"""Orquestacion del ciclo de vida: up, down, restart, status, logs.

Reglas de diseno:
  - un solo lock (state/lock) evita dos operaciones a la vez;
  - antes de `up` se ejecuta el doctor (salvo --no-doctor);
  - si algo ocupa la GPU o el puerto, se detiene limpiamente tras confirmar
    (o con --force / --yes) y se verifica que libero la memoria;
  - si el healthcheck falla o llega SIGINT/SIGTERM, el contenedor recien
    lanzado se detiene para no dejar la GPU ocupada.
"""

from __future__ import annotations

import signal
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from strix_serve import conflict, health, memory, output, state as state_mod
from strix_serve.config import Config
from strix_serve.doctor import run_doctor, has_errors
from strix_serve.engines import EngineError, get_engine
from strix_serve.models import InstanceState, LaunchSpec
from strix_serve.runtime import (
    LABEL_KEY,
    LABEL_VALUE,
    RuntimeError_,
    detect_runtime,
    get_runtime,
)


class LifecycleError(Exception):
    """Error de ciclo de vida mostrado al usuario sin traceback."""


@dataclass
class CancelFlag:
    """Marca la senal recibida (SIGINT/SIGTERM) durante esperas largas."""

    fired: int = 0

    def __call__(self) -> bool:
        return self.fired != 0

    @property
    def exit_code(self) -> int:
        return 128 + (self.fired or signal.SIGINT)


@contextmanager
def catch_signals(flag: CancelFlag):
    def handler(signum, _frame):
        flag.fired = signum

    previous = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        previous[sig] = signal.signal(sig, handler)
    try:
        yield flag
    finally:
        for sig, old in previous.items():
            signal.signal(sig, old)


def fmt_uptime(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    minutes, secs = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {secs}s"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {minutes}m"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h"


def build_spec(
    cfg: Config,
    *,
    engine: str | None = None,
    model: str | None = None,
    profile: str | None = None,
    port: int | None = None,
    ctx: int | None = None,
    quant: str | None = None,
    extra_args: list[str] | None = None,
    runtime: str | None = None,
    host: str | None = None,
    npu: bool | None = None,
    health_timeout: int | None = None,
    require_model: bool = True,
) -> LaunchSpec:
    """Resuelve la especificacion: profile -> CLI -> defaults."""
    defaults = cfg.defaults
    prof = None
    if profile:
        prof = cfg.profiles.get(profile)
        if prof is None:
            known = ", ".join(sorted(cfg.profiles)) or "(ninguno)"
            raise LifecycleError(
                f"perfil '{profile}' no existe en {cfg.path}; disponibles: {known}"
            )

    engine_name = engine or (prof.engine if prof else None) or defaults.engine
    if engine_name not in cfg.engines:
        known = ", ".join(sorted(cfg.engines))
        raise LifecycleError(f"motor '{engine_name}' desconocido (disponibles: {known})")

    resolved_model = model or (prof.model if prof else "") or ""
    if not resolved_model and require_model:
        raise LifecycleError(
            "falta el modelo: usa --model <nombre_o_ruta> o --profile <nombre>"
        )

    spec = LaunchSpec(
        engine=engine_name,
        model=resolved_model,
        ctx=ctx or (prof.ctx if prof else defaults.ctx),
        port=port or (prof.port if prof else defaults.port),
        host=host or defaults.host,
        quant=quant or (prof.quant if prof else ""),
        runtime=runtime or defaults.runtime,
        models_dir=defaults.models_dir,
        npu=defaults.npu if npu is None else npu,
        profile=profile or "",
        health_timeout=health_timeout or 0,  # 0 = usar timeout_start del motor
        health_interval=defaults.health_interval,
        stop_timeout=defaults.stop_timeout,
        model_size_gib=prof.model_size_gib if prof else 0.0,
    )
    if prof:
        spec.env.update(prof.env)
        spec.extra_args.extend(prof.extra_args)
        if npu is None and prof.npu:
            spec.npu = True
    if extra_args:
        spec.extra_args.extend(extra_args)
    # el motor puede traer su propio directorio de modelos (p. ej. halogen)
    engine_models_dir = cfg.engines[engine_name].models_dir
    if engine_models_dir:
        spec.models_dir = engine_models_dir
    return spec


def _probe_host(host: str) -> str:
    return "127.0.0.1" if host in ("0.0.0.0", "", "::", "[::]") else host


def _urls_for(spec: LaunchSpec, paths: list[str]) -> list[str]:
    base = f"http://{_probe_host(spec.host)}:{spec.port}"
    return [base + path for path in paths]


def _ask_to_stop(occupants: list[conflict.Occupant], force: bool, assume_yes: bool) -> None:
    listing = "\n".join(f"  - {o.description}" for o in occupants)
    if force or assume_yes:
        return
    import sys

    if not sys.stdin.isatty():
        raise LifecycleError(
            f"la GPU/puerto la ocupan:\n{listing}\n"
            "sin terminal no puedo confirmar: relanza con --force (o --yes)"
        )
    question = (
        f"La GPU/puerto los ocupa:\n{listing}\n"
        "¿Detenerlos para continuar? [s/N]: "
    )
    answer = output.console.confirm(question, default=False, abort=False)
    if not answer:
        raise LifecycleError("cancelado por el usuario; nada se ha tocado")


def _stop_all(occupants: list[conflict.Occupant], stop_timeout: int) -> None:
    for occupant in occupants:
        output.step(f"Deteniendo {occupant.description}...")
        try:
            conflict.stop_occupant(occupant, timeout=stop_timeout)
        except RuntimeError as exc:
            raise LifecycleError(str(exc)) from exc
        output.ok("detenido")


def _gpu_settled(npu: bool, seconds: int = 10) -> bool:
    """Espera a que la GPU se libere tras detener un motor."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if not conflict.gpu_occupants(npu=npu):
            return True
        time.sleep(0.5)
    return not conflict.gpu_occupants(npu=npu)


def _managed_containers() -> list[tuple[str, str]]:
    """Contenedores con nuestra label: [(nombre, runtime)]."""
    import shutil

    found: list[tuple[str, str]] = []
    for runtime_name in ("podman", "docker"):
        if not shutil.which(runtime_name):
            continue
        proc = subprocess.run(
            [runtime_name, "ps", "--filter", f"label={LABEL_KEY}={LABEL_VALUE}",
             "--format", "{{.Names}}"],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if proc.returncode == 0:
            for name in proc.stdout.split():
                found.append((name, runtime_name))
    return found


def _tail_logs(runtime_name: str, handle: str, log_path: str = "", lines: int = 30) -> str:
    try:
        proc = subprocess.run(
            [runtime_name, "logs", "--tail", str(lines), handle]
            if runtime_name in ("podman", "docker")
            else ["tail", "-n", str(lines), log_path],
            capture_output=True, text=True, timeout=20, check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return ""
    text = (proc.stdout or proc.stderr or "").strip()
    return text


def up(
    cfg: Config,
    spec: LaunchSpec,
    *,
    force: bool = False,
    assume_yes: bool = False,
    no_doctor: bool = False,
) -> int:
    engine_cfg = cfg.engines[spec.engine]
    engine = get_engine(engine_cfg)

    try:
        runtime_name = detect_runtime(spec.runtime)
    except RuntimeError_ as exc:
        output.die(str(exc))
    container = runtime_name != "native"

    # 1) modelo: fallar temprano con un mensaje claro
    try:
        engine.resolve_model(spec, container)
        need_bytes = engine.estimate_bytes(spec)
    except EngineError as exc:
        output.die(str(exc))

    with state_mod.lock():
        # 3) conflictos: GPU y puerto (tambien alimenta al doctor)
        occupants = conflict.all_occupants(npu=spec.npu)
        unstoppables = [o for o in occupants if not o.stoppable]
        if unstoppables:
            listing = "\n".join(f"  - {o.description}" for o in unstoppables)
            output.die(
                "la GPU/puerto los ocupa algo que no puedo detener:\n"
                f"{listing}\nresuelvelo a mano y vuelve a intentarlo"
            )

        # 2) doctor
        if no_doctor:
            output.warn("doctor omitido (--no-doctor)")
        else:
            output.step("Ejecutando doctor...")
            checks = run_doctor(engine_cfg, spec, need_bytes=need_bytes, npu=spec.npu)
            output.print_checks(checks)
            if has_errors(checks):
                output.die(
                    "el doctor ha detectado errores; corrigelos o usa --no-doctor"
                )

        if occupants:
            _ask_to_stop(occupants, force=force, assume_yes=assume_yes)
            _stop_all(occupants, spec.stop_timeout)
            if not _gpu_settled(spec.npu):
                output.warn("la GPU sigue ocupada tras detener; puede tardar")
        if conflict.port_in_use(spec.port, spec.host):
            owner = conflict.port_owner(spec.port)
            output.die(
                f"el puerto {spec.port} sigue ocupado por {owner}; "
                "usa --port para elegir otro"
            )

        # 4) lanzar
        plan = engine.build_plan(spec, runtime_name)
        runtime = get_runtime(runtime_name)
        output.step(
            f"Lanzando {spec.engine} / {spec.model} "
            f"(ctx {spec.ctx}, puerto {spec.port}, runtime {runtime_name})..."
        )
        try:
            handle = runtime.up(spec, engine_cfg, plan)
        except RuntimeError_ as exc:
            output.die(str(exc))

        flag = CancelFlag()
        urls = _urls_for(spec, engine.ready_paths())
        served = engine.served_model(spec)
        started = time.monotonic()
        timeout_s = float(spec.health_timeout or plan.timeout_start or 600)

        def on_tick(_probe):
            elapsed = time.monotonic() - started
            output.console.print(
                f"  [dim]esperando {urls[0]} ({elapsed:.0f}s)[/dim]",
                end="\r",
            )

        try:
            with catch_signals(flag):
                url, elapsed = health.wait_ready(
                    urls,
                    timeout=timeout_s,
                    interval=spec.health_interval,
                    served_model=served,
                    on_tick=on_tick,
                    cancelled=flag,
                )
        except TimeoutError as exc:
            output.console.print()
            log_path = getattr(runtime, "last_log_path", "")
            detail = _tail_logs(runtime_name, handle, log_path)
            runtime.down(handle, spec.stop_timeout)
            output.error(f"el motor no arranco: {exc}")
            if detail:
                output.error("ultimas lineas del log:")
                output.err_console.print(detail)
            output.error("intenta ver los logs completos: strix-serve logs --tail 200")
            return 1
        except KeyboardInterrupt:
            output.console.print()
            output.warn("interrumpido: deteniendo el motor para liberar la GPU")
            runtime.down(handle, spec.stop_timeout)
            raise SystemExit(flag.exit_code)

        # 5) guardar estado
        saved = InstanceState(
            engine=spec.engine,
            model=spec.model,
            ctx=spec.ctx,
            port=spec.port,
            host=spec.host,
            runtime=runtime_name,
            handle=handle,
            started_at=time.time(),
            profile=spec.profile,
            quant=spec.quant,
            extra_args=list(spec.extra_args),
            env=dict(spec.env),
            npu=spec.npu,
            log_path=getattr(runtime, "last_log_path", ""),
            models_dir=spec.models_dir,
        )
        state_mod.save_state(saved)

    output.console.print()
    output.ok(f"listo en {elapsed:.1f}s -> {url}")
    output.endpoint_panel(saved.endpoint, spec.engine, spec.model)
    _print_status_body(saved)
    return 0


def down(cfg: Config, *, stop_timeout: int | None = None) -> int:
    timeout = stop_timeout or cfg.defaults.stop_timeout
    stopped: list[str] = []
    with state_mod.lock():
        saved = state_mod.load_state()
        if saved is not None:
            runtime = get_runtime(saved.runtime)
            if runtime.is_running(saved.handle):
                output.step(
                    f"Deteniendo {saved.engine} / {saved.model} "
                    f"(pid/contenedor {saved.handle})..."
                )
                runtime.down(saved.handle, timeout)
                stopped.append(f"{saved.engine}/{saved.model}")
            else:
                # limpieza por si quedo el contenedor detenido
                runtime.down(saved.handle, timeout)
        # barrido de restos con nuestra label (estado perdido, up a medias)
        for name, runtime_name in _managed_containers():
            if saved is not None and name == f"strix-{saved.engine}":
                continue
            output.step(f"Limpiando contenedor huérfano '{name}'...")
            get_runtime(runtime_name).down(name, timeout)
            stopped.append(name)
        state_mod.clear_state()

    if not stopped:
        output.info("nada que detener: no hay instancia strix-serve activa")
        return 0
    output.ok(f"detenido: {', '.join(stopped)}; memoria liberada")
    rows = memory.summary_rows()
    if rows:
        output.console.print(output.memory_table(rows))
    return 0


def restart(cfg: Config, *, force: bool = False, assume_yes: bool = False,
            no_doctor: bool = False) -> int:
    saved = state_mod.load_state()
    if saved is None:
        raise LifecycleError("no hay instancia registrada; usa strix-serve up")
    spec = LaunchSpec(
        engine=saved.engine,
        model=saved.model,
        ctx=saved.ctx,
        port=saved.port,
        host=saved.host,
        quant=saved.quant,
        extra_args=list(saved.extra_args),
        env=dict(saved.env),
        runtime=saved.runtime,
        models_dir=saved.models_dir or cfg.defaults.models_dir,
        npu=saved.npu,
        profile=saved.profile,
        health_timeout=0,  # el motor pone su timeout_start
        health_interval=cfg.defaults.health_interval,
        stop_timeout=cfg.defaults.stop_timeout,
    )
    output.step("Reiniciando la instancia...")
    down(cfg)
    return up(cfg, spec, force=True, assume_yes=True, no_doctor=no_doctor)


def _print_status_body(saved: InstanceState) -> None:
    from rich.table import Table

    engine_running = get_runtime(saved.runtime).is_running(saved.handle)
    table = Table(show_header=False, box=None, padding=(0, 2))
    table.add_column("k", style="cyan")
    table.add_column("v")
    table.add_row("motor", saved.engine)
    table.add_row("modelo", saved.model)
    if saved.profile:
        table.add_row("perfil", saved.profile)
    table.add_row("runtime", saved.runtime)
    table.add_row("estado", "[green]corriendo[/green]" if engine_running else "[red]detenido[/red]")
    if engine_running:
        table.add_row("uptime", fmt_uptime(time.time() - saved.started_at))
    table.add_row("endpoint", saved.endpoint)
    table.add_row("healthcheck", _health_line(saved))
    output.console.print(table)
    rows = memory.summary_rows()
    if rows:
        output.console.print(output.memory_table(rows))


def _health_line(saved: InstanceState) -> str:
    base = f"http://{_probe_host(saved.host)}:{saved.port}"
    for path in ("/v1/models", "/ready", "/health"):
        ok, detail = health.quick_status(base + path)
        if ok:
            return f"[green]{path} responde 200[/green]"
    return f"[red]sin respuesta[/red] ({detail})"


def status(cfg: Config) -> int:
    saved = state_mod.load_state()
    if saved is None:
        output.info("ninguna instancia strix-serve registrada")
        # aun asi, avisar de quien tenga la GPU
        occupants = conflict.gpu_occupants(npu=False)
        if occupants:
            output.warn("la GPU la tiene:")
            for occupant in occupants:
                output.warn(f"  - {occupant.description}")
        rows = memory.summary_rows()
        if rows:
            output.console.print(output.memory_table(rows))
        return 0

    _print_status_body(saved)

    # avisar de otros ocupantes de la GPU (p. ej. gufo-stack)
    others = [
        o for o in conflict.gpu_occupants(npu=saved.npu)
        if o.handle != saved.handle
    ]
    if others:
        output.warn("otros procesos con la GPU abierta:")
        for occupant in others:
            output.warn(f"  - {occupant.description}")
    if conflict.port_in_use(saved.port, saved.host):
        owner = conflict.port_owner(saved.port)
        if f"'{saved.handle}'" not in owner and saved.engine not in owner:
            output.warn(f"el puerto {saved.port} lo toca tambien: {owner}")
    return 0


def logs(
    cfg: Config,
    *,
    follow: bool = False,
    tail: int = 100,
    which: str = "",
) -> int:
    saved = state_mod.load_state()
    if which:
        # logs de un contenedor cualquiera (compatibilidad con gufo-stack)
        runtime_name = "podman"
        import shutil

        if not shutil.which(runtime_name):
            output.die("podman no esta instalado")
        try:
            proc = subprocess.run(
                ["podman", "logs", "--tail", str(tail)]
                + (["-f"] if follow else [])
                + [which],
                check=False,
            )
        except KeyboardInterrupt:
            return 130
        return proc.returncode
    if saved is None:
        output.die("no hay instancia strix-serve registrada; usa strix-serve up")
    runtime = get_runtime(saved.runtime)
    return runtime.logs(saved.handle, follow=follow, tail=tail, log_path=saved.log_path)
