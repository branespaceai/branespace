"""Fresh human admission shared by managed metadata and pending-input owners."""

from branespace.kernel.domain.governance.managed_identity import ExternalIdentityKey
from branespace.kernel.ports.governance.managed_access import ManagedEndpointError
from branespace.kernel.ports.governance.managed_identity import (
    ManagedConversationInspectionRequest,
    ManagedHumanSelectors,
)
from branespace.kernel.services.branes.managed_identity import (
    require_active_membership,
    require_membership_history,
)

from .config import ManagedAuthenticationError


def inspect_managed_human(
    *,
    storage,
    namespace,
    authentication,
    authorization,
    contract,
    expected_contract,
    store_id,
    history_id,
    kind,
    conversation_id=None,
    limit=50,
    include_archived=False,
):
    """Fixed metadata input composition; current authorization stays in its owner.

    Only the standard trusted-clock application route uses this operation.
    Authentication can perform external work here, before acquiring any native
    namespace or database custody. No external proof or bearer enters storage.
    """
    request, _ = _verified_request(
        namespace=namespace,
        authentication=authentication,
        authorization=authorization,
        contract=contract,
        expected_contract=expected_contract,
        store_id=store_id,
        history_id=history_id,
        kind=kind,
        conversation_id=conversation_id,
        limit=limit,
        include_archived=include_archived,
    )
    return storage.inspect_managed_conversations(request, namespace=namespace)


def execute_managed_conversation(
    *,
    storage,
    namespace,
    authentication,
    authorization,
    contract,
    expected_contract,
    store_id,
    history_id,
    conversation_id,
    operation,
):
    """Fixed initial facts, followed by the existing ordinary application body."""
    request, proof = _verified_request(
        namespace=namespace,
        authentication=authentication,
        authorization=authorization,
        contract=contract,
        expected_contract=expected_contract,
        store_id=store_id,
        history_id=history_id,
        kind="get",
        conversation_id=conversation_id,
    )
    with storage.managed_conversation_entry(request, namespace=namespace) as (
        session,
        scope,
        facts,
    ):
        if not facts.records:
            raise ManagedEndpointError("not_found")
        return operation(session, scope, facts.membership, proof, facts.records[0])


def _verified_request(
    *,
    namespace,
    authentication,
    authorization,
    contract,
    expected_contract,
    store_id,
    history_id,
    kind,
    conversation_id=None,
    limit=50,
    include_archived=False,
):
    if contract != expected_contract:
        raise ManagedEndpointError("upgrade_required")
    proof = authentication.verify(authorization)
    stamp = namespace.stamp
    if (store_id, history_id) != (stamp.store_id, stamp.history_id):
        raise ManagedEndpointError("workspace_changed")
    request = ManagedConversationInspectionRequest(
        None,
        stamp,
        ManagedHumanSelectors(
            ExternalIdentityKey(proof.context_id, proof.issuer, proof.subject),
            proof.issued_at,
            proof.expires_at,
        ),
        kind,
        conversation_id,
        limit,
        include_archived,
    )
    return request, proof


def execute_managed_human(
    *,
    storage,
    namespace,
    authentication,
    clock,
    authorization,
    contract,
    expected_contract,
    store_id,
    history_id,
    operation,
):
    """Verify externally before opening the exact selected writer transaction.

    The callback receives current membership and verified proof only under that
    transaction. No returned proof or cached profile grants another operation.
    Error translation remains with the specific application owner.
    """
    if contract != expected_contract:
        raise ManagedEndpointError("upgrade_required")
    proof = authentication.verify(authorization)
    key = ExternalIdentityKey(proof.context_id, proof.issuer, proof.subject)
    with (
        storage.session() as session,
        namespace.admission(session),
        session.transactions.transaction() as scope,
    ):
        session.require_participants(scope)
        namespace.validate_transaction(session, scope)
        stamp = namespace.stamp
        if (store_id, history_id) != (stamp.store_id, stamp.history_id):
            raise ManagedEndpointError("workspace_changed")
        if not proof.issued_at <= clock() < proof.expires_at:
            raise ManagedAuthenticationError("Managed API proof expired.")
        history = session.history.current(scope=scope)
        if (history.identity.store_id, history.history_id) != (stamp.store_id, stamp.history_id):
            raise ManagedEndpointError("workspace_changed")
        if history.cutover_iat is not None and proof.issued_at <= history.cutover_iat:
            raise ManagedAuthenticationError("Managed API proof predates current history.")
        membership = require_active_membership(session.managed_identities, key)
        require_membership_history(
            membership, session.events.get_event(membership.source_event_id), history
        )
        session.ownership.require_private_scope(membership.principal_scope)
        result = operation(session, scope, membership, proof)
    return result
