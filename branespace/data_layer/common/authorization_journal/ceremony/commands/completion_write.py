"""Closed refresh candidate and publication commands with real event set writes."""

from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
    _LIFECYCLE,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    CUSTODY_OBSERVED,
    _check_observation,
    _prepare_observation,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.publications import (
    CANDIDATE_VALIDATED,
    validation_event,
)
from branespace.data_layer.common.authorization_journal.phase.closed import closed_phase
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    POINTER_SCHEMA_ID,
    OAuthCredentialBundleMetadata,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    OAuthRefreshValidation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_SETTLED_EVENT,
    operation_settled_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)

from .ceremony_credentials import _prepare_publication, _prepare_validation
from .fixed_writes import append_candidate, append_publication


def _require_closed(journal, scope):
    owner = journal._projection
    if not closed_phase(owner._observed_phase) or not owner._depth:
        raise AuthorizationCeremonyUnavailable
    owner._require_observed_scope()
    owner._observed_phase.require_scope(scope)
    return owner


def validate_refresh_candidate(
    journal, *, scope, current, operation, expected, metadata, evidence_digest, observed
):
    owner = _require_closed(journal, scope)
    if type(metadata) is not OAuthCredentialBundleMetadata or operation.state.kind != "refresh":
        raise AuthorizationCeremonyConflict
    with journal._mutation(scope):
        proof = observed.custody_evidence(expected, "written", evidence_digest)
        _check_observation(journal, scope, expected, "written", evidence_digest, proof)
        _, custody_payload, written = _prepare_observation(
            journal,
            scope,
            expected,
            "written",
            operation.record.payload["operation_id"],
            evidence_digest,
            proof,
        )
        # This is a planned domain state, not an invented event or durable fact.
        # The two actual returned events must independently pass normal replay.
        custody = tuple(written if item is expected else item for item in current.custody)
        validation = _prepare_validation(
            journal,
            scope,
            current,
            operation,
            metadata,
            observed.candidate_evidence(metadata, evidence_digest),
            custody=custody,
        )
        if type(validation) is not OAuthRefreshValidation:
            raise AuthorizationCeremonyConflict
        append_candidate(
            owner,
            (
                (CUSTODY_OBSERVED, custody_payload),
                (CANDIDATE_VALIDATED, validation_event(validation)),
            ),
        )
        result = journal.get_current_operation(operation.record.payload["operation_id"])
        return next(value for value in result.validations if value.digest == validation.digest)


def publish_refresh_candidate(
    journal, *, scope, current, operation, validation, metadata, evidence_digest, observed
):
    owner = _require_closed(journal, scope)
    if (
        type(validation) is not OAuthRefreshValidation
        or type(metadata) is not OAuthCredentialBundleMetadata
        or operation.state.kind != "refresh"
    ):
        raise AuthorizationCeremonyConflict
    with journal._mutation(scope):
        records, prepared, _ = _prepare_publication(
            journal,
            scope,
            current,
            validation,
            observed.candidate_evidence(metadata, evidence_digest),
        )
        if prepared != operation or operation not in current.operations:
            raise AuthorizationCeremonyConflict
        pointer = records[0][1]["pointer_record"]
        successor = current.lifecycle.settle(expected=current.lifecycle, outcome="succeeded")
        records += (
            (
                OPERATION_SETTLED_EVENT,
                operation_settled_event(
                    operation,
                    outcome="succeeded",
                    diagnostic_code="completed",
                    evidence_digest=value_digest(POINTER_SCHEMA_ID, pointer),
                ),
            ),
            (_LIFECYCLE, journal._lifecycle_event(current, operation, successor, "completed")),
        )
        # Normal replay calls the existing _require_published predicate after
        # applying the actual publication/custody events and before settlement.
        append_publication(owner, records)
        return journal.get_current(current.authorization_id)


def update_publication_custody(owner, changes):
    """One exact two-row CAS; a partial match rolls back the complete command."""
    if not closed_phase(owner._observed_phase) or len(changes) != 2:
        raise AuthorizationCeremonyUnavailable
    columns = schema.COLUMNS[schema.CUSTODY]
    if (
        any(old is None or old["custody_id"] != new["custody_id"] for old, new in changes)
        or len({old["custody_id"] for old, _ in changes}) != 2
        or len({row["authorization_id"] for pair in changes for row in pair}) != 1
        or {(old["status"], new["status"]) for old, new in changes}
        != {("current", "superseded_unretired"), ("written", "current")}
    ):
        raise AuthorizationCeremonyUnavailable
    parameters, predicates = {}, []
    for index, (old, new) in enumerate(changes):
        expected = []
        for column in columns:
            parameters[f"new{index}_{column}"] = new[column]
            if old[column] is None:
                expected.append(column + " IS NULL")
            else:
                name = f"old{index}_{column}"
                parameters[name] = old[column]
                expected.append(column + "=" + owner._bind(name))
        predicates.append("(" + " AND ".join(expected) + ")")
    assignments = ",".join(
        column
        + "=CASE WHEN custody_id="
        + owner._bind("old0_custody_id")
        + " THEN "
        + owner._bind("new0_" + column)
        + " ELSE "
        + owner._bind("new1_" + column)
        + " END"
        for column in columns
    )
    if (
        owner._write(
            "UPDATE "
            + schema.CUSTODY
            + " SET "
            + assignments
            + " WHERE "
            + " OR ".join(predicates),
            parameters,
        )
        != 2
    ):
        raise AuthorizationCeremonyConflict
