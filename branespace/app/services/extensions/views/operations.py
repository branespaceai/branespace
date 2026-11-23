from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_untyped_prepared_capability_provider,
    revalidate_prepared_invocation,
)
from branespace.app.services.governance.local_access.http_capability_invocations.commands import (
    invoke_capability_from_local_http,
)
from branespace.app.services.memory.management.service import (
    MemoryManagerOutcomeUnknown,
    MemoryManagerService,
    MemoryManagerUnavailable,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.memory.memory_management import (
    MEMORY_ITEM_FORGET_CAPABILITY_NAME,
    MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
    MemoryItemForgetRequest,
    MemoryItemsQueryRequest,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)

from .catalog import ActivatedPluginViewType, resolve_activated_plugin_view_type

MAX_VIEW_OPERATION_REQUEST_BYTES = 65_536
MAX_VIEW_OPERATION_RESPONSE_BYTES = 1_048_576
_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=32_768,
    max_depth=32,
    max_string_utf8_bytes=1_048_576,
    max_array_items=4_096,
    max_integer_bits=64,
)
_MEMORY_OPERATIONS = frozenset(
    (MEMORY_ITEMS_QUERY_CAPABILITY_NAME, MEMORY_ITEM_FORGET_CAPABILITY_NAME)
)


class PluginViewOperationService:
    """A declared view is a bounded consumer of the existing capability machinery."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        storage_provider: ConversationStorageProvider,
    ):
        self._home = app_home
        self._roots = plugin_source_roots
        self._runtime = mounted_runtime
        self._storage_provider = storage_provider

    def invoke(
        self,
        *,
        coordinate: Mapping[str, Any],
        operation_id: str,
        payload: Mapping[str, Any],
        authority_scope: str,
        action_id: str,
    ) -> dict[str, Any]:
        entered = False
        scope = None
        try:
            storage_provider = self._storage_provider
            scope = self._runtime.open_operation_scope()
            view = self._current(coordinate, storage_provider)
            operation = next(
                item for item in view.operation_access if item.operation_id == operation_id
            )
            runtime = self._runtime.loading_result
            provider = next(
                item
                for item in runtime.active_capabilities.descriptors_for(operation.capability_name)
                if item.provider_id == operation.provider_id
                and item.provider_plugin_id == view.declaring_plugin_id
            )
            reference = operation.contract_reference
            seal = _seal_exact_provider_runtime_route(
                runtime_snapshot=runtime,
                provider_id=provider.provider_id,
                provider_plugin_id=view.declaring_plugin_id,
                capability_name=provider.capability_name,
                risk_class=provider.risk_class,
                contract_steward_plugin_id=reference.steward_plugin_id,
                contract_id=reference.contract_id,
                contract_digest=reference.contract_digest,
                require_context=False,
            )
            if (
                seal._activation.manifest_digest != view.manifest_digest
                or seal._activation.runtime_artifact_revision != view.runtime_artifact_revision
            ):
                raise ValueError
            discovery = runtime._published_source_discovery or discover_source_plugins(self._roots)
            catalog = DeclaredCapabilityContractCatalog.from_source_records(discovery.records)
            packages = tuple(
                item
                for item in catalog.packages()
                if item.declared_steward_plugin_id == reference.steward_plugin_id
                and item.contract_id == reference.contract_id
                and item.contract_digest == reference.contract_digest
                and item.capability_name == operation.capability_name
            )
            if len(packages) != 1 or not catalog.structurally_valid():
                raise ValueError
            package = packages[0]
            _validate_value(package.request_schema, payload, MAX_VIEW_OPERATION_REQUEST_BYTES)

            def current() -> str | None:
                try:
                    scope.ensure_active()
                    if (
                        self._current(coordinate, storage_provider) != view
                        or self._runtime.loading_result is not runtime
                    ):
                        raise ValueError
                    _revalidate_exact_provider_runtime_route(runtime_snapshot=runtime, seal=seal)
                except Exception:
                    return "unavailable"
                return None

            if current() is not None:
                return {"outcome": "refused"}
            if operation.capability_name in _MEMORY_OPERATIONS:
                # These local-operator contracts retain private custody and do not
                # enter the generic HTTP payload-hash/idempotency/trace ledger.
                manager = MemoryManagerService(
                    app_home=self._home,
                    plugin_source_roots=self._roots,
                    mounted_runtime=self._runtime,
                    provider_plugin_id=view.declaring_plugin_id,
                    query_provider_id=operation.provider_id
                    if operation.capability_name == MEMORY_ITEMS_QUERY_CAPABILITY_NAME
                    else None,
                    forget_provider_id=operation.provider_id
                    if operation.capability_name == MEMORY_ITEM_FORGET_CAPABILITY_NAME
                    else None,
                )
                if operation.capability_name == MEMORY_ITEMS_QUERY_CAPABILITY_NAME:
                    response = manager.query(MemoryItemsQueryRequest.from_payload(payload)).payload
                else:
                    request = MemoryItemForgetRequest.from_payload(payload)
                    if request.action_id != action_id:
                        return {"outcome": "refused"}
                    entered = True
                    response = manager.forget(request).payload
                entered = operation.capability_name == MEMORY_ITEM_FORGET_CAPABILITY_NAME
            else:
                if (
                    operation.capability_name == "model.infer"
                    or generic_capability_invocation_unsupported_reason(operation.capability_name)
                ):
                    return {"outcome": "refused"}

                def invoke(prepared):
                    nonlocal entered

                    def before_handler():
                        nonlocal entered
                        failure = current()
                        if failure is None:
                            entered = True
                        return failure

                    # Reservation and current policy belong to the existing HTTP
                    # command owner; this profile only adds exact-view fences.
                    result = _invoke_untyped_prepared_capability_provider(
                        prepared,
                        pre_handler_check=before_handler,
                        provider_exception_is_outcome_unknown=True,
                        response_validator=lambda response: _validate_value(
                            package.response_schema, response, MAX_VIEW_OPERATION_RESPONSE_BYTES
                        ),
                    )
                    if result.invocation_state in {"succeeded", "response_invalid"}:
                        try:
                            if result.invocation_state == "response_invalid":
                                raise ValueError
                            if (
                                current() is not None
                                or revalidate_prepared_invocation(
                                    prepared=prepared,
                                    request_envelope=prepared.request_envelope,
                                )
                                is not None
                            ):
                                raise ValueError
                        except Exception:
                            result = replace(
                                result,
                                invocation_state="outcome_unknown",
                                invocation_reason="View operation result could not be released.",
                                response_envelope=None,
                            )
                    return result

                result = invoke_capability_from_local_http(
                    home=self._home,
                    authority_scope=authority_scope,
                    idempotency_key=action_id,
                    caller_plugin_id=view.declaring_plugin_id,
                    capability_name=operation.capability_name,
                    provider_id=operation.provider_id,
                    payload=payload,
                    plugin_source_roots=self._roots,
                    runtime_loading_result=runtime,
                    storage_provider=storage_provider,
                    invoke=invoke,
                )
                if result.result_state != "completed" or result.response_envelope is None:
                    uncertain = entered or result.idempotency_state in {
                        "duplicate_in_progress",
                        "duplicate_completed",
                        "duplicate_failed",
                    }
                    return {"outcome": "outcome_unknown" if uncertain else "refused"}
                response = result.response_envelope.data
            _validate_value(package.response_schema, response, MAX_VIEW_OPERATION_RESPONSE_BYTES)
            if current() is not None:
                raise ValueError
            return {"outcome": "completed", "result": to_json_compatible(response)}
        except MemoryManagerOutcomeUnknown:
            return {"outcome": "outcome_unknown"}
        except MemoryManagerUnavailable:
            return {"outcome": "refused"}
        except Exception:
            return {"outcome": "outcome_unknown" if entered else "refused"}
        finally:
            if scope is not None:
                scope.revoke()

    def _current(self, coordinate: Mapping[str, Any], storage_provider) -> ActivatedPluginViewType:
        if not self._runtime.started:
            raise ValueError
        view = resolve_activated_plugin_view_type(
            app_home=self._home,
            plugin_source_roots=self._roots,
            storage_provider=storage_provider,
            expected_history=getattr(
                self._runtime.loading_result._publication_metadata, "history", None
            ),
            **coordinate,
        )
        if view.bridge_version not in (2, 3, 5, 6):
            raise ValueError
        return view


def _validate_value(schema: Mapping[str, Any], value: Any, maximum_bytes: int) -> None:
    validate_capability_contract_instance(schema, value, budget=_BUDGET)
    if len(canonical_json_bytes(value)) > maximum_bytes:
        raise ValueError
