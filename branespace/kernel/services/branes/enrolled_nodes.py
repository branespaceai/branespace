"""Purpose-bound executor authority within caller-owned canonical transactions."""

from dataclasses import replace
from hmac import compare_digest

from branespace.kernel.domain.governance.identity import IDENTITY_EVENT_SOURCE
from branespace.kernel.domain.governance.managed_identity import (
    ATTEMPT_AUTHORITY_BRANE_TYPE,
    ATTEMPT_AUTHORITY_CHANGED,
    ATTEMPT_AUTHORITY_RETAINED,
    ATTEMPT_NODE_RELATION,
    NODE_BRANE_TYPE,
    NODE_CHANGED,
    NODE_ENROLLED,
    NODE_OWNERSHIP_RELATION,
    EnrolledNodeDenied,
    EnrolledNodeError,
    NodeAuthorityScope,
    NodeEnrollment,
    PriorAttemptAuthority,
    PriorAttemptBinding,
    _node_credential,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.governance.enrolled_nodes import (
    EnrolledNodeStore,
    RetainedAttemptOwner,
)
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)
from branespace.kernel.services.branes.service import BraneRegistryService


class EnrolledNodeRegistry:
    """Trusted composition supplies operator, namespace and command admission.

    A verifier argument is a SHA-256 digest produced by the authenticated transport
    from a presented random credential; accepting digests on the wire is forbidden.
    Returned records are facts, not reusable authorization permits. Callers keep
    the namespace gate and transaction until their bounded authorization point.
    This registry does not open connections, mint secrets or execute operations.
    """

    def __init__(
        self,
        *,
        nodes: EnrolledNodeStore,
        registry: BraneRegistryService,
        events: EventAppender,
        transactions: ScopedTransactionManager,
    ) -> None:
        self._nodes = nodes
        self._registry = registry
        self._events = events
        self._transactions = transactions

    def enroll(
        self,
        authority_scope: NodeAuthorityScope,
        *,
        credential_id: str,
        verifier_digest: str,
        actor_id: str,
        scope: TransactionScope,
    ) -> NodeEnrollment:
        self._transactions.require_active(scope)
        _node_credential(credential_id, verifier_digest)
        self._nodes.require_membership(authority_scope, scope=scope)
        node = self._registry.create_brane_in_current_transaction(
            brane_type=NODE_BRANE_TYPE, actor_id=actor_id, scope=scope
        )
        relation = self._registry.create_relation_in_current_transaction(
            relation_type=NODE_OWNERSHIP_RELATION,
            participants=(
                RelationParticipant(
                    "owner",
                    RelationTargetType.BRANE,
                    authority_scope.principal_scope.principal_id,
                    1,
                ),
                RelationParticipant("node", RelationTargetType.BRANE, node.id, 2),
            ),
            actor_id=actor_id,
            scope=scope,
        )
        enrolled = NodeEnrollment(
            node.id,
            relation.id,
            authority_scope,
            credential_id,
            verifier_digest,
            "active",
            1,
            node.source_event_id,
            node.source_event_id,
        )
        event = self._events.append(
            event_type=NODE_ENROLLED,
            source=IDENTITY_EVENT_SOURCE,
            actor_id=actor_id,
            payload=enrolled.payload(),
        )
        enrolled = replace(enrolled, enrollment_event_id=event.id, source_event_id=event.id)
        self._nodes.create_node(enrolled, scope=scope)
        return enrolled

    def rotate(
        self,
        node_id: str,
        *,
        credential_id: str,
        verifier_digest: str,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> NodeEnrollment:
        node = self._node(node_id, expected_revision=expected_revision, scope=scope)
        _node_credential(credential_id, verifier_digest)
        if node.state != "active":
            raise EnrolledNodeDenied("Revoked node authority cannot be rotated into active work.")
        if credential_id == node.credential_id or verifier_digest == node.verifier_digest:
            raise EnrolledNodeError("Credential rotation requires an independent credential.")
        self._nodes.require_membership(node.authority_scope, scope=scope)
        return self._change_node(
            replace(node, credential_id=credential_id, verifier_digest=verifier_digest),
            actor_id=actor_id,
            scope=scope,
        )

    def revoke(
        self, node_id: str, *, expected_revision: int, actor_id: str, scope: TransactionScope
    ) -> NodeEnrollment:
        node = self._node(node_id, expected_revision=expected_revision, scope=scope)
        if node.state == "revoked":
            return node
        return self._change_node(replace(node, state="revoked"), actor_id=actor_id, scope=scope)

    def authenticate_new_work(
        self,
        node_id: str,
        *,
        authority_scope: NodeAuthorityScope,
        credential_id: str,
        presented_digest: str,
        expected_revision: int,
        scope: TransactionScope,
    ) -> NodeEnrollment:
        node = self._node(node_id, expected_revision=expected_revision, scope=scope)
        if node.state != "active" or node.authority_scope != authority_scope:
            raise EnrolledNodeDenied("Node credential is unavailable for new work.")
        self._credential(node.credential_id, node.verifier_digest, credential_id, presented_digest)
        self._nodes.require_membership(node.authority_scope, scope=scope)
        return node

    def retain_attempt_authority(
        self,
        binding: PriorAttemptBinding,
        *,
        owner: RetainedAttemptOwner,
        credential_id: str,
        verifier_digest: str,
        actor_id: str,
        scope: TransactionScope,
    ) -> PriorAttemptAuthority:
        self._transactions.require_active(scope)
        _node_credential(credential_id, verifier_digest)
        node = self._nodes.get_node(binding.node_id, scope=scope)
        if node is None or node.authority_scope != binding.authority_scope:
            raise EnrolledNodeDenied("Prior attempt does not belong to this enrolled node.")
        # An operation owner verifies actual canonical dispatch and retained
        # custody. Merely constructing a binding grants no evidence authority.
        owner.require_dispatched_attempt(binding, scope=scope)
        authority = self._registry.create_brane_in_current_transaction(
            brane_type=ATTEMPT_AUTHORITY_BRANE_TYPE, actor_id=actor_id, scope=scope
        )
        relation = self._registry.create_relation_in_current_transaction(
            relation_type=ATTEMPT_NODE_RELATION,
            participants=(
                RelationParticipant("node", RelationTargetType.BRANE, node.node_id, 1),
                RelationParticipant("authority", RelationTargetType.BRANE, authority.id, 2),
            ),
            actor_id=actor_id,
            scope=scope,
        )
        retained = PriorAttemptAuthority(
            authority.id,
            relation.id,
            binding,
            credential_id,
            verifier_digest,
            "active",
            "unresolved",
            1,
            authority.source_event_id,
            authority.source_event_id,
        )
        event = self._events.append(
            event_type=ATTEMPT_AUTHORITY_RETAINED,
            source=IDENTITY_EVENT_SOURCE,
            actor_id=actor_id,
            payload=retained.payload(),
        )
        retained = replace(retained, retained_event_id=event.id, source_event_id=event.id)
        self._nodes.create_attempt(retained, scope=scope)
        return retained

    def authenticate_prior_attempt(
        self,
        authority_id: str,
        *,
        binding: PriorAttemptBinding,
        credential_id: str,
        presented_digest: str,
        expected_revision: int,
        scope: TransactionScope,
    ) -> PriorAttemptAuthority:
        authority = self._attempt(authority_id, expected_revision=expected_revision, scope=scope)
        if (
            authority.binding != binding
            or authority.intake_state != "active"
            or authority.custody_state != "unresolved"
        ):
            raise EnrolledNodeDenied("Prior attempt credential cannot admit evidence.")
        self._credential(
            authority.credential_id, authority.verifier_digest, credential_id, presented_digest
        )
        # No membership/new-work credential check: their revocation must not
        # silently destroy custody of an already dispatched external operation.
        return authority

    def revoke_evidence(
        self, authority_id: str, *, expected_revision: int, actor_id: str, scope: TransactionScope
    ) -> PriorAttemptAuthority:
        authority = self._attempt(authority_id, expected_revision=expected_revision, scope=scope)
        if authority.intake_state == "revoked":
            return authority
        return self._change_attempt(
            replace(authority, intake_state="revoked"), actor_id=actor_id, scope=scope
        )

    def dispose_custody(
        self,
        authority_id: str,
        *,
        disposition: str,
        owner: RetainedAttemptOwner,
        expected_revision: int,
        actor_id: str,
        scope: TransactionScope,
    ) -> PriorAttemptAuthority:
        authority = self._attempt(authority_id, expected_revision=expected_revision, scope=scope)
        if disposition not in {"settled", "disposed"}:
            raise EnrolledNodeError("Prior attempt disposition is invalid.")
        if authority.custody_state == disposition:
            return authority
        if authority.custody_state != "unresolved":
            raise EnrolledNodeDenied("Prior attempt custody is already closed.")
        owner.require_custody_disposition(authority.binding, disposition=disposition, scope=scope)
        return self._change_attempt(
            replace(authority, intake_state="revoked", custody_state=disposition),
            actor_id=actor_id,
            scope=scope,
        )

    def _node(self, node_id, *, expected_revision, scope):
        self._transactions.require_active(scope)
        node = self._nodes.get_node(node_id, scope=scope)
        if node is None:
            raise EnrolledNodeDenied("Enrolled node is unavailable.")
        self._revision(node.revision, expected_revision)
        return node

    def _attempt(self, authority_id, *, expected_revision, scope):
        self._transactions.require_active(scope)
        authority = self._nodes.get_attempt(authority_id, scope=scope)
        if authority is None:
            raise EnrolledNodeDenied("Prior attempt authority is unavailable.")
        self._revision(authority.revision, expected_revision)
        return authority

    def _change_node(self, node, *, actor_id, scope):
        previous_revision = node.revision
        updated = replace(node, revision=previous_revision + 1)
        event = self._events.append(
            event_type=NODE_CHANGED,
            source=IDENTITY_EVENT_SOURCE,
            actor_id=actor_id,
            payload=updated.payload(),
        )
        updated = replace(updated, source_event_id=event.id)
        self._nodes.update_node(updated, expected_revision=previous_revision, scope=scope)
        return updated

    def _change_attempt(self, authority, *, actor_id, scope):
        previous_revision = authority.revision
        updated = replace(authority, revision=previous_revision + 1)
        event = self._events.append(
            event_type=ATTEMPT_AUTHORITY_CHANGED,
            source=IDENTITY_EVENT_SOURCE,
            actor_id=actor_id,
            payload=updated.payload(),
        )
        updated = replace(updated, source_event_id=event.id)
        self._nodes.update_attempt(updated, expected_revision=previous_revision, scope=scope)
        return updated

    @staticmethod
    def _revision(actual, expected):
        if type(expected) is not int or actual != expected:
            raise EnrolledNodeDenied("Enrolled node authority revision changed.")

    @staticmethod
    def _credential(actual_id, actual_digest, presented_id, presented_digest):
        _node_credential(presented_id, presented_digest)
        if actual_id != presented_id or not compare_digest(actual_digest, presented_digest):
            raise EnrolledNodeDenied("Enrolled node credential is invalid.")
