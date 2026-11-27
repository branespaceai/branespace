"""One-use preallocated Job/Run identities on the selected native writer."""

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.postgresql.extensions.runtime import (
    PostgreSQLRuntimeStore,
    _encode_payload,
    _job,
    _run,
)
from branespace.data_layer.postgresql.sequential.delegations import _require_uuid
from branespace.kernel.domain.extensions.runtime import (
    JobState,
    RunState,
    RuntimeValidationError,
    require_non_empty,
)


class PostgreSQLSequentialInitializationRuntimeStore(PostgreSQLRuntimeStore):
    def __init__(self, connection, *, transactions, scope, job_id, run_id):
        super().__init__(connection, transactions)
        self._scope = scope
        self._pinned_job_id = _require_uuid("job_id", job_id)
        self._pinned_run_id = _require_uuid("run_id", run_id)
        self._job_created = self._run_created = False

    def create_job(self, *, job_type, payload):
        self._transactions.require_active_for_connection(self._scope, connection=self._connection)
        if self._job_created:
            raise RuntimeValidationError("pinned runtime Job id was already consumed.")
        row = self._connection.execute(
            "INSERT INTO jobs (id, job_type, state, payload_json) "
            "VALUES (%s, %s, %s, %s) RETURNING *",
            (
                self._pinned_job_id,
                require_non_empty("job_type", job_type),
                JobState.QUEUED.value,
                _encode_payload(payload),
            ),
        ).fetchone()
        self._job_created = True
        return _job(row)

    def create_run(self, *, job_id):
        self._transactions.require_active_for_connection(self._scope, connection=self._connection)
        if self._run_created:
            raise RuntimeValidationError("pinned runtime Run id was already consumed.")
        if require_non_empty("job_id", job_id) != self._pinned_job_id:
            raise RuntimeValidationError("pinned runtime Run has the wrong Job id.")
        row = self._connection.execute(
            "INSERT INTO runs (id, job_id, state) VALUES (%s, %s, %s) RETURNING *",
            (self._pinned_run_id, job_id, RunState.QUEUED.value),
        ).fetchone()
        self._run_created = True
        return _run(row)


_PINNED_RUNTIME_IMPLEMENTATIONS = (
    PostgreSQLSequentialInitializationRuntimeStore,
    capture_command_implementations({"runtime": PostgreSQLSequentialInitializationRuntimeStore}),
)
