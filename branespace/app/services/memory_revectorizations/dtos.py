from __future__ import annotations

import re
from dataclasses import dataclass

__all__: tuple[str, ...] = ()

_TARGET_INSPECTION_UNAVAILABLE_REASON = (
    "Memory revectorization embedding target inspection unavailable."
)
_MAX_IDENTIFIER_CHARACTERS = 255
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class _MemoryRevectorizationTargetInspectionUnavailable(RuntimeError):
    """Fixed internal failure for the autonomous revectorization target gate."""


@dataclass(frozen=True, slots=True, repr=False)
class _EligibleMemoryRevectorizationEmbeddingTarget:
    """Callable-free evidence that one exact target may proceed to binding resolution."""

    provider_id: str
    provider_plugin_id: str
    model_id: str
    capability_name: str
    risk_class: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str
    connection_type_digest: str

    def __post_init__(self) -> None:
        try:
            _require_identifier("provider_id", self.provider_id)
            _require_identifier("provider_plugin_id", self.provider_plugin_id)
            _require_identifier("model_id", self.model_id)
            _require_identifier("connection_type_id", self.connection_type_id)
            _require_sha256_digest(self.connection_type_digest)
            if (
                self.provider_id == self.provider_plugin_id
                or self.capability_name != "model.embed"
                or self.risk_class != "high"
                or self.provider_class != "local_runtime"
                or self.data_egress_class != "local_process"
            ):
                raise ValueError
        except Exception:
            raise ValueError(_TARGET_INSPECTION_UNAVAILABLE_REASON) from None

    def __repr__(self) -> str:
        return "<eligible Memory revectorization embedding target>"


def _require_identifier(field_name: str, value: object) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value) > _MAX_IDENTIFIER_CHARACTERS
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise ValueError(f"{field_name} is invalid")
    return value


def _require_sha256_digest(value: object) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError
    return value
