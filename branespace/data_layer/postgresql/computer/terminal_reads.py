"""Native computer metadata readers; these ports grant no dispatch or approval."""

import json
import re
from contextlib import contextmanager

from psycopg import Error

from branespace.data_layer.postgresql.computer.records import (
    _RUN_OPERATION_COLUMNS,
    _RUN_OPERATION_COLUMNS_SQL,
    _require_uuid,
)
from branespace.data_layer.postgresql.governance.composition.reads import authority_snapshot
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.ports.agents.sequential_computer_executions import (
    ComputerExecutionPhysicalResourceReservation,
    SequentialRunComputerExecutionPersistenceError,
)
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalPersistenceError,
)
from branespace.kernel.ports.computer.computer_executions import ComputerExecutionPersistenceError

_APPROVAL_FIELDS = (
    "schema_id",
    "schema_version",
    "approval_id",
    "invocation_id",
    "job_id",
    "run_id",
    "delegation_id",
    "worker_generation_id",
    "callback_ordinal",
    "predicate_ordinal",
    "expected_delegation_revision",
    "operation_id",
    "prospective_allowance_ordinal",
    "operation_request_commitment",
    "approval_plan_commitment",
    "fingerprint",
    "presenter_session_id",
    "presenter_nonce",
    "presenter_id",
    "approval_method",
    "state",
    "issued_at",
    "expires_at",
    "state_changed_at",
    "approved_at",
    "consumed_at",
    "invalidation_code",
)
_APPROVAL_COLUMNS = ", ".join(
    (*_APPROVAL_FIELDS, "remote_channel_json", "presenter_decision_proof_digest")
)


class PostgreSQLSequentialComputerOperationReader:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    @contextmanager
    def _snapshot(self):
        try:
            if self._transactions._connection is not self._connection:
                raise ValueError
            with authority_snapshot(self._connection, self._transactions):
                yield
        except (
            Error,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            ComputerExecutionPersistenceError,
        ):
            raise SequentialRunComputerExecutionPersistenceError(
                "computer operation metadata unavailable"
            ) from None

    def get_operation(self, operation_id):
        with self._snapshot():
            row = self._connection.execute(
                f"SELECT {_RUN_OPERATION_COLUMNS_SQL} FROM agent_run_sequential_computer_operations "
                "WHERE operation_id = %s",
                (_require_uuid("operation_id", operation_id),),
            ).fetchone()
            return (
                None
                if row is None
                else SequentialRunComputerOperationRecord(
                    {column: row[column] for column in _RUN_OPERATION_COLUMNS}
                )
            )

    def read_operations_for_run(self, *, run_id, limit, after_operation_id=None):
        run_id = _require_uuid("run_id", run_id)
        after = (
            "" if after_operation_id is None else _require_uuid("operation_id", after_operation_id)
        )
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError("computer operation page limit is invalid.")
        with self._snapshot():
            rows = self._connection.execute(
                f"SELECT {_RUN_OPERATION_COLUMNS_SQL} FROM agent_run_sequential_computer_operations "
                'WHERE run_id = %s AND operation_id COLLATE "C" > %s '
                'ORDER BY operation_id COLLATE "C" LIMIT %s',
                (run_id, after, limit),
            ).fetchall()
            return tuple(
                SequentialRunComputerOperationRecord(
                    {column: row[column] for column in _RUN_OPERATION_COLUMNS}
                )
                for row in rows
            )

    def get_physical_resource_reservation(self, physical_resource_lock_id):
        with self._snapshot():
            if (
                type(physical_resource_lock_id) is not str
                or re.fullmatch(r"sha256:[0-9a-f]{64}", physical_resource_lock_id) is None
            ):
                raise ValueError
            row = self._connection.execute(
                "SELECT physical_resource_lock_id, operation_schema_id, operation_id, reserved_at "
                "FROM computer_execution_physical_resource_reservations WHERE physical_resource_lock_id = %s",
                (physical_resource_lock_id,),
            ).fetchone()
            return None if row is None else ComputerExecutionPhysicalResourceReservation(**row)


class PostgreSQLSequentialComputerApprovalReader:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    @contextmanager
    def _snapshot(self):
        try:
            if self._transactions._connection is not self._connection:
                raise ValueError
            with authority_snapshot(self._connection, self._transactions):
                yield
        except (
            Error,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            ComputerExecutionPersistenceError,
        ):
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer approval metadata unavailable"
            ) from None

    def get_by_id(self, approval_id):
        with self._snapshot():
            row = self._connection.execute(
                f"SELECT {_APPROVAL_COLUMNS} FROM agent_run_sequential_computer_operation_approvals "
                "WHERE approval_id = %s",
                (_require_uuid("approval_id", approval_id),),
            ).fetchone()
            return None if row is None else _approval(row)

    def get_nonterminal_for_run(self, run_id):
        with self._snapshot():
            rows = self._connection.execute(
                f"SELECT {_APPROVAL_COLUMNS} FROM agent_run_sequential_computer_operation_approvals "
                "WHERE run_id = %s AND state IN ('prepared', 'approved') ORDER BY issued_at, approval_id LIMIT 2",
                (_require_uuid("run_id", run_id),),
            ).fetchall()
            if len(rows) > 1:
                raise ValueError
            return None if not rows else _approval(rows[0])


def _approval(row):
    payload = {column: row[column] for column in _APPROVAL_FIELDS}
    raw = row["remote_channel_json"]
    if raw is not None:
        context = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
        if canonical_json_bytes(context).decode("utf-8") != raw:
            raise ValueError
        payload.update(
            remote_channel=context,
            presenter_decision_proof_digest=row["presenter_decision_proof_digest"],
        )
    elif row["presenter_decision_proof_digest"] is not None:
        raise ValueError
    return SequentialComputerOperationApproval.from_payload(payload)
