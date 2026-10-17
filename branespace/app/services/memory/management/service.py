from __future__ import annotations

import hashlib
import inspect
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseContext,
    _open_memory_provider_database,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.app.services.memory.provider_databases.manager_binding import manager_corpus_binding
from branespace.app.services.memory.provider_databases.queries import (
    _prepare_memory_provider_database,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.memory.memory_management import (
    MEMORY_ITEM_FORGET_CAPABILITY_NAME,
    MEMORY_ITEM_FORGET_CONTRACT_DIGEST,
    MEMORY_ITEM_FORGET_CONTRACT_ID,
    MEMORY_ITEM_FORGET_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_ITEM_FORGET_REQUIRED_RISK_CLASS,
    MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
    MEMORY_ITEMS_QUERY_CONTRACT_DIGEST,
    MEMORY_ITEMS_QUERY_CONTRACT_ID,
    MEMORY_ITEMS_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_ITEMS_QUERY_REQUIRED_RISK_CLASS,
    MemoryItemForgetRequest,
    MemoryItemForgetResponse,
    MemoryItemsQueryRequest,
    MemoryItemsQueryResponse,
)

_OPERATION_BINDING_PROTOCOL = "branespace.memory_management.operation_binding.v1"


class MemoryManagerUnavailable(RuntimeError):
    """Fixed failure when the exact active Memory manager route cannot be proven."""


class MemoryManagerOutcomeUnknown(RuntimeError):
    """The forget transaction may have committed and must not be retried automatically."""


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryManagerProviderContext:
    provider_database: MemoryProviderDatabaseContext

    def __post_init__(self) -> None:
        if type(self.provider_database) is not MemoryProviderDatabaseContext:
            raise TypeError("Memory manager provider context is unavailable.")

    def __repr__(self) -> str:
        return "<Memory manager provider context>"


@dataclass(frozen=True, slots=True)
class _ManagerContractRoute:
    capability_name: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    risk_class: Any
    response_type: type[MemoryItemsQueryResponse] | type[MemoryItemForgetResponse]


_QUERY_ROUTE = _ManagerContractRoute(
    capability_name=MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
    contract_steward_plugin_id=MEMORY_ITEMS_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
    contract_id=MEMORY_ITEMS_QUERY_CONTRACT_ID,
    contract_digest=MEMORY_ITEMS_QUERY_CONTRACT_DIGEST,
    risk_class=MEMORY_ITEMS_QUERY_REQUIRED_RISK_CLASS,
    response_type=MemoryItemsQueryResponse,
)
_FORGET_ROUTE = _ManagerContractRoute(
    capability_name=MEMORY_ITEM_FORGET_CAPABILITY_NAME,
    contract_steward_plugin_id=MEMORY_ITEM_FORGET_CONTRACT_STEWARD_PLUGIN_ID,
    contract_id=MEMORY_ITEM_FORGET_CONTRACT_ID,
    contract_digest=MEMORY_ITEM_FORGET_CONTRACT_DIGEST,
    risk_class=MEMORY_ITEM_FORGET_REQUIRED_RISK_CLASS,
    response_type=MemoryItemForgetResponse,
)


class MemoryManagerService:
    """Invoke exact Memory-owned management handlers without reading private SQL."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        provider_plugin_id: str | None = None,
        query_provider_id: str | None = None,
        forget_provider_id: str | None = None,
    ) -> None:
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise TypeError("mounted_runtime must be a MountedPluginRuntime.")
        self._app_home = Path(app_home)
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime
        self._provider_plugin_id = provider_plugin_id
        self._provider_ids = {
            MEMORY_ITEMS_QUERY_CAPABILITY_NAME: query_provider_id,
            MEMORY_ITEM_FORGET_CAPABILITY_NAME: forget_provider_id,
        }

    def query(self, request: MemoryItemsQueryRequest) -> MemoryItemsQueryResponse:
        if type(request) is not MemoryItemsQueryRequest:
            raise TypeError("request must be a MemoryItemsQueryRequest.")
        response = self._invoke(
            route=_QUERY_ROUTE,
            request=request,
            operation_nonce=str(uuid4()),
        )
        if type(response) is not MemoryItemsQueryResponse:
            raise MemoryManagerUnavailable("Memory manager is unavailable.")
        return response

    def forget(self, request: MemoryItemForgetRequest) -> MemoryItemForgetResponse:
        if type(request) is not MemoryItemForgetRequest:
            raise TypeError("request must be a MemoryItemForgetRequest.")
        response = self._invoke(
            route=_FORGET_ROUTE,
            request=request,
            operation_nonce=request.action_id,
        )
        if type(response) is not MemoryItemForgetResponse:
            raise MemoryManagerUnavailable("Memory manager is unavailable.")
        return response

    def _invoke(
        self,
        *,
        route: _ManagerContractRoute,
        request: MemoryItemsQueryRequest | MemoryItemForgetRequest,
        operation_nonce: str,
    ) -> MemoryItemsQueryResponse | MemoryItemForgetResponse:
        operation = None
        raw_response: object = None
        handler_failed = False
        handler_entered = False
        snapshot: MemoryProviderDatabaseOperationSnapshot | None = None
        try:
            runtime_snapshot = self._mounted_runtime.loading_result
            registry = runtime_snapshot.active_capabilities
            provider_plugin_id = self._provider_plugin_id
            if provider_plugin_id is None:
                # Legacy typed HTTP clients may select only an unambiguous manager.
                query_owners = {
                    item.provider_plugin_id
                    for item in registry.descriptors_for(MEMORY_ITEMS_QUERY_CAPABILITY_NAME)
                }
                forget_owners = {
                    item.provider_plugin_id
                    for item in registry.descriptors_for(MEMORY_ITEM_FORGET_CAPABILITY_NAME)
                }
                owners = query_owners & forget_owners
                if len(owners) != 1:
                    raise ValueError
                provider_plugin_id = owners.pop()
            selected = tuple(
                item
                for item in registry.descriptors_for(route.capability_name)
                if item.provider_plugin_id == provider_plugin_id
                and (
                    self._provider_ids[route.capability_name] is None
                    or item.provider_id == self._provider_ids[route.capability_name]
                )
            )
            if len(selected) != 1:
                raise ValueError
            provider_id = selected[0].provider_id
            route_seal = _seal_exact_provider_runtime_route(
                runtime_snapshot=runtime_snapshot,
                provider_id=provider_id,
                provider_plugin_id=provider_plugin_id,
                capability_name=route.capability_name,
                risk_class=route.risk_class,
                contract_steward_plugin_id=route.contract_steward_plugin_id,
                contract_id=route.contract_id,
                contract_digest=route.contract_digest,
                require_context=True,
            )
            if self._mounted_runtime.loading_result is not runtime_snapshot:
                raise ValueError
            prepared_database = _prepare_memory_provider_database(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                mounted_runtime=self._mounted_runtime,
                provider_id=provider_id,
                capability_name=route.capability_name,
                operation_binding_digest=_operation_binding_digest(
                    capability_name=route.capability_name,
                    operation_nonce=operation_nonce,
                ),
            )
            if self._mounted_runtime.loading_result is not runtime_snapshot:
                raise ValueError
            operation = _open_memory_provider_database(
                prepared_database, corpus_binding=manager_corpus_binding(prepared_database, request)
            )
            operation.__enter__()
            _revalidate_exact_provider_runtime_route(
                runtime_snapshot=runtime_snapshot,
                seal=route_seal,
            )
            handler = object.__getattribute__(route_seal, "_handler_callable")
            if not callable(handler) or inspect.iscoroutinefunction(handler):
                raise ValueError
            provider_context = _MemoryManagerProviderContext(
                provider_database=operation.provider_context,
            )
            try:
                handler_entered = True
                raw_response = handler(request, provider_context)
            except Exception:
                handler_failed = True
            if inspect.isawaitable(raw_response) or type(raw_response) is not dict:
                _close_escaped_awaitable(raw_response)
                handler_failed = True
                raw_response = None
            if self._mounted_runtime.loading_result is not runtime_snapshot:
                raise ValueError
            _revalidate_exact_provider_runtime_route(
                runtime_snapshot=runtime_snapshot,
                seal=route_seal,
            )
        except Exception:
            handler_failed = True
        except BaseException:
            if operation is not None:
                operation.interrupt_and_revoke()
            raise
        finally:
            if operation is not None:
                try:
                    snapshot = operation.freeze_and_revoke()
                except Exception:
                    snapshot = operation.snapshot

        if route is _FORGET_ROUTE and snapshot is not None and snapshot.outcome_unknown:
            raise MemoryManagerOutcomeUnknown("Memory forget outcome is unknown.")
        operation_proven = _snapshot_proves_operation(snapshot=snapshot, route=route)
        if (
            route is _FORGET_ROUTE
            and not operation_proven
            and handler_entered
            and not _snapshot_proves_no_forget_write(snapshot)
        ):
            raise MemoryManagerOutcomeUnknown("Memory forget outcome is unknown.")
        if not operation_proven:
            raise MemoryManagerUnavailable("Memory manager is unavailable.")
        if handler_failed:
            if route is _FORGET_ROUTE:
                raise MemoryManagerOutcomeUnknown("Memory forget outcome is unknown.")
            raise MemoryManagerUnavailable("Memory manager is unavailable.")
        try:
            response = route.response_type.from_payload(raw_response)
        except Exception:
            if route is _FORGET_ROUTE:
                raise MemoryManagerOutcomeUnknown("Memory forget outcome is unknown.") from None
            raise MemoryManagerUnavailable("Memory manager is unavailable.") from None
        return response


def _snapshot_proves_operation(
    *,
    snapshot: MemoryProviderDatabaseOperationSnapshot | None,
    route: _ManagerContractRoute,
) -> bool:
    if (
        type(snapshot) is not MemoryProviderDatabaseOperationSnapshot
        or not snapshot.revoked
        or snapshot.outcome_unknown
        or not snapshot.sessions
    ):
        return False
    expected_mode = (
        MemoryProviderDatabaseSessionMode.READ
        if route is _QUERY_ROUTE
        else MemoryProviderDatabaseSessionMode.WRITE
    )
    expected_outcome = (
        MemoryProviderDatabaseSessionOutcome.KNOWN_READ
        if route is _QUERY_ROUTE
        else MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED
    )
    return all(
        session.mode is expected_mode and session.outcome is expected_outcome
        for session in snapshot.sessions
    )


def _snapshot_proves_no_forget_write(
    snapshot: MemoryProviderDatabaseOperationSnapshot | None,
) -> bool:
    return type(snapshot) is MemoryProviderDatabaseOperationSnapshot and all(
        session.mode is MemoryProviderDatabaseSessionMode.WRITE
        and session.outcome is MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK
        for session in snapshot.sessions
    )


def _operation_binding_digest(*, capability_name: str, operation_nonce: str) -> str:
    envelope = {
        "protocol": _OPERATION_BINDING_PROTOCOL,
        "capability_name": capability_name,
        "operation_nonce": operation_nonce,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _close_escaped_awaitable(value: object) -> None:
    if not inspect.isawaitable(value):
        return
    close = getattr(value, "close", None)
    if callable(close):
        try:
            close()
        except BaseException:
            return


__all__ = (
    "MemoryManagerOutcomeUnknown",
    "MemoryManagerService",
    "MemoryManagerUnavailable",
)
