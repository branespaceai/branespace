"""Join one freshly acquired function-tool turn with its private owner facts."""

from branespace.data_layer.common.transactions.observations import detached
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def acquire_turns(session, request):
    """Reuse only facts acquired here, on this original admitted native phase.

    Function-tool and personal turns use the same lifecycle vocabulary. The
    former's reader rejects a sixth event, so a successful acquisition contains
    the complete lifecycle required by the broader personal-turn validator.
    Private scope, candidate selection, canonical ownership and history checks
    still run through their original native owners.
    """
    session.require_coherent_read()
    personal, function = session.personal_turns, session.function_tool_turns
    for participant in (personal, function):
        if (
            participant._connection is not session._connection
            or participant._transactions is not session.transactions
        ):
            raise TransactionScopeError("Selected turn belongs to another native phase.")
    turn = function.for_run(job_id=request.job_id, run_id=request.run_id)
    expected = request.expected_turn
    private, _ = acquire_private_turn(
        session,
        turn,
        conversation_id=expected.conversation_id,
        accepted_event_sequence=expected.accepted_event_sequence,
        execution_profile=expected.execution_profile,
        principal=request.expected_principal,
    )
    return turn, private


def acquire_steering_inputs(session, request):
    """Read the original complete private input inventory, without its writer.

    The Run join intentionally remains the pending-input owner's join: its
    canonical prefix also detects contradictory turn identities. The inventory
    reader validates terminal histories before omitting them and checks every
    active queue/steering record before the host selects model updates. No
    target-only absence shortcut may suppress those existing integrity checks.
    """
    if not request.read_steering_inputs:
        return None
    session.require_coherent_read()
    participant = session.personal_inputs
    if (
        participant._connection is not session._connection
        or participant._transactions is not session.transactions
    ):
        raise TransactionScopeError("Steering input belongs to another native phase.")
    with participant.reader(request.expected_principal) as store:
        turn = store.turn_for_run(request.run_id)
        if turn != request.expected_turn:
            raise TransactionScopeError("Steering input Run-to-turn facts differ.")
        return detached(store.list(turn.conversation_id))


def acquire_private_turn(
    session,
    turn,
    *,
    conversation_id,
    accepted_event_sequence,
    execution_profile,
    principal,
):
    """Validate one exact private turn using freshly acquired canonical rows."""
    session.require_coherent_read()
    personal = session.personal_turns
    if (
        personal._connection is not session._connection
        or personal._transactions is not session.transactions
    ):
        raise TransactionScopeError("Private turn belongs to another native phase.")
    conversation_id = validate_uuid("conversation_id", conversation_id)
    after = accepted_event_sequence - 1
    if type(after) is not int or not 0 <= after < 2**63:
        raise AgentSessionTurnValidationError("Personal turn inventory cursor is invalid.")
    with personal._snapshot(principal, (execution_profile,), None) as current:
        ownership = personal._ownership.get_owned(conversation_id, principal)
        if ownership is None:
            raise AgentSessionTurnValidationError("Conversation is outside the private scope.")
        candidates = personal._conversation_rows(
            conversation_id,
            after_sequence=after,
            before_sequence=None,
            limit=1,
            terminal=False,
        )
        records = []
        for candidate in candidates:
            if turn is not None and candidate["turn_id"] == turn.turn.turn_id:
                record = personal._validate(
                    turn.turn,
                    turn.lifecycle,
                    principal,
                    current,
                    ownership=ownership,
                )
            else:
                record = personal._read(candidate["turn_id"], principal, current)
            if (
                record is None
                or record.conversation_id != conversation_id
                or record.accepted_event_sequence <= after
            ):
                raise AgentSessionTurnValidationError(
                    "Personal turn inventory contradicts canonical facts."
                )
            records.append(detached(record))
        if len(records) > 1:
            raise TransactionScopeError("Selected Run has ambiguous private-turn facts.")
    return (None if not records else records[0]), ownership
