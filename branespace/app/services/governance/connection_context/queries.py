from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, fields, is_dataclass, replace
from pathlib import Path
from threading import Condition, Lock, get_ident
from types import MappingProxyType, MethodType
from typing import Any

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.governance.connections import (
    ConnectionQueryError,
    ConnectionRecordResult,
    resolve_global_default_connection,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    resolve_activated_connection_type_in_session,
)
from branespace.app.services.governance.connections.lifecycle.dtos import ConnectionDefinitionReview
from branespace.app.services.governance.connections.lifecycle.queries import (
    CONNECTION_QUERY_OPERATION_ERRORS,
    resolve_global_default_connection_in_session,
)
from branespace.app.services.governance.connections.lifecycle.storage import connection_storage
from branespace.kernel.domain.substrate.connections import ConnectionRecord, ConnectionStatus
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretRefValidationError,
    SecretValue,
)
from branespace.kernel.ports.substrate.secrets import SecretNotFound, SecretVault, SecretVaultError
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery

from .dtos import RuntimeConnectionResolutionError


def _same_authority_guard(first, second):
    """Compare callable ownership without invoking caller-defined equality."""
    return first is second or (
        type(first) is MethodType
        and type(second) is MethodType
        and first.__self__ is second.__self__
        and first.__func__ is second.__func__
    )


@dataclass(frozen=True, slots=True)
class _ConnectionValidationAuthority:
    """Own fresh authority together with validation of the exact captured record."""

    authority_guard: Callable[[], bool]
    validate_record: Callable[[ConnectionRecord], None]

    def __post_init__(self):
        if not callable(self.authority_guard) or not callable(self.validate_record):
            raise RuntimeConnectionResolutionError("connection unavailable")

    def __call__(self, record):
        if self.authority_guard() is not True:
            raise RuntimeConnectionResolutionError("connection unavailable")
        if self.validate_record(record) is not None:
            raise RuntimeConnectionResolutionError("connection unavailable")


_CONNECTION_VALIDATION_CALL = _ConnectionValidationAuthority.__call__


def _register_connection_callback(scope, callback, validator, *, unavailable_message):
    if type(validator) is _ConnectionValidationAuthority:
        if type(validator).__call__ is not _CONNECTION_VALIDATION_CALL:
            raise RuntimeConnectionResolutionError(unavailable_message)
        return scope.register_with_authority_owner(
            callback,
            authority_guard=validator.authority_guard,
            unavailable_message=unavailable_message,
        )
    return scope.register(callback, unavailable_message=unavailable_message)


class _OperationScope:
    """Scope callbacks and reauthorize new host access or effects.

    Prepared-request consumption retains the same current-authority boundary.
    This does not cancel provider code or revoke a value/effect already released.
    """

    __slots__ = (
        "_active",
        "_authority_guard",
        "_callbacks",
        "_condition",
        "_in_flight",
        "_next_token",
        "_owner_thread_id",
    )

    def __init__(self, *, authority_guard: Callable[[], bool] | None = None) -> None:
        if authority_guard is not None and not callable(authority_guard):
            raise RuntimeConnectionResolutionError("provider operation unavailable") from None
        self._active = True
        self._authority_guard = authority_guard
        self._callbacks: dict[int, tuple[Callable[[Any], Any], Callable | None]] = {}
        self._condition = Condition(Lock())
        self._in_flight = 0
        self._next_token = 0
        self._owner_thread_id = get_ident()

    def register(
        self,
        callback: Callable[[Any], Any],
        *,
        unavailable_message: str,
    ) -> _OperationScopedCallback:
        return self._register(callback, unavailable_message=unavailable_message)

    def register_with_authority_owner(
        self, callback, *, authority_guard, unavailable_message
    ) -> _OperationScopedCallback:
        """A trusted callback owns the same fresh guard before any effect/release.

        This hands off one check; it retains no authorization result. The owner
        must require an explicit True, retain the guard identity and reject
        replacement implementations. A different scope guard remains additional.
        Ordinary provider callbacks must use register().
        """
        if not callable(authority_guard):
            raise RuntimeConnectionResolutionError(unavailable_message) from None
        return self._register(
            callback, unavailable_message=unavailable_message, authority_owner=authority_guard
        )

    def register_native_request(self, custody) -> _OperationScopedCallback:
        """Release the exact prepared value once, under current authority."""
        from .native_model import NativeModelRequestCustody

        if type(custody) is not NativeModelRequestCustody:
            raise RuntimeConnectionResolutionError("prepared model request unavailable") from None

        def release(args):
            if len(args) == 2:
                payload, revision = args
                return custody.consume(payload, model_revision=revision)
            payload, revision, alternative, tokens = args
            return custody.consume_image_fallback(
                payload, alternative, tokens, model_revision=revision
            )

        return self._register(release, unavailable_message="prepared model request unavailable")

    def _register(self, callback, *, unavailable_message, authority_owner=None):
        with self._condition:
            if not self._active or get_ident() != self._owner_thread_id:
                raise RuntimeConnectionResolutionError(unavailable_message) from None
            token = self._next_token
            self._next_token += 1
            self._callbacks[token] = callback, authority_owner
        return _OperationScopedCallback(
            operation_scope=self,
            token=token,
            unavailable_message=unavailable_message,
        )

    def invoke(self, token: int, payload: Any, *, unavailable_message: str) -> Any:
        with self._condition:
            registered = self._callbacks.get(token)
            if not self._active or get_ident() != self._owner_thread_id or registered is None:
                raise RuntimeConnectionResolutionError(unavailable_message) from None
            callback, authority_owner = registered
            authority_guard = self._authority_guard
            if authority_owner is not None and _same_authority_guard(
                authority_owner, authority_guard
            ):
                authority_guard = None
            self._in_flight += 1

        try:
            if authority_guard is not None:
                try:
                    authorized = authority_guard()
                except BaseException:
                    authorized = False
                if authorized is not True:
                    raise RuntimeConnectionResolutionError(unavailable_message) from None
            return callback(payload)
        finally:
            with self._condition:
                self._in_flight -= 1
                if self._in_flight == 0:
                    self._condition.notify_all()

    def invalidate(self) -> None:
        with self._condition:
            self._active = False
            self._authority_guard = None
            self._callbacks.clear()
            if get_ident() == self._owner_thread_id and self._in_flight:
                return
            while self._in_flight:
                self._condition.wait()


class _OperationScopedCallback:
    __slots__ = ("_operation_scope", "_token", "_unavailable_message")

    def __init__(
        self,
        *,
        operation_scope: _OperationScope,
        token: int,
        unavailable_message: str,
    ) -> None:
        self._operation_scope = operation_scope
        self._token = token
        self._unavailable_message = unavailable_message

    def __call__(self, payload: Any) -> Any:
        return self._operation_scope.invoke(
            self._token,
            payload,
            unavailable_message=self._unavailable_message,
        )

    def invalidate(self) -> None:
        self._operation_scope.invalidate()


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
        "_activity_emitter",
        "_bound_model_inference_invoker",
        "_operation_binding_context",
        "_require_default_connection_by_type",
        "_native_stats_recorder",
        "_channel_receive_context",
        "_compaction_context",
        "_prepared_model_request",
        "requested_model_context_tokens",
        "model_response_streaming",
        "model_reasoning_effort",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        storage_provider=None,
        selected_provider_plugin_id: str,
        vault: SecretVault,
        secret_value_recorder: Callable[[str], None] | None = None,
        operation_binding_context: Any | None = None,
        bound_model_inference_invoker: Callable[[Any], Any] | None = None,
        enforce_bound_connection_type: bool = False,
        bound_connection_type_id: str | None = None,
        activity_sink: Callable[[str, Mapping[str, Any]], None] | None = None,
        operation_authority_guard: Callable[[], bool] | None = None,
        connection_record_validator: Callable[[ConnectionRecord], None] | None = None,
        native_stats_sink: Callable[[Mapping[str, Any]], None] | None = None,
        channel_receive_context=None,
        compaction_context=None,
        native_model_request=None,
        requested_model_context_tokens=None,
        model_response_streaming=False,
        model_reasoning_effort=None,
    ) -> None:
        if connection_record_validator is not None and not callable(connection_record_validator):
            raise RuntimeConnectionResolutionError("connection unavailable") from None
        resolved_app_home = app_home
        resolved_source_roots = tuple(Path(root) for root in plugin_source_roots)
        operation_scope = _OperationScope(authority_guard=operation_authority_guard)
        if requested_model_context_tokens is not None and (
            type(requested_model_context_tokens) is not int or requested_model_context_tokens <= 0
        ):
            raise RuntimeConnectionResolutionError("invalid requested model context allocation")
        self.requested_model_context_tokens = requested_model_context_tokens
        if type(model_response_streaming) is not bool:
            raise RuntimeConnectionResolutionError("invalid model response mode")
        from branespace.kernel.domain.models.reasoning import validate_reasoning_effort

        self.model_reasoning_effort = validate_reasoning_effort(model_reasoning_effort)
        self.model_response_streaming = model_response_streaming
        self._prepared_model_request = (
            None
            if native_model_request is None
            else operation_scope.register_native_request(native_model_request)
        )
        self._compaction_context = None
        if compaction_context is not None:
            from .compaction import CompactionProviderContext

            self._compaction_context = CompactionProviderContext(
                compaction_context, operation_scope
            )
        self._channel_receive_context = None
        if channel_receive_context is not None:
            from branespace.app.services.governance.remote_channels.commands import (
                scoped_channel_receiver,
            )

            self._channel_receive_context = scoped_channel_receiver(
                channel_receive_context, operation_scope
            )

        def require_default_connection_by_type(connection_type_id: str) -> RuntimeConnection:
            if enforce_bound_connection_type and (
                bound_connection_type_id is None or connection_type_id != bound_connection_type_id
            ):
                raise RuntimeConnectionResolutionError("connection unavailable") from None
            return _resolve_default_connection(
                app_home=resolved_app_home,
                storage_provider=storage_provider,
                plugin_source_roots=resolved_source_roots,
                selected_provider_plugin_id=selected_provider_plugin_id,
                vault=vault,
                connection_type_id=connection_type_id,
                secret_value_recorder=secret_value_recorder,
                operation_scope=operation_scope,
                connection_record_validator=connection_record_validator,
            )

        self._operation_binding_context = require_immutable_operation_binding_context(
            operation_binding_context
        )
        self._require_default_connection_by_type = _register_connection_callback(
            operation_scope,
            require_default_connection_by_type,
            connection_record_validator,
            unavailable_message="connection unavailable",
        )
        self._bound_model_inference_invoker = (
            None
            if bound_model_inference_invoker is None
            else operation_scope.register(
                bound_model_inference_invoker,
                unavailable_message="bound model inference unavailable",
            )
        )
        self._activity_emitter = (
            None
            if activity_sink is None
            else operation_scope.register(
                lambda value: activity_sink(value[0], value[1]),
                unavailable_message="provider activity unavailable",
            )
        )
        self._native_stats_recorder = (
            None
            if native_stats_sink is None
            else operation_scope.register(
                native_stats_sink,
                unavailable_message="native statistics reporting unavailable",
            )
        )

    def record_native_stats(self, metrics: Mapping[str, Any]) -> None:
        reporter = self._native_stats_recorder
        if reporter is not None:
            reporter(metrics)

    @property
    def operation_binding_context(self) -> Any | None:
        return self._operation_binding_context

    @property
    def compaction(self):
        if self._compaction_context is None:
            raise RuntimeConnectionResolutionError("compaction unavailable")
        return self._compaction_context

    @property
    def model_request_prepared(self):
        return self._prepared_model_request is not None

    def consume_prepared_model_request(self, payload, *, model_revision=None):
        if self._prepared_model_request is None:
            raise RuntimeConnectionResolutionError("prepared model request unavailable")
        return self._prepared_model_request((payload, model_revision))

    def consume_prepared_image_fallback(
        self, payload, native, input_tokens, *, model_revision=None
    ):
        if self._prepared_model_request is None:
            raise RuntimeConnectionResolutionError("prepared model request unavailable")
        return self._prepared_model_request((payload, model_revision, native, input_tokens))

    @property
    def channel_receive(self):
        if self._channel_receive_context is None:
            raise RuntimeConnectionResolutionError("channel receive unavailable")
        return self._channel_receive_context

    @property
    def activity_available(self) -> bool:
        """Report whether this operation has a live Core-owned activity sink."""

        return self._activity_emitter is not None

    def require_default_connection(self, connection_type_id: str) -> RuntimeConnection:
        return self._require_default_connection_by_type(connection_type_id)

    def invoke_bound_model_inference(self, payload: Any) -> Any:
        invoker = self._bound_model_inference_invoker
        if invoker is None:
            raise RuntimeConnectionResolutionError("bound model inference unavailable") from None
        return invoker(payload)

    def emit_activity(self, kind: str, payload: Mapping[str, Any]) -> None:
        emitter = self._activity_emitter
        if emitter is None:
            raise RuntimeConnectionResolutionError("provider activity unavailable") from None
        if type(kind) is not str or not isinstance(payload, Mapping):
            raise RuntimeConnectionResolutionError("provider activity is invalid") from None
        emitter((kind, payload))

    def _invalidate_operation_scope(self) -> None:
        self._require_default_connection_by_type.invalidate()
        self._bound_model_inference_invoker = None
        self._activity_emitter = None
        self._native_stats_recorder = None
        self._channel_receive_context = None
        self._compaction_context = None
        self._prepared_model_request = None

    def _invalidate_bound_invoker(self) -> None:
        """Compatibility alias for invocation hosts predating shared scope revocation."""

        self._invalidate_operation_scope()


class _ModelProviderOptionsConnectionAttempt:
    __slots__ = ("_lock", "_requested", "_settings", "_state")

    def __init__(self) -> None:
        self._lock = Lock()
        self._requested = False
        self._settings: Mapping[str, Any] | None = None
        self._state = "unresolved"

    def mark_requested(self) -> None:
        with self._lock:
            self._requested = True

    def resolve(self, resolver: Callable[[], Mapping[str, Any]]) -> Mapping[str, Any]:
        with self._lock:
            if self._state == "available":
                if self._settings is None:
                    self._state = "unavailable"
                    raise RuntimeConnectionResolutionError("connection unavailable") from None
                return self._settings
            if self._state == "unavailable":
                raise RuntimeConnectionResolutionError("connection unavailable") from None
            try:
                settings = resolver()
            except Exception:
                self._state = "unavailable"
                raise RuntimeConnectionResolutionError("connection unavailable") from None
            self._settings = settings
            self._state = "available"
            return settings

    def outcome(self) -> tuple[bool, bool]:
        with self._lock:
            return self._requested, self._state == "available"


class ModelProviderOptionsContext:
    """Secretless access to settings for one host-bound provider connection type."""

    __slots__ = ("_connection_attempt", "_require_bound_connection_settings_callback")

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        storage_provider=None,
        selected_provider_plugin_id: str,
        bound_connection_type_id: str | None,
        _source_discovery: SourcePluginDiscovery | None = None,
        _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
        _on_definition_review: Callable[[ConnectionDefinitionReview], None] | None = None,
    ) -> None:
        resolved_app_home = app_home
        resolved_source_roots = tuple(Path(root) for root in plugin_source_roots)
        operation_scope = _OperationScope()
        connection_attempt = _ModelProviderOptionsConnectionAttempt()

        def require_bound_connection_settings(_payload: Any) -> Mapping[str, Any]:
            return connection_attempt.resolve(
                lambda: _resolve_bound_connection_settings(
                    app_home=resolved_app_home,
                    storage_provider=storage_provider,
                    plugin_source_roots=resolved_source_roots,
                    selected_provider_plugin_id=selected_provider_plugin_id,
                    bound_connection_type_id=bound_connection_type_id,
                    on_definition_review=_on_definition_review,
                    _source_discovery=_source_discovery,
                    _activation_candidates=_activation_candidates,
                )
            )

        self._connection_attempt = connection_attempt
        self._require_bound_connection_settings_callback = operation_scope.register(
            require_bound_connection_settings,
            unavailable_message="connection unavailable",
        )

    def require_bound_connection_settings(self) -> Mapping[str, Any]:
        self._connection_attempt.mark_requested()
        return self._require_bound_connection_settings_callback(None)

    def _connection_settings_outcome(self) -> tuple[bool, bool]:
        return self._connection_attempt.outcome()

    def _invalidate_operation_scope(self) -> None:
        self._require_bound_connection_settings_callback.invalidate()


class ProviderAccountCatalogContext:
    """Secret-capable connection access for one exact provider catalog operation."""

    __slots__ = ("_bound_connection", "_require_bound_connection_callback")

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        storage_provider=None,
        selected_provider_id: str,
        selected_provider_plugin_id: str,
        bound_connection_type_id: str | None,
        vault: SecretVault,
        secret_value_recorder: Callable[[str], None] | None = None,
        connection_record_validator: Callable[[ConnectionRecord], None] | None = None,
    ) -> None:
        if connection_record_validator is not None and not callable(connection_record_validator):
            raise RuntimeConnectionResolutionError("connection unavailable") from None
        if type(selected_provider_id) is not str or not selected_provider_id:
            raise RuntimeConnectionResolutionError("connection unavailable")
        if type(selected_provider_plugin_id) is not str or not selected_provider_plugin_id:
            raise RuntimeConnectionResolutionError("connection unavailable")
        if type(bound_connection_type_id) is not str or not bound_connection_type_id:
            raise RuntimeConnectionResolutionError("connection unavailable")

        resolved_app_home = app_home
        resolved_source_roots = tuple(Path(root) for root in plugin_source_roots)
        operation_scope = _OperationScope()

        def require_bound_connection(_payload: Any) -> RuntimeConnection:
            return _resolve_default_connection(
                app_home=resolved_app_home,
                storage_provider=storage_provider,
                plugin_source_roots=resolved_source_roots,
                selected_provider_plugin_id=selected_provider_plugin_id,
                vault=vault,
                connection_type_id=bound_connection_type_id,
                secret_value_recorder=secret_value_recorder,
                operation_scope=operation_scope,
                connection_record_validator=connection_record_validator,
            )

        self._require_bound_connection_callback = operation_scope.register(
            require_bound_connection,
            unavailable_message="connection unavailable",
        )
        self._bound_connection: RuntimeConnection | None = None

    def require_bound_connection(self) -> RuntimeConnection:
        if self._bound_connection is None:
            self._bound_connection = self._require_bound_connection_callback(None)
        return self._bound_connection

    def _invalidate_operation_scope(self) -> None:
        self._require_bound_connection_callback.invalidate()
        self._bound_connection = None


def require_immutable_operation_binding_context(value: Any | None) -> Any | None:
    if value is None:
        return None
    if not is_immutable_operation_binding_value(value):
        raise ValueError("operation_binding_context must be immutable data.")
    try:
        snapshot = _snapshot_immutable_operation_binding_value(value)
    except Exception:
        raise ValueError("operation_binding_context must be immutable data.") from None
    if not is_immutable_operation_binding_value(snapshot):
        raise ValueError("operation_binding_context must be immutable data.")
    return snapshot


def is_immutable_operation_binding_value(value: Any) -> bool:
    if value is None or type(value) in {str, bool, int}:
        return True
    if type(value) is FrozenJsonArray:
        return all(is_immutable_operation_binding_value(item) for item in value)
    if isinstance(value, MappingProxyType):
        return all(
            type(key) is str and is_immutable_operation_binding_value(item)
            for key, item in value.items()
        )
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


def _snapshot_immutable_operation_binding_value(value: Any) -> Any:
    if value is None or type(value) in {str, bool, int}:
        return value
    if type(value) is FrozenJsonArray:
        # Canonical arrays have a private backing tuple. Always copy the
        # wrapper as well as its children; provider-owned data must not alias
        # the host's sealed model metadata.
        return FrozenJsonArray(_snapshot_immutable_operation_binding_value(item) for item in value)
    if isinstance(value, MappingProxyType):
        return MappingProxyType(
            {key: _snapshot_immutable_operation_binding_value(item) for key, item in value.items()}
        )
    if isinstance(value, tuple):
        items = tuple(_snapshot_immutable_operation_binding_value(item) for item in value)
        return (
            value
            if all(item is original for item, original in zip(items, value, strict=True))
            else items
        )
    if isinstance(value, frozenset):
        originals = tuple(value)
        items = tuple(_snapshot_immutable_operation_binding_value(item) for item in originals)
        return (
            value
            if all(item is original for item, original in zip(items, originals, strict=True))
            else frozenset(items)
        )
    if is_dataclass(value) and not isinstance(value, type):
        replacements = {
            field_info.name: _snapshot_immutable_operation_binding_value(
                getattr(value, field_info.name)
            )
            for field_info in fields(value)
            if field_info.init
        }
        if all(
            replacement is getattr(value, field_name)
            for field_name, replacement in replacements.items()
        ):
            return value
        return replace(value, **replacements)
    raise ValueError("operation_binding_context must be immutable data.")


def _resolve_default_connection(
    *,
    app_home: Path,
    storage_provider=None,
    plugin_source_roots: tuple[Path, ...],
    selected_provider_plugin_id: str,
    vault: SecretVault,
    connection_type_id: str,
    secret_value_recorder: Callable[[str], None] | None,
    operation_scope: _OperationScope,
    connection_record_validator: Callable[[ConnectionRecord], None] | None = None,
) -> RuntimeConnection:
    source_discovery = discover_source_plugins(plugin_source_roots)
    try:
        provider = connection_storage(storage_provider)
        with provider.session(readonly=True) as session, session.read_snapshot():
            resolved_type = resolve_activated_connection_type_in_session(
                _source_discovery=source_discovery,
                app_home=app_home,
                storage_session=session,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=connection_type_id,
            )
            if resolved_type.plugin_id != selected_provider_plugin_id:
                raise RuntimeConnectionResolutionError(
                    "connection type not owned by selected provider plugin"
                )
            default = resolve_global_default_connection_in_session(
                _source_discovery=source_discovery,
                home=app_home,
                storage_session=session,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=connection_type_id,
                _resolved_connection_type=resolved_type,
            )
    except (
        ConnectionQueryError,
        ConnectionContractResolutionError,
        *CONNECTION_QUERY_OPERATION_ERRORS,
    ):
        raise RuntimeConnectionResolutionError("connection unavailable") from None
    if not default.available or default.connection is None:
        if default.default_connection_id is None:
            raise RuntimeConnectionResolutionError("default connection missing")
        raise RuntimeConnectionResolutionError("default connection unavailable")

    connection = _validate_connection_record(default.connection, connection_record_validator)
    secret_refs = MappingProxyType(dict(connection.secret_refs))

    def require_secret_by_name(requirement_name: str) -> SecretValue:
        # Recheck the exact captured record, not a fresh default that could have
        # changed away and back while this callback retained another credential.
        _validate_connection_record(connection, connection_record_validator)
        value = _resolve_secret_by_requirement_name(
            secret_refs=secret_refs,
            vault=vault,
            requirement_name=requirement_name,
            secret_value_recorder=secret_value_recorder,
        )
        _validate_connection_record(connection, connection_record_validator)
        return value

    return RuntimeConnection(
        connection_id=connection.connection_id,
        connection_type_id=connection.connection_type_id,
        declaring_plugin_id=connection.declaring_plugin_id,
        settings=connection.settings,
        _require_secret_by_name=_register_connection_callback(
            operation_scope,
            require_secret_by_name,
            connection_record_validator,
            unavailable_message="secret unavailable",
        ),
    )


def _validate_connection_record(connection, validator):
    if validator is None:
        return connection
    try:
        if (
            type(validator) is _ConnectionValidationAuthority
            and type(validator).__call__ is not _CONNECTION_VALIDATION_CALL
        ):
            raise RuntimeConnectionResolutionError("connection unavailable")
        if type(connection) is ConnectionRecordResult:
            # The application query returns a detached DTO. Normalize that exact
            # capture once so its settings, credential references and validator
            # all use the same immutable domain record, without another query.
            connection = ConnectionRecord(
                **{
                    field.name: getattr(connection, field.name)
                    for field in fields(ConnectionRecord)
                    if field.name != "status"
                },
                status=ConnectionStatus(connection.status),
            )
        if type(connection) is not ConnectionRecord or validator(connection) is not None:
            raise ValueError
        return connection
    except Exception:
        raise RuntimeConnectionResolutionError("connection unavailable") from None


def _resolve_bound_connection_settings(
    *,
    app_home: Path,
    storage_provider=None,
    plugin_source_roots: tuple[Path, ...],
    selected_provider_plugin_id: str,
    bound_connection_type_id: str | None,
    on_definition_review: Callable[[ConnectionDefinitionReview], None] | None,
    _source_discovery: SourcePluginDiscovery | None = None,
    _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
) -> Mapping[str, Any]:
    if bound_connection_type_id is None:
        raise RuntimeConnectionResolutionError("connection unavailable") from None
    if _source_discovery is None:
        _source_discovery = discover_source_plugins(plugin_source_roots)
    try:
        # The default owner resolves the activated type and validates its
        # declaring plugin in the same fresh snapshot as the connection.
        default = resolve_global_default_connection(
            home=app_home,
            storage_provider=storage_provider,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=bound_connection_type_id,
            _source_discovery=_source_discovery,
            _activation_candidates=_activation_candidates,
        )
        connection = default.connection
        if not default.available:
            if (
                on_definition_review is not None
                and (review := default.definition_review) is not None
                and review.declaring_plugin_id == selected_provider_plugin_id
                and review.connection_type_id == bound_connection_type_id
            ):
                on_definition_review(review)
            raise RuntimeConnectionResolutionError("connection unavailable")
        if (
            connection is None
            or connection.connection_type_id != bound_connection_type_id
            or connection.declaring_plugin_id != selected_provider_plugin_id
        ):
            raise RuntimeConnectionResolutionError("connection unavailable")
        settings = freeze_json_like(to_json_compatible(connection.settings))
        if not isinstance(settings, Mapping):
            raise RuntimeConnectionResolutionError("connection unavailable")
        return settings
    except Exception:
        raise RuntimeConnectionResolutionError("connection unavailable") from None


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
