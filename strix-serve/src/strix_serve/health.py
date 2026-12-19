"""Healthcheck HTTP con timeout y reintentos (stdlib, sin dependencias)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass
class Probe:
    ok: bool
    status: int = 0
    detail: str = ""
    model_ids: list[str] | None = None


def probe(url: str, timeout: float = 3.0) -> Probe:
    """Una sola consulta GET a `url`."""
    request = urllib.request.Request(url, method="GET")
    request.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(65536).decode("utf-8", "replace")
            status = response.status
    except urllib.error.HTTPError as exc:
        return Probe(False, exc.code, f"HTTP {exc.code} en {url}")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return Probe(False, 0, f"{url} -> {reason}")

    model_ids: list[str] | None = None
    if body.strip().startswith("{"):
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("data"), list):
            model_ids = [
                str(item.get("id", ""))
                for item in payload["data"]
                if isinstance(item, dict)
            ]
    return Probe(status == 200, status, f"{url} -> {status}", model_ids)


def wait_ready(
    urls: list[str],
    timeout: float,
    interval: float = 3.0,
    served_model: str = "",
    on_tick=None,
    cancelled=None,
) -> tuple[str, float]:
    """Repite el sondeo hasta que uno de `urls` responda 200.

    - `served_model`: si la API lista modelos, exige que aparezca ese id.
    - `on_tick(probe)`: callback por intento (para la barra de progreso).
    - `cancelled()`: devuelve True para abortar (SIGINT/SIGTERM).
    Devuelve (url_que_respondio, segundos_transcurridos).
    Lanza TimeoutError si se agota el plazo o KeyboardInterrupt si se cancela.
    """
    if not urls:
        raise ValueError("wait_ready sin urls")
    start = time.monotonic()
    deadline = start + timeout
    last = Probe(False, 0, "sin intentos")
    while True:
        if cancelled is not None and cancelled():
            raise KeyboardInterrupt
        for url in urls:
            result = probe(url)
            last = result
            if on_tick is not None:
                on_tick(result)
            if result.ok:
                if served_model and result.model_ids is not None:
                    if served_model not in result.model_ids:
                        last = Probe(
                            False, result.status,
                            f"el modelo '{served_model}' aun no aparece en /v1/models",
                        )
                        continue
                return url, time.monotonic() - start
        elapsed = time.monotonic() - start
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"sin respuesta en {timeout:.0f}s (ultimo intento: {last.detail})"
            )
        sleep_for = min(interval, max(0.2, deadline - time.monotonic() - elapsed))
        # dormir en cortos trozos para reaccionar a senales
        end = time.monotonic() + sleep_for
        while time.monotonic() < end:
            if cancelled is not None and cancelled():
                raise KeyboardInterrupt
            time.sleep(0.2)


def quick_status(url: str, timeout: float = 2.0) -> tuple[bool, str]:
    """Para 'status': un sondeo rapido sin esperas."""
    result = probe(url, timeout=timeout)
    if result.ok:
        return True, "responde 200"
    return False, result.detail
