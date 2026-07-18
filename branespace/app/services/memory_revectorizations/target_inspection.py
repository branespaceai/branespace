from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.connections.contract_resolution import (
    ResolvedConnectionType,
    resolve_activated_connection_type,
)
from branespace.app.services.plugin_runtime import (
    ModelEmbeddingProviderAuthorityDescriptor,
    PluginRuntimeLoadingResult,
    runtime_admission_unavailable_reason,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.model_inference_authority import (
    DATA_EGRESS_CLASS_LOCAL_PROCESS,
    PROVIDER_CLASS_LOCAL_RUNTIME,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)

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
                or self.capability_name != MODEL_EMBED_CAPABILITY_NAME
                or self.risk_class != MODEL_EMBED_REQUIRED_RISK_CLASS.value
                or self.provider_class != PROVIDER_CLASS_LOCAL_RUNTIME
                or self.data_egress_class != DATA_EGRESS_CLASS_LOCAL_PROCESS
            ):
                raise ValueError
        except Exception:
            raise ValueError(_TARGET_INSPECTION_UNAVAILABLE_REASON) from None

    def __repr__(self) -> str:
        return "<eligible Memory revectorization embedding target>"


def _inspect_memory_revectorization_target_eligibility(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_snapshot: PluginRuntimeLoadingResult,
    provider_id: str,
    model_id: str,
) -> _EligibleMemoryRevectorizationEmbeddingTarget:
    """Admit only one exact activated local, process-local, secretless target.

    This gate intentionally stops before ``model.provider_options.v1``. Its
    callable-free result supplies the selector and authority identity to the
    later exact model-embedding binding resolver; it is not a model catalog or
    a general provider-inspection surface.
    """

    eligibility: _EligibleMemoryRevectorizationEmbeddingTarget | None = None
    try:
        normalized_provider_id = _require_identifier("provider_id", provider_id)
        normalized_model_id = _require_identifier("model_id", model_id)
        source_roots = _snapshot_source_roots(plugin_source_roots)
        provider = _exact_embedding_provider(
            runtime_snapshot,
            provider_id=normalized_provider_id,
        )
        authority = _exact_local_embedding_authority(
            runtime_snapshot,
            provider=provider,
        )
        connection_type_id = authority.connection_type_id
        if connection_type_id is None:
            raise ValueError
        resolved_connection_type = resolve_activated_connection_type(
            home,
            source_roots,
            connection_type_id,
        )
        connection_type_digest = _require_secretless_provider_connection(
            resolved_connection_type,
            provider=provider,
            connection_type_id=connection_type_id,
        )
        eligibility = _EligibleMemoryRevectorizationEmbeddingTarget(
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            model_id=normalized_model_id,
            capability_name=provider.capability_name,
            risk_class=provider.risk_class.value,
            provider_class=authority.provider_class,
            data_egress_class=authority.data_egress_class,
            connection_type_id=connection_type_id,
            connection_type_digest=connection_type_digest,
        )
    except Exception:
        pass
    if eligibility is None:
        raise _MemoryRevectorizationTargetInspectionUnavailable(
            _TARGET_INSPECTION_UNAVAILABLE_REASON
        ) from None
    return eligibility


def _exact_embedding_provider(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider_id: str,
) -> ActiveCapabilityProviderDescriptor:
    if type(runtime_snapshot) is not PluginRuntimeLoadingResult:
        raise ValueError
    if (
        runtime_admission_unavailable_reason(
            runtime_snapshot,
            caller_plugin_id=None,
        )
        is not None
    ):
        raise ValueError
    registry = runtime_snapshot.active_capabilities
    if type(registry) is not ActiveCapabilityRegistry or not registry.sealed:
        raise ValueError
    matches = tuple(
        candidate for candidate in registry.descriptors() if candidate.provider_id == provider_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActiveCapabilityProviderDescriptor:
        raise ValueError
    provider = matches[0]
    exact = ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
    )
    if (
        provider != exact
        or provider.capability_name != MODEL_EMBED_CAPABILITY_NAME
        or provider.risk_class is not MODEL_EMBED_REQUIRED_RISK_CLASS
        or runtime_admission_unavailable_reason(
            runtime_snapshot,
            caller_plugin_id=provider.provider_plugin_id,
        )
        is not None
    ):
        raise ValueError
    return exact


def _exact_local_embedding_authority(
    runtime_snapshot: PluginRuntimeLoadingResult,
    *,
    provider: ActiveCapabilityProviderDescriptor,
) -> ModelEmbeddingProviderAuthorityDescriptor:
    authorities = runtime_snapshot.model_embedding_authorities
    if type(authorities) is not tuple or any(
        type(candidate) is not ModelEmbeddingProviderAuthorityDescriptor
        for candidate in authorities
    ):
        raise ValueError
    matches = tuple(
        candidate
        for candidate in authorities
        if candidate.provider_id == provider.provider_id
        and candidate.provider_plugin_id == provider.provider_plugin_id
    )
    if len(matches) != 1:
        raise ValueError
    authority = matches[0]
    exact = ModelEmbeddingProviderAuthorityDescriptor(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    if (
        authority != exact
        or authority.provider_class != PROVIDER_CLASS_LOCAL_RUNTIME
        or authority.data_egress_class != DATA_EGRESS_CLASS_LOCAL_PROCESS
        or authority.connection_type_id is None
    ):
        raise ValueError
    return exact


def _require_secretless_provider_connection(
    resolved: ResolvedConnectionType,
    *,
    provider: ActiveCapabilityProviderDescriptor,
    connection_type_id: str,
) -> str:
    if (
        type(resolved) is not ResolvedConnectionType
        or type(resolved.plugin_id) is not str
        or resolved.plugin_id != provider.provider_plugin_id
        or type(resolved.connection_type_id) is not str
        or resolved.connection_type_id != connection_type_id
        or not isinstance(resolved.settings_schema, Mapping)
        or type(resolved.required_secret_names) is not frozenset
        or type(resolved.allowed_secret_names) is not frozenset
        or resolved.required_secret_names
        or resolved.allowed_secret_names
    ):
        raise ValueError
    return _require_sha256_digest(resolved.digest)


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError
    roots = tuple(Path(root).expanduser() for root in source_roots)
    if not roots:
        raise ValueError
    return roots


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
