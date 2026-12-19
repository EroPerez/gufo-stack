"""Persistencia del estado de la instancia (state.json) con bloqueo."""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from strix_serve.models import InstanceState


def state_dir() -> Path:
    override = os.environ.get("STRIX_SERVE_STATE_DIR")
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME", "~/.local/state")
    return Path(xdg).expanduser() / "strix-serve"


def state_path() -> Path:
    return state_dir() / "state.json"


def lock_path() -> Path:
    return state_dir() / "lock"


class StateLock:
    """Bloqueo exclusivo para evitar dos 'up' a la vez."""

    def __init__(self) -> None:
        self._fh = None

    def acquire(self, blocking: bool = True) -> bool:
        state_dir().mkdir(parents=True, exist_ok=True)
        self._fh = open(lock_path(), "a+")
        flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
        try:
            fcntl.flock(self._fh, flags)
        except OSError:
            self._fh.close()
            self._fh = None
            return False
        self._fh.seek(0)
        self._fh.truncate()
        self._fh.write(f"{os.getpid()}\n")
        self._fh.flush()
        return True

    def release(self) -> None:
        if self._fh is not None:
            fcntl.flock(self._fh, fcntl.LOCK_UN)
            self._fh.close()
            self._fh = None

    def __enter__(self) -> "StateLock":
        if not self.acquire():
            raise RuntimeError("otro proceso strix-serve esta en marcha")
        return self

    def __exit__(self, *exc) -> None:
        self.release()


@contextmanager
def lock(blocking: bool = True):
    lk = StateLock()
    if not lk.acquire(blocking):
        raise RuntimeError("otro proceso strix-serve esta en marcha (state/lock)")
    try:
        yield
    finally:
        lk.release()


def load_state() -> InstanceState | None:
    path = state_path()
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    try:
        return InstanceState(
            engine=str(raw["engine"]),
            model=str(raw["model"]),
            ctx=int(raw["ctx"]),
            port=int(raw["port"]),
            host=str(raw.get("host", "0.0.0.0")),
            runtime=str(raw["runtime"]),
            handle=str(raw["handle"]),
            started_at=float(raw.get("started_at", 0.0)),
            profile=str(raw.get("profile", "")),
            quant=str(raw.get("quant", "")),
            extra_args=[str(a) for a in raw.get("extra_args", [])],
            env={str(k): str(v) for k, v in raw.get("env", {}).items()},
            npu=bool(raw.get("npu", False)),
            log_path=str(raw.get("log_path", "")),
            models_dir=str(raw.get("models_dir", "")),
        )
    except (KeyError, TypeError, ValueError):
        return None


def save_state(state: InstanceState) -> None:
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "engine": state.engine,
        "model": state.model,
        "ctx": state.ctx,
        "port": state.port,
        "host": state.host,
        "runtime": state.runtime,
        "handle": state.handle,
        "started_at": state.started_at,
        "profile": state.profile,
        "quant": state.quant,
        "extra_args": state.extra_args,
        "env": state.env,
        "npu": state.npu,
        "log_path": state.log_path,
        "models_dir": state.models_dir,
        "updated_at": time.time(),
    }
    # escritura atomica: tmp en el mismo directorio + rename
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".state-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, state_path())
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def clear_state() -> None:
    try:
        state_path().unlink(missing_ok=True)
    except OSError:
        pass
