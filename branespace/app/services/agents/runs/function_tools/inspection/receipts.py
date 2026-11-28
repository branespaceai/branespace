"""Rebuild bounded known tool receipts without live runtime or content custody."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.app.services.agents.runs.function_tools.inspection.proposal_history import (
    require_proposal_order,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.computer_scope_integrity import (
    job_metadata_matches_immutable_delegation_scope,
)
from branespace.app.services.agents.runs.sequential.inspection.move_facts import _move_evidence
from branespace.app.services.governance.connections.catalog.bindings import (
    remote_tool_invocation_scope,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    MoveState,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    ModelToolsAuthorityScope,
    ToolUseAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    CONNECTION_COMMITMENT_FIELDS,
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    LOCAL_STORAGE_BUSY_BEFORE_DISPATCH,
)
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_PROPOSALS,
    SIGNED_64_MAX,
    require_correlation_id,
)


class FunctionToolReceiptsUnavailable(RuntimeError):
    """No partial page is published when its canonical metadata cannot be joined."""


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolReceiptPage:
    job_id: str
    run_id: str
    known_attempt_count: int
    known_unsuccessful_count: int
    items: tuple
    next_after_sequence: int | None


def read_function_tool_receipts(
    *, home, job_id, storage_provider, after_sequence=0, page_limit=256, expected_history=None
):
    """A private application projection, not an execution or terminal-state decision.

    Unsettled invocations produce no receipt, limitation count or invented
    timestamp. Run/turn inspection owns their separate live/uncertain state.
    The cursor is the known settlement/rejection event sequence, so an eventual
    settlement can appear on a later page while its intent remains immutable.
    """
    if storage_provider is None:
        raise TypeError("function-tool receipts require selected storage.")
    require_correlation_id(job_id)
    if (
        type(after_sequence) is not int
        or not 0 <= after_sequence <= SIGNED_64_MAX
        or type(page_limit) is not int
        or not 1 <= page_limit <= 256
    ):
        raise ValueError("function_tool_receipt_page_invalid")
    try:
        with storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.require_current(
                storage.admitted_history if expected_history is None else expected_history
            )
            # Run inspection also uses this module's receipt validator.
            # Resolve composition only after module initialization is over.
            from branespace.app.services.agents.runs.function_tools.inspection.runs import (
                read_function_tool_run_rows_in_storage,
            )

            run = read_function_tool_run_rows_in_storage(
                storage, home=home, job_id=job_id, page_limit=1
            )
            rows = None if run is None else run.receipts
            result = (
                None
                if rows is None
                else _receipt_page_from_rows(
                    rows, after_sequence=after_sequence, page_limit=page_limit
                )
            )
            storage.history.require_current(history)
            return result
    except Exception:
        raise FunctionToolReceiptsUnavailable("function_tool_receipts_unavailable") from None


def _receipt_page_from_rows(rows, *, after_sequence=0, page_limit=256):
    bindings = _require_context(rows)
    events = {event.id: event for event in rows.invocation_events}
    receipts = []
    for record in rows.invocations:
        if record.settlement is None:
            continue
        binding = bindings[record.reservation.approval.payload["saved_profile_tool_binding_digest"]]
        event = events[record.settlement_event_id]
        receipts.append(
            _receipt(
                binding=binding,
                attempt_id=record.reservation.payload["invocation_id"],
                move_id=record.move.id,
                source_model_move_id=record.reservation.approval.payload["source_model_move_id"],
                sequence=event.sequence,
                settlement=record.settlement,
                observed_at=events[record.reservation_event_id].created_at,
                settled_at=record.settlement["settled_at"],
                rejected_at=None,
            )
        )
    for event in rows.rejections:
        value = event.payload
        binding = bindings.get(value["binding_digest"])
        recovery = _rejection_recovery(value["diagnostic_code"], binding)
        receipts.append(
            _receipt(
                binding=binding,
                attempt_id=event.id,
                move_id=None,
                source_model_move_id=value["source_model_move_id"],
                sequence=event.sequence,
                settlement={
                    "settlement": "failed",
                    "effect_certainty": "no_effect",
                    "stage": "proposal",
                    "diagnostic_code": value["diagnostic_code"],
                    "recovery": recovery,
                },
                observed_at=event.created_at,
                settled_at=None,
                rejected_at=event.created_at,
            )
        )
    receipts.sort(key=lambda item: item["sequence"])
    if len(receipts) > MAX_PROPOSALS or len({item["sequence"] for item in receipts}) != len(
        receipts
    ):
        raise ValueError
    page, next_after = receipt_window(receipts, after_sequence, page_limit)
    return FunctionToolReceiptPage(
        job_id=rows.job.id,
        run_id=rows.run.id,
        known_attempt_count=len(receipts),
        known_unsuccessful_count=sum(item["settlement"] == "failed" for item in receipts),
        items=page,
        next_after_sequence=next_after,
    )


def receipt_window(receipts, after_sequence, page_limit):
    selected = tuple(item for item in receipts if item["sequence"] > after_sequence)
    page = selected[:page_limit]
    return page, page[-1]["sequence"] if len(selected) > page_limit else None


def _require_context(rows):
    metadata = validate_recorded_sequential_agent_run_job_metadata(rows.job.payload)
    job_created, run_created = rows.root_events
    if (
        job_created.event_type != JOB_CREATED_EVENT_TYPE
        or run_created.event_type != RUN_CREATED_EVENT_TYPE
        or any(event.source != RUNTIME_EVENT_SOURCE for event in rows.root_events)
        or job_created.actor_id != metadata["initiator"]["actor_id"]
        or run_created.actor_id != metadata["agent_provider_plugin_id"]
        or job_created.sequence >= run_created.sequence
        or job_created.payload
        != {
            "job_id": rows.job.id,
            "job_type": rows.job.job_type,
            "state": "queued",
            "payload": metadata,
        }
        or run_created.payload
        != {
            "run_id": rows.run.id,
            "job_id": rows.job.id,
            "state": "queued",
        }
    ):
        raise ValueError
    if not job_metadata_matches_immutable_delegation_scope(
        metadata=metadata, delegation=rows.delegation
    ):
        raise ValueError
    root = metadata["binding"]
    bindings = SavedToolBindingSet(
        tuple(SavedToolBinding(value) for value in root["function_tool_bindings"])
    )
    selected = {item.digest: item for item in bindings.bindings}
    sources = {}
    for bundle in rows.source_models:
        evidence = _move_evidence(bundle, metadata=metadata, delegation=rows.delegation)
        if evidence.move.state is not MoveState.COMPLETED or any(
            event.sequence <= run_created.sequence for event in bundle.events
        ):
            raise ValueError
        sources[evidence.move.id] = evidence.move
    if len({item.payload["worker_generation"] for item in rows.approvals}) > 1:
        raise ValueError
    if any(
        event.actor_id != metadata["initiator"]["actor_id"]
        or event.sequence <= run_created.sequence
        for event in rows.invocation_events
    ):
        raise ValueError
    model = ModelToolsAuthorityScope(
        root["model_authority_scope_schema_id"], root["model_tools_authority_scope"]
    )
    model.require_binding_set(bindings)
    for approval in rows.approvals:
        value = approval.payload
        binding = selected[value["saved_profile_tool_binding_digest"]]
        source = sources[value["source_model_move_id"]]
        use = ToolUseAuthorityScope.from_binding_set(
            bindings=bindings,
            binding_id=binding.payload["binding_id"],
            execution_profile=metadata["execution_profile"],
            agent_provider={
                "provider_id": root["agent_provider_id"],
                "provider_plugin_id": root["agent_provider_plugin_id"],
                "runtime_artifact_revision": root["agent_runtime_artifact_revision"],
            },
        )
        if (
            value["job_id"] != rows.job.id
            or value["run_id"] != rows.run.id
            or value["execution_profile"] != metadata["execution_profile"]
            or value["saved_profile_tool_binding_set_digest"] != bindings.digest
            or value["agent_use_scope_digest"] != use.digest
            or source.run_id != rows.run.id
            or value["provider"] != {key: binding.payload[key] for key in value["provider"]}
            or any(
                value[key] != binding.payload[key]
                for key in CONNECTION_COMMITMENT_FIELDS
                | {"source_class", "authentication_class", "endpoint_digest"}
            )
            or value["effect_class"] != binding.payload["effective_policy"]["effect_floor"]
            or value["data_egress_class"]
            != binding.payload["effective_policy"]["data_egress_floor"]
            or value["destination_model"]
            != {
                "provider_id": model.payload["provider"]["provider_id"],
                "provider_plugin_id": model.payload["provider"]["provider_plugin_id"],
                "model_id": model.payload["model"]["model_id"],
                "authority_scope_schema_id": model.schema_id,
                "authority_scope_digest": model.digest,
            }
        ):
            raise ValueError
        if binding.payload["source_class"] == "remote_mcp":
            leaf = remote_tool_invocation_scope(binding)
            if (value["leaf_scope_schema_id"], value["leaf_scope_digest"]) != (
                leaf.schema_id,
                leaf.digest,
            ):
                raise ValueError
    invoked = {record.reservation.approval.payload["approval_id"] for record in rows.invocations}
    if invoked != {
        item.payload["approval_id"]
        for item in rows.approvals
        if item.payload["state"] == "consumed"
    }:
        raise ValueError
    for ordinal, record in enumerate(rows.invocations, 1):
        value = record.reservation.approval.payload
        if (
            value["call_ordinal"] != ordinal
            or sources[value["source_model_move_id"]].sequence != record.move.sequence - 1
        ):
            raise ValueError
    require_proposal_order(
        {move.id: move.sequence for move in sources.values()},
        rows.invocations,
        rows.rejections,
        rows.app_dispatches,
    )
    return selected


def _rejection_recovery(code, binding):
    if binding is None or code in {
        "invalid_arguments_json",
        "arguments_schema_invalid",
        "arguments_limit_exceeded",
    }:
        return "repair_arguments"
    if code in {
        "approval_denied",
        "approval_expired",
        "authorization_required",
        "authorization_reconciliation_required",
    }:
        return "user_action_required"
    return "tool_disabled_for_run"


def _receipt(
    *,
    binding,
    attempt_id,
    move_id,
    source_model_move_id,
    sequence,
    settlement,
    observed_at,
    settled_at,
    rejected_at,
):
    value = None if binding is None else binding.payload
    failed = settlement["settlement"] == "failed"
    next_action = "none"
    if failed:
        next_action = (
            "inspect_run"
            if settlement["effect_certainty"] == "confirmed"
            or settlement["diagnostic_code"] == LOCAL_STORAGE_BUSY_BEFORE_DISPATCH
            else {
                "repair_arguments": "revise_request",
                "engine_may_replan": "revise_request",
                "tool_disabled_for_run": "review_tool_settings",
                "user_action_required": "review_authorization",
                "stop": "inspect_run",
            }[settlement["recovery"]]
        )
    return bounded_json_value(
        {
            "attempt_id": attempt_id,
            "move_id": move_id,
            "source_model_move_id": source_model_move_id,
            "sequence": sequence,
            "display_name": "Unknown tool" if value is None else value["public_name"],
            "binding_digest": None if binding is None else binding.digest,
            "source_class": None if value is None else value["source_class"],
            "source_id": None if value is None else value["source_id"],
            "connection_binding_digest": None
            if value is None
            else value["connection_binding_digest"],
            "settlement": settlement["settlement"],
            "effect_certainty": settlement["effect_certainty"],
            "stage": settlement["stage"],
            "reason_code": settlement["diagnostic_code"],
            "recovery": settlement["recovery"],
            "next_action": next_action,
            "observed_at": observed_at,
            "settled_at": settled_at,
            "rejected_at": rejected_at,
        },
        maximum_bytes=8192,
    )
