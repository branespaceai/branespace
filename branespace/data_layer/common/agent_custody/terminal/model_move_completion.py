"""Close a model Move with its canonical model events and attempted-inference relation."""

import json
from dataclasses import dataclass, replace
from importlib import import_module

from branespace.data_layer.common.agent_custody.currentness.parents import _FIELDS
from branespace.data_layer.common.agent_custody.graph_sets.read import _equal
from branespace.data_layer.common.agent_custody.terminal.runtime_batch import _NOW
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.kernel.domain.extensions.runtime import (
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    Move,
    MoveState,
    validate_move_transition,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import move_transition_payload


@dataclass(slots=True)
class ModelMoveCompletion:
    move: Move
    job_id: str
    completed: Move | None = None

    def event(self, actor_id):
        validate_move_transition(self.move.state, MoveState.COMPLETED)
        return dict(
            event_type=MOVE_STATE_CHANGED_EVENT_TYPE,
            source=RUNTIME_EVENT_SOURCE,
            actor_id=actor_id,
            payload=move_transition_payload(
                self.move.id, self.move.run_id, self.move.state, MoveState.COMPLETED
            ),
        )

    def parameters(self):
        return dict(
            move_id=self.move.id,
            run_id=self.move.run_id,
            job_id=self.job_id,
            ordinal=self.move.sequence,
            prior=self.move.state.value,
            target=MoveState.COMPLETED.value,
        )

    def write_document(self, writer, graph, event):
        document = json.dumps(dict(self.parameters(), events=[event]), separators=(",", ":"))
        if writer.dialect == "sqlite":
            writer.connection.execute(
                "INSERT INTO model_move_completions VALUES (?,?,?,?,?)", (*graph, document)
            ).close()
        else:
            from branespace.data_layer.mysql.database.statements import execute

            execute(
                writer.connection,
                "CALL core_complete_model_move(%s,%s,%s,%s,%s)",
                (*graph, document),
            )

    def transition_sql(self, dialect):
        native = _Native(dialect)
        b, table = native.bind, native.table
        return (
            f"UPDATE {table('moves')} SET state={b('target')},updated_at={_NOW[dialect]} "
            f"WHERE id={b('move_id')} AND run_id={b('run_id')} AND sequence={b('ordinal')} AND state={b('prior')} "
            f"AND EXISTS (SELECT 1 FROM {table('runs')} r WHERE r.id={b('run_id')} "
            f"AND r.job_id={b('job_id')} AND r.state='running')"
        ), self.parameters()

    def receipt_fields(self, dialect):
        native = _Native(dialect)
        table, members = native.table, native.table("relation_participants")
        fields = [f"m.{name} AS completed_move_{name}" for name in _FIELDS["move"]]
        # The graph receipt checks the full edge. Every one of its five exact targets
        # must also be free of competing attempted-inference edges after triggers.
        fields.append(
            "CASE WHEN EXISTS (SELECT 1 FROM "
            + members
            + " own JOIN "
            + members
            + " other ON "
            + _equal("own.target_type", "other.target_type", dialect)
            + " AND "
            + _equal("own.target_id", "other.target_id", dialect)
            + f" JOIN {table('relations')} incident ON incident.id=other.relation_id "
            + "WHERE own.relation_id=s.edge_id AND incident.id<>s.edge_id AND "
            + _equal("incident.relation_type", "r.relation_type", dialect)
            + ") THEN 1 ELSE 0 END AS competing_move_relation"
        )
        joins = f" LEFT JOIN {table('moves')} m ON s.selector_index=0 AND m.id={native.bind('closed_move')} "
        return fields, joins, {"closed_move": self.move.id}

    def check_receipt(self, rows, dialect):
        if any(row["competing_move_relation"] != 0 for row in rows):
            raise TransactionScopeError("Model relation participant is already used.")
        values = {key: rows[0]["completed_move_" + key] for key in _FIELDS["move"]}
        if values["id"] != self.move.id:
            raise TransactionScopeError("Model Move is missing from its closure.")
        if dialect == "sqlite":
            from branespace.data_layer.sqlite.extensions.runtime.store import move_from_row
        else:
            move_from_row = import_module(
                f"branespace.data_layer.{dialect}.extensions.runtime"
            )._move
        actual = move_from_row(values)
        if actual != replace(self.move, state=MoveState.COMPLETED, updated_at=actual.updated_at):
            raise TransactionScopeError("Model Move differs from its completed transition.")
        self.completed = actual
