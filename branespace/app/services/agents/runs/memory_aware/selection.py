from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.core.lifecycle import AgentRunLifecycle
from branespace.app.services.agents.runs.memory_aware.context import (
    _AgentRunMemorySelectionEvidence,
    _AgentRunMemorySelectionSlotEvidence,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_facts import (
    agent_run_memory_selection_recorded_payload,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_EVENT_SOURCE
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
)
from branespace.kernel.services.agent_runs import (
    AgentRunLifecycleIdentity,
    agent_run_memory_selection_prefix_matches,
    validate_agent_run_running_prefix,
)

__all__: tuple[str, ...] = ()

_SELECTION_WRITE_STATES = frozenset(("confirmed", "unavailable", "outcome_unknown"))
_SELECTION_INVARIANT_REASON = "Memory-aware agent selection unavailable."


class _AgentRunMemorySelectionInvariantError(RuntimeError):
    """Private transaction-body sentinel for an unproven selection prefix."""


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemorySelectionWriteResult:
    state: str
    selection_event: Event | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.state not in _SELECTION_WRITE_STATES:
            raise ValueError(_SELECTION_INVARIANT_REASON)
        if (self.state == "confirmed") is not (type(self.selection_event) is Event):
            raise ValueError(_SELECTION_INVARIANT_REASON)


def _write_agent_run_memory_selection(
    *,
    app_home: Path,
    lifecycle: AgentRunLifecycle,
    agent_run_invocation_id: str,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    evidence: _AgentRunMemorySelectionEvidence,
) -> _AgentRunMemorySelectionWriteResult:
    """Commit and prove one metadata-only Memory selection before model effects."""

    try:
        (
            resolved_home,
            identity,
            actor_id,
            payload,
        ) = _validated_write_inputs(
            app_home=app_home,
            lifecycle=lifecycle,
            agent_run_invocation_id=agent_run_invocation_id,
            binding=binding,
            authority_scope=authority_scope,
            evidence=evidence,
        )
    except Exception:
        return _result("unavailable")

    commit_confirmed = False
    transactions: SQLiteUnitOfWork | None = None
    scope: TransactionScope | None = None
    body_error: Exception | None = None
    preserved_fatal: BaseException | None = None
    canonical_selection: Event | None = None
    early_state: str | None = None
    outcome_unknown_seen = False
    append_attempted = False
    try:
        with closing(connect_existing_database(database_path(resolved_home))) as connection:
            events = SQLiteEventStore(connection)
            relations = SQLiteRelationStore(connection)
            runtime = SQLiteRuntimeStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            try:
                with transactions.transaction() as active_scope:
                    scope = active_scope
                    try:
                        transactions.require_active(active_scope)
                        before = validate_agent_run_running_prefix(
                            runtime=runtime,
                            events=events,
                            relations=relations,
                            job_id=lifecycle.job_id,
                        )
                        _require_selection_prefix(
                            before,
                            identity=identity,
                            expected_selection_event=None,
                        )
                        append_attempted = True
                        written = events.append(
                            event_type=AGENT_RUN_MEMORY_SELECTION_RECORDED_EVENT_TYPE,
                            actor_id=actor_id,
                            source=AGENT_RUN_EVENT_SOURCE,
                            payload=payload,
                        )
                        transactions.require_active(active_scope)
                        after_append = validate_agent_run_running_prefix(
                            runtime=runtime,
                            events=events,
                            relations=relations,
                            job_id=lifecycle.job_id,
                        )
                        _require_selection_prefix(
                            after_append,
                            identity=identity,
                            expected_selection_event=written,
                        )
                    except Exception as exc:
                        body_error = exc
                        raise
                    except BaseException as exc:
                        preserved_fatal = exc
                        raise
            except TransactionOutcomeUnknownError as exc:
                if preserved_fatal is not None:
                    raise preserved_fatal from None
                if _rollback_confirmed(transactions=transactions, scope=scope):
                    early_state = "unavailable"
                else:
                    if scope is not None and exc is not body_error:
                        preserved_fatal = _uow_control_flow(exc)
                        if preserved_fatal is not None:
                            raise preserved_fatal from None
                    if append_attempted:
                        outcome_unknown_seen = True
                        early_state = "outcome_unknown"
                    else:
                        early_state = "unavailable"
            except Exception:
                if scope is None or not append_attempted:
                    early_state = "unavailable"
                elif not _rollback_confirmed(transactions=transactions, scope=scope):
                    outcome_unknown_seen = True
                    early_state = "outcome_unknown"
                else:
                    early_state = "unavailable"

            if early_state is None:
                commit_confirmed = True
                readback = validate_agent_run_running_prefix(
                    runtime=runtime,
                    events=events,
                    relations=relations,
                    job_id=lifecycle.job_id,
                )
                if not agent_run_memory_selection_prefix_matches(
                    readback,
                    identity=identity,
                    expected_selection_event=written,
                ):
                    outcome_unknown_seen = True
                    early_state = "outcome_unknown"
                else:
                    canonical_selection = readback.memory_selection_event
    except Exception:
        if preserved_fatal is not None:
            raise preserved_fatal from None
        return _result(
            "outcome_unknown" if commit_confirmed or outcome_unknown_seen else "unavailable"
        )
    except BaseException:
        if preserved_fatal is not None:
            raise preserved_fatal from None
        raise

    if early_state is not None:
        return _result(early_state)
    if type(canonical_selection) is not Event:
        return _result("outcome_unknown")
    return _result("confirmed", selection_event=canonical_selection)


def _validated_write_inputs(
    *,
    app_home: object,
    lifecycle: object,
    agent_run_invocation_id: object,
    binding: object,
    authority_scope: object,
    evidence: object,
) -> tuple[Path, AgentRunLifecycleIdentity, str, Mapping[str, Any]]:
    if (
        not isinstance(app_home, Path)
        or type(lifecycle) is not AgentRunLifecycle
        or type(agent_run_invocation_id) is not str
        or type(binding) is not AgentRunMemoryAwareBinding
        or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
        or type(evidence) is not _AgentRunMemorySelectionEvidence
    ):
        raise _AgentRunMemorySelectionInvariantError
    slots = _selection_slots_from_evidence(evidence)
    resolved_home = resolve_home(app_home)
    identity = AgentRunLifecycleIdentity(
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
    )
    payload = agent_run_memory_selection_recorded_payload(
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=lifecycle.job_id,
        run_id=lifecycle.run_id,
        move_id=lifecycle.move_id,
        binding=binding,
        authority_scope=authority_scope,
        recall_attempted=evidence.recall_attempted,
        base_block_count=evidence.base_block_count,
        selected_base_block_count=evidence.selected_base_block_count,
        memory_recall_slots=slots,
        payload_persisted=False,
        response_data_persisted=False,
    )
    actor_id = binding.payload["agent_provider"]["provider_plugin_id"]
    if type(actor_id) is not str:
        raise _AgentRunMemorySelectionInvariantError
    return resolved_home, identity, actor_id, payload


def _selection_slots_from_evidence(
    evidence: _AgentRunMemorySelectionEvidence,
) -> tuple[dict[str, object], ...]:
    count_values = (
        evidence.base_block_count,
        evidence.recall_slot_count,
        evidence.recalled_memory_item_count,
        evidence.selected_reference_count,
        evidence.selected_base_block_count,
        evidence.selected_memory_item_count,
    )
    if (
        type(evidence.schema_version) is not int
        or evidence.schema_version != 1
        or type(evidence.recall_attempted) is not bool
        or any(type(value) is not int or value < 0 for value in count_values)
        or type(evidence.slots) is not tuple
        or any(type(slot) is not _AgentRunMemorySelectionSlotEvidence for slot in evidence.slots)
    ):
        raise _AgentRunMemorySelectionInvariantError
    slots = tuple(
        {
            "provider_id": slot.provider_id,
            "provider_plugin_id": slot.provider_plugin_id,
            "participant_ordinal": slot.participant_ordinal,
            "participant_required": slot.participant_required,
            "slot_state": slot.slot_state,
            "recalled_item_count": slot.recalled_item_count,
            "selected_item_count": slot.selected_item_count,
        }
        for slot in evidence.slots
    )
    recalled_count = sum(slot.recalled_item_count for slot in evidence.slots)
    selected_memory_count = sum(slot.selected_item_count for slot in evidence.slots)
    if (
        evidence.recall_slot_count != len(evidence.slots)
        or evidence.recalled_memory_item_count != recalled_count
        or evidence.selected_memory_item_count != selected_memory_count
        or evidence.selected_reference_count
        != evidence.selected_base_block_count + evidence.selected_memory_item_count
    ):
        raise _AgentRunMemorySelectionInvariantError
    return slots


def _require_selection_prefix(
    facts: object,
    *,
    identity: AgentRunLifecycleIdentity,
    expected_selection_event: Event | None,
) -> None:
    if not agent_run_memory_selection_prefix_matches(
        facts,
        identity=identity,
        expected_selection_event=expected_selection_event,
    ):
        raise _AgentRunMemorySelectionInvariantError


def _rollback_confirmed(
    *,
    transactions: SQLiteUnitOfWork | None,
    scope: TransactionScope | None,
) -> bool:
    if transactions is None or scope is None:
        return False
    try:
        transactions.require_rolled_back(scope)
    except Exception:
        return False
    return True


def _uow_control_flow(error: TransactionOutcomeUnknownError) -> BaseException | None:
    if type(error) not in {
        TransactionCommitOutcomeUnknownError,
        TransactionRollbackOutcomeUnknownError,
    }:
        return None
    cause = error.__cause__
    if cause is not None and not isinstance(cause, Exception):
        return cause
    if type(error) is TransactionCommitOutcomeUnknownError and isinstance(cause, Exception):
        commit_control_flow = cause.__context__
        if commit_control_flow is not None and not isinstance(commit_control_flow, Exception):
            return commit_control_flow
    return None


def _result(
    state: str,
    *,
    selection_event: Event | None = None,
) -> _AgentRunMemorySelectionWriteResult:
    return _AgentRunMemorySelectionWriteResult(
        state=state,
        selection_event=selection_event,
    )
