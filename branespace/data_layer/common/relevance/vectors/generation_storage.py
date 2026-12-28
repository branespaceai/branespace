"""Projection generation progress under the adapter's own writer and savepoint."""

from branespace.data_layer.common.relevance.vectors.artifact_operations import (
    batch_inputs,
    require_inheritance,
)
from branespace.data_layer.common.relevance.vectors.generation_records import (
    record_values,
    require_batch_outputs,
    require_change,
    require_retirement,
)
from branespace.kernel.ports.relevance.projection_generations import ProjectionGenerationError


class ProjectionGenerationStorage:
    """The selected store owns all SQL, artifacts and transaction boundaries."""

    def __init__(
        self, connection, transactions, *, coordination, journal, vectors, require_readable
    ):
        self._connection, self._transactions = connection, transactions
        self._coordination, self._journal = coordination, journal
        self._require_readable = require_readable
        self._vectors, self._artifacts = vectors, vectors._artifacts

    def _inheritance_membership(self, job_id, base, operation, vector_space):
        parent = self._coordination.get(job_id)
        publication = self._get(job_id)
        journal = self._journal.get(job_id=job_id, operation_id=operation.operation_id)
        require_inheritance(
            parent=parent,
            operation=operation,
            base=base,
            vector_space=vector_space,
            publication=publication,
            base_parent=self._coordination.get(base.job_id),
            base_publication=self._get(base.job_id),
            journal=journal,
        )
        generation = self._artifacts.ensure(parent)
        base_membership = self._artifacts.generation(base.job_id)
        return generation, base_membership

    def _complete_batch(self, job_id, operation, message_sources, record_sources, tombstones):
        parent = self._coordination.get(job_id)
        journal = self._journal.get(job_id=job_id, operation_id=operation.operation_id)
        family, positive, negative, inputs = batch_inputs(
            parent=parent,
            operation=operation,
            journal=journal,
            message_sources=message_sources,
            record_sources=record_sources,
            tombstones=tombstones,
        )
        generation = self._artifacts.ensure(parent)
        if generation["published_epoch"] is not None:
            raise ProjectionGenerationError("Published vector generation is not writable.")
        existing = self._row(self._BATCH_INPUT, (job_id, operation.operation_id))
        if existing is not None:
            if existing["input_digest"] != inputs:
                raise ProjectionGenerationError("Vector completion inputs conflict.")
            return
        keys = tuple((source, facet) for source, _, facet, _ in positive)
        if keys:
            rows = self._batch_outputs(job_id, keys)
            require_batch_outputs(rows, operation, positive)
        self._require_current_sources(parent, family, positive, negative)
        if negative:
            self._stage_tombstones(parent, family, negative)
        self._execute(self._INSERT_COMPLETION, (job_id, operation.operation_id, inputs))

    def _save_generation(self, record, previous):
        if self.get_retirement(job_id=record.job_id) is not None:
            raise ProjectionGenerationError("Retired generation cannot be changed.")
        existing = self._get(record.job_id)
        if existing == record:
            return existing
        if existing != previous:
            raise ProjectionGenerationError("Projection generation compare-and-set failed.")
        parent = self._coordination.get(record.job_id)
        journal = self._journal.get(job_id=record.job_id, operation_id=record.last_operation_id)
        base, base_parent = None, None
        if previous is None and record.base_job_id is not None:
            base = self._get(record.base_job_id)
            base_parent = self._coordination.get(record.base_job_id)
        require_change(
            record, previous, parent=parent, journal=journal, base=base, base_parent=base_parent
        )
        self._artifacts.ensure(parent)
        if (
            record.base_inheritance_complete
            and self._row(self._BASE_RECEIPT, (record.job_id, parent.base_generation.digest))
            is None
        ):
            raise ProjectionGenerationError("Logical base inheritance is incomplete.")
        if (
            previous is not None
            and record.state.value != "abandoned"
            and journal.operation.operation_kind.value == "apply"
            and self._row(self._BATCH_RECEIPT, (record.job_id, journal.operation.operation_id))
            is None
        ):
            raise ProjectionGenerationError("Vector batch completion is unavailable.")
        values = record_values(record)
        if previous is None:
            changed = self._insert_generation(values)
        else:
            changed = self._execute(
                self._UPDATE_GENERATION,
                (*values[3:], record.job_id, previous.revision, previous.state.value),
            )
        if changed != 1:
            raise ProjectionGenerationError("Projection generation compare-and-set failed.")
        return record

    def _retire_generation(self, record):
        existing = self.get_retirement(job_id=record.job_id)
        if existing is not None:
            if existing != record:
                raise ProjectionGenerationError("Projection retirement request conflicts.")
            return existing
        previous = self._get(record.job_id)
        retired = require_retirement(
            record, parent=self._coordination.get(record.job_id), generation=previous
        )
        self._execute(self._INSERT_RETIREMENT, (record.job_id, record.request_digest))
        if retired is not None:
            changed = self._execute(
                self._ABANDON_GENERATION,
                (retired.revision, record.job_id, previous.revision, previous.state.value),
            )
            if changed != 1:
                raise ProjectionGenerationError("Projection retirement compare-and-set failed.")
        # Native children follow their canonical FKs. Keep source objects and journal evidence.
        self._artifacts.retire(record.job_id)
        return record
