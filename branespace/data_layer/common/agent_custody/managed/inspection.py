"""Closed managed metadata operation under exact namespace and writer custody."""

import time
from dataclasses import replace

from branespace.data_layer.common.transactions.admission import read_history_pin
from branespace.data_layer.common.transactions.canonical_commands.event_commands import _enter
from branespace.data_layer.common.transactions.observations import detached
from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.governance.managed_access import ManagedEndpointError
from branespace.kernel.ports.governance.managed_identity import (
    ManagedConversationInspection,
    ManagedConversationInspectionRequest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from .components import ManagedComponents
from .membership import read_membership
from .metadata import inspect_metadata
from .namespace import ManagedNamespaceAcquisition


def inspect_managed_conversations(provider, request, *, namespace, dialect):
    request = pin_managed_request(provider, request)
    history = request.expected_history
    components = ManagedComponents(dialect)
    with provider.phase_session(expected_history=history) as owner:
        session = _enter(owner, history)
        acquisition = ManagedNamespaceAcquisition(components, namespace, session, request)
        try:
            with (
                namespace._fixed_admission(session, acquisition),
                session.transactions.transaction() as scope,
            ):
                original = session.transactions.phase_checkpoint(scope)
                namespace._fixed_validate_transaction(session, scope, acquisition)
                _require_time(request)
                membership = read_membership(
                    components, session._connection, request.human.key, history
                )
                records = inspect_metadata(components, session, request, membership)
                result = ManagedConversationInspection(membership, records)
                session.transactions.require_phase_unchanged(scope, original)
                acquisition.require_live()
                session._require_read_participants()
                if owner._closed:
                    raise TransactionScopeError("Managed metadata owner closed before release.")
                phase = _ClosedCommandPhase(session, scope, acquisition.observation, dialect)
                session.transactions._storage_phase = phase
                try:
                    if phase._exit_owner is not None:
                        phase._exit_owner.seal(phase.witness())
                finally:
                    session.transactions._storage_phase = None
                    phase.close()
        except BaseException:
            if session._idle_proof is not None:
                session._idle_proof.fail()
            raise
        finally:
            acquisition.close()
            owner._entered = False
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise TransactionScopeError("Managed metadata cleanup is unconfirmed.")
    return result


def pin_managed_request(provider, request):
    """Resolve only the original provider pin before either managed entry."""
    if type(request) is not ManagedConversationInspectionRequest:
        raise ValueError("Managed inspection requires its exact request.")
    request.__post_init__()
    history = read_history_pin(provider.expected_history, request.expected_history)
    if history is None:
        identity = getattr(provider, "expected_identity", None) or (
            None if provider.expected_revision is None else provider.expected_revision.identity
        )
        if type(identity) is CoreStoreIdentity:
            # The original unenrolled history is fully specified by this
            # captured identity. Never read/adopt a later database head here.
            history = read_history_pin(None, CoreHistoryAdmission(identity, identity.history_id))
    if type(history) is not CoreHistoryAdmission:
        raise CoreStorageUnavailable("Managed inspection has no original captured history.")
    if (request.namespace.store_id, request.namespace.history_id) != (
        history.identity.store_id,
        history.history_id,
    ):
        raise CoreStorageUnavailable("Managed inspection differs from its captured history.")
    request = detached(replace(request, expected_history=history))
    request.__post_init__()
    return request


def _require_time(request):
    human, history = request.human, request.expected_history
    # The fixed owner samples its trusted clock after the serialized writer
    # wait. Caller-provided clocks are never admitted to this closed path.
    if not human.issued_at <= time.time() < human.expires_at:
        raise ManagedEndpointError("authentication_required")
    if history.cutover_iat is not None and human.issued_at <= history.cutover_iat:
        raise ManagedEndpointError("authentication_required")
