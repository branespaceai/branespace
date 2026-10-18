"""Bounded authority-local readiness observation for one exact relevance route."""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from threading import Event, Lock, Thread, get_ident
from typing import Any, NoReturn

from branespace.app.services.extensions.runtime.facets.relevance_authority_local_readiness_facets import (
    RELEVANCE_AUTHORITY_LOCAL_READINESS_FACET_ID,
    RelevanceAuthorityLocalReadinessRuntimeFacet,
)
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.governance.capabilities.invocations.results import (
    provider_payload_contains_revealed_secret,
)
from branespace.app.services.governance.connection_context import (
    ProviderInvocationContext,
    RuntimeConnection,
    RuntimeConnectionResolutionError,
)
from branespace.app.services.relevance.sources.connection_authority import bind_relevance_connection
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.relevance.query_v1 import RelevanceQueryAuthorityScope
from branespace.kernel.domain.substrate.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.ports.substrate.secrets import SecretVault

from ..sources.routes import (
    RelevanceRouteNoLongerCurrent,
    SealedRelevanceRoute,
    _revalidate_provider_runtime_custody,
)

RELEVANCE_AUTHORITY_LOCAL_READINESS_REQUEST_SCHEMA_ID = (
    "relevance.query.authority_local.readiness.request.v1"
)
RELEVANCE_AUTHORITY_LOCAL_READINESS_RESPONSE_SCHEMA_ID = (
    "relevance.query.authority_local.readiness.response.v1"
)
RELEVANCE_AUTHORITY_LOCAL_READINESS_OPERATION_BINDING_SCHEMA_ID = (
    "branespace.relevance_query.authority_local_readiness.binding.v1"
)

_CONTEXT_GUARD = object()
_MAX_PAYLOAD_BYTES = 16_384
_MAX_SECRET_VALUES = 64
_MAX_SECRET_CHARACTERS = 16 * 1024
_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_AUTHORITY_PATTERN = re.compile(
    r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*/"
    r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$"
)
_PROVIDER_STATES = frozenset({"indexing", "ready", "degraded", "unavailable"})
_COVERAGE_STATES = frozenset({"complete", "partial", "lagging"})
_FRESHNESS_STATES = frozenset({"current", "stale", "indeterminate"})
_REQUEST_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "operation_id",
        "operation_nonce",
        "operation_route_digest",
        "authority_scope",
        "authority_scope_digest",
        "deadline_unix_ms",
    }
)
_RESPONSE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "operation_id",
        "operation_route_digest",
        "authority_scope_digest",
        "authority_id",
        "corpus_id",
        "provider_id",
        "provider_runtime_artifact_digest",
        "state",
        "coverage",
        "freshness",
        "corpus_revision",
        "indexed_through_revision",
        "generation_digest",
        "ranking",
    }
)
_RANKING_FIELDS = frozenset(
    {
        "algorithm_id",
        "algorithm_digest",
        "index_generation",
        "ranking_space_id",
        "ranking_space_digest",
        "rerank_rule_digest",
    }
)


class RelevanceAuthorityLocalReadinessInvocationState(StrEnum):
    OBSERVED = "observed"
    UNAVAILABLE = "unavailable"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    PROVIDER_FAILED = "provider_failed"
    RESPONSE_INVALID = "response_invalid"


class RelevanceAuthorityLocalReadinessInvocationReason(StrEnum):
    OBSERVED = "observed"
    INVOCATION_AUTHORITY_UNAVAILABLE = "invocation_authority_unavailable"
    MOUNTED_RUNTIME_UNAVAILABLE = "mounted_runtime_unavailable"
    ROUTE_NO_LONGER_CURRENT = "route_no_longer_current"
    GRANT_NO_LONGER_CURRENT = "grant_no_longer_current"
    SOURCE_NO_LONGER_CURRENT = "source_no_longer_current"
    OPERATION_NONCE_UNAVAILABLE = "operation_nonce_unavailable"
    PROVIDER_INVOCATION_IN_FLIGHT = "provider_invocation_in_flight"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    PROVIDER_FAILED = "provider_failed"
    PROVIDER_RESPONSE_INVALID = "provider_response_invalid"


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceAuthorityLocalReadinessOperationBindingContext:
    """Exact, content-free coordinates visible to one readiness handler."""

    schema_id: str
    schema_version: int
    operation_id: str
    operation_nonce: str = field(repr=False)
    operation_route_digest: str
    authority_scope_digest: str
    deadline_unix_ms: int
    source_plugin_id: str
    authority_kind: str
    authority_mode_id: str
    authority_id: str
    authority_binding_digest: str
    privacy_scope_digest: str
    tenant_scope_digest: str
    provider_id: str
    provider_plugin_id: str
    provider_runtime_artifact_digest: str
    readiness_facet_id: str
    connection_type_id: str
    connection_binding_digest: str
    corpus_id: str

    def __post_init__(self) -> None:
        if (
            self.schema_id != RELEVANCE_AUTHORITY_LOCAL_READINESS_OPERATION_BINDING_SCHEMA_ID
            or type(self.schema_version) is not int
            or self.schema_version != 1
            or self.readiness_facet_id != RELEVANCE_AUTHORITY_LOCAL_READINESS_FACET_ID
        ):
            raise ValueError("relevance readiness binding unavailable")
        for field_name in ("operation_id", "operation_nonce"):
            _uuid(field_name, getattr(self, field_name))
        for field_name in (
            "operation_route_digest",
            "authority_scope_digest",
            "authority_binding_digest",
            "privacy_scope_digest",
            "tenant_scope_digest",
            "provider_runtime_artifact_digest",
            "connection_binding_digest",
        ):
            _digest(field_name, getattr(self, field_name))
        for field_name in (
            "source_plugin_id",
            "authority_kind",
            "authority_mode_id",
            "provider_id",
            "provider_plugin_id",
            "connection_type_id",
            "corpus_id",
        ):
            _identifier(field_name, getattr(self, field_name))
        _authority_id("authority_id", self.authority_id)
        if (
            self.authority_id != f"{self.source_plugin_id}/{self.authority_mode_id}"
            or type(self.deadline_unix_ms) is not int
            or self.deadline_unix_ms <= 0
        ):
            raise ValueError("relevance readiness binding unavailable")


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceAuthorityLocalReadinessResponse:
    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", _validate_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> RelevanceAuthorityLocalReadinessResponse:
        return cls(payload=payload)

    @property
    def query_ranking(self) -> Mapping[str, Any]:
        return self.payload["ranking"]

    @property
    def query_ready(self) -> bool:
        return (
            self.payload["state"] == "ready"
            and self.payload["coverage"] == "complete"
            and self.payload["freshness"] == "current"
            and self.payload["indexed_through_revision"] == self.payload["corpus_revision"]
        )


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceAuthorityLocalReadinessInvocationResult:
    state: RelevanceAuthorityLocalReadinessInvocationState
    reason: RelevanceAuthorityLocalReadinessInvocationReason
    response: RelevanceAuthorityLocalReadinessResponse | None = field(
        default=None,
        repr=False,
    )

    def __post_init__(self) -> None:
        if (
            type(self.state) is not RelevanceAuthorityLocalReadinessInvocationState
            or type(self.reason) is not RelevanceAuthorityLocalReadinessInvocationReason
        ):
            raise ValueError("relevance readiness invocation result is invalid")
        observed = self.state is RelevanceAuthorityLocalReadinessInvocationState.OBSERVED
        if observed != (type(self.response) is RelevanceAuthorityLocalReadinessResponse):
            raise ValueError("only an observed readiness operation may carry a response")
        if (
            observed
            and self.reason is not RelevanceAuthorityLocalReadinessInvocationReason.OBSERVED
        ):
            raise ValueError("observed readiness result has an invalid reason")


class RelevanceAuthorityLocalReadinessProviderContext:
    """Revocable context exposing only the selected connection and exact binding."""

    __slots__ = (
        "__active",
        "__binding",
        "__lock",
        "__owner_thread_id",
        "__require_default_connection",
    )

    def __init__(
        self,
        *,
        binding: RelevanceAuthorityLocalReadinessOperationBindingContext,
        generic_context: ProviderInvocationContext,
        _guard: object,
    ) -> None:
        if (
            _guard is not _CONTEXT_GUARD
            or type(binding) is not RelevanceAuthorityLocalReadinessOperationBindingContext
            or type(generic_context) is not ProviderInvocationContext
            or generic_context.operation_binding_context != binding
        ):
            raise RuntimeConnectionResolutionError("relevance readiness context unavailable")
        self.__active = True
        self.__binding = binding
        self.__lock = Lock()
        self.__owner_thread_id = get_ident()
        self.__require_default_connection = generic_context.require_default_connection

    @property
    def operation_binding_context(
        self,
    ) -> RelevanceAuthorityLocalReadinessOperationBindingContext:
        with self.__lock:
            self.__require_active()
            return self.__binding

    def require_default_connection(self, connection_type_id: str) -> RuntimeConnection:
        with self.__lock:
            self.__require_active()
            require_connection = self.__require_default_connection
            if connection_type_id != self.__binding.connection_type_id:
                raise RuntimeConnectionResolutionError("connection unavailable")
        connection = require_connection(connection_type_id)
        if (
            type(connection) is not RuntimeConnection
            or connection.connection_type_id != self.__binding.connection_type_id
            or connection.declaring_plugin_id != self.__binding.provider_plugin_id
        ):
            raise RuntimeConnectionResolutionError("connection unavailable")
        return connection

    def _revoke(self) -> None:
        with self.__lock:
            self.__active = False

    def __require_active(self) -> None:
        if not self.__active or get_ident() != self.__owner_thread_id:
            raise RuntimeConnectionResolutionError("relevance readiness context unavailable")

    def __repr__(self) -> str:
        return "<relevance authority-local readiness provider context>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("relevance readiness provider contexts are process-local")


class RelevanceAuthorityLocalReadinessLane:
    """Serialize one route without claiming timeout cancelled provider execution."""

    __slots__ = ("_in_flight", "_lock")

    def __init__(self) -> None:
        self._lock = Lock()
        self._in_flight = False

    def has_active_work(self) -> bool:
        """Observe the provider lifetime, including after its caller timed out."""
        with self._lock:
            return self._in_flight

    def invoke(
        self,
        operation: Callable[[], RelevanceAuthorityLocalReadinessInvocationResult],
        *,
        deadline_seconds: float,
    ) -> tuple[str, RelevanceAuthorityLocalReadinessInvocationResult | None]:
        if not isinstance(deadline_seconds, int | float) or not 0 < deadline_seconds <= 300:
            raise ValueError("readiness deadline is outside the closed bound")
        completion = Event()
        outcome: list[RelevanceAuthorityLocalReadinessInvocationResult | None] = []
        with self._lock:
            if self._in_flight:
                return "busy", None
            self._in_flight = True

        def run() -> None:
            try:
                result = operation()
                outcome.append(
                    result
                    if type(result) is RelevanceAuthorityLocalReadinessInvocationResult
                    else None
                )
            except BaseException:
                outcome.append(None)
            finally:
                with self._lock:
                    self._in_flight = False
                completion.set()

        worker = Thread(
            target=run,
            name="branespace-relevance-readiness",
            daemon=True,
        )
        try:
            worker.start()
        except Exception:
            with self._lock:
                self._in_flight = False
            return "failed", None
        if not completion.wait(deadline_seconds):
            return "timed_out", None
        if len(outcome) != 1 or outcome[0] is None:
            return "failed", None
        return "completed", outcome[0]


ReadinessPreconditionRevalidator = Callable[
    [RelevanceQueryAuthorityScope, SealedRelevanceRoute], bool
]
ReadinessNonceConsumer = Callable[[str], bool]


def invoke_relevance_authority_local_readiness(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    sealed_route: SealedRelevanceRoute,
    authority_scope: RelevanceQueryAuthorityScope,
    operation_id: str,
    operation_nonce: str,
    deadline_unix_ms: int,
    connection_binding_digest: str,
    consume_operation_nonce: ReadinessNonceConsumer | None,
    revalidate_grant: ReadinessPreconditionRevalidator | None,
    revalidate_currentness: ReadinessPreconditionRevalidator | None,
    invocation_lane: RelevanceAuthorityLocalReadinessLane | None,
    vault: SecretVault | None = None,
    now_unix_ms: Callable[[], int] | None = None,
) -> RelevanceAuthorityLocalReadinessInvocationResult:
    """Observe readiness once under an exact route, grant, deadline, and nonce."""

    clock = now_unix_ms or _wall_clock_unix_ms
    if not all(
        callable(item)
        for item in (consume_operation_nonce, revalidate_grant, revalidate_currentness, clock)
    ):
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.INVOCATION_AUTHORITY_UNAVAILABLE,
        )
    try:
        app_home, source_roots = _require_mounted_host(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
        facet = _readiness_facet_for_route(sealed_route, mounted_runtime=mounted_runtime)
        binding = _binding_from_route(
            sealed_route=sealed_route,
            authority_scope=authority_scope,
            facet=facet,
            operation_id=operation_id,
            operation_nonce=operation_nonce,
            deadline_unix_ms=deadline_unix_ms,
            connection_binding_digest=connection_binding_digest,
        )
        request = _request_from_binding(binding, authority_scope=authority_scope)
        remaining_seconds = (deadline_unix_ms - clock()) / 1000
    except Exception:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.ROUTE_NO_LONGER_CURRENT,
        )
    if remaining_seconds <= 0:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.DEADLINE_EXCEEDED,
            RelevanceAuthorityLocalReadinessInvocationReason.DEADLINE_EXCEEDED,
        )
    if type(invocation_lane) is not RelevanceAuthorityLocalReadinessLane:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.INVOCATION_AUTHORITY_UNAVAILABLE,
        )
    lane_state, outcome = invocation_lane.invoke(
        lambda: _invoke_while_mounted(
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            sealed_route=sealed_route,
            authority_scope=authority_scope,
            facet=facet,
            binding=binding,
            request=request,
            consume_operation_nonce=consume_operation_nonce,
            revalidate_grant=revalidate_grant,
            revalidate_currentness=revalidate_currentness,
            vault=vault,
            clock=clock,
        ),
        deadline_seconds=remaining_seconds,
    )
    if lane_state == "busy":
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.PROVIDER_INVOCATION_IN_FLIGHT,
        )
    if lane_state == "timed_out":
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.DEADLINE_EXCEEDED,
            RelevanceAuthorityLocalReadinessInvocationReason.DEADLINE_EXCEEDED,
        )
    if lane_state != "completed" or outcome is None:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.MOUNTED_RUNTIME_UNAVAILABLE,
        )
    return outcome


def _invoke_while_mounted(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    sealed_route: SealedRelevanceRoute,
    authority_scope: RelevanceQueryAuthorityScope,
    facet: RelevanceAuthorityLocalReadinessRuntimeFacet,
    binding: RelevanceAuthorityLocalReadinessOperationBindingContext,
    request: Mapping[str, Any],
    consume_operation_nonce: ReadinessNonceConsumer,
    revalidate_grant: ReadinessPreconditionRevalidator,
    revalidate_currentness: ReadinessPreconditionRevalidator,
    vault: SecretVault | None,
    clock: Callable[[], int],
) -> RelevanceAuthorityLocalReadinessInvocationResult:
    try:
        operation_scope = mounted_runtime.open_operation_scope()
    except BaseException:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.MOUNTED_RUNTIME_UNAVAILABLE,
        )
    try:
        result = operation_scope._run_while_active(
            lambda: _invoke_exact_facet(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                sealed_route=sealed_route,
                authority_scope=authority_scope,
                facet=facet,
                binding=binding,
                request=request,
                consume_operation_nonce=consume_operation_nonce,
                revalidate_grant=revalidate_grant,
                revalidate_currentness=revalidate_currentness,
                vault=vault,
                clock=clock,
            )
        )
        return (
            result
            if type(result) is RelevanceAuthorityLocalReadinessInvocationResult
            else _result(
                RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
                RelevanceAuthorityLocalReadinessInvocationReason.MOUNTED_RUNTIME_UNAVAILABLE,
            )
        )
    except BaseException:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.MOUNTED_RUNTIME_UNAVAILABLE,
        )
    finally:
        with suppress(BaseException):
            operation_scope.revoke()


def _invoke_exact_facet(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    sealed_route: SealedRelevanceRoute,
    authority_scope: RelevanceQueryAuthorityScope,
    facet: RelevanceAuthorityLocalReadinessRuntimeFacet,
    binding: RelevanceAuthorityLocalReadinessOperationBindingContext,
    request: Mapping[str, Any],
    consume_operation_nonce: ReadinessNonceConsumer,
    revalidate_grant: ReadinessPreconditionRevalidator,
    revalidate_currentness: ReadinessPreconditionRevalidator,
    vault: SecretVault | None,
    clock: Callable[[], int],
) -> RelevanceAuthorityLocalReadinessInvocationResult:
    if clock() >= binding.deadline_unix_ms:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.DEADLINE_EXCEEDED,
            RelevanceAuthorityLocalReadinessInvocationReason.DEADLINE_EXCEEDED,
        )
    try:
        current_facet = _readiness_facet_for_route(
            sealed_route,
            mounted_runtime=mounted_runtime,
        )
        if current_facet is not facet:
            raise RelevanceRouteNoLongerCurrent
    except BaseException:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.ROUTE_NO_LONGER_CURRENT,
        )
    if not _callback_succeeds(revalidate_currentness, authority_scope, sealed_route):
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.SOURCE_NO_LONGER_CURRENT,
        )
    if not _callback_succeeds(revalidate_grant, authority_scope, sealed_route):
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.GRANT_NO_LONGER_CURRENT,
        )
    if not _callback_succeeds(consume_operation_nonce, binding.operation_nonce):
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.OPERATION_NONCE_UNAVAILABLE,
        )

    revealed_secrets: set[str] = set()

    def record_secret(value: str) -> None:
        if (
            type(value) is not str
            or not value
            or len(value) > _MAX_SECRET_CHARACTERS
            or (value not in revealed_secrets and len(revealed_secrets) >= _MAX_SECRET_VALUES)
        ):
            raise RuntimeConnectionResolutionError("relevance readiness context unavailable")
        revealed_secrets.add(value)

    def operation_authority_guard() -> bool:
        if clock() >= binding.deadline_unix_ms:
            return False
        try:
            current_facet = _readiness_facet_for_route(
                sealed_route,
                mounted_runtime=mounted_runtime,
            )
        except BaseException:
            return False
        return (
            current_facet is facet
            and _callback_succeeds(revalidate_currentness, authority_scope, sealed_route)
            and _callback_succeeds(revalidate_grant, authority_scope, sealed_route)
            and clock() < binding.deadline_unix_ms
        )

    storage_provider, validate_connection = bind_relevance_connection(
        mounted_runtime,
        app_home,
        expected_digest=binding.connection_binding_digest,
        require_authority=operation_authority_guard,
    )
    generic_context = ProviderInvocationContext(
        app_home=app_home,
        plugin_source_roots=source_roots,
        storage_provider=storage_provider,
        connection_record_validator=validate_connection,
        selected_provider_plugin_id=binding.provider_plugin_id,
        vault=vault if vault is not None else default_secret_vault_registry(),
        secret_value_recorder=record_secret,
        operation_binding_context=binding,
        enforce_bound_connection_type=True,
        bound_connection_type_id=binding.connection_type_id,
        operation_authority_guard=operation_authority_guard,
    )
    context = RelevanceAuthorityLocalReadinessProviderContext(
        binding=binding,
        generic_context=generic_context,
        _guard=_CONTEXT_GUARD,
    )
    try:
        raw_response = facet.invoke(request, context)
    except Exception:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.PROVIDER_FAILED,
            RelevanceAuthorityLocalReadinessInvocationReason.PROVIDER_FAILED,
        )
    finally:
        context._revoke()
        generic_context._invalidate_operation_scope()
    try:
        if provider_payload_contains_revealed_secret(
            raw_response,
            revealed_secret_values=frozenset(revealed_secrets),
        ):
            raise ValueError
        response = RelevanceAuthorityLocalReadinessResponse.from_payload(raw_response)
        _validate_response_for_binding(response, binding=binding)
    except Exception:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.RESPONSE_INVALID,
            RelevanceAuthorityLocalReadinessInvocationReason.PROVIDER_RESPONSE_INVALID,
        )
    if clock() >= binding.deadline_unix_ms:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.DEADLINE_EXCEEDED,
            RelevanceAuthorityLocalReadinessInvocationReason.DEADLINE_EXCEEDED,
        )
    try:
        if _readiness_facet_for_route(sealed_route, mounted_runtime=mounted_runtime) is not facet:
            raise RelevanceRouteNoLongerCurrent
    except BaseException:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.ROUTE_NO_LONGER_CURRENT,
        )
    if not _callback_succeeds(revalidate_currentness, authority_scope, sealed_route):
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.SOURCE_NO_LONGER_CURRENT,
        )
    if not _callback_succeeds(revalidate_grant, authority_scope, sealed_route):
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE,
            RelevanceAuthorityLocalReadinessInvocationReason.GRANT_NO_LONGER_CURRENT,
        )
    if clock() >= binding.deadline_unix_ms:
        return _result(
            RelevanceAuthorityLocalReadinessInvocationState.DEADLINE_EXCEEDED,
            RelevanceAuthorityLocalReadinessInvocationReason.DEADLINE_EXCEEDED,
        )
    return _result(
        RelevanceAuthorityLocalReadinessInvocationState.OBSERVED,
        RelevanceAuthorityLocalReadinessInvocationReason.OBSERVED,
        response=response,
    )


def _readiness_facet_for_route(
    sealed_route: SealedRelevanceRoute,
    *,
    mounted_runtime: MountedPluginRuntime,
) -> RelevanceAuthorityLocalReadinessRuntimeFacet:
    try:
        if (
            type(sealed_route) is not SealedRelevanceRoute
            or sealed_route.provider.route_kind is not RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
            or sealed_route.provider.authority_kind
            is not DomainRecordAuthorityKind.EXTERNAL_PROVIDER
        ):
            raise ValueError
        custody = object.__getattribute__(sealed_route, "_runtime_custody")
        _revalidate_provider_runtime_custody(custody, mounted_runtime=mounted_runtime)
        loading = mounted_runtime.loading_result
        facets = object.__getattribute__(
            loading,
            "relevance_authority_local_readiness_runtime_facets",
        )
        matches = tuple(
            facet
            for facet in facets
            if type(facet) is RelevanceAuthorityLocalReadinessRuntimeFacet
            and facet.provider_runtime_facet is custody.facet
            and facet.route_support is custody.support
        )
        if len(matches) != 1:
            raise ValueError
        facet = matches[0]
        load_facets = object.__getattribute__(
            custody.load_result,
            "_relevance_authority_local_readiness_runtime_facets",
        )
        if (
            type(load_facets) is not tuple
            or sum(candidate is facet for candidate in load_facets) != 1
        ):
            raise ValueError
        return facet
    except (AttributeError, IndexError, TypeError, ValueError) as exc:
        raise RelevanceRouteNoLongerCurrent(
            "The exact relevance readiness facet is no longer current."
        ) from exc


def _binding_from_route(
    *,
    sealed_route: SealedRelevanceRoute,
    authority_scope: RelevanceQueryAuthorityScope,
    facet: RelevanceAuthorityLocalReadinessRuntimeFacet,
    operation_id: str,
    operation_nonce: str,
    deadline_unix_ms: int,
    connection_binding_digest: str,
) -> RelevanceAuthorityLocalReadinessOperationBindingContext:
    scope = authority_scope.payload
    provider = sealed_route.provider
    connection = scope["connection"]
    if (
        scope["route_kind"] != RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER.value
        or scope["provider"]["provider_id"] != provider.provider_id
        or scope["provider"]["plugin_id"] != provider.provider_plugin_id
        or scope["provider"]["runtime_artifact_digest"] != provider.provider_runtime_artifact_digest
        or scope["authority"]["kind"] != DomainRecordAuthorityKind.EXTERNAL_PROVIDER.value
        or connection.get("kind") != "bound"
        or connection.get("binding_digest") != connection_binding_digest
        or provider.connection_type_id is None
        or scope["corpus_id"] != facet.corpus_id
    ):
        raise ValueError
    return RelevanceAuthorityLocalReadinessOperationBindingContext(
        schema_id=RELEVANCE_AUTHORITY_LOCAL_READINESS_OPERATION_BINDING_SCHEMA_ID,
        schema_version=1,
        operation_id=operation_id,
        operation_nonce=operation_nonce,
        operation_route_digest=sealed_route.operation_route_digest,
        authority_scope_digest=authority_scope.digest,
        deadline_unix_ms=deadline_unix_ms,
        source_plugin_id=sealed_route.dataset.source_plugin_id,
        authority_kind=sealed_route.dataset.authority_mode.kind.value,
        authority_mode_id=sealed_route.dataset.authority_mode.id,
        authority_id=scope["authority"]["authority_id"],
        authority_binding_digest=scope["authority"]["binding_digest"],
        privacy_scope_digest=scope["privacy_scope_digest"],
        tenant_scope_digest=scope["tenant_scope_digest"],
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_runtime_artifact_digest=provider.provider_runtime_artifact_digest,
        readiness_facet_id=facet.facet_id,
        connection_type_id=provider.connection_type_id,
        connection_binding_digest=connection_binding_digest,
        corpus_id=facet.corpus_id,
    )


def _request_from_binding(
    binding: RelevanceAuthorityLocalReadinessOperationBindingContext,
    *,
    authority_scope: RelevanceQueryAuthorityScope,
) -> Mapping[str, Any]:
    payload = {
        "schema_id": RELEVANCE_AUTHORITY_LOCAL_READINESS_REQUEST_SCHEMA_ID,
        "schema_version": 1,
        "operation_id": binding.operation_id,
        "operation_nonce": binding.operation_nonce,
        "operation_route_digest": binding.operation_route_digest,
        "authority_scope": authority_scope.payload,
        "authority_scope_digest": binding.authority_scope_digest,
        "deadline_unix_ms": binding.deadline_unix_ms,
    }
    if len(canonical_json_bytes(payload)) > _MAX_PAYLOAD_BYTES:
        raise ValueError
    return freeze_json_like(payload)


def _validate_response_payload(payload: Any) -> Mapping[str, Any]:
    value = to_json_compatible(payload)
    if type(value) is not dict or frozenset(value) != _RESPONSE_FIELDS:
        raise ValueError("relevance readiness response is malformed")
    if (
        value["schema_id"] != RELEVANCE_AUTHORITY_LOCAL_READINESS_RESPONSE_SCHEMA_ID
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
    ):
        raise ValueError("relevance readiness response schema is unsupported")
    _uuid("operation_id", value["operation_id"])
    for field_name in (
        "operation_route_digest",
        "authority_scope_digest",
        "provider_runtime_artifact_digest",
        "generation_digest",
    ):
        _digest(field_name, value[field_name])
    _authority_id("authority_id", value["authority_id"])
    for field_name in ("corpus_id", "provider_id"):
        _identifier(field_name, value[field_name])
    if value["state"] not in _PROVIDER_STATES:
        raise ValueError("relevance readiness provider state is unsupported")
    if value["coverage"] not in _COVERAGE_STATES:
        raise ValueError("relevance readiness coverage is unsupported")
    if value["freshness"] not in _FRESHNESS_STATES:
        raise ValueError("relevance readiness freshness is unsupported")
    for field_name in ("corpus_revision", "indexed_through_revision"):
        if type(value[field_name]) is not int or not 0 <= value[field_name] <= 2**53 - 1:
            raise ValueError(f"{field_name} is invalid")
    if value["indexed_through_revision"] > value["corpus_revision"]:
        raise ValueError("indexed-through revision exceeds corpus revision")
    ranking = value["ranking"]
    if type(ranking) is not dict or frozenset(ranking) != _RANKING_FIELDS:
        raise ValueError("relevance readiness ranking is malformed")
    for field_name in ("algorithm_id", "ranking_space_id"):
        _identifier(f"ranking.{field_name}", ranking[field_name])
    for field_name in ("algorithm_digest", "ranking_space_digest", "rerank_rule_digest"):
        _digest(f"ranking.{field_name}", ranking[field_name])
    if type(ranking["index_generation"]) is not int or not (
        0 <= ranking["index_generation"] <= 2**53 - 1
    ):
        raise ValueError("ranking.index_generation is invalid")
    if (
        value["state"] == "ready"
        and value["coverage"] == "complete"
        and (
            value["freshness"] != "current"
            or value["indexed_through_revision"] != value["corpus_revision"]
        )
    ):
        raise ValueError("complete ready relevance status must be current and caught up")
    if len(canonical_json_bytes(value)) > _MAX_PAYLOAD_BYTES:
        raise ValueError("relevance readiness response exceeds the closed byte bound")
    return freeze_json_like(value)


def _validate_response_for_binding(
    response: RelevanceAuthorityLocalReadinessResponse,
    *,
    binding: RelevanceAuthorityLocalReadinessOperationBindingContext,
) -> None:
    value = response.payload
    if (
        value["operation_id"] != binding.operation_id
        or value["operation_route_digest"] != binding.operation_route_digest
        or value["authority_scope_digest"] != binding.authority_scope_digest
        or value["authority_id"] != binding.authority_id
        or value["corpus_id"] != binding.corpus_id
        or value["provider_id"] != binding.provider_id
        or value["provider_runtime_artifact_digest"] != binding.provider_runtime_artifact_digest
    ):
        raise ValueError("relevance readiness response escaped its operation binding")


def _require_mounted_host(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
) -> tuple[Path, tuple[Path, ...]]:
    if not isinstance(app_home, Path) or isinstance(plugin_source_roots, str | bytes | Path):
        raise ValueError
    resolved_home = resolve_home(app_home)
    roots = tuple(Path(root).expanduser().resolve() for root in plugin_source_roots)
    if mounted_runtime.loading_result_for_host(app_home=resolved_home, source_roots=roots) is None:
        raise ValueError
    return resolved_home, roots


def _callback_succeeds(callback: Callable[..., bool], *args: object) -> bool:
    try:
        return callback(*args) is True
    except BaseException:
        return False


def _result(
    state: RelevanceAuthorityLocalReadinessInvocationState,
    reason: RelevanceAuthorityLocalReadinessInvocationReason,
    *,
    response: RelevanceAuthorityLocalReadinessResponse | None = None,
) -> RelevanceAuthorityLocalReadinessInvocationResult:
    return RelevanceAuthorityLocalReadinessInvocationResult(
        state=state,
        reason=reason,
        response=response,
    )


def _uuid(field_name: str, value: object) -> str:
    try:
        parsed = uuid.UUID(value) if type(value) is str else None
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} is invalid") from exc
    if parsed is None or parsed.version != 4 or str(parsed) != value:
        raise ValueError(f"{field_name} is invalid")
    return value


def _digest(field_name: str, value: object) -> str:
    if type(value) is not str or _DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} is invalid")
    return value


def _identifier(field_name: str, value: object) -> str:
    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} is invalid")
    return value


def _authority_id(field_name: str, value: object) -> str:
    if type(value) is not str or _AUTHORITY_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} is invalid")
    return value


def _wall_clock_unix_ms() -> int:
    return time.time_ns() // 1_000_000


__all__ = (
    "RELEVANCE_AUTHORITY_LOCAL_READINESS_OPERATION_BINDING_SCHEMA_ID",
    "RELEVANCE_AUTHORITY_LOCAL_READINESS_REQUEST_SCHEMA_ID",
    "RELEVANCE_AUTHORITY_LOCAL_READINESS_RESPONSE_SCHEMA_ID",
    "RelevanceAuthorityLocalReadinessInvocationReason",
    "RelevanceAuthorityLocalReadinessInvocationResult",
    "RelevanceAuthorityLocalReadinessInvocationState",
    "RelevanceAuthorityLocalReadinessLane",
    "RelevanceAuthorityLocalReadinessOperationBindingContext",
    "RelevanceAuthorityLocalReadinessProviderContext",
    "RelevanceAuthorityLocalReadinessResponse",
    "invoke_relevance_authority_local_readiness",
)
