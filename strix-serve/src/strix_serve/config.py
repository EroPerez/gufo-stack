"""Carga y validacion de ~/.config/strix-serve/config.toml."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from strix_serve.models import Config, Defaults, EngineConfig, Profile

CONFIG_ENV = "STRIX_SERVE_CONFIG"

BUILTIN_ENGINES: dict[str, EngineConfig] = {
    "gufo": EngineConfig(
        name="gufo",
        image="ghcr.io/gufo-org/toolboxes/gufo-runtime:latest",
        binary="gufo",
        command=[
            "serve", "--host", "{host}", "--port", "{port}",
            "llm", "--model", "{model}", "--context", "{ctx}",
        ],
        env={"GUFO_MODELS_DIR": "{models_dir}"},
        devices=["/dev/kfd", "/dev/dri"],
        container_port=8080,
        ready_paths=["/ready", "/v1/models"],
        health_paths=["/v1/models"],
        npu=False,
        models_mount="/models",
        timeout_start=600,
    ),
    "halogen": EngineConfig(
        name="halogen",
        image="ghcr.io/peonist-ai/halogen-flash-server:0.23.9",
        binary="halogen",
        # La imagen no acepta argumentos: el modelo entra por variables de
        # entorno (HALOGEN_DOWNLOAD / HALOGEN_CHECKPOINT); el puerto del
        # contenedor es fijo (8731).
        command=[],
        env={
            "HALOGEN_DOWNLOAD": "{model}",
            "HALOGEN_CHECKPOINT": "{model}",
        },
        devices=["/dev/kfd", "/dev/dri", "/dev/accel/accel0"],
        container_port=8731,
        ready_paths=["/health", "/v1/models"],
        health_paths=["/v1/models"],
        npu=True,
        models_mount="/models",
        models_readonly=False,  # el primer arranque descarga los pesos a /models
        timeout_start=900,
    ),
}


class ConfigError(Exception):
    """Error de configuracion mostrado al usuario sin traceback."""


def config_path() -> Path:
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "~/.config")
    return Path(xdg).expanduser() / "strix-serve" / "config.toml"


def _merge_engine(base: EngineConfig, raw: dict, name: str) -> EngineConfig:
    known = {
        "image", "binary", "command", "env", "devices", "container_port",
        "health_paths", "ready_paths", "npu", "model_size_gib",
        "models_mount", "models_dir", "models_readonly", "served_model_name",
        "timeout_start",
    }
    unknown = set(raw) - known
    if unknown:
        raise ConfigError(
            f"[engines.{name}] claves desconocidas: {', '.join(sorted(unknown))}"
        )
    return EngineConfig(
        name=name,
        image=raw.get("image", base.image),
        binary=raw.get("binary", base.binary),
        command=raw.get("command", list(base.command)),
        env={**base.env, **raw.get("env", {})},
        devices=raw.get("devices", list(base.devices)),
        container_port=int(raw.get("container_port", base.container_port)),
        health_paths=raw.get("health_paths", list(base.health_paths)),
        ready_paths=raw.get("ready_paths", list(base.ready_paths)),
        npu=bool(raw.get("npu", base.npu)),
        model_size_gib=float(raw.get("model_size_gib", base.model_size_gib)),
        models_mount=raw.get("models_mount", base.models_mount),
        models_dir=str(raw.get("models_dir", base.models_dir)),
        models_readonly=bool(raw.get("models_readonly", base.models_readonly)),
        served_model_name=raw.get("served_model_name", base.served_model_name),
        timeout_start=int(raw.get("timeout_start", base.timeout_start)),
    )


def _load_defaults(raw: dict) -> Defaults:
    known = {
        "engine", "host", "port", "ctx", "models_dir", "runtime", "health_timeout",
        "health_interval", "stop_timeout", "npu",
    }
    unknown = set(raw) - known
    if unknown:
        raise ConfigError(f"[defaults] claves desconocidas: {', '.join(sorted(unknown))}")
    d = Defaults()
    d.engine = str(raw.get("engine", d.engine))
    d.host = str(raw.get("host", d.host))
    d.port = int(raw.get("port", d.port))
    d.ctx = int(raw.get("ctx", d.ctx))
    d.models_dir = str(raw.get("models_dir", d.models_dir))
    d.runtime = str(raw.get("runtime", d.runtime))
    d.health_timeout = int(raw.get("health_timeout", d.health_timeout))
    d.health_interval = float(raw.get("health_interval", d.health_interval))
    d.stop_timeout = int(raw.get("stop_timeout", d.stop_timeout))
    d.npu = bool(raw.get("npu", d.npu))
    if d.runtime not in ("auto", "podman", "docker", "native"):
        raise ConfigError(f"[defaults] runtime invalido: {d.runtime}")
    return d


def _load_profile(name: str, raw: dict) -> Profile:
    known = {
        "engine", "model", "ctx", "port", "quant", "extra_args", "env",
        "npu", "model_size_gib",
    }
    unknown = set(raw) - known
    if unknown:
        raise ConfigError(
            f"[profiles.{name}] claves desconocidas: {', '.join(sorted(unknown))}"
        )
    if "engine" not in raw or "model" not in raw:
        raise ConfigError(f"[profiles.{name}] hacen falta 'engine' y 'model'")
    return Profile(
        name=name,
        engine=str(raw["engine"]),
        model=str(raw["model"]),
        ctx=int(raw.get("ctx", 32768)),
        port=int(raw.get("port", 8080)),
        quant=str(raw.get("quant", "")),
        extra_args=[str(a) for a in raw.get("extra_args", [])],
        env={str(k): str(v) for k, v in raw.get("env", {}).items()},
        npu=bool(raw.get("npu", False)),
        model_size_gib=float(raw.get("model_size_gib", 0.0)),
    )


def load_config(path: Path | None = None) -> Config:
    """Carga el config.toml; si no existe, usa los valores integrados."""
    cfg_path = path or config_path()
    if not cfg_path.exists():
        return Config(
            defaults=Defaults(),
            engines=dict(BUILTIN_ENGINES),
            profiles={},
            path=str(cfg_path),
        )
    try:
        with open(cfg_path, "rb") as fh:
            raw = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"TOML invalido en {cfg_path}: {exc}") from exc

    known_top = {"defaults", "engines", "profiles"}
    unknown_top = set(raw) - known_top
    if unknown_top:
        raise ConfigError(
            f"secciones desconocidas en {cfg_path}: {', '.join(sorted(unknown_top))}"
        )

    defaults = _load_defaults(raw.get("defaults", {}))

    engines: dict[str, EngineConfig] = {}
    for name, base in BUILTIN_ENGINES.items():
        engines[name] = base
    for name, engine_raw in raw.get("engines", {}).items():
        if not isinstance(engine_raw, dict):
            raise ConfigError(f"[engines.{name}] debe ser una tabla")
        base = engines.get(name, EngineConfig(name=name))
        engines[name] = _merge_engine(base, engine_raw, name)

    profiles: dict[str, Profile] = {}
    for name, profile_raw in raw.get("profiles", {}).items():
        if not isinstance(profile_raw, dict):
            raise ConfigError(f"[profiles.{name}] debe ser una tabla")
        profile = _load_profile(name, profile_raw)
        if profile.engine not in engines:
            raise ConfigError(
                f"[profiles.{name}] motor desconocido: {profile.engine} "
                f"(disponibles: {', '.join(sorted(engines))})"
            )
        profiles[name] = profile

    if defaults.engine not in engines:
        raise ConfigError(f"[defaults] motor desconocido: {defaults.engine}")

    return Config(defaults=defaults, engines=engines, profiles=profiles, path=str(cfg_path))
