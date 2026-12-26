"""Store-bound approval operations shared by the five native journals.

Each store retains its snapshots, writer scopes and database statements.
"""

from __future__ import annotations

from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_APPROVAL_EVENT_SOURCE,
    TOOL_APPROVAL_EVENT_TYPE,
    TOOL_DELEGATION_ALLOWANCE_SCHEMA_ID,
    ToolOperationApproval,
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
from branespace.kernel.domain.tools.agent.execution.operations import ToolInvocationReservation
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.ports.tools.approvals import (
    RememberedToolApprovalUnavailable,
    ToolApprovalCompareAndSetError,
    ToolApprovalPersistenceError,
    ToolDelegationPersistenceError,
)


def checked_approval(self, row, canonical, latest, first, approval_id):
    if canonical is None:
        if row is not None:
            raise ToolApprovalPersistenceError("approval_event_lineage_missing")
        return None
    self._require_brane(approval_id, first, canonical.payload["schema_id"])
    if canonical.delegated:
        self._delegations.require_operation(canonical)
    if canonical.remembered:
        self._remembered.require_operation(canonical)
    self._require_projection(row, canonical, latest)
    return canonical


def create_prepared(
    self, *, scope: TransactionScope, approval: ToolOperationApproval
) -> ToolOperationApproval:
    return self._create(scope=scope, approval=approval, delegated=False)


def create_delegated_approved(self, *, scope, approval):
    """Derive an operation from published initial consent, without a new human decision."""
    return self._create(scope=scope, approval=approval, delegated=True)


def create(self, *, scope, approval, delegated):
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


def rebuild_projection(self, *, scope: TransactionScope, approval_id: str) -> ToolOperationApproval:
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
        self._delete_projection(approval_id)
        self._insert_projection(canonical, latest)
        return self._readback(canonical)


def require_brane(self, approval_id: str, first_event_id: str | None, schema_id: str) -> None:
    brane = self._branes.get_brane(approval_id)
    if brane is None or brane.brane_type != schema_id or brane.source_event_id != first_event_id:
        raise ToolApprovalPersistenceError("approval_brane_mismatch")


def checked_consent(self, rows, consent_id, revision, principal_scope):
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


def publish_remembered(self, *, scope, record):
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


def revoke_remembered(self, *, scope, expected, now):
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


def require_remembered_operation(self, approval, *, current=False):
    record = self.get(
        approval.payload["remembered_approval_id"],
        revision=None if current else approval.payload["remembered_approval_revision"],
    )
    if record is None:
        raise RememberedToolApprovalUnavailable("remembered_consent_missing")
    record.require_operation(approval)
    return record


def append_remembered(self, record):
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


def checked_allowance(self, rows, allowance_id):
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


def require_delegated_operation(self, approval):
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


def publish_allowance(self, *, scope, publication):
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
        self._require_live_run(value)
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
