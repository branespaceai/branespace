"""Canonical remembered consent and revocation; no competing mutable authority table."""

from contextlib import nullcontext

from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_SOURCE,
    TOOL_APPROVAL_EVENT_TYPE,
    ToolOperationApproval,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_EVENT,
    RememberedToolApproval,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.ports.tools.approvals import (
    RememberedToolApprovalUnavailable as RememberedToolApprovalUnavailable,
)


class SQLiteRememberedToolApprovalStore:
    def __init__(self, connection, *, transactions):
        self._db, self._transactions = connection, transactions
        self._events, self._branes = SQLiteEventStore(connection), SQLiteBraneStore(connection)

    def _snapshot(self):
        return (
            nullcontext()
            if self._db.in_transaction
            else sqlite_read_snapshot(self._db, transactions=self._transactions)
        )

    def get(self, consent_id, *, revision=None, principal_scope=None):
        require_correlation_id(consent_id)
        with self._snapshot():
            private, arguments = self._private_filter(principal_scope)
            rows = self._db.execute(
                """SELECT e.id, e.source, e.payload_json FROM events e WHERE e.event_type = ?
                   AND json_extract(e.payload_json, '$.consent_id') = ?"""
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
                """SELECT DISTINCT json_extract(e.payload_json, '$.consent_id') AS consent_id
                   FROM events e WHERE e.event_type = ? AND json_extract(e.payload_json, '$.record.profile_id') = ?
                   AND json_extract(e.payload_json, '$.consent_id') > ?"""
                + private
                + " ORDER BY consent_id LIMIT ?",
                (REMEMBERED_TOOL_APPROVAL_EVENT, profile_id, after_id, *arguments, limit),
            ).fetchall()
            return tuple(self.get(row["consent_id"]) for row in rows)

    def find_active(self, *, profile_id, conversation_id, identity, principal_scope=None):
        # Select current matches directly; stale catalog snapshots need no rewrite.
        with self._snapshot():
            private, arguments = self._private_filter(principal_scope)
            rows = self._db.execute(
                """SELECT DISTINCT json_extract(e.payload_json, '$.consent_id') AS consent_id
                   FROM events e WHERE e.event_type = ?
                   AND json_extract(e.payload_json, '$.record.profile_id') = ?
                   AND json_extract(e.payload_json, '$.record.tool_identity_digest') = ?
                   AND (json_extract(e.payload_json, '$.record.conversation_id') IS NULL
                        OR json_extract(e.payload_json, '$.record.conversation_id') = ?)
                   AND NOT EXISTS (SELECT 1 FROM events r WHERE r.event_type = e.event_type
                       AND json_extract(r.payload_json, '$.consent_id') = json_extract(e.payload_json, '$.consent_id')
                       AND json_extract(r.payload_json, '$.record.state') = 'revoked')"""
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
            WHERE t.job_id = json_extract(e.payload_json, '$.record.source_approval.job_id')
              AND t.run_id = json_extract(e.payload_json, '$.record.source_approval.run_id')
              AND t.preset_id = json_extract(e.payload_json, '$.record.profile_id')
              AND o.principal_id = ? AND o.private_space_id = ?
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
            """SELECT source, payload_json FROM events WHERE event_type = ?
               AND json_extract(payload_json, '$.approval_id') = ?
               AND json_extract(payload_json, '$.to_state') = 'approved' LIMIT 2""",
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
