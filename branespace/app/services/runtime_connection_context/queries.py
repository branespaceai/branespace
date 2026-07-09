from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from threading import Lock
from types import MappingProxyType
from typing import Any

from branespace.app.services.connections import (
    ConnectionQueryError,
    resolve_global_default_connection,
)
from branespace.app.services.connections.contract_resolution import (
    ConnectionContractResolutionError,
    resolve_activated_connection_type,
)
from branespace.kernel.domain.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.domain.secrets import SecretRef, SecretRefValidationError, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound, SecretVault, SecretVaultError

from .dtos import RuntimeConnectionResolutionError


class _OperationScopedCallback:
    __slots__ = ("_invoke", "_revoke")

    def __init__(self, callback: Callable[[Any], Any]) -> None:
        lock = Lock()
        active_callback: Callable[[Any], Any] | None = callback

        def invoke(payload: Any) -> Any:
            with lock:
                current_callback = active_callback
                if current_callback is None:
                    raise RuntimeConnectionResolutionError(
                        "bound model inference unavailable"
                    ) from None
                return current_callback(payload)

        def revoke() -> None:
            nonlocal active_callback
            with lock:
                active_callback = None

        self._invoke = invoke
        self._revoke = revoke

    def __call__(self, payload: Any) -> Any:
        return self._invoke(payload)

    def invalidate(self) -> None:
        self._revoke()


@dataclass(frozen=True, slots=True)
class RuntimeConnection:
    connection_id: str
    connection_type_id: str
    declaring_plugin_id: str
    settings: Mapping[str, Any]
    _require_secret_by_name: Callable[[str], SecretValue] = field(
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "settings", freeze_json_like(to_json_compatible(self.settings)))

    def require_secret(self, requirement_name: str) -> SecretValue:
        return self._require_secret_by_name(requirement_name)


class ProviderInvocationContext:
    __slots__ = (
        "_bound_model_inference_invoker",
        "_operation_binding_context",
        "_require_default_connection_by_type",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        selected_provider_plugin_id: str,
        vault: SecretVault,
        secret_value_recorder: Callable[[str], None] | None = None,
        operation_binding_context: Any | None = None,
        bound_model_inference_invoker: Callable[[Any], Any] | None = None,
    ) -> None:
        resolved_app_home = app_home
        resolved_source_roots = tuple(Path(root) for root in plugin_source_roots)

        def require_default_connection_by_type(connection_type_id: str) -> RuntimeConnection:
            return _resolve_default_connection(
                app_home=resolved_app_home,
                plugin_source_roots=resolved_source_roots,
                selected_provider_plugin_id=selected_provider_plugin_id,
                vault=vault,
                connection_type_id=connection_type_id,
                secret_value_recorder=secret_value_recorder,
            )

        self._operation_binding_context = require_immutable_operation_binding_context(
            operation_binding_context
        )
        self._require_default_connection_by_type = require_default_connection_by_type
        self._bound_model_inference_invoker = (
            None
            if bound_model_inference_invoker is None
            else _OperationScopedCallback(bound_model_inference_invoker)
        )

    @property
    def operation_binding_context(self) -> Any | None:
        return self._operation_binding_context

    def require_default_connection(self, connection_type_id: str) -> RuntimeConnection:
        return self._require_default_connection_by_type(connection_type_id)

    def invoke_bound_model_inference(self, payload: Any) -> Any:
        invoker = self._bound_model_inference_invoker
        if invoker is None:
            raise RuntimeConnectionResolutionError("bound model inference unavailable") from None
        return invoker(payload)

    def _invalidate_bound_invoker(self) -> None:
        invoker = self._bound_model_inference_invoker
        if invoker is None:
            return
        invoker.invalidate()
        self._bound_model_inference_invoker = None


def require_immutable_operation_binding_context(value: Any | None) -> Any | None:
    if value is None:
        return None
    if is_immutable_operation_binding_value(value):
        return value
    raise ValueError("operation_binding_context must be immutable data.")


def is_immutable_operation_binding_value(value: Any) -> bool:
    if value is None or type(value) in {str, bool, int}:
        return True
    if isinstance(value, tuple | frozenset):
        return all(is_immutable_operation_binding_value(item) for item in value)
    if is_dataclass(value) and not isinstance(value, type):
        params = getattr(type(value), "__dataclass_params__", None)
        if params is None or not params.frozen:
            return False
        return all(
            is_immutable_operation_binding_value(getattr(value, field_info.name))
            for field_info in fields(value)
        )
    return False


def _resolve_default_connection(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    selected_provider_plugin_id: str,
    vault: SecretVault,
    connection_type_id: str,
    secret_value_recorder: Callable[[str], None] | None,
) -> RuntimeConnection:
    try:
        resolved_type = resolve_activated_connection_type(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
        )
    except ConnectionContractResolutionError:
        raise RuntimeConnectionResolutionError("connection unavailable") from None

    if resolved_type.plugin_id != selected_provider_plugin_id:
        raise RuntimeConnectionResolutionError(
            "connection type not owned by selected provider plugin"
        )

    try:
        default = resolve_global_default_connection(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
        )
    except ConnectionQueryError:
        raise RuntimeConnectionResolutionError("connection unavailable") from None
    if not default.available or default.connection is None:
        if default.default_connection_id is None:
            raise RuntimeConnectionResolutionError("default connection missing")
        raise RuntimeConnectionResolutionError("default connection unavailable")

    connection = default.connection
    secret_refs = MappingProxyType(dict(connection.secret_refs))

    def require_secret_by_name(requirement_name: str) -> SecretValue:
        return _resolve_secret_by_requirement_name(
            secret_refs=secret_refs,
            vault=vault,
            requirement_name=requirement_name,
            secret_value_recorder=secret_value_recorder,
        )

    return RuntimeConnection(
        connection_id=connection.connection_id,
        connection_type_id=connection.connection_type_id,
        declaring_plugin_id=connection.declaring_plugin_id,
        settings=connection.settings,
        _require_secret_by_name=require_secret_by_name,
    )


def _resolve_secret_by_requirement_name(
    *,
    secret_refs: Mapping[str, str],
    vault: SecretVault,
    requirement_name: str,
    secret_value_recorder: Callable[[str], None] | None = None,
) -> SecretValue:
    try:
        raw_ref = secret_refs[requirement_name]
    except KeyError:
        raise RuntimeConnectionResolutionError("secret requirement missing") from None
    try:
        secret_ref = SecretRef.parse(raw_ref)
    except SecretRefValidationError:
        raise RuntimeConnectionResolutionError("secret ref unavailable") from None
    try:
        secret_value = vault.read_secret(secret_ref)
    except SecretNotFound:
        raise RuntimeConnectionResolutionError("secret value not found") from None
    except SecretVaultError:
        raise RuntimeConnectionResolutionError("secret backend unavailable") from None
    if secret_value_recorder is not None:
        secret_value_recorder(secret_value.reveal())
    return secret_value
