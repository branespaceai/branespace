"""Complete candidate validation and publication under the owning authorization lease."""

from __future__ import annotations

import time

from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
    current_projection,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
    _LIFECYCLE,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_OBSERVED,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.publications import (
    CANDIDATE_VALIDATED,
    QUARANTINE_RECORDED,
    QUARANTINE_SCHEMA_ID,
    candidate_parents,
    publication_events,
    quarantine_event,
    validation_event,
)
from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    POINTER_SCHEMA_ID,
    OAuthCredentialBundleMetadata,
    OAuthCredentialValidation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    OAuthRefreshValidation,
    maintenance_scope,
    refresh_grant_key,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    operation_authority,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    effect_event,
    trace_record,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_SETTLED_EVENT,
    OAuthOperationSnapshot,
    operation_settled_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)


def validate_candidate(journal, *, scope, expected_operation, candidate, require_evidence):
    if not current_projection(journal).accepts_evidence(require_evidence, "candidate"):
        raise AuthorizationCeremonyConflict
    if not callable(require_evidence) and (
        type(candidate) is not OAuthCredentialBundleMetadata
        or type(expected_operation) is not OAuthOperationSnapshot
    ):
        # Closed evidence must not turn duck-typed input properties into an
        # unguarded participant before the later equality comparison.
        raise AuthorizationCeremonyConflict
    with journal._mutation(scope):
        current = journal.get_current_operation(expected_operation.record.payload["operation_id"])
        validation = _prepare_validation(
            journal,
            scope,
            current,
            expected_operation,
            candidate,
            require_evidence,
            custody=current.custody if current is not None else (),
        )
        journal._append(CANDIDATE_VALIDATED, validation_event(validation))
        result = journal.get_current_operation(expected_operation.record.payload["operation_id"])
        return next(value for value in result.validations if value.digest == validation.digest)


def _prepare_validation(
    journal, scope, current, operation, candidate, require_evidence, *, custody
):
    """Validate intent; the closed command may supply its planned custody state."""
    if (
        current is None
        or operation not in current.operations
        or current.lease.operation_id != operation.record.payload["operation_id"]
        or current.lease.unresolved
    ):
        raise AuthorizationCeremonyConflict
    approval = operation_authority(current.approvals, operation, current.binding)
    journal._require_live(scope, operation.record, approval)
    validation_type = (
        OAuthRefreshValidation if operation.state.kind == "refresh" else OAuthCredentialValidation
    )
    validation = validation_type.from_parents(
        candidate=candidate,
        observed_at_epoch_ms=time.time_ns() // 1_000_000,
        **candidate_parents(
            operation=operation,
            approval=approval,
            effects=current.effects,
            custody=custody,
            lifecycle=current.lifecycle,
            pointer=current.pointer,
            binding=current.binding,
        ),
    )
    if (
        current_projection(journal).run_candidate_evidence(scope, require_evidence, validation)
        is not None
    ):
        raise AuthorizationCeremonyConflict
    journal._require_live(scope, operation.record, approval)
    return validation


def publish_candidate(journal, *, scope, validation, require_evidence, require_recovery=None):
    if type(validation) not in (
        OAuthCredentialValidation,
        OAuthRefreshValidation,
    ) or not current_projection(journal).accepts_evidence(require_evidence, "candidate"):
        raise AuthorizationCeremonyConflict
    with journal._mutation(scope):
        current = journal.get_current_operation(validation.payload["operation_id"])
        records, operation, approval = _prepare_publication(
            journal, scope, current, validation, require_evidence, require_recovery
        )
        for kind, payload in records:
            journal._append(kind, payload)
        if (
            operation.state.kind != "refresh"
            and approval.payload["parents"]["allow_refresh"]
            and validation.payload["candidate_metadata"]["refresh_available"]
        ):
            published = journal.get_current(current.authorization_id)
            authority = maintenance_scope(binding=published.binding, approval=approval)
            ScopedPermissionGrantService(
                grants=journal._scoped_grants(),
                events=journal._events,
                transactions=journal._transactions,
            ).grant_in_current_transaction(
                scope=scope,
                **refresh_grant_key(authority),
                authority_scope=authority,
                actor_id="local.node.operator",
            )
            # This grant is part of the fixed publication transition, after its
            # canonical custody writes. A surrounding phase must distinguish it
            # from unrelated application or participant writes.
            journal._transactions.accept_phase_owned_writes(scope)
        return journal.get_current(current.authorization_id)


def _prepare_publication(
    journal, scope, current, validation, require_evidence, require_recovery=None
):
    """Validate publication intent without inventing any canonical event."""
    if (
        current is None
        or validation not in current.validations
        or validation.payload["expected_credential_revision"]
        != (0 if current.pointer is None else current.pointer["bundle_revision"])
        or current.lease.unresolved
        or current.lease.operation_id != validation.payload["operation_id"]
    ):
        raise AuthorizationCeremonyConflict
    operation = next(
        o
        for o in current.operations
        if o.record.payload["operation_id"] == current.lease.operation_id
    )
    approval = operation_authority(current.approvals, operation, current.binding)
    parents = candidate_parents(
        operation=operation,
        approval=approval,
        effects=current.effects,
        custody=current.custody,
        lifecycle=current.lifecycle,
        pointer=current.pointer,
        binding=current.binding,
    )
    validation.require_parents(**parents)

    def require_current():
        if require_recovery is None:
            journal._require_live(scope, operation.record, approval)
        else:
            if (
                not callable(require_recovery)
                or journal._run_callback(scope, require_recovery, current, operation, scope)
                is not None
            ):
                raise AuthorizationCeremonyConflict
            journal._require_current_parents(scope, operation.record, approval)

    require_current()
    if (
        time.time_ns() // 1_000_000
        >= validation.payload["candidate_metadata"]["expires_at_epoch_ms"]
        or current_projection(journal).run_candidate_evidence(scope, require_evidence, validation)
        is not None
    ):
        raise AuthorizationCeremonyConflict
    require_current()
    records = publication_events(
        validation=validation,
        operation=operation,
        approval=approval,
        prior_binding=current.binding,
        prior_pointer=current.pointer,
        binding_revision=current.binding_revision,
        pointer_revision=current.pointer_revision,
    )
    pointer = records[-1][1]["pointer_record"]
    if current.pointer is not None:
        previous = next(c for c in current.custody if c.state.status == "current")
        replacement = previous.state.observe(
            expected=previous.state, successor="superseded_unretired"
        )
        records += (
            (
                CUSTODY_OBSERVED,
                {
                    **previous.record,
                    "operation_id": operation.record.payload["operation_id"],
                    "lease_generation": current.lease.generation,
                    "revision": replacement.revision,
                    "expected_revision": previous.state.revision,
                    "from_status": previous.state.status,
                    "to_status": replacement.status,
                    "evidence_digest": value_digest(POINTER_SCHEMA_ID, pointer),
                },
            ),
        )
    item = parents["custody"]
    state = item.state.observe(expected=item.state, successor="current")
    records += (
        (
            CUSTODY_OBSERVED,
            {
                **item.record,
                "revision": state.revision,
                "expected_revision": item.state.revision,
                "from_status": item.state.status,
                "to_status": "current",
                "evidence_digest": validation.digest,
            },
        ),
    )
    return records, operation, approval


def settle_published(journal, *, scope, expected_operation):
    with journal._mutation(scope):
        current = journal.get_current_operation(expected_operation.record.payload["operation_id"])
        if (
            current is None
            or expected_operation not in current.operations
            or current.lease.operation_id != expected_operation.record.payload["operation_id"]
            or current.lease.unresolved
        ):
            raise AuthorizationCeremonyConflict
        journal._require_published(current, expected_operation)
        evidence = value_digest(POINTER_SCHEMA_ID, current.pointer)
        journal._append(
            OPERATION_SETTLED_EVENT,
            operation_settled_event(
                expected_operation,
                outcome="succeeded",
                diagnostic_code="completed",
                evidence_digest=evidence,
            ),
        )
        successor = current.lifecycle.settle(expected=current.lifecycle, outcome="succeeded")
        journal._append(
            _LIFECYCLE,
            journal._lifecycle_event(current, expected_operation, successor, "completed"),
        )
        return journal.get_current(current.authorization_id)


def record_exchange_failure(
    journal,
    *,
    scope,
    expected_operation,
    candidate,
    diagnostic_code,
    protocol_error_code=None,
    require_evidence,
):
    if not callable(require_evidence):
        raise AuthorizationCeremonyConflict
    with journal._mutation(scope):
        current = journal.get_current_operation(expected_operation.record.payload["operation_id"])
        if (
            current is None
            or expected_operation not in current.operations
            or (
                current.pointer is not None
                and any(
                    v.payload["operation_id"] == expected_operation.record.payload["operation_id"]
                    and v.digest == current.pointer["validation_fact_digest"]
                    for v in current.validations
                )
            )
            or current.lease.unresolved
            or current.lease.operation_id != expected_operation.record.payload["operation_id"]
        ):
            raise AuthorizationCeremonyConflict
        approval = operation_authority(current.approvals, expected_operation, current.binding)
        parents = candidate_parents(
            operation=expected_operation,
            approval=approval,
            effects=current.effects,
            custody=current.custody,
            lifecycle=current.lifecycle,
            pointer=current.pointer,
            binding=current.binding,
        )
        effect, item = parents["effect"], parents["custody"]
        if not effect.state.dispatched:
            raise AuthorizationCeremonyConflict
        if effect.state.stage != "traced":
            kind, value = effect_event(
                effect.record,
                effect,
                trace=trace_record(effect, diagnostic_code="token_provider_failed"),
            )
            journal._append(kind, value)
            current = journal.get_current(current.authorization_id)
            effect = next(e for e in current.effects if e.record == effect.record)
        if diagnostic_code not in ("exchange_outcome_unknown", "refresh_outcome_unknown"):
            journal._require_live(scope, expected_operation.record, approval)
        value = quarantine_event(
            operation=expected_operation,
            approval=approval,
            effect=effect,
            custody=item,
            candidate=candidate,
            diagnostic_code=diagnostic_code,
            protocol_error_code=protocol_error_code,
            binding=current.binding,
            pointer=current.pointer,
        )
        if journal._run_callback(scope, require_evidence, value, scope) is not None:
            raise AuthorizationCeremonyConflict
        evidence = value_digest(QUARANTINE_SCHEMA_ID, value)
        journal._append(QUARANTINE_RECORDED, value)
        state = item.state.observe(expected=item.state, successor="quarantined")
        journal._append(
            CUSTODY_OBSERVED,
            {
                **item.record,
                "revision": state.revision,
                "expected_revision": item.state.revision,
                "from_status": item.state.status,
                "to_status": "quarantined",
                "evidence_digest": evidence,
            },
        )
        journal._append(
            OPERATION_SETTLED_EVENT,
            operation_settled_event(
                expected_operation,
                outcome=value["outcome"],
                diagnostic_code=diagnostic_code,
                evidence_digest=evidence,
            ),
        )
        successor = current.lifecycle.settle(expected=current.lifecycle, outcome=value["outcome"])
        journal._append(
            _LIFECYCLE,
            journal._lifecycle_event(current, expected_operation, successor, diagnostic_code),
        )
        return journal.get_current(current.authorization_id)
