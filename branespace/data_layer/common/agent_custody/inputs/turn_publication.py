"""Advance the exact queued input alongside acceptance or publication of its answer."""

from contextlib import nullcontext
from dataclasses import dataclass

from branespace.data_layer.common.agent_custody.inputs.personal_facts import relation_fields
from branespace.data_layer.common.agent_custody.inputs.transitions import input_column
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.transactions.admission_rows import repository_write
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInput,
    PendingInputConflict,
    require_personal_input_change,
)
from branespace.kernel.domain.substrate.branes import RelationDraft


@dataclass(frozen=True, slots=True)
class InputHandoff:
    previous: PendingInput
    linked: PendingInput

    @classmethod
    def prepare(cls, claim, personal, principal, scope, conversation_id, turn_id):
        store, previous = claim
        adapter = getattr(store, "_input_reads", None)
        if (
            type(previous) is not PendingInput
            or previous.session_id != conversation_id
            or previous.mode != "queue"
            or previous.state != "dispatching"
            or previous.turn_id is not None
            or adapter is None
            or not adapter.group_creation_links(store)
            or store._personal_turns is not personal
            or store._transactions is not personal._transactions
            or store._scope is not scope
            or store._principal_scope != principal
            or store._readonly
            or any(name in vars(store) for name in ("link_accepted_turn", "put", "advance"))
        ):
            return NotImplemented
        store._require_writer()
        observed, current = adapter.read(store, (previous.input_id,))[0]
        if not current or observed != previous:
            raise PendingInputConflict("The queued input changed before its turn was accepted.")
        following = previous.advance(state="running", turn_id=turn_id)
        require_personal_input_change(following, previous)
        return cls(previous, following)

    def event(self):
        return dict(
            event_type=INPUT_EVENT,
            source=INPUT_SOURCE,
            actor_id="local.node.operator",
            payload=self.linked.payload(),
        )

    @property
    def creates_link(self):
        return self.previous.turn_id is None

    @classmethod
    def for_answer(cls, locator, personal, phase, principal, turn):
        """A local receipt locates the row. Its current private graph authorizes the change."""
        from branespace.data_layer.common.agent_custody.currentness.parents import _read
        from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState

        if turn.state is not AgentSessionTurnState.RUNNING or turn.command_origin != "local.http":
            return None
        store = phase.session.personal_inputs.bound(principal, phase.scope)
        adapter = getattr(store, "_input_reads", None)
        if (
            adapter is None
            or not adapter.group_creation_links(store)
            or store._personal_turns is not personal
            or store._transactions is not personal._transactions
            or any(name in vars(store) for name in ("get", "advance", "put"))
        ):
            return None
        if locator is None:
            locator = _linked_input(store, adapter.dialect, turn)
        if (
            type(locator) is not tuple
            or len(locator) != 2
            or type(locator[0]) is not str
            or type(locator[1]) is not int
        ):
            return None
        identity, revision = locator
        if adapter.dialect != "sqlite":
            # Another writer may settle or invalidate this input independently.
            # Hold only its exact row while checking its graph and writing the answer.
            native = _Native(adapter.dialect)
            table = native.table("conversation_pending_inputs")
            if adapter.dialect == "sqlserver":
                table += " WITH (UPDLOCK, ROWLOCK)"
            sql = (
                f"SELECT input_id FROM {table} WHERE input_id={native.bind('input_id')} "
                f"AND session_id={native.bind('session_id')} AND turn_id={native.bind('turn_id')} "
                f"AND revision={native.bind('revision')} AND state='running'"
            )
            if adapter.dialect != "sqlserver":
                sql += " FOR UPDATE"
            params = dict(
                input_id=identity,
                session_id=turn.conversation_id,
                turn_id=turn.turn_id,
                revision=revision,
            )
            # Oracle advances DBMS_TRANSACTION.STEP_ID when this row is locked.
            # Check the prior witness and acknowledge only the fixed locking statement.
            lock_scope = (
                repository_write(store, phase.scope)
                if adapter.dialect == "oracle"
                else nullcontext()
            )
            with lock_scope:
                locked = _read(store._connection, sql, params, dialect=adapter.dialect, bound=1)
            if not locked:
                return None
        try:
            ((previous, current),) = adapter.read(
                store, (identity,), known_turns={turn.turn_id: turn}
            )
        except PendingInputConflict:
            # An unavailable queue projection can still be reconciled independently.
            return None
        if (
            not current
            or previous is None
            or previous.input_id != identity
            or previous.revision != revision
            or previous.session_id != turn.conversation_id
            or previous.turn_id != turn.turn_id
            or previous.state != "running"
            or previous.mode != "queue"
        ):
            return None
        following = previous.advance(state="completed", reason=None)
        require_personal_input_change(following, previous)
        return cls(previous, following)

    def edge(self, index):
        edge = relation_fields(self.linked.input_id, "turn", self.linked.turn_id, None)
        return (
            edge["relation_id"],
            RelationDraft(edge["relation_type"], edge["participants"]),
            index,
        )

    def projection_sql(self, dialect, event_id):
        native = _Native(dialect)
        b = native.bind
        reason = "" if self.creates_link else "reason=NULL,"
        sql = (
            f"UPDATE {native.table('conversation_pending_inputs')} SET {reason}state={b('handoff_state')},"
            f"revision=revision+1,turn_id={b('handoff_turn')},latest_event_id={b('handoff_event')} "
            f"WHERE input_id={b('handoff_input')} AND session_id={b('handoff_session')} "
            f"AND revision={b('handoff_revision')} AND state={b('handoff_previous')} AND "
            + ("turn_id IS NULL" if self.creates_link else f"turn_id={b('handoff_turn')}")
        )
        if dialect == "postgresql":
            sql += (
                f" AND EXISTS (SELECT 1 FROM written_turn WHERE turn_id={b('handoff_turn')})"
                f" AND EXISTS (SELECT 1 FROM written_events WHERE id={b('handoff_event')})"
            )
        parameters = dict(
            handoff_turn=self.linked.turn_id,
            handoff_event=event_id,
            handoff_input=self.previous.input_id,
            handoff_session=self.previous.session_id,
            handoff_revision=self.previous.revision,
            handoff_state=self.linked.state,
            handoff_previous=self.previous.state,
        )
        if dialect == "postgresql" and self.creates_link:
            sql += f" AND EXISTS (SELECT 1 FROM written_relations WHERE id={b('handoff_link')})"
            parameters["handoff_link"] = self.edge(0)[0]
        return sql, parameters


def _linked_input(store, dialect, turn):
    """A restarted worker can find the input through its indexed, typed turn relation."""
    from branespace.data_layer.common.agent_custody.currentness.parents import _read

    native = _Native(dialect)
    parties, relations = native.table("relation_participants"), native.table("relations")
    inputs = native.table("conversation_pending_inputs")
    top = "TOP (2) " if dialect == "sqlserver" else ""
    limit = {"oracle": " FETCH FIRST 2 ROWS ONLY", "sqlserver": ""}.get(dialect, " LIMIT 2")
    sql = (
        f"SELECT {top}i.input_id,i.revision FROM {parties} t "
        f"JOIN {relations} r ON r.id=t.relation_id AND r.relation_type='core.conversation.pending_input.turn' "
        f"JOIN {parties} p ON p.relation_id=r.id AND p.position=1 AND p.role='input' AND p.target_type='brane' "
        f"JOIN {inputs} i ON i.input_id=p.target_id AND i.turn_id=t.target_id "
        f"WHERE t.target_type='brane' AND t.target_id={native.bind('turn')} AND t.role='turn' AND t.position=2 "
        f"AND i.session_id={native.bind('conversation')} "
        f"AND i.{input_column(dialect, 'mode')}='queue' AND i.state='running'" + limit
    )
    rows = _read(
        store._connection,
        sql,
        dict(turn=turn.turn_id, conversation=turn.conversation_id),
        dialect=dialect,
        bound=2,
    )
    if len(rows) == 1:
        return rows[0]["input_id"], int(rows[0]["revision"])
    return None
