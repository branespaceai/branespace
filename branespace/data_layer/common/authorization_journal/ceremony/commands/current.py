"""Exact current-head expectations and fixed journal command ownership."""

from functools import wraps

from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
    AuthorizationCeremonySnapshot,
    AuthorizationCurrentFacts,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    replay_operation_event,
)


def current_projection(journal):
    projection = getattr(journal, "_projection", None)
    if projection is None:
        raise AuthorizationCeremonyUnavailable
    return projection


def source_command(method):
    """Own the fixed repository body; application participants keep fresh checks.

    Applied only to journal implementations below, never to supplied work or an
    application callback. The source phase already owns acquired facts and an
    independently confirmed transaction. Repository getters share its local
    lifetime and acknowledge repository writes together at the next boundary.
    SQLite's local mutation witness needs no consolidation. No exit receipt is
    issued: arbitrary application work resumes after this command returns.
    """

    @wraps(method)
    def execute(subject, *, scope, **kwargs):
        from branespace.data_layer.common.transactions.phase import (
            StorageObservationPhase,
            _ClosedWriterExit,
        )

        from .ceremonies import AuthorizationCeremonyJournal
        from .metadata_effects import AuthorizationMetadataEffectStore

        if type(subject) is AuthorizationMetadataEffectStore:
            journal = subject._journal
        elif isinstance(subject, AuthorizationCeremonyJournal):
            journal = subject
        else:
            raise AuthorizationCeremonyUnavailable
        projection = current_projection(journal)
        transactions = journal._transactions
        phase = transactions._storage_phase
        if (
            type(phase) is not StorageObservationPhase
            or projection._source_phase is not phase
            or scope is None
            or projection._dialect == "sqlite"
            or getattr(transactions, "_closed_writer_lifetime", None) is not None
            or not _closed_source_values(kwargs)
        ):
            return method(subject, scope=scope, **kwargs)
        with journal._boundary():
            phase.require_scope(scope)
            phase.finish()
            owner = _ClosedWriterExit(transactions, scope, command_phase=phase)
            try:
                result = method(subject, scope=scope, **kwargs)
                owner.observe_command(phase.checkpoint(scope))
                return result
            finally:
                owner.close()

    return execute


def _closed_source_values(arguments):
    """Opaque legacy inputs may execute properties; retain their generic guards.

    These exact protocol records validate and freeze their contents when built.
    Custody snapshots deliberately have opaque fields, so they are not admitted
    here. Supplied evidence functions run only through the journal's callback
    boundary; no other callable or caller-defined container enters a fixed body.
    """
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization import (
        ceremony_approvals,
        ceremony_effects,
        credentials,
    )
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery import (
        approvals,
        issuer_candidates,
        metadata_effects,
    )
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals import (
        effect_events,
    )
    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records import (
        events,
        operations,
    )

    records = (
        ceremony_approvals.OAuthCeremonyApproval,
        ceremony_effects.OAuthCeremonyEffect,
        ceremony_effects.OAuthPendingAttempt,
        credentials.OAuthCredentialBundleMetadata,
        credentials.OAuthCredentialValidation,
        approvals.OAuthMetadataDiscoveryApproval,
        issuer_candidates.OAuthAuthorizationServerCandidates,
        metadata_effects.OAuthMetadataEffect,
        effect_events.OAuthMetadataEffectSnapshot,
        events.OAuthCallbackAdmission,
        events.OAuthOperationSnapshot,
        operations.OAuthAuthorizationOperation,
    )

    def data(value, depth=0):
        if type(value) in (type(None), str, bool, int, float, *records):
            return True
        if depth >= 8 or type(value) not in (dict, tuple, list) or len(value) > 4096:
            return False
        if type(value) is dict:
            return all(type(key) is str and data(item, depth + 1) for key, item in value.items())
        return all(data(item, depth + 1) for item in value)

    return all(
        callable(value)
        if name in ("require_evidence", "require_received", "require_recovery")
        else data(value)
        for name, value in arguments.items()
    )


def operation_reservation(event, operation_id):
    """Validate the indexed first canonical witness, never an arbitrary match."""
    if event is None:
        return None
    try:
        if event.event_type != OPERATION_RESERVED_EVENT or event.source != OPERATION_EVENT_SOURCE:
            raise AuthorizationCeremonyUnavailable
        operation = replay_operation_event(None, event.event_type, event.payload)
        if operation.record.payload["operation_id"] != operation_id or event.actor_id != (
            "ai.branespace.core.connections"
            if operation.state.kind == "refresh"
            else "local.node.operator"
        ):
            raise AuthorizationCeremonyUnavailable
    except (KeyError, TypeError, ValueError) as exc:
        raise AuthorizationCeremonyUnavailable from exc
    return event


def require_expected_current(current, expected):
    """Compare the exact head and selected evidence without demanding all history.

    Legacy full snapshots remain accepted during caller conversion, with every
    selected current record checked against their complete historical contents.
    A current-facts expectation additionally binds the canonical head event.
    """
    if type(current) is not AuthorizationCurrentFacts or type(expected) not in (
        AuthorizationCurrentFacts,
        AuthorizationCeremonySnapshot,
    ):
        raise AuthorizationCeremonyConflict
    if any(
        getattr(current, field) != getattr(expected, field)
        for field in (
            "authorization_id",
            "lifecycle",
            "lease",
            "binding",
            "pointer",
            "binding_revision",
            "pointer_revision",
            "disconnect_requested",
        )
    ):
        raise AuthorizationCeremonyConflict
    if type(expected) is AuthorizationCurrentFacts:
        if any(
            getattr(current, field) != getattr(expected, field)
            for field in (
                "initial_operation_id",
                "latest_operation_id",
                "binding_operation_id",
                "maximum_generation",
                "current_custody_id",
                "last_event_id",
                "last_event_sequence",
            )
        ):
            raise AuthorizationCeremonyConflict
    elif (
        not expected.operations
        or expected.operations[0].record.payload["operation_id"] != current.initial_operation_id
        or expected.operations[-1].record.payload["operation_id"] != current.latest_operation_id
        or max((item.record["generation"] for item in expected.custody), default=0)
        != current.maximum_generation
    ):
        raise AuthorizationCeremonyConflict
    for field in (
        "operations",
        "approvals",
        "effects",
        "custody",
        "callbacks",
        "validations",
        "quarantines",
        "disconnects",
    ):
        if any(item not in getattr(expected, field) for item in getattr(current, field)):
            raise AuthorizationCeremonyConflict
