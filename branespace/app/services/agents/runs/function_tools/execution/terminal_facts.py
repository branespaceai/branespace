"""Aggregate metadata integrity for the admitted typed and remote tool Run lanes."""

from __future__ import annotations

from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_operation_approvals import (
    SQLiteToolOperationApprovalStore,
)
from branespace.data_layer.sqlite.agents.delegations.tool_proposal_rejections import (
    SQLiteToolProposalRejectionStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.authority.execution_authority import (
    TypedToolExecutionAuthorityScope,
)
from branespace.kernel.domain.tools.agent.authority.read_authority import (
    TypedToolReadAuthorityScope,
)
from branespace.kernel.domain.tools.agent.authority.run_admission import (
    ToolLeafConsumerRequirement,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    ModelToolsAuthorityScope,
    ToolUseAuthorityScope,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_MOVE_TYPE,
    RunToolLimits,
)
from branespace.kernel.domain.tools.agent.values.primitives import MAX_PROPOSALS


class FunctionToolTerminalFacts:
    """Same-connection readers bound to the actual closed host composition.

    Historical leaf scopes are compared with their captured bindings. A later
    catalog loss or leaf revocation cannot invalidate an already known effect;
    current model/Root authority is checked independently by the terminal fence.
    """

    def __init__(self, *, currentness, transactions, events, relations):
        if (
            type(currentness) is not FunctionToolRunCurrentness
            or transactions is not currentness._transactions
            or type(events) is not SQLiteEventStore
            or type(relations) is not SQLiteRelationStore
            or events._connection is not currentness._connection
            or relations._connection is not currentness._connection
        ):
            raise TypeError("function_tool_terminal_facts_affinity_invalid")
        self._currentness = currentness
        self._invocations = SQLiteToolInvocationStore(
            currentness._connection, transactions=transactions
        )
        self._approvals = SQLiteToolOperationApprovalStore(
            currentness._connection, transactions=transactions
        )
        self._rejections = SQLiteToolProposalRejectionStore(
            currentness._connection, transactions=transactions
        )

    def require(self, *, metadata, delegation, moves, lifecycle):
        live = self._currentness
        if (
            metadata["binding"] != live._binding.payload
            or delegation.scope.run_id != live._run.id
            or delegation.scope.job_id != live._job.id
        ):
            raise ValueError("function_tool_terminal_root_changed")
        invocations = self._invocations.list_for_run(live._run.id)
        approvals = self._approvals.list_for_run(live._run.id)
        rejections = self._rejections.list_for_run(live._run.id)
        expected = tuple(record.move for record in invocations)
        actual = tuple(move for move in moves if move.move_type == TOOL_INVOCATION_MOVE_TYPE)
        if expected != actual:
            raise ValueError("function_tool_terminal_move_inventory_changed")
        records = {record.move.id: record for record in lifecycle.records}
        consumed = {item.reservation.approval.payload["approval_id"] for item in invocations}
        rejected = {event.payload["source_model_move_id"]: event.payload for event in rejections}
        sources, proposals, challenges, approval_nonces = set(), set(), set(), set()
        for approval in approvals:
            self._require_approval(approval, metadata, moves)
            value = approval.payload
            if (
                value["source_model_move_id"] in sources
                or value["proposal_id"] in proposals
                or value["challenge_id"] in challenges
                or value["nonce"] in approval_nonces
            ):
                raise ValueError("function_tool_terminal_approval_reused")
            sources.add(value["source_model_move_id"])
            proposals.add(value["proposal_id"])
            challenges.add(value["challenge_id"])
            approval_nonces.add(value["nonce"])
            if value["state"] == "consumed":
                if value["approval_id"] not in consumed:
                    raise ValueError("function_tool_terminal_consumption_missing")
            elif value["state"] in {"denied", "expired", "invalidated"}:
                receipt = rejected.get(value["source_model_move_id"])
                if (
                    receipt is None
                    or receipt["binding_digest"] != value["saved_profile_tool_binding_digest"]
                ):
                    raise ValueError("function_tool_terminal_rejection_missing")
            else:
                raise ValueError("function_tool_terminal_approval_pending")
        if consumed != {
            item.payload["approval_id"] for item in approvals if item.payload["state"] == "consumed"
        }:
            raise ValueError("function_tool_terminal_approval_inventory_changed")
        if len(invocations) + len(rejections) > MAX_PROPOSALS:
            raise ValueError("function_tool_terminal_proposal_budget_exceeded")
        source_order = {move.id: move.sequence for move in moves}
        proposals = sorted(
            [
                (source_order[item.reservation.approval.payload["source_model_move_id"]], None)
                for item in invocations
            ]
            + [
                (
                    source_order[event.payload["source_model_move_id"]],
                    event.payload["proposal_ordinal"],
                )
                for event in rejections
            ]
        )
        if any(
            actual is not None and actual != ordinal
            for ordinal, (_, actual) in enumerate(proposals, 1)
        ):
            raise ValueError("function_tool_terminal_proposal_order_changed")
        self._require_invocations(invocations, records, moves, rejections)
        return frozenset(move.id for move in actual)

    def _require_approval(self, approval, metadata, moves):
        live, value = self._currentness, approval.payload
        profile, binding = live._profile, live._binding.payload
        bindings = profile.record.document.function_tool_bindings
        selected = next(
            tool
            for tool in bindings.bindings
            if tool.digest == value["saved_profile_tool_binding_digest"]
        )
        agent = profile.agent
        release = {
            "agent_provider_id": binding["agent_provider_id"],
            "agent_provider_plugin_id": binding["agent_provider_plugin_id"],
            "agent_plugin_version": agent.caller_activation.version,
            "agent_activated_manifest_digest": agent.caller_activation.manifest_digest,
            "agent_runtime_artifact_revision": agent.caller_activation.runtime_artifact_revision,
            "agent_worker_facet_digest": agent.worker_facet_digest,
        }
        requirement = ToolLeafConsumerRequirement.from_bound_run(
            bindings=bindings,
            binding_id=selected.payload["binding_id"],
            execution_profile=metadata["execution_profile"],
            job_id=live._job.id,
            run_id=live._run.id,
            worker_generation=live._worker_generation,
            agent_release=release,
        )
        use = ToolUseAuthorityScope.from_binding_set(
            bindings=bindings,
            binding_id=selected.payload["binding_id"],
            execution_profile=metadata["execution_profile"],
            agent_provider={
                "provider_id": binding["agent_provider_id"],
                "provider_plugin_id": binding["agent_provider_plugin_id"],
                "runtime_artifact_revision": binding["agent_runtime_artifact_revision"],
            },
        )
        model = ModelToolsAuthorityScope(
            binding["model_authority_scope_schema_id"], binding["model_tools_authority_scope"]
        )
        leaf = (
            (
                TypedToolExecutionAuthorityScope(selected)
                if selected.payload["schema_version"] == 2
                else TypedToolReadAuthorityScope(selected)
            )
            if selected.payload["source_class"] == "typed_capability"
            else next(
                item.authority_scope for item in profile.remote_tools if item.binding == selected
            )
        )
        approval.require_context(
            bindings=bindings,
            requirement=requirement,
            agent_use=use,
            model=model,
            leaf_scope_schema_id=leaf.schema_id,
            leaf_scope_digest=leaf.digest,
            canonical_request_digest=value["canonical_request_digest"],
        )
        source = next((move for move in moves if move.id == value["source_model_move_id"]), None)
        if (
            source is None
            or source.move_type != "agent.run.model_inference.v1"
            or source.state is not MoveState.COMPLETED
        ):
            raise ValueError("function_tool_terminal_proposal_source_changed")

    def _require_invocations(self, invocations, records, moves, rejections):
        prior, nonces, stopped, disabled = [], set(), False, set()
        limits = None
        source_order = {move.id: move.sequence for move in moves}
        for ordinal, invocation in enumerate(invocations, 1):
            reservation, settlement = invocation.reservation, invocation.settlement
            value, approval = reservation.payload, reservation.approval.payload
            record = records[invocation.move.id]
            if (
                settlement is None
                or record.role is not SequentialMoveRole.TOOL_INVOCATION
                or record.move != invocation.move
                or record.terminal is None
                or record.intent.intent_event_id != invocation.reservation_event_id
                or record.intent.supporting_event_ids
                or record.terminal.terminal_event_ids != (invocation.settlement_event_id,)
                or record.terminal.relation_id != value["invocation_id"]
                or approval["call_ordinal"] != ordinal
                or value["nonce"] in nonces
                or source_order[approval["source_model_move_id"]] != invocation.move.sequence - 1
            ):
                raise ValueError("function_tool_terminal_invocation_changed")
            nonces.add(value["nonce"])
            current_limits = RunToolLimits(value["limits"])
            current_limits.require_bindings(
                self._currentness._profile.record.document.function_tool_bindings
            )
            if limits is None:
                limits = current_limits.payload
            if current_limits.payload != limits or stopped:
                raise ValueError("function_tool_terminal_budget_changed")
            digest = approval["saved_profile_tool_binding_digest"]
            # Argument repair remains possible. Host-origin admission refusals
            # disable their exact binding for every later invocation in this Run.
            for event in rejections:
                rejected = event.payload
                if source_order[
                    rejected["source_model_move_id"]
                ] < invocation.move.sequence and rejected["diagnostic_code"] not in {
                    "invalid_arguments_json",
                    "arguments_schema_invalid",
                    "arguments_limit_exceeded",
                }:
                    disabled.add(rejected["binding_digest"])
            if digest in disabled:
                raise ValueError("function_tool_terminal_disabled_tool_invoked")
            selected = [
                item
                for item in prior
                if item.reservation.approval.payload["saved_profile_tool_binding_digest"] == digest
            ]
            per_tool = next(item for item in limits["per_tool"] if item["binding_digest"] == digest)
            for history, bounds in ((prior, limits), (selected, per_tool)):
                if (
                    len(history) + 1 > bounds["maximum_calls"]
                    or sum(item.reservation.payload["argument_bytes"] for item in history)
                    + value["argument_bytes"]
                    > bounds["maximum_argument_bytes"]
                    or sum(item.settlement["result_bytes"] for item in history)
                    + value["result_limit_bytes"]
                    > bounds["maximum_result_bytes"]
                ):
                    raise ValueError("function_tool_terminal_budget_exceeded")
            prior.append(invocation)
            stopped = settlement["recovery"] == "stop"
            if settlement["recovery"] in {"tool_disabled_for_run", "user_action_required"}:
                disabled.add(digest)
