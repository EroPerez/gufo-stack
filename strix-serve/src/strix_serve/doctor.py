"""Doctor: comprobaciones previas de Strix Halo antes de arrancar.

Se ejecuta automaticamente en cada `up` (salvo --no-doctor) y con el
comando `strix-serve doctor`. Devuelve una lista de Check; cualquier
Check con nivel ERROR impide arrancar.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from strix_serve import conflict, memory
from strix_serve.models import Check, EngineConfig, LaunchSpec, Level
from strix_serve.runtime import detect_runtime, runtime_health


def _check_rw(path: str) -> Check:
    p = Path(path)
    if not p.exists():
        return Check(Level.ERROR, path, "no existe (¿driver ROCm instalado?)")
    readable = os.access(path, os.R_OK)
    writable = os.access(path, os.W_OK)
    if readable and writable:
        return Check(Level.OK, path, "presente, lectura/escritura OK")
    perms = oct(p.stat().st_mode & 0o777)
    return Check(
        Level.ERROR, path,
        f"sin permisos completos ({perms}); ¿el usuario esta en los grupos "
        f"'render' y 'video'?",
    )


def _check_groups() -> Check:
    try:
        import grp

        gids = set(os.getgroups())
        group_names = set()
        for gid in gids:
            try:
                group_names.add(grp.getgrgid(gid).gr_name)
            except KeyError:
                continue
    except (OSError, ImportError):
        return Check(Level.WARN, "grupos", "no pude leer los grupos del usuario")
    wanted = {"render", "video"}
    have = wanted & group_names
    if have:
        return Check(Level.OK, "grupos", f"perteneces a: {', '.join(sorted(have))}")
    return Check(
        Level.ERROR, "grupos",
        "el usuario no esta en 'render' ni 'video': rootless podman "
        "(keep-groups) no podra abrir la GPU",
    )


def _check_render_nodes() -> Check:
    dri = Path("/dev/dri")
    nodes = sorted(dri.glob("renderD*")) if dri.is_dir() else []
    if not nodes:
        return Check(Level.ERROR, "/dev/dri/renderD*", "no hay nodos render")
    return Check(Level.OK, "/dev/dri/renderD*", ", ".join(n.name for n in nodes))


def _check_npu() -> list[Check]:
    checks: list[Check] = []
    accel = Path("/dev/accel/accel0")
    if accel.exists():
        checks.append(Check(Level.OK, "/dev/accel/accel0", "presente (NPU XDNA)"))
    else:
        checks.append(Check(
            Level.ERROR, "/dev/accel/accel0",
            "no existe: la NPU no esta disponible (¿firmware/driver amdxdna?)",
        ))
    module = Path("/sys/module/amdxdna")
    if module.exists():
        checks.append(Check(Level.OK, "modulo amdxdna", "cargado"))
    else:
        checks.append(Check(
            Level.ERROR, "modulo amdxdna",
            "no cargado: instala el driver xdna de AMD o el del kernel",
        ))
    try:
        cmdline = Path("/proc/cmdline").read_text(encoding="utf-8")
    except OSError:
        cmdline = ""
    if re.search(r"amd_iommu=off", cmdline):
        checks.append(Check(
            Level.WARN, "IOMMU",
            "amd_iommu=off en el cmdline: la NPU lo necesita activo",
        ))
    else:
        checks.append(Check(Level.OK, "IOMMU", "no desactivado en el cmdline"))
    # reloj de fabrica: Halogen lo exige para trabajar con NPU al lado de la GPU
    if shutil.which("systemctl"):
        proc = subprocess.run(
            ["systemctl", "is-active", "halogen-fabric-clock"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if proc.stdout.strip() == "active":
            checks.append(Check(Level.OK, "halogen-fabric-clock", "activo"))
        else:
            checks.append(Check(
                Level.WARN, "halogen-fabric-clock",
                "inactivo: Halogen puede rechazar arrancar con NPU "
                "(instala la unidad de deploy/host/)",
            ))
    return checks


def _check_memory(spec: LaunchSpec | None, need_bytes: int) -> list[Check]:
    checks: list[Check] = []
    gtt_total, gtt_used = memory.gtt_limits()
    if gtt_total is not None:
        pct = (gtt_used or 0) * 100 // gtt_total
        checks.append(Check(
            Level.OK, "GTT (memoria unificada)",
            f"{memory.fmt_bytes(gtt_used)} / {memory.fmt_bytes(gtt_total)} ({pct}%)",
        ))
    pages = memory.ttm_pages_limit()
    if pages is not None:
        limit_bytes = pages * memory.PAGE
        checks.append(Check(
            Level.OK, "limite TTM",
            f"{pages} paginas = {memory.fmt_bytes(limit_bytes)}",
        ))
    else:
        checks.append(Check(
            Level.WARN, "limite TTM",
            "no encontrado en /proc/cmdline ni en sysfs; no puedo validar la memoria",
        ))
    fits, detail = memory.would_fit(need_bytes)
    if need_bytes <= 0:
        checks.append(Check(Level.WARN, "tamano del modelo", detail))
    elif fits:
        checks.append(Check(Level.OK, "cabida en memoria", detail))
    else:
        checks.append(Check(Level.ERROR, "cabida en memoria", detail))
    avail = memory.mem_available()
    if avail is not None:
        checks.append(Check(Level.OK, "RAM disponible", memory.fmt_bytes(avail)))
    return checks


def _check_port(port: int, host: str, stoppable: bool = False) -> Check:
    if conflict.port_in_use(port, host):
        owner = conflict.port_owner(port)
        if stoppable:
            return Check(
                Level.WARN, f"puerto {port}",
                f"ocupado por {owner}; se detendra automaticamente al arrancar",
            )
        return Check(
            Level.ERROR, f"puerto {port}",
            f"ocupado por {owner}; liberalo o usa --port otro",
        )
    return Check(Level.OK, f"puerto {port}", "libre")


def _check_runtime(pref: str) -> list[Check]:
    checks: list[Check] = []
    try:
        chosen = detect_runtime(pref)
    except Exception as exc:
        return [Check(Level.ERROR, "runtime", str(exc))]
    healthy, detail = runtime_health(chosen)
    level = Level.OK if healthy else Level.ERROR
    if healthy and "NO rootless" in detail:
        level = Level.WARN
    checks.append(Check(level, f"runtime ({chosen})", detail))
    if chosen != "native" and pref == "auto":
        other = "docker" if chosen == "podman" else "podman"
        if shutil.which(other):
            checks.append(Check(Level.OK, f"fallback {other}", "instalado"))
    return checks


def _check_selinux(container: bool) -> Check | None:
    if not shutil.which("getenforce"):
        return None
    proc = subprocess.run(
        ["getenforce"], capture_output=True, text=True, timeout=10, check=False
    )
    mode = proc.stdout.strip()
    if mode != "Enforcing":
        return Check(Level.OK, "SELinux", f"{mode or 'desconocido'}")
    if not container:
        return Check(Level.OK, "SELinux", "Enforcing (irrelevante en runtime nativo)")
    bool_proc = subprocess.run(
        ["getsebool", "container_use_devices"],
        capture_output=True, text=True, timeout=10, check=False,
    )
    if "on" in bool_proc.stdout:
        return Check(Level.OK, "SELinux container_use_devices", "activado")
    return Check(
        Level.WARN, "SELinux container_use_devices",
        "desactivado con SELinux Enforcing: el contenedor puede no ver la GPU "
        "(sudo setsebool -P container_use_devices true)",
    )


def _check_memlock(container: bool) -> Check:
    try:
        import resource

        soft, _hard = resource.getrlimit(resource.RLIMIT_MEMLOCK)
    except (ImportError, ValueError, OSError):
        return Check(Level.WARN, "memlock", "no pude leer el limite")
    if soft == resource.RLIM_INFINITY:
        return Check(Level.OK, "memlock", "sin limite")
    if container:
        return Check(
            Level.OK, "memlock",
            f"limite {soft} bytes (el contenedor usa --ulimit memlock=-1:-1)",
        )
    return Check(
        Level.WARN, "memlock",
        f"limite {soft} bytes; en nativo puede fallar el registro de memoria "
        "(sube RLIMIT_MEMLOCK)",
    )


def _check_models_dir(spec: LaunchSpec | None) -> Check | None:
    if spec is None:
        return None
    directory = Path(spec.models_dir).expanduser()
    if directory.is_dir():
        return Check(Level.OK, "directorio de modelos", str(directory))
    return Check(
        Level.WARN, "directorio de modelos",
        f"{directory} no existe aun (se creara al descargar modelos)",
    )


def _check_occupants(npu: bool) -> list[Check]:
    """Quien tiene hoy la GPU/puerto y si 'up' puede liberarlos."""
    checks: list[Check] = []
    for occupant in conflict.all_occupants(npu=npu):
        if occupant.stoppable:
            checks.append(Check(
                Level.WARN, "GPU/puerto ocupados",
                f"{occupant.description} (up lo detendra automaticamente)",
            ))
        else:
            checks.append(Check(
                Level.ERROR, "GPU/puerto ocupados",
                f"{occupant.description} (no se puede detener solo)",
            ))
    return checks


def run_doctor(
    engine: EngineConfig,
    spec: LaunchSpec | None = None,
    need_bytes: int = 0,
    npu: bool = False,
) -> list[Check]:
    """Ejecuta todas las comprobaciones; `spec=None` usa valores por defecto."""
    checks: list[Check] = []
    checks.append(_check_rw("/dev/kfd"))
    checks.append(_check_groups())
    checks.append(_check_render_nodes())

    if npu:
        checks.extend(_check_npu())

    checks.extend(_check_memory(spec, need_bytes))

    port = spec.port if spec else 8080
    host = spec.host if spec else "0.0.0.0"
    container = (spec.runtime if spec else "auto") != "native"
    occupant_checks = _check_occupants(npu)
    stoppable = all(c.level is not Level.ERROR for c in occupant_checks) and bool(
        occupant_checks
    )
    checks.append(_check_port(port, host, stoppable=stoppable))
    checks.extend(occupant_checks)
    checks.extend(_check_runtime(spec.runtime if spec else "auto"))
    selinux = _check_selinux(container)
    if selinux:
        checks.append(selinux)
    checks.append(_check_memlock(container))
    models = _check_models_dir(spec)
    if models:
        checks.append(models)
    return checks


def has_errors(checks: list[Check]) -> bool:
    return any(c.failed for c in checks)
