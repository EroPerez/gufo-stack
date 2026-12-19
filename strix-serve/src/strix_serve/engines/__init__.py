"""Registro de motores: nombre -> implementacion."""

from __future__ import annotations

from strix_serve.engines.base import Engine, EngineError
from strix_serve.engines.gufo import GufoEngine
from strix_serve.engines.halogen import HalogenEngine
from strix_serve.models import EngineConfig, LaunchSpec

_REGISTRY: dict[str, type[Engine]] = {
    "gufo": GufoEngine,
    "halogen": HalogenEngine,
}


class GenericEngine(Engine):
    """Motor declarativo sin logica propia: solo plantillas del config.toml."""

    def resolve_model(self, spec: LaunchSpec, container: bool) -> str:
        return spec.model

    def estimate_bytes(self, spec: LaunchSpec) -> int:
        if spec.model_size_gib > 0:
            return int(spec.model_size_gib * 1024**3)
        return int(self.config.model_size_gib * 1024**3)


def get_engine(config: EngineConfig) -> Engine:
    """Motor propio si existe; si no, el generico de plantillas."""
    cls = _REGISTRY.get(config.name, GenericEngine)
    return cls(config)


__all__ = ["get_engine", "Engine", "EngineError"]
