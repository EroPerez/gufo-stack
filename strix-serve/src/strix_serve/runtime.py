"""Abstraccion de runtime: Podman (rootless, preferido), Docker y binario nativo.

Todos los motores se lanzan con la misma interfaz:
  up() -> handle, down(), is_running(), logs()
El handle es el nombre de contenedor (podman/docker) o el pid (natvio).
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from strix_serve.models import EngineConfig, LaunchSpec
from strix_serve import state as state_mod

CONTAINER_PREFIX = "strix-"
LABEL_KEY = "strix-serve.managed"
LABEL_VALUE = "true"


class RuntimeError_(Exception):
    """Fallo de runtime mostrado al usuario sin traceback."""


@dataclass
class Plan:
    """Que lanzar: comando, entorno, dispositivos y montajes."""

    command: list[str]
    env: dict[str, str] = field(default_factory=dict)
    devices: list[str] = field(default_factory=list)
    container_port: int = 8080
    models_dir: str = ""
    models_mount: str = "/models"
    models_readonly: bool = True
    image: str = ""
    timeout_start: int = 600


def container_name(engine: str) -> str:
    return f"{CONTAINER_PREFIX}{engine}"


def _which_podman() -> str | None:
    return shutil.which("podman")


def _which_docker() -> str | None:
    return shutil.which("docker")


def detect_runtime(preference: str) -> str:
    """auto -> podman, luego docker, luego native; o la preferencia explicita."""
    if preference != "auto":
        if preference in ("podman", "docker") and not (
            _which_podman() if preference == "podman" else _which_docker()
        ):
            raise RuntimeError_(f"el runtime {preference} no esta instalado")
        return preference
    if _which_podman():
        return "podman"
    if _which_docker():
        return "docker"
    return "native"


def runtime_binary(name: str) -> str:
    if name == "podman":
        return _which_podman() or "podman"
    if name == "docker":
        return _which_docker() or "docker"
    raise RuntimeError_(f"runtime {name} no soportado aqui")


def _run_quiet(args: list[str], timeout: float = 20.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        args, capture_output=True, text=True, timeout=timeout, check=False
    )


def runtime_health(runtime_name: str) -> tuple[bool, str]:
    """Comprobacion profunda para doctor: binario presente y responde."""
    if runtime_name == "native":
        return True, "runtime nativo (subprocesos locales)"
    binary = shutil.which(runtime_name)
    if not binary:
        return False, f"{runtime_name} no esta en el PATH"
    try:
        proc = _run_quiet([binary, "info", "--format", "{{.Host.Security.Rootless}}"])
    except (subprocess.SubprocessError, OSError) as exc:
        return False, f"{runtime_name} info fallo: {exc}"
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        return False, f"{runtime_name} no responde: {detail[0] if detail else 'error'}"
    rootless = proc.stdout.strip()
    if runtime_name == "podman" and rootless == "false":
        return True, "podman disponible pero NO rootless (se prefiere rootless)"
    if runtime_name == "podman":
        return True, "podman rootless disponible"
    return True, f"{runtime_name} disponible"


class Runtime(ABC):
    name: str

    @abstractmethod
    def up(self, spec: LaunchSpec, engine: EngineConfig, plan: Plan) -> str:
        """Lanza la instancia y devuelve el handle."""

    @abstractmethod
    def down(self, handle: str, timeout: int = 30) -> None:
        """Para y elimina la instancia; no falla si ya no existe."""

    @abstractmethod
    def is_running(self, handle: str) -> bool: ...

    @abstractmethod
    def logs(
        self, handle: str, follow: bool = False, tail: int = 100, log_path: str = ""
    ) -> int:
        """Muestra logs (bloqueante con follow). Devuelve el codigo de salida."""


class ContainerRuntime(Runtime):
    """Podman y Docker comparten casi todo; solo cambian flags de grupo."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.binary = runtime_binary(name)

    def _group_flags(self) -> list[str]:
        if self.name == "podman":
            return ["--group-add", "keep-groups"]
        # Docker no entiende keep-groups: se agregan los grupos del host
        return ["--group-add", "video", "--group-add", "render"]

    def _userns_flags(self) -> list[str]:
        # keep-id solo lo soporta Podman; en Docker la imagen corre como root
        if self.name == "podman":
            uid, gid = os.getuid(), os.getgid()
            return ["--userns", f"keep-id:uid={uid},gid={gid}"]
        return []

    def up(self, spec: LaunchSpec, engine: EngineConfig, plan: Plan) -> str:
        name = container_name(spec.engine)
        # limpiar restos de una corrida anterior
        self.down(name, timeout=10)

        args = [
            self.binary, "run", "-d",
            "--name", name,
            "--label", f"{LABEL_KEY}={LABEL_VALUE}",
            "--label", f"strix-serve.engine={spec.engine}",
            "--publish", f"{spec.host}:{spec.port}:{plan.container_port}",
            "--ipc", "host",
            "--ulimit", "memlock=-1:-1",
            "--restart", "no",
        ]
        args += self._group_flags()
        args += self._userns_flags()
        for device in plan.devices:
            if Path(device).exists():
                args += ["--device", device]
        for key, value in sorted(plan.env.items()):
            args += ["-e", f"{key}={value}"]
        if plan.models_dir:
            mode = ":ro,z" if plan.models_readonly else ":z"
            args += ["-v", f"{plan.models_dir}:{plan.models_mount}{mode}"]
        args.append(plan.image)
        args += plan.command

        try:
            proc = subprocess.run(
                args, capture_output=True, text=True, timeout=120, check=False
            )
        except (subprocess.SubprocessError, OSError) as exc:
            raise RuntimeError_(f"no pude lanzar {self.name}: {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise RuntimeError_(f"{self.name} run fallo (codigo {proc.returncode}):\n{detail}")
        return name

    def down(self, handle: str, timeout: int = 30) -> None:
        if not self.is_running(handle):
            # por si quedo un contenedor detenido con nombre identico
            subprocess.run(
                [self.binary, "rm", "-f", handle],
                capture_output=True, text=True, timeout=60, check=False,
            )
            return
        subprocess.run(
            [self.binary, "stop", "-t", str(timeout), handle],
            capture_output=True, text=True, timeout=timeout + 30, check=False,
        )
        subprocess.run(
            [self.binary, "rm", "-f", handle],
            capture_output=True, text=True, timeout=60, check=False,
        )

    def is_running(self, handle: str) -> bool:
        proc = _run_quiet([self.binary, "inspect", "-f", "{{.State.Running}}", handle])
        return proc.returncode == 0 and proc.stdout.strip() == "true"

    def logs(
        self, handle: str, follow: bool = False, tail: int = 100, log_path: str = ""
    ) -> int:
        args = [self.binary, "logs", "--tail", str(tail)]
        if follow:
            args.append("-f")
        args.append(handle)
        try:
            proc = subprocess.run(args, check=False)
        except KeyboardInterrupt:
            return 130
        return proc.returncode


class NativeRuntime(Runtime):
    """Binario local: subproceso propio, logs en fichero, pid en el estado."""

    name = "native"

    def up(self, spec: LaunchSpec, engine: EngineConfig, plan: Plan) -> str:
        if not plan.command:
            raise RuntimeError_(
                f"el motor {engine.name} no define command para runtime nativo; "
                f"anadelo en [engines.{engine.name} del config.toml"
            )
        binary = plan.command[0]
        if shutil.which(binary) is None and not Path(binary).exists():
            raise RuntimeError_(f"binario '{binary}' no encontrado en el PATH")

        log_dir = state_mod.state_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{spec.engine}.log"
        env = os.environ.copy()
        env.update(plan.env)

        try:
            log_fh = open(log_path, "ab", buffering=0)
        except OSError as exc:
            raise RuntimeError_(f"no puedo escribir {log_path}: {exc}") from exc
        try:
            proc = subprocess.Popen(
                plan.command,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
                start_new_session=True,
                cwd=plan.models_dir or None,
            )
        except OSError as exc:
            log_fh.close()
            raise RuntimeError_(f"no pude lanzar {plan.command[0]}: {exc}") from exc
        finally:
            log_fh.close()
        # pequeño margen para fallos instantaneos de arranque
        time.sleep(0.3)
        if proc.poll() is not None:
            raise RuntimeError_(
                f"{plan.command[0]} termino enseguida (codigo {proc.returncode}); "
                f"ver {log_path}"
            )
        # guardamos el log_path en una variable temporal para que el llamador lo
        # persista en el estado
        self.last_log_path = str(log_path)
        return str(proc.pid)

    last_log_path = ""

    def down(self, handle: str, timeout: int = 30) -> None:
        pid = self._pid(handle)
        if pid is None:
            return
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._pid(handle) is None:
                return
            time.sleep(0.5)
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    @staticmethod
    def _pid(handle: str) -> int | None:
        try:
            pid = int(handle)
        except ValueError:
            return None
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return None
        except PermissionError:
            return pid
        # comprobar que sigue siendo nuestro: /proc/<pid>/cmdline legible
        if not Path(f"/proc/{pid}").exists():
            return None
        return pid

    def is_running(self, handle: str) -> bool:
        return self._pid(handle) is not None

    def logs(
        self, handle: str, follow: bool = False, tail: int = 100, log_path: str = ""
    ) -> int:
        path = log_path or self.last_log_path
        if not path or not Path(path).exists():
            raise RuntimeError_(f"no hay fichero de logs para el proceso {handle}")
        args = ["tail", "-n", str(tail)]
        if follow:
            args.append("-f")
        args.append(path)
        try:
            proc = subprocess.run(args, check=False)
        except KeyboardInterrupt:
            return 130
        return proc.returncode


def get_runtime(name: str) -> Runtime:
    if name in ("podman", "docker"):
        return ContainerRuntime(name)
    if name == "native":
        return NativeRuntime()
    raise RuntimeError_(f"runtime desconocido: {name}")
