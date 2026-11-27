"""Event-backed finite allowances; invocation intents are their bounded usage ledger."""

import sqlite3
from contextlib import contextmanager, nullcontext

from branespace.data_layer.sqlite.agents.challenges.store import (
    SQLiteSequentialRunChallengeStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_SOURCE,
    TOOL_DELEGATION_ALLOWANCE_SCHEMA_ID,
)
from branespace.kernel.domain.tools.agent.authority.delegation_records import (
    TOOL_DELEGATION_PUBLISHED_EVENT,
    ToolDelegationPublication,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_RESERVED_EVENT,
    ToolInvocationReservation,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_TOOL_CALLS,
    require_correlation_id,
)
from branespace.kernel.ports.tools.approvals import (
    ToolDelegationPersistenceError as ToolDelegationPersistenceError,
)


class SQLiteToolDelegationStore:
    def __init__(self, connection, *, transactions):
        self._db, self._transactions = connection, transactions
        self._events = SQLiteEventStore(connection, transactions=transactions)
        self._branes = SQLiteBraneStore(connection)

    def _snapshot(self):
        return (
            nullcontext()
            if self._db.in_transaction
            else sqlite_read_snapshot(self._db, transactions=self._transactions)
        )

    def get(self, allowance_id):
        require_correlation_id(allowance_id)
        with self._snapshot():
            rows = self._db.execute(
                """SELECT id, source, payload_json FROM events WHERE event_type = ?
                   AND json_extract(payload_json, '$.allowance_id') = ? ORDER BY sequence LIMIT 2""",
                (TOOL_DELEGATION_PUBLISHED_EVENT, allowance_id),
            ).fetchall()
            if not rows:
                if self._branes.get_brane(allowance_id) is not None:
                    raise ToolDelegationPersistenceError("tool_allowance_lineage_missing")
                return None
            if len(rows) != 1 or rows[0]["source"] != TOOL_APPROVAL_EVENT_SOURCE:
                raise ToolDelegationPersistenceError("tool_allowance_lineage_invalid")
            publication = ToolDelegationPublication(
                parse_bounded_json(rows[0]["payload_json"], maximum_bytes=24_576)
            )
            brane = self._branes.get_brane(allowance_id)
            if (
                publication.payload["allowance_id"] != allowance_id
                or brane is None
                or brane.brane_type != TOOL_DELEGATION_ALLOWANCE_SCHEMA_ID
                or brane.source_event_id != rows[0]["id"]
            ):
                raise ToolDelegationPersistenceError("tool_allowance_brane_invalid")
            self._require_parent(publication)
            return publication

    def publish(self, *, scope, publication):
        with self._mutation(scope):
            if type(publication) is not ToolDelegationPublication:
                raise ToolDelegationPersistenceError("tool_allowance_record_invalid")
            value = publication.payload
            previous = self.get(value["allowance_id"])
            if previous is not None:
                if previous != publication:
                    raise ToolDelegationPersistenceError("tool_allowance_identity_reused")
                return previous
            self._require_parent(publication)
            live = self._db.execute(
                """SELECT r.id FROM runs r JOIN jobs j ON r.job_id = j.id
                   WHERE r.id = ? AND j.id = ? AND r.state = 'running' AND j.state = 'running'""",
                (value["run_id"], value["job_id"]),
            ).fetchone()
            if live is None:
                raise ToolDelegationPersistenceError("tool_allowance_parent_not_live")
            event = self._events.append(
                event_type=TOOL_DELEGATION_PUBLISHED_EVENT,
                source=TOOL_APPROVAL_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=value,
            )
            self._branes.create_brane(
                brane_id=value["allowance_id"],
                brane_type=TOOL_DELEGATION_ALLOWANCE_SCHEMA_ID,
                source_event_id=event.id,
            )
            if self.get(value["allowance_id"]) != publication:
                raise ToolDelegationPersistenceError("tool_allowance_readback_unconfirmed")
            return publication

    def require_operation(self, approval):
        with self._snapshot():
            publication = self.get(approval.payload["delegation_allowance_id"])
            if publication is None:
                raise ToolDelegationPersistenceError("tool_allowance_missing")
            publication.require_operation(approval)
            self._consumed(publication)
            return publication

    def require_available(self, approval, *, now):
        with self._snapshot():
            publication = self.require_operation(approval)
            self.request_ordinal(publication, approval.payload["canonical_request_digest"], now=now)

    def request_ordinal(self, publication, commitment, *, now):
        with self._snapshot():
            if self.get(publication.payload["allowance_id"]) != publication:
                raise ToolDelegationPersistenceError("tool_allowance_changed")
            consumed = self._consumed(publication)
            return publication.allowance.request_ordinal(
                commitment, now=now, consumed_call_count=consumed
            )

    def _consumed(self, publication):
        rows = self._db.execute(
            """SELECT source, payload_json FROM events WHERE event_type = ?
               AND json_extract(payload_json, '$.run_id') = ? ORDER BY sequence LIMIT ?""",
            (TOOL_INVOCATION_RESERVED_EVENT, publication.payload["run_id"], MAX_TOOL_CALLS + 1),
        ).fetchall()
        if len(rows) > MAX_TOOL_CALLS:
            raise ToolDelegationPersistenceError("tool_allowance_usage_invalid")
        seen, consumed = set(), 0
        for row in rows:
            if row["source"] != TOOL_APPROVAL_EVENT_SOURCE:
                raise ToolDelegationPersistenceError("tool_allowance_usage_invalid")
            reservation = ToolInvocationReservation.from_reserved_fact(
                parse_bounded_json(row["payload_json"], maximum_bytes=49_152)
            )
            if reservation.payload["invocation_id"] in seen:
                raise ToolDelegationPersistenceError("tool_allowance_usage_invalid")
            seen.add(reservation.payload["invocation_id"])
            if (
                reservation.approval.payload.get("delegation_allowance_id")
                == publication.payload["allowance_id"]
            ):
                publication.require_operation(reservation.approval)
                consumed += 1
        if consumed > publication.allowance.payload["maximum_call_count"]:
            raise ToolDelegationPersistenceError("tool_allowance_count_exceeded")
        return consumed

    def _require_parent(self, publication):
        value, allowance = publication.payload, publication.allowance.payload
        challenge = SQLiteSequentialRunChallengeStore(
            self._db, transactions=self._transactions
        ).get(value["initial_challenge_id"])
        if challenge is None:
            raise ToolDelegationPersistenceError("tool_allowance_challenge_missing")
        parent = challenge.payload
        if (
            parent["state"] != "consumed"
            or any(
                parent[key] != value[key] for key in ("job_id", "run_id", "agent_binding_digest")
            )
            or parent["plan_commitment"] != value["initial_plan_commitment"]
            or parent["command_origin"] != allowance["presenter_origin"]
            or parent["execution_profile"] != allowance["execution_profile"]
            or parent["issued_at"] != allowance["issued_at"]
            or parent["consumed_at"] >= allowance["deadline"]
            or (parent["presenter_session_id"] or parent["challenge_id"])
            != allowance["presenter_session_id"]
        ):
            raise ToolDelegationPersistenceError("tool_allowance_challenge_mismatch")

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._db)
        from branespace.data_layer.common.transactions.phase import repository_write

        with repository_write(self, scope):
            self._db.execute("SAVEPOINT agent_tool_delegation")
            try:
                yield
                self._db.execute("RELEASE SAVEPOINT agent_tool_delegation")
            except BaseException:
                try:
                    self._db.execute("ROLLBACK TO SAVEPOINT agent_tool_delegation")
                    self._db.execute("RELEASE SAVEPOINT agent_tool_delegation")
                except sqlite3.Error:
                    raise ToolDelegationPersistenceError(
                        "tool_allowance_rollback_uncertain"
                    ) from None
                raise
