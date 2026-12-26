"""Canonical remembered consent and revocation; no competing mutable authority table."""

from contextlib import nullcontext

from branespace.data_layer.common.agent_custody.tool_invocations import (
    approval_evidence,
    approval_operations,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_TYPE,
    ToolOperationApproval,
)
from branespace.kernel.domain.tools.agent.authority.remembered_approvals import (
    REMEMBERED_TOOL_APPROVAL_EVENT,
)
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.ports.tools.approvals import (
    RememberedToolApprovalUnavailable as RememberedToolApprovalUnavailable,
)


class SQLiteRememberedToolApprovalStore:
    _remembered_versions = staticmethod(approval_evidence.remembered_versions)
    _require_remembered_source = staticmethod(approval_evidence.require_remembered_source)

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
            versions = self._remembered_versions(rows, consent_id)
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

    publish = approval_operations.publish_remembered
    revoke = approval_operations.revoke_remembered
    require_operation = approval_operations.require_remembered_operation
    _append = approval_operations.append_remembered

    def _require_source(self, record):
        source = ToolOperationApproval(record.payload["source_approval"])
        rows = self._db.execute(
            """SELECT source, payload_json FROM events WHERE event_type = ?
               AND json_extract(payload_json, '$.approval_id') = ?
               AND json_extract(payload_json, '$.to_state') = 'approved' LIMIT 2""",
            (TOOL_APPROVAL_EVENT_TYPE, source.payload["approval_id"]),
        ).fetchall()
        self._require_remembered_source(rows, source, record)
