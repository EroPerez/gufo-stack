"""Deteccion y liberacion de conflictos: puerto y GPU (memoria unificada).

Antes de 'up' se comprueba:
  - el puerto destino esta libre (o quien lo ocupa)
  - la GPU (/dev/kfd, y /dev/accel/accel0 si hay NPU) no la usa otro motor
Ocupantes conocidos:
  - strix-serve  : contenedor con nuestra label o el proceso del estado
  - gufo-stack   : contenedores stack-gufo* (unidades Quadlet del stack actual)
  - desconocidos : se informa y NO se matan; hay que resolverlos a mano
"""

from __future__ import annotations

import re
import shutil
import socket
import subprocess
from dataclasses import dataclass

from strix_serve import state as state_mod
from strix_serve.models import InstanceState
from strix_serve.runtime import (
    LABEL_KEY,
    LABEL_VALUE,
    ContainerRuntime,
    NativeRuntime,
    get_runtime,
)


@dataclass
class Occupant:
    kind: str  # strix | gufo-stack | desconocido
    description: str
    handle: str = ""  # contenedor o pid, para detenerlo
    runtime_name: str = ""

    @property
    def stoppable(self) -> bool:
        return self.kind in ("strix", "gufo-stack")


def port_in_use(port: int, host: str = "0.0.0.0") -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host if host else "0.0.0.0", port))
        except OSError:
            return True
    return False


def port_owner(port: int) -> str:
    """Quien escucha en `port`, con la mejor informacion disponible."""
    # 1) contenedores publicando ese puerto
    for runtime_name in ("podman", "docker"):
        if shutil.which(runtime_name) is None:
            continue
        proc = subprocess.run(
            [runtime_name, "ps", "--format", "{{.Names}}\t{{.Ports}}"],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if proc.returncode != 0:
            continue
        for line in proc.stdout.splitlines():
            name, _, ports = line.partition("\t")
            if re.search(rf":{port}\b", ports):
                return f"contenedor {runtime_name} '{name}'"
    # 2) proceso local (ss -p: solo ve los propios sin permisos extra)
    if shutil.which("ss"):
        proc = subprocess.run(
            ["ss", "-ltnpH", f"sport = :{port}"],
            capture_output=True, text=True, timeout=20, check=False,
        )
        match = re.search(r'users:\(\("([^"]+)",pid=(\d+)', proc.stdout)
        if match:
            return f"proceso {match.group(1)} (pid {match.group(2)})"
    return "proceso desconocido"


def _container_pids(runtime_name: str) -> dict[int, str]:
    """pid del host -> nombre de contenedor, para todos los que corren."""
    binary = shutil.which(runtime_name)
    if not binary:
        return {}
    proc = subprocess.run(
        [binary, "ps", "--format", "{{.Names}}"],
        capture_output=True, text=True, timeout=20, check=False,
    )
    if proc.returncode != 0:
        return {}
    mapping: dict[int, str] = {}
    names = [n for n in proc.stdout.split() if n]
    if not names:
        return mapping
    inspect = subprocess.run(
        [binary, "inspect", "-f",
         "{{.Name}} {{.State.Pid}}"] + names,
        capture_output=True, text=True, timeout=30, check=False,
    )
    if inspect.returncode != 0:
        return mapping
    for line in inspect.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                mapping[int(parts[1])] = parts[0].lstrip("/")
            except ValueError:
                continue
    return mapping


def _pids_using(device: str) -> list[int]:
    if not shutil.which("fuser"):
        return []
    try:
        proc = subprocess.run(
            ["fuser", device], capture_output=True, text=True, timeout=10, check=False
        )
    except (subprocess.SubprocessError, OSError):
        return []
    pids: list[int] = []
    for token in proc.stdout.split():
        if token.isdigit():
            pids.append(int(token))
    return pids


def _cmdline(pid: int) -> str:
    try:
        raw = open(f"/proc/{pid}/cmdline", "rb").read().decode("utf-8", "replace")
    except OSError:
        return ""
    return raw.replace("\x00", " ").strip()[:120]


def gpu_occupants(npu: bool = False) -> list[Occupant]:
    """Procesos/contenedores con la GPU (y la NPU si aplica) abierta."""
    devices = ["/dev/kfd"]
    if npu:
        devices.append("/dev/accel/accel0")
    pids: set[int] = set()
    for device in devices:
        pids.update(_pids_using(device))

    own = {__import__("os").getpid(), __import__("os").getppid()}
    pids -= own
    if not pids:
        return []

    container_pids: dict[int, str] = {}
    for runtime_name in ("podman", "docker"):
        container_pids.update(_container_pids(runtime_name))

    occupants: list[Occupant] = []
    seen_containers: set[str] = set()
    for pid in sorted(pids):
        container = container_pids.get(pid)
        if container:
            if container in seen_containers:
                continue
            seen_containers.add(container)
            if container.startswith("strix-"):
                occupants.append(
                    Occupant("strix", f"contenedor strix-serve '{container}'",
                             handle=container, runtime_name=_runtime_of(container))
                )
            elif container.startswith("stack-"):
                occupants.append(
                    Occupant("gufo-stack", f"instancia de gufo-stack '{container}'",
                             handle=container, runtime_name="podman")
                )
            else:
                occupants.append(
                    Occupant("desconocido", f"contenedor '{container}' con la GPU abierta")
                )
        else:
            cmd = _cmdline(pid) or f"pid {pid}"
            occupants.append(
                Occupant("desconocido", f"proceso con la GPU abierta: {cmd}")
            )
    return occupants


def _runtime_of(container: str) -> str:
    for runtime_name in ("podman", "docker"):
        if shutil.which(runtime_name) is None:
            continue
        proc = subprocess.run(
            [runtime_name, "inspect", "-f", "{{.Config.Labels}}", container],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if proc.returncode == 0 and f"{LABEL_KEY}={LABEL_VALUE}" in proc.stdout:
            return runtime_name
    return "podman"


def state_occupant() -> Occupant | None:
    """La instancia que registra state.json, si sigue corriendo."""
    saved = state_mod.load_state()
    if saved is None:
        return None
    try:
        runtime = get_runtime(saved.runtime)
    except Exception:
        return None
    if runtime.is_running(saved.handle):
        return Occupant(
            "strix",
            f"instancia strix-serve: {saved.engine} / {saved.model} "
            f"(puerto {saved.port})",
            handle=saved.handle,
            runtime_name=saved.runtime,
        )
    return None


def all_occupants(npu: bool = False) -> list[Occupant]:
    found: list[Occupant] = []
    seen: set[str] = set()

    def add(item: Occupant | None) -> None:
        if item is None:
            return
        key = item.description
        if key in seen:
            return
        seen.add(key)
        found.append(item)

    add(state_occupant())
    for item in gpu_occupants(npu=npu):
        add(item)
    return found


def stop_occupant(occupant: Occupant, timeout: int = 30) -> None:
    """Detiene un ocupante de forma limpia y verifica que libero la GPU."""
    if not occupant.stoppable:
        raise RuntimeError(f"no se puede detener automaticamente: {occupant.description}")
    if occupant.kind == "gufo-stack":
        # unidades Quadlet de gufo-stack: systemd es quien las gestiona
        subprocess.run(
            ["systemctl", "--user", "stop", f"{occupant.handle}.service"],
            capture_output=True, text=True, timeout=timeout + 30, check=False,
        )
        # por si no era unidad systemd (contenedor suelto)
        for runtime_name in ("podman", "docker"):
            if shutil.which(runtime_name):
                subprocess.run(
                    [runtime_name, "stop", "-t", str(timeout), occupant.handle],
                    capture_output=True, text=True, timeout=timeout + 30, check=False,
                )
                subprocess.run(
                    [runtime_name, "rm", "-f", occupant.handle],
                    capture_output=True, text=True, timeout=60, check=False,
                )
                break
        return
    # strix-serve: runtime conocido desde el estado o desde la label
    runtime_name = occupant.runtime_name or "podman"
    if occupant.handle and occupant.handle.isdigit():
        NativeRuntime().down(occupant.handle, timeout=timeout)
    else:
        get_runtime(runtime_name).down(occupant.handle, timeout=timeout)


def wait_port_free(port: int, host: str, seconds: int = 15) -> bool:
    import time

    deadline = time.time() + seconds
    while time.time() < deadline:
        if not port_in_use(port, host):
            return True
        time.sleep(0.5)
    return not port_in_use(port, host)


def describe_state(saved: InstanceState | None) -> str:
    if saved is None:
        return "ninguna"
    return f"{saved.engine} / {saved.model} (puerto {saved.port})"
