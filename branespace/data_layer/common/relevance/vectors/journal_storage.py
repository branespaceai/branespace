"""Operation journal custody shared by the five native projection stores.

The selected adapter supplies its statements and owns the savepoint.
"""

from branespace.data_layer.common.relevance.vectors.commands import projection_write
from branespace.data_layer.common.relevance.vectors.journal_records import (
    record_from_row,
    record_values,
    require_change,
    require_page,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionJournalError,
    ProjectionOperationRecord,
    ProjectionOperationState,
    require_journal_identity,
)


def save(self, *, record, previous, scope):
    self._transactions.require_active_for_connection(scope, connection=self._connection)
    if type(record) is not ProjectionOperationRecord:
        raise ProjectionJournalError("Projection journal record is invalid.")
    with projection_write(self, scope), self._atomic():
        if self._row(self._retirement_sql, (record.job_id,)) is not None:
            raise ProjectionJournalError("Retired generation journal is immutable.")
        parent = self._coordination.get(record.job_id)
        existing = self._get(parent, record.job_id, record.operation.operation_id)
        # Replaying dispatch must not authorize a second embedding call.
        if existing == record and record.state is not ProjectionOperationState.EMBEDDING_DISPATCHED:
            return existing
        require_change(record, previous, parent)
        if existing != previous:
            raise ProjectionJournalError("Projection journal compare-and-set failed.")
        values = record_values(record)
        if previous is None:
            changed = self._execute(self._insert_sql, values, response_index=17)
        else:
            changed = self._execute(
                self._update_sql,
                (
                    *values[12:],
                    record.operation.operation_id,
                    record.job_id,
                    previous.revision,
                    previous.state.value,
                ),
                response_index=5,
            )
        if changed != 1:
            raise ProjectionJournalError("Projection journal compare-and-set failed.")
    return record


def _get(self, parent, job_id, operation_id):
    value = self._row(self._get_sql, (job_id, operation_id))
    return None if value is None else record_from_row(value, parent)


def get(self, *, job_id, operation_id):
    self._require_readable()
    require_journal_identity(job_id)
    require_journal_identity(operation_id)
    parent = self._coordination.get(job_id)
    return self._get(parent, job_id, operation_id)


def list_page(self, *, job_id, after_operation_id=None, limit=64):
    self._require_readable()
    require_page(job_id, after_operation_id, limit)
    parent = self._coordination.get(job_id)
    comparison = ">=" if after_operation_id is None else ">"
    values = self._rows(
        self._page_sql.format(comparison=comparison),
        (job_id, after_operation_id or "00000000-0000-0000-0000-000000000000", limit),
    )
    return tuple(record_from_row(value, parent) for value in values)
