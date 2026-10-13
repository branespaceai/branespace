"""Explicit local operator composition on an already-admitted selected session."""

import json

from branespace.app.services.governance.managed_access.node_credentials import (
    LocalNodeOperator,
    NodeCredentialError,
    NodeCredentialRegistration,
    NodeCredentialTarget,
    require_local_node_operator,
)
from branespace.kernel.domain.governance.managed_identity import (
    NodeAuthorityScope,
    NodeEnrollment,
    NodeEnrollmentManifest,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.substrate.namespace import ManagedRuntimeHandle
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.enrolled_nodes import EnrolledNodeRegistry
from branespace.kernel.services.branes.service import BraneRegistryService


def parse_node_enrollment_manifest(source: bytes) -> NodeEnrollmentManifest:
    """Strict public input; no credential secret or vault reference is accepted."""

    def unique_object(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError
            value[key] = item
        return value

    def nonfinite(_value):
        raise ValueError

    try:
        if type(source) is not bytes or not 1 <= len(source) <= 16_384:
            raise ValueError
        value = json.loads(source, object_pairs_hook=unique_object, parse_constant=nonfinite)
        return NodeEnrollmentManifest.from_payload(value)
    except Exception:
        raise NodeCredentialError("Public node enrollment manifest is invalid.") from None


def enroll_manifest_in_transaction(
    *, session, transaction_scope, namespace, operator, manifest, service_origin
) -> NodeEnrollment:
    """Captain action on an already configured service; never first-login enrollment.

    The existing principal/context membership must be active. The caller owns
    the selected service's independent operator authority, namespace and commit.
    """
    if type(manifest) is not NodeEnrollmentManifest:
        raise NodeCredentialError("Public node enrollment manifest is invalid.")
    return enroll_node_in_transaction(
        session=session,
        transaction_scope=transaction_scope,
        namespace=namespace,
        operator=operator,
        service_origin=service_origin,
        registration=NodeCredentialRegistration(
            manifest.credential_id,
            manifest.verifier_digest,
            NodeCredentialTarget(manifest.service_origin, manifest.authority_scope, "new_work"),
        ),
    )


def registry_for_session(session: ConversationStorageSession) -> EnrolledNodeRegistry:
    """Caller owns the selected session, namespace permit and complete transaction."""
    return EnrolledNodeRegistry(
        nodes=session.enrolled_nodes,
        registry=BraneRegistryService(
            branes=session.branes,
            relations=session.relations,
            events=session.events,
            transactions=session.transactions,
        ),
        events=session.events,
        transactions=session.transactions,
    )


def _admit(*, session, transaction_scope, namespace, authority_scope, operator, action) -> str:
    actor = require_local_node_operator(operator, action)
    session.require_participants(transaction_scope)
    namespace.validate_transaction(session, transaction_scope)
    if (authority_scope.store_id, authority_scope.history_id) != (
        namespace.stamp.store_id,
        namespace.stamp.history_id,
    ):
        raise NodeCredentialError("Node enrollment targets another namespace or history.")
    return actor


def enroll_node_in_transaction(
    *,
    session: ConversationStorageSession,
    transaction_scope: TransactionScope,
    namespace: ManagedRuntimeHandle,
    operator: LocalNodeOperator,
    registration: NodeCredentialRegistration,
    service_origin: str,
) -> NodeEnrollment:
    actor = _admit(
        session=session,
        transaction_scope=transaction_scope,
        namespace=namespace,
        authority_scope=registration.target.authority_scope,
        operator=operator,
        action="enroll",
    )
    if (
        registration.target.purpose != "new_work"
        or registration.target.service_origin != service_origin
    ):
        raise NodeCredentialError("Node enrollment target or purpose does not match this service.")
    return registry_for_session(session).enroll(
        registration.target.authority_scope,
        credential_id=registration.credential_id,
        verifier_digest=registration.verifier_digest,
        actor_id=actor,
        scope=transaction_scope,
    )


def rotate_node_in_transaction(
    *,
    session: ConversationStorageSession,
    transaction_scope: TransactionScope,
    namespace: ManagedRuntimeHandle,
    operator: LocalNodeOperator,
    node_id: str,
    expected_revision: int,
    registration: NodeCredentialRegistration,
    service_origin: str,
) -> NodeEnrollment:
    actor = _admit(
        session=session,
        transaction_scope=transaction_scope,
        namespace=namespace,
        authority_scope=registration.target.authority_scope,
        operator=operator,
        action="rotate",
    )
    existing = session.enrolled_nodes.get_node(node_id, scope=transaction_scope)
    if (
        existing is None
        or existing.authority_scope != registration.target.authority_scope
        or registration.target.purpose != "new_work"
        or registration.target.service_origin != service_origin
    ):
        raise NodeCredentialError("Node rotation target or purpose does not match.")
    return registry_for_session(session).rotate(
        node_id,
        expected_revision=expected_revision,
        credential_id=registration.credential_id,
        verifier_digest=registration.verifier_digest,
        actor_id=actor,
        scope=transaction_scope,
    )


def revoke_node_in_transaction(
    *,
    session: ConversationStorageSession,
    transaction_scope: TransactionScope,
    namespace: ManagedRuntimeHandle,
    operator: LocalNodeOperator,
    authority_scope: NodeAuthorityScope,
    node_id: str,
    expected_revision: int,
) -> NodeEnrollment:
    actor = _admit(
        session=session,
        transaction_scope=transaction_scope,
        namespace=namespace,
        authority_scope=authority_scope,
        operator=operator,
        action="revoke",
    )
    existing = session.enrolled_nodes.get_node(node_id, scope=transaction_scope)
    if existing is None or existing.authority_scope != authority_scope:
        raise NodeCredentialError("Node revocation target does not match.")
    return registry_for_session(session).revoke(
        node_id, expected_revision=expected_revision, actor_id=actor, scope=transaction_scope
    )
