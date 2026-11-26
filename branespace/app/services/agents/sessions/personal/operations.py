"""Selected personal lifecycle orchestration around existing canonical phases."""

from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionRecoveryResult,
    AgentSessionTurnCancellationResult,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionNotFound,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.lifecycle.submission import (
    claim_turn_in_current_transaction,
)
from branespace.app.services.agents.sessions.personal.lineage import ModelLineageParticipants
from branespace.app.services.agents.sessions.personal.projections import (
    inspect_turn,
    require_session,
    turn_view,
)
from branespace.app.services.agents.sessions.personal.storage import (
    SELECTED_FUNCTION_TOOL_PROFILES,
    QueuedAnswerInput,
    personal_operation,
    personal_turn_session,
)
from branespace.app.services.agents.sessions.personal.turn_state import (
    cancel_turn_in_current_transaction,
    reconcile_interrupted_turns_in_current_transaction,
)
from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead


def prepare_worker_inventory(service):
    with (
        personal_operation("durable worker inventory could not be prepared."),
        personal_turn_session(service._execution, readonly=True, worker_read=True) as context,
    ):
        context.turns.next_queued()


def claim_next_turn(service, *, generation_id, work_observed=False, return_backlog=False):
    with personal_operation("next durable turn could not be claimed."):
        if not work_observed:
            with personal_turn_session(
                service._execution, readonly=True, worker_read=True
            ) as context:
                if context.turns.next_queued() is None:
                    return (None, False) if return_backlog else None
        with personal_turn_session(service._execution, atomic=True, worker_read=True) as context:
            if return_backlog:
                queued, more = context.turns.queued_for_claim()
            else:
                queued = context.turns.next_queued()
            if queued is None:
                return (None, False) if return_backlog else None
            claimed = claim_turn_in_current_transaction(
                transaction_scope=context.scope,
                turns=context.turns,
                events=context.session.events,
                record=queued,
                generation_id=generation_id,
                timestamp=_timestamp_milliseconds(service._clock()),
            )
        return (claimed, more) if return_backlog else claimed


def poll_next_turn(service, *, generation_id):
    """Only the local worker may skip an empty ledger before personal admission."""
    with personal_operation("next durable turn could not be claimed."):
        available = service._execution.provider.queued_turn_work_available()
        if available is False:
            return None
        return claim_next_turn(
            service, generation_id=generation_id, work_observed=available is True
        )


def cancel_turn(service, *, session_id, turn_id, _remote_control=None, **kwargs):
    if _remote_control is not None or kwargs["origin"] == "remote.channel":
        from branespace.app.services.governance.remote_channels.control import (
            _ChannelControlAdmission,
        )

        if type(_remote_control) is not _ChannelControlAdmission:
            raise AgentSessionUnavailable("remote cancellation authority is unavailable.")
        _remote_control.require_cancel(home=service.app_home, session_id=session_id, **kwargs)
    with personal_operation("turn cancellation could not be recorded."):
        with personal_turn_session(
            # Cancellation also writes remote receipts and raw turn projections,
            # which are outside the admitted personal command program.
            service._execution,
            profiles=service._execution.view_profiles,
            admitted_writer=False,
        ) as context:
            require_session(context, session_id, turn_id=turn_id)
            current = inspect_turn(service, context, turn_id)
            if current is None or current.conversation_id != session_id:
                raise AgentSessionNotFound("agent session turn was not found.")
            if _remote_control is not None:
                if (
                    current.command_origin != "remote.channel"
                    or current.selection.preset_id != _remote_control.binding.profile_id
                    or current.selection.preset_revision != _remote_control.binding.profile_revision
                ):
                    raise AgentSessionUnavailable("remote cancellation target is unavailable.")
                _remote_control.record_in_session(context.session, context.scope)
            record, duplicate = cancel_turn_in_current_transaction(
                transaction_scope=context.scope,
                events=context.session.events,
                turns=(
                    context.session.turns
                    if current.command_origin == "remote.channel"
                    else context.turns
                ),
                idempotency=context.session.idempotency,
                clock=service._clock,
                session_id=session_id,
                turn_id=turn_id,
                **kwargs,
            )
            view = (
                None
                if current.command_origin == "remote.channel"
                else turn_view(service, context, record)
            )
        if view is None:
            try:
                view = service.get_turn(session_id=record.conversation_id, turn_id=record.turn_id)
            except Exception:
                raise AgentSessionOutcomeUnknown(
                    "Turn cancellation was recorded but its response is unavailable. "
                    "Inspect the turn before retrying."
                ) from None
        return AgentSessionTurnCancellationResult(turn=view, duplicate=duplicate)


def run_turn_phase(
    service,
    phase,
    *,
    lineage=False,
    publishes_message=False,
    queued_answer=None,
    selected_history=(),
    sequential=False,
    expected_history=None,
    **kwargs,
):
    from branespace.app.services.agents.sessions.personal.sequential_completion import (
        sequential_turn_session,
    )

    owner = (
        sequential_turn_session(
            service._execution.provider,
            claimed=kwargs["claimed"],
            expected_history=expected_history,
        )
        if sequential
        else personal_turn_session(
            service._execution,
            atomic=True,
            private_read=PersonalConversationRead(
                kwargs["claimed"].conversation_id,
                kwargs["claimed"].turn_id,
                input_id=queued_answer.selected_input_id()
                if type(queued_answer) is QueuedAnswerInput
                else None,
            ),
        )
    )
    with (
        personal_operation("durable personal turn could not be settled."),
        owner as context,
    ):
        claimed = kwargs["claimed"]
        session = context.session
        if not sequential:
            session.history.require_current(
                (session.admitted_history if expected_history is None else expected_history),
                scope=context.scope,
            )
            require_session(context, claimed.conversation_id, turn_id=claimed.turn_id)
            from branespace.app.services.agents.sessions.lifecycle.command_support import _utc_now
            from branespace.app.services.agents.sessions.personal.completion import (
                complete_turn_in_current_transaction,
            )
            from branespace.app.services.agents.sessions.personal.turn_state import (
                fail_turn_in_current_transaction,
                settle_requested_cancellation_in_current_transaction,
            )

            if service._clock is _utc_now and phase in (
                complete_turn_in_current_transaction,
                settle_requested_cancellation_in_current_transaction,
                fail_turn_in_current_transaction,
            ):
                kwargs["_require_current_turn"] = True
            else:
                context.turns.require(claimed.turn_id)
        if kwargs.get("response_payload", {}).get("artifacts"):
            kwargs["artifact_ownership"] = session.ownership
            kwargs["artifact_principal_scope"] = context.principal_scope
        if publishes_message:
            kwargs["content_store"] = session.structured_content
            context.turns.queued_answer = queued_answer
        if lineage:
            kwargs["lineage_participants"] = ModelLineageParticipants(
                idempotency=session.idempotency,
                runtime=session.runtime,
                branes=session.branes,
                relations=session.relations,
                read_graph_counts=getattr(session, "history_graph_counts", None),
                read_generation_use=getattr(session, "read_recorded_generation_use", None),
                read_answer_inputs=getattr(session, "read_turn_answer_inputs", None),
                read_answer_with_dispatch=getattr(session, "read_answer_with_dispatch", None),
                read_answer_publication=getattr(session, "read_answer_publication", None),
                read_answer_history=getattr(session, "read_answer_history", None),
                selected_history=selected_history,
            )
        return phase(
            events=session.events,
            turns=context.turns,
            registry=context.registry,
            scope=context.scope,
            app_home=service.app_home,
            clock=service._clock,
            **kwargs,
        )


def reconcile_interrupted_turns(service):
    recovered = []
    with personal_operation("interrupted personal turns could not be reconciled."):
        while True:
            # Startup recovery includes foreground owners; background dispatch
            # retains its narrower profile selection in claim_next_turn.
            with personal_turn_session(
                service._execution, profiles=service._execution.view_profiles
            ) as context:
                batch = reconcile_interrupted_turns_in_current_transaction(
                    transaction_scope=context.scope,
                    clock=service._clock,
                    events=context.session.events,
                    turns=context.turns,
                )
            recovered.extend(batch)
            if len(batch) < 100:
                break
        recovered.extend(_reconcile_interrupted_remote_turns(service))
    return AgentSessionRecoveryResult(outcome_unknown_turn_ids=tuple(recovered))


class _InterruptedRemoteTurns:
    """Historical recovery only; the separate remote owner handles dispatch."""

    def __init__(self, turns, records):
        self._turns, self._records = turns, records

    def list_running(self, *, limit):
        return self._records[:limit]

    def mark_terminal(self, **kwargs):
        return self._turns.mark_terminal(**kwargs)


def _reconcile_interrupted_remote_turns(service):
    recovered = []
    while True:
        with personal_turn_session(
            service._execution, profiles=SELECTED_FUNCTION_TOOL_PROFILES, admitted_writer=False
        ) as context:
            records = context.session.personal_turns.list_interrupted_remote_turns(
                principal_scope=context.principal_scope,
                allowed_profiles=SELECTED_FUNCTION_TOOL_PROFILES,
                limit=100,
                scope=context.scope,
            )
            batch = reconcile_interrupted_turns_in_current_transaction(
                transaction_scope=context.scope,
                clock=service._clock,
                events=context.session.events,
                turns=_InterruptedRemoteTurns(context.session.turns, records),
            )
        recovered.extend(batch)
        if len(batch) < 100:
            return recovered
