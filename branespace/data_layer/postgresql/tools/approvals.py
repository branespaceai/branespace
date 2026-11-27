"""Transactional Agent-tool approval projections rebuilt from closed event records."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext

from psycopg import Connection, Error
from psycopg.pq import TransactionStatus

from branespace.data_layer.common.agent_custody.tool_invocations.readback import (
    final_approval_snapshot,
    read_approval_snapshot,
)
from branespace.data_layer.common.transactions.observations import graph_reader_implementations
from branespace.data_layer.postgresql.sequential.challenges import (
    PostgreSQLSequentialRunChallengeStore,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.substrate.graph import PostgreSQLBraneStore
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_SOURCE,
    TOOL_APPROVAL_EVENT_TYPE,
    TOOL_DELEGATION_ALLOWANCE_SCHEMA_ID,
    ToolOperationApproval,
    replay_tool_approval_transition,
    tool_approval_transition_fact,
)
from branespace.kernel.domain.tools.agent.authority.delegation_records import (
    TOOL_DELEGATION_PUBLISHED_EVENT,
    ToolDelegationPublication,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_EVENT,
    RememberedToolApproval,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_EVENT_SOURCE,
    TOOL_INVOCATION_RESERVED_EVENT,
    ToolInvocationReservation,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_PROPOSALS,
    MAX_TOOL_CALLS,
    AgentToolContractValidationError,
    require_correlation_id,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.ports.tools.approvals import (
    RememberedToolApprovalUnavailable,
    ToolDelegationPersistenceError,
)
from branespace.kernel.ports.tools.approvals import (
    ToolApprovalCompareAndSetError as ToolApprovalCompareAndSetError,
)
from branespace.kernel.ports.tools.approvals import (
    ToolApprovalPersistenceError as ToolApprovalPersistenceError,
)


class PostgreSQLToolOperationApprovalStore:
    def __init__(self, connection: Connection, *, transactions: PostgreSQLUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions
        self._events = PostgreSQLEventStore(connection, transactions)
        self._branes = PostgreSQLBraneStore(connection, transactions)
        self._delegations = PostgreSQLToolDelegationStore(connection, transactions=transactions)
        self._remembered = PostgreSQLRememberedToolApprovalStore(
            connection, transactions=transactions
        )

    @property
    def remembered(self):
        return self._remembered

    @property
    def delegations(self):
        return self._delegations

    def list_for_run(self, run_id: str) -> tuple[ToolOperationApproval, ...]:
        """Bounded canonical approval inventory; mutable rows cannot add authority."""
        require_correlation_id(run_id)
        with (
            self._read_boundary(),
            nullcontext()
            if self._connection.info.transaction_status != TransactionStatus.IDLE
            else postgresql_read_snapshot(self._connection),
        ):
            rows = self._connection.execute(
                """SELECT source, (payload_json::jsonb ->> 'approval_id') AS approval_id
                   FROM events WHERE event_type = %s AND (payload_json::jsonb ->> 'run_id') = %s
                   ORDER BY sequence LIMIT %s""",
                (TOOL_APPROVAL_EVENT_TYPE, run_id, MAX_PROPOSALS * 3 + 1),
            ).fetchall()
            ids = tuple(dict.fromkeys(row["approval_id"] for row in rows))
            if (
                len(rows) > MAX_PROPOSALS * 3
                or len(ids) > MAX_PROPOSALS
                or any(row["source"] != TOOL_APPROVAL_EVENT_SOURCE for row in rows)
            ):
                raise ToolApprovalPersistenceError("approval_run_history_invalid")
            records = tuple(self.get_by_id(approval_id) for approval_id in ids)
            projected = self._connection.execute(
                "SELECT approval_id FROM agent_tool_operation_approvals WHERE run_id = %s LIMIT %s",
                (run_id, MAX_PROPOSALS + 1),
            ).fetchall()
            if {row["approval_id"] for row in projected} != set(ids) or any(
                record is None or record.payload["run_id"] != run_id for record in records
            ):
                raise ToolApprovalPersistenceError("approval_run_history_invalid")
            return records

    def get_by_id(self, approval_id: str) -> ToolOperationApproval | None:
        require_correlation_id(approval_id)
        with (
            self._read_boundary(),
            nullcontext()
            if self._connection.info.transaction_status != TransactionStatus.IDLE
            else postgresql_read_snapshot(self._connection),
        ):
            acquired = read_approval_snapshot(
                self,
                approval_id,
                dialect="postgresql",
                implementations=_APPROVAL_READERS,
                lineage_sql=_APPROVAL_LINEAGE_SQL,
            )
            if acquired is not NotImplemented:
                return acquired
            canonical, latest, first = self._lineage(approval_id)
            row = self._connection.execute(
                "SELECT * FROM agent_tool_operation_approvals WHERE approval_id = %s",
                (approval_id,),
            ).fetchone()
            if canonical is None:
                if row is not None:
                    raise ToolApprovalPersistenceError("approval_event_lineage_missing")
                return None
            self._require_brane(approval_id, first, canonical.payload["schema_id"])
            if canonical.delegated:
                self._delegations.require_operation(canonical)
            if canonical.remembered:
                self._remembered.require_operation(canonical)
            if row is None:
                raise ToolApprovalPersistenceError("approval_projection_missing")
            projected = ToolOperationApproval(
                parse_bounded_json(row["record_json"], maximum_bytes=16_384, require_canonical=True)
            )
            if (
                projected.payload != canonical.payload
                or row["source_event_id"] != latest
                or row["record_digest"] != canonical.digest
                or any(
                    row[key] != canonical.payload[key]
                    for key in (
                        "approval_id",
                        "run_id",
                        "source_model_move_id",
                        "state",
                        "revision",
                    )
                )
            ):
                raise ToolApprovalPersistenceError("approval_projection_mismatch")
            return canonical

    def source_event_id(self, approval: ToolOperationApproval) -> str:
        if type(approval) is not ToolOperationApproval:
            raise ToolApprovalPersistenceError("approval_record_invalid")
        with (
            self._read_boundary(),
            nullcontext()
            if self._connection.info.transaction_status != TransactionStatus.IDLE
            else postgresql_read_snapshot(self._connection),
        ):
            if self.get_by_id(approval.payload["approval_id"]) != approval:
                raise ToolApprovalCompareAndSetError("approval_compare_and_set_lost")
            _, event_id, _ = self._lineage(approval.payload["approval_id"])
            if event_id is None:
                raise ToolApprovalPersistenceError("approval_event_lineage_missing")
            return event_id

    def create_prepared(
        self, *, scope: TransactionScope, approval: ToolOperationApproval
    ) -> ToolOperationApproval:
        return self._create(scope=scope, approval=approval, delegated=False)

    def create_delegated_approved(self, *, scope, approval):
        """Derive an operation from published initial consent, without a new human decision."""
        return self._create(scope=scope, approval=approval, delegated=True)

    def _create(self, *, scope, approval, delegated):
        with self._mutation(scope):
            if (
                type(approval) is not ToolOperationApproval
                or approval.derived != delegated
                or approval.payload["state"] != ("approved" if delegated else "prepared")
            ):
                raise ToolApprovalPersistenceError("approval_initial_state_invalid")
            existing = self.get_by_id(approval.payload["approval_id"])
            if existing is not None:
                _, _, first = self._lineage(approval.payload["approval_id"])
                event = self._events.get_event(first)
                if event is None or event.payload["record_digest"] != approval.digest:
                    raise ToolApprovalCompareAndSetError("approval_identity_reused")
                return existing
            self._require_live_parents(approval)
            if approval.delegated:
                self._delegations.require_available(approval, now=approval.payload["issued_at"])
            if approval.remembered:
                self._remembered.require_operation(approval, current=True)

            event = self._events.append(
                event_type=TOOL_APPROVAL_EVENT_TYPE,
                source=TOOL_APPROVAL_EVENT_SOURCE,
                actor_id=approval.actor_id,
                payload=tool_approval_transition_fact(
                    None, approval, transitioned_at=approval.payload["issued_at"]
                ),
            )
            self._branes.create_brane(
                brane_id=approval.payload["approval_id"],
                brane_type=approval.payload["schema_id"],
                source_event_id=event.id,
            )
            self._insert_projection(approval, event.id)
            return self._readback(approval)

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: ToolOperationApproval,
        replacement: ToolOperationApproval,
        transitioned_at: str,
        reservation: ToolInvocationReservation | None = None,
    ) -> ToolOperationApproval:
        if isinstance(transitioned_at, str):
            transitioned_at = str.__str__(transitioned_at)
        with self._mutation(scope):
            if (
                type(expected) is not ToolOperationApproval
                or type(replacement) is not ToolOperationApproval
            ):
                raise ToolApprovalPersistenceError("approval_record_invalid")
            expected.require_successor(replacement, now=transitioned_at)
            if replacement.payload["state"] == "consumed":
                self._require_reserved_invocation(expected, reservation)
            elif reservation is not None:
                raise ToolApprovalPersistenceError("approval_reservation_not_applicable")
            current = self.get_by_id(expected.payload["approval_id"])
            if current is None or current.payload != expected.payload:
                raise ToolApprovalCompareAndSetError("approval_compare_and_set_lost")
            if replacement.payload["state"] == "approved":
                self._require_live_parents(replacement)
            event = self._events.append(
                event_type=TOOL_APPROVAL_EVENT_TYPE,
                source=TOOL_APPROVAL_EVENT_SOURCE,
                actor_id=replacement.actor_id,
                payload=tool_approval_transition_fact(
                    expected, replacement, transitioned_at=transitioned_at
                ),
            )
            self._update_projection(expected, replacement, event.id)
            return self._readback(replacement)

    def _update_projection(self, expected, replacement, event_id):
        changed = self._connection.execute(
            """UPDATE agent_tool_operation_approvals
               SET state = %s, revision = %s, record_digest = %s, record_json = %s, source_event_id = %s
               WHERE approval_id = %s AND revision = %s AND record_digest = %s""",
            (
                replacement.payload["state"],
                replacement.payload["revision"],
                replacement.digest,
                self._record_json(replacement),
                event_id,
                expected.payload["approval_id"],
                expected.payload["revision"],
                expected.digest,
            ),
        )
        if changed.rowcount != 1:
            raise ToolApprovalCompareAndSetError("approval_compare_and_set_lost")

    def _require_reserved_invocation(
        self, approved: ToolOperationApproval, reservation: ToolInvocationReservation | None
    ) -> None:
        if type(reservation) is not ToolInvocationReservation:
            raise ToolApprovalPersistenceError(
                "approval_consumption_requires_atomic_invocation_reservation"
            )
        row = self._connection.execute(
            "WITH reserved AS (SELECT payload_json FROM events WHERE source = %s AND event_type = %s AND "
            "(payload_json::jsonb ->> 'invocation_id') = %s LIMIT 2), live_parent AS (SELECT m.id FROM "
            "moves m JOIN runs r ON r.id = m.run_id JOIN jobs j ON j.id = r.job_id WHERE m.id = %s AND "
            "r.id = %s AND j.id = %s AND m.move_type = 'agent.run.tool_invocation.v1' AND m.state = "
            "'running' AND r.state = 'running' AND j.state = 'running') SELECT reserved.payload_json, "
            "CASE WHEN EXISTS (SELECT 1 FROM live_parent) THEN 1 ELSE 0 END AS parent_live FROM reserved",
            (
                TOOL_INVOCATION_EVENT_SOURCE,
                TOOL_INVOCATION_RESERVED_EVENT,
                reservation.payload["invocation_id"],
                reservation.payload["move_id"],
                approved.payload["run_id"],
                approved.payload["job_id"],
            ),
        ).fetchall()
        if (
            len(row) != 1
            or reservation.approval != approved
            or ToolInvocationReservation.from_reserved_fact(
                parse_bounded_json(row[0]["payload_json"], maximum_bytes=49_152)
            )
            != reservation
        ):
            raise ToolApprovalPersistenceError("approval_reservation_missing")
        if row[0]["parent_live"] != 1:
            raise ToolApprovalPersistenceError("approval_reservation_parent_not_live")

    def rebuild_projection(
        self, *, scope: TransactionScope, approval_id: str
    ) -> ToolOperationApproval:
        """Replay without granting, approving, dispatching, or renewing anything."""
        approval_id = str.__str__(require_correlation_id(approval_id))
        with self._mutation(scope):
            canonical, latest, first = self._lineage(approval_id)
            if canonical is None:
                raise ToolApprovalPersistenceError("approval_event_lineage_missing")
            brane = self._branes.get_brane(approval_id)
            if brane is None:
                self._branes.create_brane(
                    brane_id=approval_id,
                    brane_type=canonical.payload["schema_id"],
                    source_event_id=first,
                )
            else:
                self._require_brane(approval_id, first, canonical.payload["schema_id"])
            self._connection.execute(
                "DELETE FROM agent_tool_operation_approvals WHERE approval_id = %s", (approval_id,)
            )
            self._insert_projection(canonical, latest)
            return self._readback(canonical)

    def _lineage(
        self, approval_id: str
    ) -> tuple[ToolOperationApproval | None, str | None, str | None]:
        rows = self._connection.execute(
            _APPROVAL_LINEAGE_SQL,
            (approval_id,),
        ).fetchall()
        if len(rows) > 3:
            raise ToolApprovalPersistenceError("approval_event_lineage_invalid")
        current = None
        for row in rows:
            fact = parse_bounded_json(row["payload_json"], maximum_bytes=32_768)
            current = replay_tool_approval_transition(current, fact)
            if current.payload["approval_id"] != approval_id:
                raise ToolApprovalPersistenceError("approval_event_lineage_invalid")
        return current, rows[-1]["id"] if rows else None, rows[0]["id"] if rows else None

    def _require_brane(self, approval_id: str, first_event_id: str | None, schema_id: str) -> None:
        brane = self._branes.get_brane(approval_id)
        if (
            brane is None
            or brane.brane_type != schema_id
            or brane.source_event_id != first_event_id
        ):
            raise ToolApprovalPersistenceError("approval_brane_mismatch")

    def _require_live_parents(self, approval: ToolOperationApproval) -> None:
        value = approval.payload
        row = self._connection.execute(
            """SELECT j.id FROM jobs j JOIN runs r ON r.job_id = j.id JOIN moves m ON m.run_id = r.id
               WHERE j.id = %s AND r.id = %s AND m.id = %s AND j.state = 'running' AND r.state = 'running'
               AND m.state = 'completed' AND m.move_type = 'agent.run.model_inference.v1'""",
            (value["job_id"], value["run_id"], value["source_model_move_id"]),
        ).fetchone()
        if row is None:
            raise ToolApprovalPersistenceError("approval_parent_not_live")

    def _insert_projection(self, approval: ToolOperationApproval, event_id: str) -> None:
        value = approval.payload
        self._connection.execute(
            """INSERT INTO agent_tool_operation_approvals
               (approval_id, run_id, source_model_move_id, state, revision, record_digest, record_json, source_event_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                value["approval_id"],
                value["run_id"],
                value["source_model_move_id"],
                value["state"],
                value["revision"],
                approval.digest,
                self._record_json(approval),
                event_id,
            ),
        )

    @staticmethod
    def _record_json(approval: ToolOperationApproval) -> str:
        return canonical_json_bytes(approval.payload).decode("utf-8")

    def _readback(self, expected: ToolOperationApproval) -> ToolOperationApproval:
        persisted = final_approval_snapshot(
            self,
            expected,
            dialect="postgresql",
            implementations=_APPROVAL_READERS,
            lineage_sql=_APPROVAL_LINEAGE_SQL,
        )
        if persisted is None or persisted.payload != expected.payload:
            raise ToolApprovalPersistenceError("approval_readback_uncertain")
        return persisted

    @contextmanager
    def _read_boundary(self) -> Iterator[None]:
        try:
            yield
        except Error, AgentToolContractValidationError, KeyError, TypeError:
            raise ToolApprovalPersistenceError("approval_persistence_unavailable") from None

    @contextmanager
    def _mutation(self, scope: TransactionScope) -> Iterator[None]:
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        from branespace.data_layer.common.agent_custody.tool_invocations.commands import (
            invocation_fragment_owner,
        )
        from branespace.data_layer.common.transactions.phase import (
            poison_failed_fragment,
            repository_write,
        )

        phase = invocation_fragment_owner(self, scope)
        if phase is not None:
            with self._read_boundary(), poison_failed_fragment(phase):
                yield
            return
        with repository_write(self, scope), self._read_boundary():
            self._connection.execute("SAVEPOINT agent_tool_approval_mutation")
            try:
                yield
                self._connection.execute("RELEASE SAVEPOINT agent_tool_approval_mutation")
            except BaseException:
                try:
                    self._connection.execute("ROLLBACK TO SAVEPOINT agent_tool_approval_mutation")
                    self._connection.execute("RELEASE SAVEPOINT agent_tool_approval_mutation")
                except Error:
                    raise ToolApprovalPersistenceError("approval_rollback_uncertain") from None
                raise


class PostgreSQLRememberedToolApprovalStore:
    def __init__(self, connection, *, transactions):
        self._db, self._transactions = connection, transactions
        self._events, self._branes = (
            PostgreSQLEventStore(connection, transactions),
            PostgreSQLBraneStore(connection, transactions),
        )

    def _snapshot(self):
        return (
            nullcontext()
            if self._db.info.transaction_status != TransactionStatus.IDLE
            else postgresql_read_snapshot(self._db)
        )

    def get(self, consent_id, *, revision=None, principal_scope=None):
        require_correlation_id(consent_id)
        with self._snapshot():
            private, arguments = self._private_filter(principal_scope)
            rows = self._db.execute(
                """SELECT e.id, e.source, e.payload_json FROM events e WHERE e.event_type = %s
                   AND (e.payload_json::jsonb #>> '{consent_id}') = %s"""
                + private
                + " ORDER BY e.sequence LIMIT 3",
                (REMEMBERED_TOOL_APPROVAL_EVENT, consent_id, *arguments),
            ).fetchall()
            if not rows:
                if principal_scope is not None:
                    return None
                if self._branes.get_brane(consent_id) is not None:
                    raise RememberedToolApprovalUnavailable("remembered_consent_lineage_missing")
                return None
            if len(rows) > 2:
                raise RememberedToolApprovalUnavailable("remembered_consent_lineage_invalid")
            versions = []
            for index, row in enumerate(rows, 1):
                fact = parse_bounded_json(row["payload_json"], maximum_bytes=24_576)
                record = RememberedToolApproval(fact["record"])
                if (
                    set(fact) != {"schema_version", "consent_id", "record_digest", "record"}
                    or type(fact["schema_version"]) is not int
                    or fact["schema_version"] != 1
                    or row["source"] != TOOL_APPROVAL_EVENT_SOURCE
                    or fact["consent_id"] != consent_id
                    or record.payload["consent_id"] != consent_id
                    or fact["record_digest"] != record.digest
                    or record.payload["revision"] != index
                    or versions
                    and versions[0].revoke(now=record.payload["updated_at"]) != record
                ):
                    raise RememberedToolApprovalUnavailable("remembered_consent_lineage_invalid")
                versions.append(record)
            brane = self._branes.get_brane(consent_id)
            if (
                brane is None
                or brane.brane_type != versions[0].payload["schema_id"]
                or brane.source_event_id != rows[0]["id"]
            ):
                raise RememberedToolApprovalUnavailable("remembered_consent_brane_invalid")
            self._require_source(versions[0])
            if revision is not None:
                if type(revision) is not int or not 1 <= revision <= len(versions):
                    raise RememberedToolApprovalUnavailable("remembered_consent_revision_missing")
                return versions[revision - 1]
            return versions[-1]

    def list_for_profile(self, profile_id, *, limit=100, after_id="", principal_scope=None):
        with self._snapshot():
            if type(limit) is not int or not 1 <= limit <= 100:
                raise RememberedToolApprovalUnavailable("remembered_consent_limit_invalid")
            private, arguments = self._private_filter(principal_scope)
            rows = self._db.execute(
                """SELECT DISTINCT (e.payload_json::jsonb #>> '{consent_id}') AS consent_id
                   FROM events e WHERE e.event_type = %s AND (e.payload_json::jsonb #>> '{record,profile_id}') = %s
                   AND (e.payload_json::jsonb #>> '{consent_id}') > %s"""
                + private
                + " ORDER BY consent_id LIMIT %s",
                (REMEMBERED_TOOL_APPROVAL_EVENT, profile_id, after_id, *arguments, limit),
            ).fetchall()
            return tuple(self.get(row["consent_id"]) for row in rows)

    def find_active(self, *, profile_id, conversation_id, identity, principal_scope=None):
        # Select current matches directly; stale catalog snapshots need no rewrite.
        with self._snapshot():
            private, arguments = self._private_filter(principal_scope)
            rows = self._db.execute(
                """SELECT DISTINCT (e.payload_json::jsonb #>> '{consent_id}') AS consent_id
                   FROM events e WHERE e.event_type = %s
                   AND (e.payload_json::jsonb #>> '{record,profile_id}') = %s
                   AND (e.payload_json::jsonb #>> '{record,tool_identity_digest}') = %s
                   AND ((e.payload_json::jsonb #>> '{record,conversation_id}') IS NULL
                        OR (e.payload_json::jsonb #>> '{record,conversation_id}') = %s)
                   AND NOT EXISTS (SELECT 1 FROM events r WHERE r.event_type = e.event_type
                       AND (r.payload_json::jsonb #>> '{consent_id}') = (e.payload_json::jsonb #>> '{consent_id}')
                       AND (r.payload_json::jsonb #>> '{record,state}') = 'revoked')"""
                + private
                + " ORDER BY consent_id LIMIT 3",
                (REMEMBERED_TOOL_APPROVAL_EVENT, profile_id, identity, conversation_id, *arguments),
            ).fetchall()
            records = [self.get(row["consent_id"]) for row in rows]
            return next((record for record in records if record.payload["state"] == "active"), None)

    @staticmethod
    def _private_filter(principal):
        if principal is None:
            return "", ()
        if type(principal) is not PrincipalScope:
            raise RememberedToolApprovalUnavailable("remembered_consent_scope_invalid")
        return (
            """ AND EXISTS (
            SELECT 1 FROM conversation_agent_turns t
            JOIN resource_ownerships o ON o.resource_id = t.conversation_id
            WHERE t.job_id = (e.payload_json::jsonb #>> '{record,source_approval,job_id}')
              AND t.run_id = (e.payload_json::jsonb #>> '{record,source_approval,run_id}')
              AND t.preset_id = (e.payload_json::jsonb #>> '{record,profile_id}')
              AND o.principal_id = %s AND o.private_space_id = %s
        )""",
            (principal.principal_id, principal.private_space_id),
        )

    def publish(self, *, scope, record):
        self._transactions.require_active_for_connection(scope, connection=self._db)
        from branespace.data_layer.common.transactions.phase import repository_write

        with repository_write(self, scope):
            if (
                type(record) is not RememberedToolApproval
                or record.payload["state"] != "active"
                or self.get(record.payload["consent_id"]) is not None
            ):
                raise RememberedToolApprovalUnavailable("remembered_consent_publication_invalid")
            self._require_source(record)
            event = self._append(record)
            self._branes.create_brane(
                brane_id=record.payload["consent_id"],
                brane_type=record.payload["schema_id"],
                source_event_id=event.id,
            )
            if self.get(record.payload["consent_id"]) != record:
                raise RememberedToolApprovalUnavailable("remembered_consent_readback_unconfirmed")
            return record

    def revoke(self, *, scope, expected, now):
        self._transactions.require_active_for_connection(scope, connection=self._db)
        from branespace.data_layer.common.transactions.phase import repository_write

        if type(expected) is not RememberedToolApproval or type(now) is not str:
            raise RememberedToolApprovalUnavailable("remembered_consent_changed")
        with repository_write(self, scope):
            if self.get(expected.payload["consent_id"]) != expected:
                raise RememberedToolApprovalUnavailable("remembered_consent_changed")
            if expected.payload["state"] == "revoked":
                return expected
            replacement = expected.revoke(now=now)
            self._append(replacement)
            if self.get(expected.payload["consent_id"]) != replacement:
                raise RememberedToolApprovalUnavailable("remembered_consent_readback_unconfirmed")
            return replacement

    def require_operation(self, approval, *, current=False):
        record = self.get(
            approval.payload["remembered_approval_id"],
            revision=None if current else approval.payload["remembered_approval_revision"],
        )
        if record is None:
            raise RememberedToolApprovalUnavailable("remembered_consent_missing")
        record.require_operation(approval)
        return record

    def _append(self, record):
        return self._events.append(
            event_type=REMEMBERED_TOOL_APPROVAL_EVENT,
            source=TOOL_APPROVAL_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload={
                "schema_version": 1,
                "consent_id": record.payload["consent_id"],
                "record_digest": record.digest,
                "record": record.payload,
            },
        )

    def _require_source(self, record):
        source = ToolOperationApproval(record.payload["source_approval"])
        rows = self._db.execute(
            """SELECT source, payload_json FROM events WHERE event_type = %s
               AND (payload_json::jsonb #>> '{approval_id}') = %s
               AND (payload_json::jsonb #>> '{to_state}') = 'approved' LIMIT 2""",
            (TOOL_APPROVAL_EVENT_TYPE, source.payload["approval_id"]),
        ).fetchall()
        if len(rows) != 1 or rows[0]["source"] != TOOL_APPROVAL_EVENT_SOURCE:
            raise RememberedToolApprovalUnavailable("remembered_consent_source_missing")
        fact = parse_bounded_json(rows[0]["payload_json"], maximum_bytes=24_576)
        if (
            fact["record"] != source.payload
            or fact["record_digest"] != source.digest
            or fact["transitioned_at"] != record.payload["issued_at"]
        ):
            raise RememberedToolApprovalUnavailable("remembered_consent_source_changed")


class PostgreSQLToolDelegationStore:
    def __init__(self, connection, *, transactions):
        self._db, self._transactions = connection, transactions
        self._events, self._branes = (
            PostgreSQLEventStore(connection, transactions),
            PostgreSQLBraneStore(connection, transactions),
        )

    def _snapshot(self):
        return (
            nullcontext()
            if self._db.info.transaction_status != TransactionStatus.IDLE
            else postgresql_read_snapshot(self._db)
        )

    def get(self, allowance_id):
        require_correlation_id(allowance_id)
        with self._snapshot():
            rows = self._db.execute(
                """SELECT id, source, payload_json FROM events WHERE event_type = %s
                   AND (payload_json::jsonb ->> 'allowance_id') = %s ORDER BY sequence LIMIT 2""",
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
                   WHERE r.id = %s AND j.id = %s AND r.state = 'running' AND j.state = 'running'""",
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
            """SELECT source, payload_json FROM events WHERE event_type = %s
               AND (payload_json::jsonb ->> 'run_id') = %s ORDER BY sequence LIMIT %s""",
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
        challenge = PostgreSQLSequentialRunChallengeStore(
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
                except Error:
                    raise ToolDelegationPersistenceError(
                        "tool_allowance_rollback_uncertain"
                    ) from None
                raise


_APPROVAL_LINEAGE_SQL = (
    "SELECT id, payload_json FROM events WHERE source = 'kernel.agent_tools'\n               AND "
    "event_type = 'kernel.agent_tool.operation_approval.transitioned'\n               AND "
    "(payload_json::jsonb ->> 'approval_id') = %s ORDER BY sequence LIMIT 4"
)
_APPROVAL_READERS = graph_reader_implementations(
    PostgreSQLToolOperationApprovalStore, PostgreSQLBraneStore
)
