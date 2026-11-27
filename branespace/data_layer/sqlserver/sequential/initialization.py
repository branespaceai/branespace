"""One-use preallocated Job/Run identities on the selected native writer."""

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.sqlserver.database.mutations import mutate_returning
from branespace.data_layer.sqlserver.extensions.runtime import (
    SQLServerRuntimeStore,
    _encode_payload,
    _job,
    _run,
    _type_key,
)
from branespace.data_layer.sqlserver.sequential.delegations import _require_uuid
from branespace.kernel.domain.extensions.runtime import (
    JobState,
    RunState,
    RuntimeValidationError,
    require_non_empty,
)


class SQLServerSequentialInitializationRuntimeStore(SQLServerRuntimeStore):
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
        row = mutate_returning(
            self._connection,
            self._transactions,
            "INSERT INTO jobs (id, job_type, state, payload_json, job_type_key) VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s)",
            (
                self._pinned_job_id,
                require_non_empty("job_type", job_type),
                JobState.QUEUED.value,
                _encode_payload(payload),
                _type_key(job_type),
            ),
            select="SELECT * FROM jobs WHERE id=%(1)s",
            select_bindings=("1",),
            deleting=False,
        )
        self._job_created = True
        return _job(row)

    def create_run(self, *, job_id):
        self._transactions.require_active_for_connection(self._scope, connection=self._connection)
        if self._run_created:
            raise RuntimeValidationError("pinned runtime Run id was already consumed.")
        if require_non_empty("job_id", job_id) != self._pinned_job_id:
            raise RuntimeValidationError("pinned runtime Run has the wrong Job id.")
        row = mutate_returning(
            self._connection,
            self._transactions,
            "INSERT INTO runs (id, job_id, state) VALUES (%(1)s, %(2)s, %(3)s)",
            (self._pinned_run_id, job_id, RunState.QUEUED.value),
            select="SELECT * FROM runs WHERE id=%(1)s",
            select_bindings=("1",),
            deleting=False,
        )
        self._run_created = True
        return _run(row)


_PINNED_RUNTIME_IMPLEMENTATIONS = (
    SQLServerSequentialInitializationRuntimeStore,
    capture_command_implementations({"runtime": SQLServerSequentialInitializationRuntimeStore}),
)
