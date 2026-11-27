"""One maintenance attempt under the existing authorization writer and exact scoped grant."""

from datetime import datetime

from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
    _LIFECYCLE,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_RESERVED,
    custody_id,
)
from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    OAuthRefreshEffect,
    maintenance_scope,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    operation_authority,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_RESERVED_EVENT,
    effect_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_RESERVED_EVENT,
    OPERATION_SETTLED_EVENT,
    OPERATION_STAGED_EVENT,
    operation_reserved_event,
    operation_settled_event,
    operation_staged_event,
    replay_operation_event,
)


def reserve_refresh(journal, *, scope, expected, operation, invocation, require_current):
    if type(invocation) is not OAuthRefreshEffect or not callable(require_current):
        raise AuthorizationCeremonyConflict
    with journal._mutation(scope):
        current = journal.get_current(operation.payload["authorization_id"])
        journal._require_expected_current(current, expected)
        if current.binding is None or current.pointer is None:
            raise AuthorizationCeremonyConflict
        journal._require_slot(operation, current)
        active = replay_operation_event(
            None, OPERATION_RESERVED_EVENT, operation_reserved_event(operation)
        )
        staged_payload = operation_staged_event(
            active,
            successor="refreshing",
            commitment_digest=operation.payload["request_commitment_digest"],
        )
        staged = replay_operation_event(active, OPERATION_STAGED_EVENT, staged_payload)
        approval = operation_authority(current.approvals, staged, current.binding)
        invocation.require_parents(
            operation=staged, approval=approval, binding=current.binding, pointer=current.pointer
        )
        journal._require_live(scope, operation, approval)
        journal._require_refresh_grant(
            authority=invocation.payload["authority_scope"],
            revision=invocation.payload["grant_event_revision"],
        )
        if (
            journal._run_callback(scope, require_current, invocation, staged, approval, scope)
            is not None
        ):
            raise AuthorizationCeremonyConflict
        successor = current.lifecycle.begin_refresh(expected=current.lifecycle)
        records = (
            (OPERATION_RESERVED_EVENT, operation_reserved_event(operation)),
            (OPERATION_STAGED_EVENT, staged_payload),
            (_LIFECYCLE, journal._lifecycle_event(current, staged, successor)),
            (EFFECT_RESERVED_EVENT, effect_event(invocation)[1]),
            (CUSTODY_RESERVED, refresh_custody_record(staged, current.binding)),
        )
        from branespace.data_layer.common.authorization_journal.phase.closed import closed_phase

        if closed_phase(journal._transactions._storage_phase):
            from .fixed_writes import append_reservation

            append_reservation(journal._projection, records)
        else:
            for kind, payload in records:
                journal._append(kind, payload)
        return journal.get_current(current.authorization_id)


def refresh_custody_record(operation, binding):
    o, generation = operation.record.payload, binding["generation"]
    return {
        "schema_version": 1,
        "subject_id": custody_id(
            o["authorization_id"], generation, "credential", o["lease_generation"]
        ),
        "revision": 1,
        "expected_revision": 0,
        **{k: o[k] for k in ("authorization_id", "operation_id", "lease_generation")},
        "generation": generation,
        "bundle_kind": "credential",
        "bundle_revision": o["lease_generation"],
    }


def require_refresh_effect(journal, invocation, current, operation, approval):
    invocation.require_parents(
        operation=operation, approval=approval, binding=current.binding, pointer=current.pointer
    )
    if current.lifecycle.state != "refreshing" or (
        current.lease.operation_id != invocation.payload["operation_id"]
        or current.lease.unresolved
        or current.lease.generation != invocation.payload["lease_generation"]
    ):
        raise AuthorizationCeremonyConflict
    journal._require_refresh_grant(
        authority=maintenance_scope(binding=current.binding, approval=approval),
        revision=invocation.payload["grant_event_revision"],
    )
    candidates = [
        c for c in current.custody if c.record["operation_id"] == invocation.payload["operation_id"]
    ]
    if (
        len(candidates) != 1
        or candidates[0].record != refresh_custody_record(operation, current.binding)
        or (candidates[0].state.status not in ("reserved", "written"))
    ):
        raise AuthorizationCeremonyConflict


def cancel_refresh(journal, *, scope, expected_operation):
    from branespace.data_layer.common.authorization_journal.ceremony.commands.metadata_effects import (
        interrupt_metadata_effects,
    )

    with journal._mutation(scope):
        current = journal.get_current_operation(expected_operation.record.payload["operation_id"])
        op_id = expected_operation.record.payload["operation_id"]
        if (
            current is None
            or expected_operation not in current.operations
            or expected_operation.state.kind != "refresh"
            or expected_operation.state.stage != "refreshing"
            or current.lease.operation_id != op_id
            or current.lease.unresolved
            or any(
                e.record.payload["operation_id"] == op_id and e.state.dispatched
                for e in current.effects
            )
            or any(
                c.record["operation_id"] == op_id and c.state.status != "proven_deleted"
                for c in current.custody
            )
        ):
            raise AuthorizationCeremonyConflict
        interrupt_metadata_effects(journal, current, op_id)
        approval = operation_authority(current.approvals, expected_operation, current.binding)
        settlement = journal._append(
            OPERATION_SETTLED_EVENT,
            operation_settled_event(
                expected_operation,
                outcome="no_effect",
                diagnostic_code="interrupted_before_exchange",
                evidence_digest=journal._absence_digest(
                    expected_operation, approval, "interrupted_before_exchange"
                ),
            ),
        )
        predecessor = refresh_no_effect_target(
            current.pointer, current.validations, settlement.created_at
        )
        successor = current.lifecycle.restore_no_effect(
            expected=current.lifecycle, predecessor=predecessor
        )
        journal._append(
            _LIFECYCLE,
            journal._lifecycle_event(
                current, expected_operation, successor, "interrupted_before_exchange"
            ),
        )
        return journal.get_current(current.authorization_id)


def refresh_no_effect_target(pointer, validations, settled_at):
    """Use the committed settlement time, so replay cannot revive an expired access token."""
    candidate = next(
        v.payload["candidate_metadata"]
        for v in validations
        if v.digest == pointer["validation_fact_digest"]
    )
    timestamp = datetime.fromisoformat(settled_at)
    if timestamp.tzinfo is None:
        raise AuthorizationCeremonyConflict
    return (
        "ready"
        if int(timestamp.timestamp() * 1000) < candidate["expires_at_epoch_ms"]
        else "action_required"
    )
