"""Aggregate metadata integrity for the admitted typed and remote tool Run lanes."""

from __future__ import annotations

from contextlib import contextmanager
from threading import current_thread

from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    _TERMINAL_IMPLEMENTATIONS,
    FunctionToolRunCurrentness,
)
from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
    _ORIGINAL_TERMINAL_LIFECYCLE,
    _require_private_invocation_facts,
    uses_original_invocation_currentness,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.substrate.json_values import detached_value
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
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.currentness import FunctionToolInvocationCurrentnessRequest


def _uses_original_terminal_readers(live):
    return (uses_original_invocation_currentness(live)
            and getattr(live._selected.lifecycle, "__func__", None) is _ORIGINAL_TERMINAL_LIFECYCLE
            and all(getattr(getattr(live, name), "__func__", None) is original
                    for name, original in _TERMINAL_IMPLEMENTATIONS))


def read_terminal_parent_rows(rows, *, live, phase):
    if type(rows) is not _TerminalParentRows:
        raise TransactionScopeError("Terminal facts require their original observation owner.")
    rows.require(live, phase)
    return rows.read()


class _TerminalParentRows:
    """One native-guarded observation; never usable by a live worker or after writes."""

    def __init__(self, owner):
        self.owner, self.live, self.phase = owner, owner._currentness, owner._phase
        self.selected, self.storage = self.live._selected, self.live._storage
        self.session, self.scope = self.phase.session, self.phase.scope
        self.transactions = self.session.transactions
        self.reader = self.session.read_function_tool_invocation_currentness
        self.turn, self.binding, self.profile = self.live._turn, self.live._binding, self.live._profile
        self.parents = self.live._job, self.live._run, self.live._delegation
        self.execution_profile, self.history = self.selected._execution_profile, self.storage.history
        self.closed, self.reading, self.facts = False, False, None
        self.request = FunctionToolInvocationCurrentnessRequest(
            self.history, self.parents[0].id, self.parents[1].id, self.parents[2].delegation_id,
            self.turn.turn_id, self.turn.conversation_id, self.turn.accepted_event_sequence,
            self.turn.execution_profile,
        )
        self.checkpoint = self.transactions.phase_checkpoint(self.scope)
        self.require(self.live, self.phase)

    def require(self, live, phase):
        if (self.closed or live is not self.live or phase is not self.phase
                or current_thread() is not live._thread or not live._closed.is_set()
                or live._selected is not self.selected or live._storage is not self.storage
                or live._turn is not self.turn or live._binding is not self.binding
                or live._profile is not self.profile
                or any(current is not original for current, original in zip(
                    (live._job, live._run, live._delegation), self.parents, strict=True))
                or self.selected.storage is not self.storage
                or self.selected._execution_profile != self.execution_profile
                or self.selected.history != self.history or self.storage.history != self.history
                or phase.session is not self.session or phase.scope is not self.scope
                or self.session.transactions is not self.transactions
                or self.session.read_function_tool_invocation_currentness != self.reader
                or not _uses_original_terminal_readers(live)):
            raise TransactionScopeError("Terminal facts changed their original host owner.")
        self.owner._require_storage()
        self.transactions.require_phase_unchanged(self.scope, self.checkpoint)

    def read(self):
        self.require(self.live, self.phase)
        if self.reading:
            raise TransactionScopeError("Terminal facts cannot reenter their acquisition.")
        self.reading = True
        try:
            if self.facts is None:
                facts = self.reader(self.request, scope=self.scope, checkpoint=self.checkpoint)
                self.require(self.live, self.phase)
                _require_private_invocation_facts(facts, self.request, self.execution_profile)
                if facts.turn.turn.attachments:
                    raise TransactionScopeError("Terminal turn attachments changed.")
                self.facts = detached_value(facts)
            self.session.require_participants(self.scope)
            return detached_value(self.facts)
        finally:
            self.reading = False

    def close(self):
        self.closed, self.facts = True, None


class FunctionToolTerminalFacts:
    """Same-connection readers bound to the actual closed host composition.

    Historical leaf scopes are compared with their captured bindings. A later
    catalog loss or leaf revocation cannot invalidate an already known effect;
    current model/Root authority is checked independently by the terminal fence.
    """

    def __init__(self, *, currentness, transactions, events, relations, storage_phase):
        if type(currentness) is not FunctionToolRunCurrentness:
            raise TypeError("function_tool_terminal_facts_affinity_invalid")
        self._currentness = currentness
        self._selected = currentness._selected
        self._phase = storage_phase
        self._selected.storage.require_phase(storage_phase)
        storage = storage_phase.session
        if (
            transactions is not storage
            or events is not storage.events
            or relations is not storage.relations
        ):
            raise TypeError("function_tool_terminal_facts_affinity_invalid")
        self._invocations, self._approvals, self._rejections = (
            storage.tool_invocations,
            storage.tool_approvals,
            storage.tool_rejections,
        )

    def _require_storage(self):
        self._selected.storage.require_phase(self._phase)
        storage = self._phase.session
        if (
            self._currentness._selected is not self._selected
            or self._invocations is not storage.tool_invocations
            or self._approvals is not storage.tool_approvals
            or self._rejections is not storage.tool_rejections
        ):
            raise ValueError("function_tool_terminal_facts_storage_changed")

    @contextmanager
    def observe_currentness(self):
        """Share private parents only across the fixed, reaped-worker read interval."""
        live = self._currentness
        if (live._turn is None or live._turn.attachments
                or not _uses_original_terminal_readers(live)):
            yield None
            return
        rows = _TerminalParentRows(self)
        try:
            yield rows
            rows.require(live, self._phase)
        finally:
            rows.close()

    def require(self, *, metadata, delegation, moves, lifecycle):
        self._require_storage()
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
        self._require_storage()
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
