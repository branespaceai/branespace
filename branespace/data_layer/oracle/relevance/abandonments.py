"""Append-only projection of explicit, provider-confirmed index retirement."""

from oracledb import Connection

from branespace.data_layer.oracle.database.snapshots import authority_snapshot
from branespace.data_layer.oracle.database.statements import execute as native_execute
from branespace.data_layer.oracle.database.statements import numbered_bindings as native_bindings
from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

ABANDONED = "kernel.relevance.projection.abandoned"
SOURCE = "kernel.relevance.projection_maintenance"


def read_abandonment(
    connection: Connection, record: RelevanceHostProjectionCoordinationRecord, *, transactions
) -> Event | None:
    with authority_snapshot(connection, transactions):
        row = native_row(
            connection,
            (
                "SELECT event_id, request_digest, provider_receipt_digest, "
                "provider_runtime_artifact_digest FROM relevance_host_projection_abandonments WHERE "
                "job_id = :1"
            ),
            native_bindings((record.job_id,)),
            clob_parameters=(),
        )
        if row is None:
            return None
        event = OracleEventStore(connection, transactions).get_event(row["event_id"])
        claim_id = None if event is None else event.payload.get("automatic_recovery_claim_id")
        claim = promotion = None
        if claim_id is not None:
            from branespace.data_layer.common.relevance.commands.automatic_recovery import (
                require_automatic_recovery_claim,
            )

            from .projections import OracleRelevanceHostProjectionCoordinationStore

            claim, promotion = require_automatic_recovery_claim(
                OracleRelevanceHostProjectionCoordinationStore(
                    connection, transactions=transactions
                ),
                dialect="oracle",
                record=record,
                claim_id=claim_id,
                include_promotion=True,
            )
        return abandonment_from_rows(row, event, record, claim, promotion)


def abandonment_from_rows(row, event, record, automatic_claim=None, promotion_proof=None):
    if row is None:
        if event is not None:
            raise ValueError("index retirement projection is unavailable")
        return None
    if (
        event is None
        or event.event_type != ABANDONED
        or event.source != SOURCE
        or (record.inflight_operation is None)
        or (event.payload["job_id"] != record.job_id)
        or (event.payload["authorization_digest"] != record.authorization_digest)
        or (event.payload["operation_digest"] != record.inflight_operation.digest)
        or (event.payload["target_generation_digest"] != record.target_generation_digest)
        or (
            tuple(
                event.payload[key]
                for key in (
                    "request_digest",
                    "provider_receipt_digest",
                    "provider_runtime_artifact_digest",
                )
            )
            != tuple(
                row[key]
                for key in (
                    "request_digest",
                    "provider_receipt_digest",
                    "provider_runtime_artifact_digest",
                )
            )
        )
    ):
        raise ValueError("index retirement proof is unavailable")
    from branespace.data_layer.common.relevance.commands.automatic_recovery import (
        validate_abandonment_claim,
    )

    validate_abandonment_claim(event, record, automatic_claim, promotion_proof)
    return event


def append_abandonment(
    connection: Connection,
    *,
    transactions: OracleUnitOfWork,
    scope: TransactionScope,
    record: RelevanceHostProjectionCoordinationRecord,
    failure_id: str,
    failure_revision: int,
    request_digest: str,
    provider_receipt_digest: str,
    provider_runtime_artifact_digest: str,
    automatic_recovery_claim_id: str | None = None,
) -> Event:
    from .projections import OracleRelevanceHostProjectionCoordinationStore

    transactions.require_active_for_connection(scope, connection=connection)
    if (
        record.lifecycle_state is not RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
        or record.inflight_operation is None
        or OracleRelevanceHostProjectionCoordinationStore(
            connection, transactions=transactions
        ).get(record.job_id)
        != record
    ):
        raise ValueError("index retirement target changed")
    if automatic_recovery_claim_id is not None:
        from branespace.data_layer.common.relevance.commands.automatic_recovery import (
            require_automatic_recovery_claim,
        )

        require_automatic_recovery_claim(
            OracleRelevanceHostProjectionCoordinationStore(connection, transactions=transactions),
            dialect="oracle",
            record=record,
            claim_id=automatic_recovery_claim_id,
        )
    previous = read_abandonment(connection, record, transactions=transactions)
    if previous is not None:
        return previous
    event = OracleEventStore(connection, transactions).append(
        event_type=ABANDONED,
        actor_id=(
            "kernel.operational.operator"
            if automatic_recovery_claim_id is None
            else "kernel.relevance.projection_maintenance.automatic"
        ),
        source=SOURCE,
        payload={
            "schema_version": 1,
            "job_id": record.job_id,
            "authorization_digest": record.authorization_digest,
            "operation_id": record.inflight_operation.operation_id,
            "operation_digest": record.inflight_operation.digest,
            "target_generation_digest": record.target_generation_digest,
            "failure_id": failure_id,
            "failure_revision": failure_revision,
            "request_digest": request_digest,
            "provider_receipt_digest": provider_receipt_digest,
            "provider_runtime_artifact_digest": provider_runtime_artifact_digest,
            "previous_effect_outcome": "outcome_unknown",
            **(
                {}
                if automatic_recovery_claim_id is None
                else {"automatic_recovery_claim_id": automatic_recovery_claim_id}
            ),
        },
    )
    native_execute(
        connection,
        (
            "INSERT INTO relevance_host_projection_abandonments (job_id, event_id, "
            "request_digest, provider_receipt_digest, provider_runtime_artifact_digest) VALUES "
            "(:1, :2, :3, :4, :5)"
        ),
        native_bindings(
            (
                record.job_id,
                event.id,
                request_digest,
                provider_receipt_digest,
                provider_runtime_artifact_digest,
            )
        ),
        clob_parameters=(),
    )
    return event
