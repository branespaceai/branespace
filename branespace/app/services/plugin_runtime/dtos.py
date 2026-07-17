from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

APP_LIFECYCLE_READY_SIGNAL = "app.lifecycle.ready"
PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE = "kernel.plugin.runtime.observation.recorded"
PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE = "kernel.plugins.runtime"
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_MODEL_EMBED_MAX_IDENTIFIER_CHARACTERS = 255


class PluginRuntimeLoadState(StrEnum):
    LOADED = "loaded"
    SKIPPED_NOT_ACTIVATED = "skipped_not_activated"
    SKIPPED_NO_RUNTIME_ENTRYPOINT = "skipped_no_runtime_entrypoint"
    FAILED_IMPORT = "failed_import"
    FAILED_ENTRYPOINT = "failed_entrypoint"
    FAILED_PROVIDER_VALIDATION = "failed_provider_validation"


@dataclass(frozen=True)
class ActivatedPluginManifestDigest:
    plugin_id: str
    manifest_digest: str
    runtime_artifact_revision: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "plugin_id", require_non_empty("plugin_id", self.plugin_id))
        object.__setattr__(
            self,
            "manifest_digest",
            validate_sha256_digest("manifest_digest", self.manifest_digest),
        )
        if self.runtime_artifact_revision is not None:
            object.__setattr__(
                self,
                "runtime_artifact_revision",
                validate_sha256_digest(
                    "runtime_artifact_revision",
                    self.runtime_artifact_revision,
                ),
            )


@dataclass(frozen=True)
class AppLifecycleHookDescriptor:
    hook_id: str
    hook_plugin_id: str
    signal_name: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "hook_id", require_non_empty("hook_id", self.hook_id))
        object.__setattr__(
            self,
            "hook_plugin_id",
            require_non_empty("hook_plugin_id", self.hook_plugin_id),
        )
        object.__setattr__(
            self,
            "signal_name",
            validate_app_lifecycle_signal(self.signal_name),
        )


ProviderHandler = Callable[..., Any]


@dataclass(frozen=True)
class ProviderHandlerReference:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    handler: ProviderHandler
    accepts_context: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider_id",
            require_non_empty("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        if not callable(self.handler):
            raise TypeError("provider handler must be callable.")
        object.__setattr__(
            self,
            "accepts_context",
            provider_handler_accepts_context(self.handler),
        )


@dataclass(frozen=True)
class ModelInferenceProviderAuthorityDescriptor:
    provider_id: str
    provider_plugin_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider_id", require_non_empty("provider_id", self.provider_id))
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "provider_class",
            require_non_empty("provider_class", self.provider_class),
        )
        object.__setattr__(
            self,
            "data_egress_class",
            require_non_empty("data_egress_class", self.data_egress_class),
        )
        if self.connection_type_id is not None:
            object.__setattr__(
                self,
                "connection_type_id",
                require_non_empty("connection_type_id", self.connection_type_id),
            )


@dataclass(frozen=True)
class ModelEmbeddingProviderAuthorityDescriptor:
    provider_id: str
    provider_plugin_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None = None

    def __post_init__(self) -> None:
        provider_id = require_non_empty("provider_id", self.provider_id)
        provider_plugin_id = require_non_empty(
            "provider_plugin_id",
            self.provider_plugin_id,
        )
        provider_class = require_non_empty("provider_class", self.provider_class)
        data_egress_class = require_non_empty(
            "data_egress_class",
            self.data_egress_class,
        )
        connection_type_id = self.connection_type_id
        if connection_type_id is not None:
            connection_type_id = require_non_empty(
                "connection_type_id",
                connection_type_id,
            )
        object.__setattr__(self, "provider_id", provider_id)
        object.__setattr__(self, "provider_plugin_id", provider_plugin_id)
        object.__setattr__(self, "provider_class", provider_class)
        object.__setattr__(self, "data_egress_class", data_egress_class)
        object.__setattr__(self, "connection_type_id", connection_type_id)


ModelEmbeddingTargetResolver = Callable[[str], Mapping[str, object]]


@dataclass(frozen=True)
class ModelEmbeddingTargetResolverReference:
    provider_id: str
    provider_plugin_id: str
    resolver: ModelEmbeddingTargetResolver = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider_id",
            require_non_empty("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        validate_model_embedding_target_resolver(self.resolver)

    def resolve(self, model_id: str) -> Mapping[str, object]:
        model_id = require_model_embedding_identifier("model_id", model_id)
        return self.resolver(model_id)


@dataclass(frozen=True)
class AppLifecycleHookInspectionResult:
    hook_id: str
    hook_plugin_id: str
    signal_name: str


@dataclass(frozen=True)
class AppLifecycleHookDeliveryInspectionResult:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    state: str
    detail: str


@dataclass(frozen=True)
class AppLifecycleSignalDeliveryInspectionResult:
    signal_name: str
    delivered_count: int
    skipped_count: int
    failed_count: int
    hook_results: tuple[AppLifecycleHookDeliveryInspectionResult, ...]


@dataclass(frozen=True)
class PluginRuntimeObservationResult:
    event_id: str
    sequence: int


@dataclass(frozen=True)
class ProviderContractSidecarResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    steward_plugin_id: str
    contract_id: str
    contract_digest: str

    def __post_init__(self) -> None:
        for field_name in (
            "provider_id",
            "provider_plugin_id",
            "capability_name",
            "steward_plugin_id",
            "contract_id",
        ):
            object.__setattr__(
                self,
                field_name,
                require_non_empty(field_name, getattr(self, field_name)),
            )
        for field_name in (
            "activated_manifest_digest",
            "runtime_artifact_revision",
            "contract_digest",
        ):
            object.__setattr__(
                self,
                field_name,
                validate_sha256_digest(field_name, getattr(self, field_name)),
            )


@dataclass(frozen=True)
class PluginRuntimeLoadResult:
    plugin_id: str
    state: PluginRuntimeLoadState
    detail: str
    provider_ids: tuple[str, ...] = ()
    provider_handler_ids: tuple[str, ...] = ()
    provider_contract_sidecars: tuple[ProviderContractSidecarResult, ...] = ()


@dataclass(frozen=True)
class ActiveProviderInspectionResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str
    handler_registered: bool = False
    handler_accepts_context: bool = False


@dataclass(frozen=True)
class PluginRuntimeInspectionResult:
    source_roots: tuple[Path, ...]
    source_error_count: int
    source_conflict_count: int
    lifecycle_error: str | None
    activation_error: str | None
    plugin_results: tuple[PluginRuntimeLoadResult, ...]
    loaded_plugin_count: int
    skipped_not_activated_count: int
    skipped_no_runtime_entrypoint_count: int
    failed_import_count: int
    failed_entrypoint_count: int
    failed_provider_validation_count: int
    active_provider_count: int
    active_providers: tuple[ActiveProviderInspectionResult, ...]
    app_lifecycle_hook_count: int
    app_lifecycle_hooks: tuple[AppLifecycleHookInspectionResult, ...]
    provider_handler_count: int = 0
    provider_contract_sidecar_count: int = 0
    provider_contract_sidecar_omitted_count: int = 0
    provider_contract_sidecars: tuple[ProviderContractSidecarResult, ...] = ()
    activated_plugin_count: int = 0
    activated_plugin_omitted_count: int = 0
    activated_plugins: tuple[ActivatedPluginManifestDigest, ...] = ()
    started: bool = False
    app_lifecycle_ready_delivery: AppLifecycleSignalDeliveryInspectionResult | None = None


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    value = value if type(value) is str else str.__str__(value)
    if type(value) is not str or value != value.strip() or not value:
        raise ValueError(f"{field_name} must not be empty or padded.")
    return value


def validate_sha256_digest(field_name: str, value: str) -> str:
    value = require_non_empty(field_name, value)
    if _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a lowercase SHA-256 digest.")
    return value


def validate_app_lifecycle_signal(signal_name: str) -> str:
    signal_name = require_non_empty("signal_name", signal_name)
    if signal_name != APP_LIFECYCLE_READY_SIGNAL:
        raise ValueError("app lifecycle signal is not supported.")
    return signal_name


def validate_model_embedding_target_resolver(
    resolver: ModelEmbeddingTargetResolver,
) -> None:
    if not callable(resolver):
        raise TypeError("model embedding target resolver must be callable.")
    if inspect.iscoroutinefunction(resolver):
        raise TypeError("model embedding target resolver must be synchronous.")
    try:
        signature = inspect.signature(resolver)
    except (TypeError, ValueError) as exc:
        raise TypeError("model embedding target resolver signature must be inspectable.") from exc
    parameters = tuple(signature.parameters.values())
    if (
        len(parameters) != 1
        or parameters[0].kind
        not in {
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        }
        or parameters[0].default is not inspect.Parameter.empty
    ):
        raise TypeError("model embedding target resolver must accept exactly one model id.")


def require_model_embedding_identifier(field_name: str, value: Any) -> str:
    value = require_non_empty(field_name, value)
    if len(value) > _MODEL_EMBED_MAX_IDENTIFIER_CHARACTERS:
        raise ValueError(f"{field_name} is too long.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ValueError(f"{field_name} must contain only Unicode scalar values.")
    return value


def provider_handler_accepts_context(handler: ProviderHandler) -> bool:
    try:
        signature = inspect.signature(handler)
    except (TypeError, ValueError) as exc:
        raise TypeError("provider handler signature must be inspectable.") from exc

    positional = [
        parameter
        for parameter in signature.parameters.values()
        if parameter.kind
        in {
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        }
    ]
    required_positional = [
        parameter for parameter in positional if parameter.default is inspect.Parameter.empty
    ]
    required_keyword_only = [
        parameter
        for parameter in signature.parameters.values()
        if parameter.kind is inspect.Parameter.KEYWORD_ONLY
        and parameter.default is inspect.Parameter.empty
    ]
    has_varargs = any(
        parameter.kind is inspect.Parameter.VAR_POSITIONAL
        for parameter in signature.parameters.values()
    )
    has_varkwargs = any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in signature.parameters.values()
    )

    if required_keyword_only:
        raise TypeError("provider handler must not require keyword-only arguments.")
    if len(required_positional) > 2:
        raise TypeError("provider handler must accept request or request and context.")
    if has_varargs and has_varkwargs and len(required_positional) == 0:
        return False
    if len(required_positional) == 1:
        return False
    if len(required_positional) == 2:
        return True
    raise TypeError("provider handler must accept request or request and context.")
