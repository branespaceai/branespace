"""Operation record encoding and custody checks; no SQL or effect dispatch."""

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperation,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionJournalError,
    ProjectionOperationRecord,
    ProjectionOperationState,
    require_journal_identity,
)

OPERATION_COLUMNS = (
    "operation_id",
    "job_id",
    "operation_digest",
    "operation_kind",
    "opening_acquisition_generation",
    "opening_checkpoint_revision",
    "opening_target_revision",
    "target_corpus_revision",
    "from_revision",
    "through_revision",
    "batch_digest",
    "opened_at",
)
STATE_COLUMNS = (
    "execute_request_digest",
    "recovery_request_digest",
    "state",
    "embedding_was_dispatched",
    "revision",
    "response_payload",
)
COLUMNS = (*OPERATION_COLUMNS, *STATE_COLUMNS)


def require_change(record, previous, parent):
    if type(record) is not ProjectionOperationRecord or (
        previous is not None and type(previous) is not ProjectionOperationRecord
    ):
        raise ProjectionJournalError("Projection journal update is invalid.")
    if (
        parent is None
        or parent.job_id != record.job_id
        or parent.inflight_operation != record.operation
    ):
        raise ProjectionJournalError("The exact Core operation is unavailable.")
    recovery = record.state in {
        ProjectionOperationState.ABORTED,
        ProjectionOperationState.EFFECT_UNRESOLVED,
    }
    if parent.lifecycle_state is not RelevanceHostProjectionLifecycleState.ACTIVE and not (
        recovery and parent.lifecycle_state is RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
    ):
        raise ProjectionJournalError("Projection operation lifecycle does not permit this write.")
    if previous is None:
        if (
            record.revision != 0
            or record.embedding_was_dispatched
            or record.state
            not in {
                ProjectionOperationState.RESERVED,
                ProjectionOperationState.ABORTED,
                ProjectionOperationState.EFFECT_UNRESOLVED,
            }
        ):
            raise ProjectionJournalError(
                "Projection journal must start with reservation or recovery."
            )
        return
    allowed = {
        ProjectionOperationState.RESERVED: {
            ProjectionOperationState.EMBEDDING_DISPATCHED,
            ProjectionOperationState.COMPLETED,
            ProjectionOperationState.ABORTED,
            ProjectionOperationState.EFFECT_UNRESOLVED,
        },
        ProjectionOperationState.EMBEDDING_DISPATCHED: {
            ProjectionOperationState.ABORTED,
            ProjectionOperationState.COMPLETED,
            ProjectionOperationState.EFFECT_UNRESOLVED,
        },
    }
    if (
        record.job_id != previous.job_id
        or record.operation != previous.operation
        or record.execute_request_digest != previous.execute_request_digest
        or record.revision != previous.revision + 1
        or record.state not in allowed.get(previous.state, ())
        or (
            record.state is not ProjectionOperationState.EMBEDDING_DISPATCHED
            and record.embedding_was_dispatched != previous.embedding_was_dispatched
        )
    ):
        raise ProjectionJournalError("Projection journal transition conflicts.")


def record_values(record):
    operation = record.operation
    return (
        operation.operation_id,
        record.job_id,
        operation.digest,
        operation.operation_kind.value,
        operation.opening_acquisition_generation,
        operation.opening_checkpoint_revision,
        operation.opening_target_revision,
        operation.target_corpus_revision,
        operation.from_revision,
        operation.through_revision,
        operation.batch_digest,
        operation.opened_at,
        record.execute_request_digest,
        record.recovery_request_digest,
        record.state.value,
        int(record.embedding_was_dispatched),
        record.revision,
        None if record.response_utf8 is None else record.response_utf8.decode("utf-8"),
    )


def record_from_row(row, parent):
    if (
        parent is None
        or row["job_id"] != parent.job_id
        or row["embedding_was_dispatched"] not in (0, 1)
    ):
        raise ProjectionJournalError("Projection journal parent differs.")
    operation = RelevanceHostProjectionOperation(
        **{
            name: row[name]
            for name in OPERATION_COLUMNS
            if name not in {"job_id", "operation_digest"}
        },
        target_generation_digest=parent.target_generation_digest,
        base_generation_digest=None
        if parent.base_generation is None
        else parent.base_generation.digest,
    )
    if operation.digest != row["operation_digest"]:
        raise ProjectionJournalError("Stored projection operation differs.")
    return ProjectionOperationRecord(
        job_id=row["job_id"],
        operation=operation,
        execute_request_digest=row["execute_request_digest"],
        recovery_request_digest=row["recovery_request_digest"],
        state=ProjectionOperationState(row["state"]),
        embedding_was_dispatched=bool(row["embedding_was_dispatched"]),
        revision=row["revision"],
        response_utf8=None
        if row["response_payload"] is None
        else row["response_payload"].encode("utf-8"),
    )


def require_page(job_id, after_operation_id, limit):
    require_journal_identity(job_id)
    if after_operation_id is not None:
        require_journal_identity(after_operation_id)
    if type(limit) is not int or not 1 <= limit <= 64:
        raise ProjectionJournalError("Projection journal page bound is invalid.")
