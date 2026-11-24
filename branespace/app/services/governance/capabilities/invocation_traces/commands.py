from __future__ import annotations

from collections.abc import Iterable
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
    invoke_capability_provider,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    generic_capability_denied_invocation_result,
)
from branespace.app.services.governance.connections.lifecycle.storage import connection_storage
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
)
from branespace.kernel.domain.domain_records.plugin_local_authority import (
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
)
from branespace.kernel.domain.memory.memory_management import (
    MEMORY_ITEM_FORGET_CAPABILITY_NAME,
    MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.domain.relevance.query_v1 import RELEVANCE_QUERY_CAPABILITY_NAME
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from branespace.kernel.domain.tools.capabilities.web_search import WEB_SEARCH_CAPABILITY_NAME
from branespace.kernel.ports.substrate.secrets import SecretVault

from .dtos import (
    TRACE_FAILED_REASON,
    TRACE_FAILED_STATE,
    TRACE_RECORDED_REASON,
    TRACE_RECORDED_STATE,
    TRACE_SKIPPED_REASON,
    TRACE_SKIPPED_STATE,
    CapabilityProviderTracedInvocationResult,
)

UNTRACEABLE_INVOCATION_STATES = frozenset({"command_denied", "payload_invalid"})
_DEDICATED_NON_GENERIC_TRACE_CAPABILITIES = frozenset(
    (
        AGENT_RUN_CAPABILITY_NAME,
        AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        COMPUTER_EXECUTE_CAPABILITY_NAME,
        CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
        DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
        DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
        MEMORY_OBSERVE_CAPABILITY_NAME,
        MEMORY_RECALL_CAPABILITY_NAME,
        MEMORY_REVECTORIZE_CAPABILITY_NAME,
        MEMORY_ITEMS_QUERY_CAPABILITY_NAME,
        MEMORY_ITEM_FORGET_CAPABILITY_NAME,
        RELEVANCE_QUERY_CAPABILITY_NAME,
        IMAGE_GENERATE_CAPABILITY_NAME,
        WEB_SEARCH_CAPABILITY_NAME,
        "agent.run.tool_use",
        "profile.route",
        "schedule.next",
        "mcp.catalog.read",
        "mcp.tool.invoke",
        "connection.authorization.oauth.metadata.read",
        "connection.authorization.oauth.client.setup",
        "connection.authorization.oauth.browser.launch",
        "connection.authorization.oauth.code.exchange",
        "connection.authorization.oauth.token.refresh",
    )
)


def invoke_capability_provider_with_trace(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    storage_provider,
    native_stats_repository=None,
) -> CapabilityProviderTracedInvocationResult:
    if generic_capability_invocation_unsupported_reason(capability_name) is not None:
        denied = generic_capability_denied_invocation_result(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            command_origin=command_origin,
            requested_provider_id=provider_id,
        )
        return CapabilityProviderTracedInvocationResult(
            invocation_result=denied,
            trace_state=TRACE_SKIPPED_STATE,
            trace_reason=TRACE_SKIPPED_REASON,
            trace_event_id=None,
            trace_event_sequence=None,
        )

    invocation_result = invoke_capability_provider(
        native_stats_repository=native_stats_repository,
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
        storage_provider=storage_provider,
    )

    return trace_capability_provider_invocation_result(invocation_result)


def trace_capability_provider_invocation_result(
    invocation_result: CapabilityProviderInvocationResult,
    *,
    wait_for_locks: bool = True,
) -> CapabilityProviderTracedInvocationResult:
    open_storage = invocation_result._open_trace_storage
    if (
        open_storage is not None
        and invocation_result._storage_provider is None
        and _trace_candidate(invocation_result)
    ):
        # Only the original invocation can supply this scoped storage dependency.
        with ExitStack() as resources:
            try:
                provider = resources.enter_context(open_storage(invocation_result.app_home))
            except CoreStorageUnavailable:
                pass
            else:
                traced = _trace_invocation_result(
                    replace(invocation_result, _storage_provider=provider),
                    wait_for_locks=wait_for_locks,
                )
                return replace(traced, invocation_result=invocation_result)
    return _trace_invocation_result(invocation_result, wait_for_locks=wait_for_locks)


def _trace_invocation_result(
    invocation_result: CapabilityProviderInvocationResult, *, wait_for_locks: bool
) -> CapabilityProviderTracedInvocationResult:
    # Optional typed callers can decline lock waiting without changing the
    # default or the outcome/custody semantics of any other trace consumer.
    storage_options = {"wait_for_locks": wait_for_locks}
    unsupported_capability_name = _dedicated_non_generic_trace_capability_name(invocation_result)
    if unsupported_capability_name is not None:
        denied = generic_capability_denied_invocation_result(
            caller_plugin_id=invocation_result.caller_plugin_id,
            capability_name=unsupported_capability_name,
            command_origin=invocation_result.command_origin,
            requested_provider_id=invocation_result.requested_provider_id,
            preparation=invocation_result.preparation,
        )
        return CapabilityProviderTracedInvocationResult(
            invocation_result=denied,
            trace_state=TRACE_SKIPPED_STATE,
            trace_reason=TRACE_SKIPPED_REASON,
            trace_event_id=None,
            trace_event_sequence=None,
        )

    if not is_trace_eligible(invocation_result, **storage_options):
        return CapabilityProviderTracedInvocationResult(
            invocation_result=invocation_result,
            trace_state=TRACE_SKIPPED_STATE,
            trace_reason=TRACE_SKIPPED_REASON,
            trace_event_id=None,
            trace_event_sequence=None,
        )

    try:
        trace_event = record_trace_event(invocation_result, **storage_options)
    except Exception:
        return CapabilityProviderTracedInvocationResult(
            invocation_result=invocation_result,
            trace_state=TRACE_FAILED_STATE,
            trace_reason=TRACE_FAILED_REASON,
            trace_event_id=None,
            trace_event_sequence=None,
        )

    return CapabilityProviderTracedInvocationResult(
        invocation_result=invocation_result,
        trace_state=TRACE_RECORDED_STATE,
        trace_reason=TRACE_RECORDED_REASON,
        trace_event_id=trace_event.id,
        trace_event_sequence=trace_event.sequence,
    )


def _trace_candidate(result: CapabilityProviderInvocationResult) -> bool:
    if _dedicated_non_generic_trace_capability_name(result) is not None:
        return False
    # The typed embedding service only attaches a request envelope after exact
    # caller/provider/model authority has been established. Early routing and
    # admission results still contain caller-controlled selectors and must not
    # become durable generic trace metadata.
    if result.capability_name == MODEL_EMBED_CAPABILITY_NAME and result.request_envelope is None:
        return False
    if not result.command_allowed:
        return False
    if result.invocation_state in UNTRACEABLE_INVOCATION_STATES:
        return False
    return result.app_home is not None


def is_trace_eligible(
    result: CapabilityProviderInvocationResult, *, wait_for_locks: bool = True
) -> bool:
    if not _trace_candidate(result):
        return False

    try:
        provider = connection_storage(result._storage_provider)
        with (
            provider.session(readonly=True, wait_for_locks=wait_for_locks) as storage,
            storage.read_snapshot(),
        ):
            storage.history.require_current(result._storage_history)
        return True
    except Exception:
        return False


def record_trace_event(
    result: CapabilityProviderInvocationResult, *, wait_for_locks: bool = True
) -> Event:
    unsupported_capability_name = _dedicated_non_generic_trace_capability_name(result)
    if unsupported_capability_name is not None:
        raise ValueError(f"{unsupported_capability_name} requires its dedicated atomic trace path.")
    if result.app_home is None:
        raise ValueError("trace-eligible invocation result must include app_home.")

    provider = connection_storage(result._storage_provider)
    with (
        provider.session(wait_for_locks=wait_for_locks) as storage,
        storage.transaction() as scope,
    ):
        storage.require_participants(scope)
        storage.history.require_current(result._storage_history, scope=scope)
        direct = storage.direct_resource_invocations.get_if_direct(
            _optional_attribute(result.request_envelope, "invocation_id")
        )
        if direct is not None:
            if (
                direct.settlement is None
                or any(
                    direct.trace[key] != getattr(result, key)
                    for key in (
                        "caller_plugin_id",
                        "capability_name",
                        "command_name",
                        "command_origin",
                        "invocation_state",
                    )
                )
                or any(
                    direct.trace[key] != getattr(result.request_envelope, key)
                    for key in (
                        "selected_provider_id",
                        "selected_provider_plugin_id",
                        "selected_capability_name",
                        "selected_risk_class",
                    )
                )
            ):
                raise ValueError("protected-resource settlement does not match invocation.")
            return direct.events[-1]
        if result._direct_resource_invocation:
            raise ValueError("protected-resource settlement is unavailable.")
        return storage.events.append(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=result.caller_plugin_id,
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=trace_payload_from_result(result),
        )


def trace_payload_from_result(result: CapabilityProviderInvocationResult) -> dict[str, Any]:
    unsupported_capability_name = _dedicated_non_generic_trace_capability_name(result)
    if unsupported_capability_name is not None:
        raise ValueError(f"{unsupported_capability_name} requires its dedicated atomic trace path.")
    request_envelope = result.request_envelope
    selected_metadata = _selected_metadata(result)
    return dict(
        capability_invocation_trace_payload(
            invocation_id=_optional_attribute(request_envelope, "invocation_id"),
            command_name=result.command_name,
            command_origin=result.command_origin,
            caller_plugin_id=result.caller_plugin_id,
            capability_name=result.capability_name,
            requested_provider_id=result.requested_provider_id,
            selected_provider_id=selected_metadata["selected_provider_id"],
            selected_provider_plugin_id=selected_metadata["selected_provider_plugin_id"],
            selected_capability_name=selected_metadata["selected_capability_name"],
            selected_risk_class=selected_metadata["selected_risk_class"],
            invocation_state=result.invocation_state,
            invocation_reason=result.invocation_reason,
            provider_error_type=result.provider_error_type,
            provider_error_reason=result.provider_error_reason,
            response_error=result.response_error,
        )
    )


def _selected_metadata(result: CapabilityProviderInvocationResult) -> dict[str, str | None]:
    request_envelope = result.request_envelope
    if request_envelope is not None:
        return {
            "selected_provider_id": _optional_attribute(
                request_envelope,
                "selected_provider_id",
            ),
            "selected_provider_plugin_id": _optional_attribute(
                request_envelope,
                "selected_provider_plugin_id",
            ),
            "selected_capability_name": _optional_attribute(
                request_envelope,
                "selected_capability_name",
            ),
            "selected_risk_class": _optional_attribute(
                request_envelope,
                "selected_risk_class",
            ),
        }

    preflight = getattr(result.preparation, "preflight", None)
    return {
        "selected_provider_id": _optional_attribute(preflight, "selected_provider_id"),
        "selected_provider_plugin_id": _optional_attribute(
            preflight,
            "selected_provider_plugin_id",
        ),
        "selected_capability_name": _optional_attribute(preflight, "selected_capability_name"),
        "selected_risk_class": _optional_attribute(preflight, "selected_risk_class"),
    }


def _optional_attribute(source: Any, name: str) -> Any:
    if source is None:
        return None
    return getattr(source, name, None)


def _dedicated_non_generic_trace_capability_name(
    result: CapabilityProviderInvocationResult,
) -> str | None:
    candidates = [
        result.capability_name,
        getattr(result.preparation, "capability_name", None),
    ]
    request_envelope = result.request_envelope
    if isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        candidates.extend(
            (
                request_envelope.capability_name,
                request_envelope.selected_capability_name,
            )
        )
    for candidate in candidates:
        if isinstance(candidate, str) and candidate in _DEDICATED_NON_GENERIC_TRACE_CAPABILITIES:
            return candidate
    return None
