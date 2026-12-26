"""Finite publication-record checks and encoding, without native SQL or effects."""

from dataclasses import replace

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind as Kind,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionBaseInheritance,
    ProjectionGenerationError,
    ProjectionGenerationRecord,
    ProjectionRetirementRecord,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionPublicationState as State,
)
from branespace.kernel.ports.relevance.projection_journal import ProjectionOperationState as Journal

COLUMNS = (
    "job_id",
    "base_job_id",
    "created_operation_id",
    "last_operation_id",
    "state",
    "indexed_through_revision",
    "inherited_state_materialized",
    "revision",
)


def inheritance_values(job_id, operation, base, base_membership):
    receipt = ProjectionBaseInheritance(
        job_id,
        operation.operation_id,
        operation.digest,
        base.digest,
        base_membership["member_count"],
    )
    expected = (
        job_id,
        operation.operation_id,
        operation.digest,
        base.digest,
        receipt.inherited_count,
    )
    return receipt, expected


def require_inheritance_replay(existing, expected, generation, base_membership):
    if (
        tuple(existing.values()) != expected
        or generation["base_epoch"] != base_membership["published_epoch"]
    ):
        raise ProjectionGenerationError("Vector base inheritance conflicts.")


def require_batch_outputs(rows, operation, positive):
    actual = {
        (
            row["source_id"],
            row["version_id"],
            row["facet_digest"],
            row["content_object_id"],
        )
        for row in rows
        if row["operation_id"] == operation.operation_id and row["payload_id"] is not None
    }
    if actual != set(positive) or len(rows) != len(positive):
        raise ProjectionGenerationError(
            "Expected vector outputs were not published by this operation."
        )


def message_sources_changed(rows, positive, negative):
    by_id = {row["source_id"]: row for row in rows}
    return any(
        source not in by_id or by_id[source]["version_id"] != version
        for source, version, _ in negative
    ) or any(
        source not in by_id
        or not by_id[source]["eligible"]
        or by_id[source]["content_object_id"] != content
        for source, _, _, content in positive
    )


def record_sources_changed(rows, positive, negative):
    by_id = {row["source_id"]: row for row in rows}
    return any(
        source not in by_id or by_id[source]["version_id"] != version
        for source, version, _ in negative
    ) or any(
        source not in by_id
        or by_id[source]["version_id"] != version
        or by_id[source]["lifecycle_state"] != "active"
        or by_id[source]["content_object_id"] != content
        for source, version, _, content in positive
    )


def require_change(record, previous, *, parent, journal, base, base_parent):
    if type(record) is not ProjectionGenerationRecord or (
        previous is not None and type(previous) is not ProjectionGenerationRecord
    ):
        raise ProjectionGenerationError("Projection generation update is invalid.")
    if (
        parent is None
        or journal is None
        or parent.job_id != record.job_id
        or journal.job_id != record.job_id
        or parent.inflight_operation != journal.operation
        or journal.operation.operation_id != record.last_operation_id
        or record.base_job_id
        != (None if parent.base_generation is None else parent.base_generation.job_id)
        or record.indexed_through_revision > journal.operation.target_corpus_revision
        or (
            parent.lifecycle_state is not Lifecycle.ACTIVE
            and not (
                record.state is State.ABANDONED
                and parent.lifecycle_state is Lifecycle.OUTCOME_UNKNOWN
            )
        )
    ):
        raise ProjectionGenerationError("Exact generation operation is unavailable.")
    if previous is None:
        if (
            record.state is not State.BUILDING
            or record.revision != 0
            or record.indexed_through_revision != 0
            or record.base_inheritance_complete
            or record.created_operation_id != record.last_operation_id
            or journal.state is not Journal.RESERVED
        ):
            raise ProjectionGenerationError("Generation must start at its exact reservation.")
        if record.base_job_id is not None and (
            base is None
            or base.state is not State.READY
            or base_parent is None
            or base_parent.lifecycle_state is not Lifecycle.PROMOTED
            or base_parent.as_promoted_base_generation() != parent.base_generation
            or base.indexed_through_revision != parent.base_generation.indexed_through_revision
        ):
            raise ProjectionGenerationError("Exact published base is unavailable.")
        return
    if (
        record.job_id != previous.job_id
        or record.base_job_id != previous.base_job_id
        or record.created_operation_id != previous.created_operation_id
        or previous.state is not State.BUILDING
        or record.revision != previous.revision + 1
        or record.indexed_through_revision < previous.indexed_through_revision
        or (previous.base_inheritance_complete and not record.base_inheritance_complete)
    ):
        raise ProjectionGenerationError("Projection generation transition conflicts.")
    if record.state is State.ABANDONED:
        if (
            journal.state is not Journal.ABORTED
            or record.indexed_through_revision != previous.indexed_through_revision
            or record.base_inheritance_complete != previous.base_inheritance_complete
        ):
            raise ProjectionGenerationError("Generation abandonment lacks its exact abort.")
        return
    if journal.state is not Journal.COMPLETED:
        raise ProjectionGenerationError("Generation progress lacks completed owner evidence.")
    expected_state = (
        State.READY if journal.operation.operation_kind is Kind.FINALIZE else State.BUILDING
    )
    if (
        record.state is not expected_state
        or record.indexed_through_revision != journal.operation.through_revision
        or (
            record.base_inheritance_complete != previous.base_inheritance_complete
            and journal.operation.operation_kind is not Kind.SEED
        )
    ):
        raise ProjectionGenerationError("Generation progress differs from its exact operation.")


def require_retirement(record, *, parent, generation):
    """Retire only an unfinished, frozen target; never rewrite effect evidence."""
    if (
        type(record) is not ProjectionRetirementRecord
        or parent is None
        or parent.job_id != record.job_id
        or parent.lifecycle_state is not Lifecycle.OUTCOME_UNKNOWN
        or parent.inflight_operation is None
        or (
            generation is not None
            and (
                generation.job_id != record.job_id
                or generation.state not in {State.BUILDING, State.READY, State.ABANDONED}
            )
        )
    ):
        raise ProjectionGenerationError("Exact frozen generation is unavailable.")
    return (
        None
        if generation is None or generation.state is State.ABANDONED
        else replace(generation, state=State.ABANDONED, revision=generation.revision + 1)
    )


def record_values(record):
    return (
        record.job_id,
        record.base_job_id,
        record.created_operation_id,
        record.last_operation_id,
        record.state.value,
        record.indexed_through_revision,
        int(record.base_inheritance_complete),
        record.revision,
    )


def record_from_row(row):
    if row is None:
        return None
    if row["inherited_state_materialized"] not in (0, 1):
        raise ProjectionGenerationError("Stored generation inheritance flag is invalid.")
    return ProjectionGenerationRecord(
        **{
            name: row[name]
            for name in COLUMNS
            if name not in {"state", "inherited_state_materialized"}
        },
        state=State(row["state"]),
        base_inheritance_complete=bool(row["inherited_state_materialized"]),
    )
