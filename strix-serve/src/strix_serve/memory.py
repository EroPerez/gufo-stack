"""Lectura de memoria unificada / GTT / TTM en Strix Halo (gfx1151).

Fuentes, por orden:
  1. sysfs de amdgpu: mem_info_gtt_total/used, mem_info_vram_total/used
  2. limite TTM: /proc/cmdline (`ttm.pages_limit=`) o
     /sys/module/amdttm/parameters/pages_limit (paginas de 4 KiB)
  3. /proc/meminfo: RAM disponible del sistema
Todo es opcional: si un fichero no existe, la fila se omite.
"""

from __future__ import annotations

import re
from pathlib import Path

GIB = 1024 ** 3
PAGE = 4096

DRM_DIR = Path("/sys/class/drm")


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _find_card_device() -> Path | None:
    """Devuelve el device amdgpu de la tarjeta integrada (gfx1151)."""
    if not DRM_DIR.is_dir():
        return None
    for card in sorted(DRM_DIR.glob("card[0-9]*")):
        device = card / "device"
        if (device / "vendor").exists():
            try:
                vendor = (device / "vendor").read_text().strip()
            except OSError:
                continue
            if vendor == "0x1002":  # AMD
                return device
    return None


def gtt_limits() -> tuple[int | None, int | None]:
    """(total_bytes, used_bytes) de GTT, si el sysfs lo expone."""
    device = _find_card_device()
    if device is None:
        return None, None
    total = _read_int(device / "mem_info_gtt_total")
    used = _read_int(device / "mem_info_gtt_used")
    return total, used


def vram_limits() -> tuple[int | None, int | None]:
    device = _find_card_device()
    if device is None:
        return None, None
    total = _read_int(device / "mem_info_vram_total")
    used = _read_int(device / "mem_info_vram_used")
    return total, used


def ttm_pages_limit() -> int | None:
    """Limite TTM en paginas de 4 KiB (kernel cmdline o modulo amdttm)."""
    for candidate in (
        Path("/sys/module/amdttm/parameters/pages_limit"),
        Path("/sys/module/ttm/parameters/pages_limit"),
    ):
        value = _read_int(candidate)
        if value is not None and value > 0:
            return value
    try:
        cmdline = Path("/proc/cmdline").read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r"(?:^|\s)ttm\.pages_limit=(\d+)", cmdline)
    if match:
        return int(match.group(1))
    return None


def mem_available() -> int | None:
    try:
        lines = Path("/proc/meminfo").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) * 1024
    return None


def fmt_bytes(value: int | None) -> str:
    if value is None:
        return "desconocido"
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TiB"


def summary_rows() -> list[tuple[str, str]]:
    """Filas para la tabla de estado."""
    rows: list[tuple[str, str]] = []
    gtt_total, gtt_used = gtt_limits()
    if gtt_total is not None:
        pct = f" ({gtt_used * 100 // gtt_total}%)" if gtt_used and gtt_total else ""
        rows.append(("GTT", f"{fmt_bytes(gtt_used)} / {fmt_bytes(gtt_total)}{pct}"))
    vram_total, vram_used = vram_limits()
    if vram_total is not None:
        pct = f" ({vram_used * 100 // vram_total}%)" if vram_used and vram_total else ""
        rows.append(("VRAM (carve-out)", f"{fmt_bytes(vram_used)} / {fmt_bytes(vram_total)}{pct}"))
    pages = ttm_pages_limit()
    if pages is not None:
        rows.append(("Limite TTM", f"{pages} paginas = {fmt_bytes(pages * PAGE)}"))
    avail = mem_available()
    if avail is not None:
        rows.append(("RAM disponible", fmt_bytes(avail)))
    return rows


def would_fit(need_bytes: int) -> tuple[bool, str]:
    """¿Cabe `need_bytes` en la memoria unificada? Devuelve (cabe, detalle).

    En Strix Halo el GPU ve dos fondos: el carve-out VRAM (BIOS) y el GTT
    (RAM del sistema). La suma es lo que puede ocupar el modelo.
    """
    if need_bytes <= 0:
        return True, "tamano de modelo desconocido; se omite la comprobacion"

    pools: list[tuple[str, int]] = []
    vram_total, _ = vram_limits()
    if vram_total:
        pools.append(("carve-out VRAM", vram_total))
    gtt_total, _ = gtt_limits()
    if gtt_total:
        pages = ttm_pages_limit()
        if pages is not None:
            gtt_total = min(gtt_total, pages * PAGE)
        pools.append(("GTT (RAM del sistema)", gtt_total))
    if not pools:
        avail = mem_available()
        if avail:
            pools.append(("RAM disponible", avail))
        else:
            return True, "sin datos de memoria; se omite la comprobacion"

    capacity = sum(value for _label, value in pools)
    breakdown = " + ".join(f"{label} {fmt_bytes(value)}" for label, value in pools)
    margin = capacity - need_bytes
    detail = (
        f"necesita ~{fmt_bytes(need_bytes)}; memoria unificada: {breakdown} "
        f"= {fmt_bytes(capacity)}; holgura "
        f"{fmt_bytes(margin) if margin >= 0 else '-' + fmt_bytes(-margin)}"
    )
    return margin >= 0, detail
