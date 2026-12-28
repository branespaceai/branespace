"""Direct computer persistence for adapters with serialized mutation readback.

The selected adapter supplies its driver error, numbered parameter syntax,
read/write operations and authority snapshot. Its writer owns every savepoint.
"""

from __future__ import annotations

from branespace.data_layer.common.agent_custody.computer import direct_store
from branespace.data_layer.common.agent_custody.computer.execution_records import (
    _AUTHORITY_COLUMNS,
    _CHALLENGE_COLUMNS,
    _OPERATION_COLUMNS,
    _authority_from_required_row,
    _authority_from_row,
    _challenge_from_required_row,
    _challenge_from_row,
    _operation_from_required_row,
    _operation_from_row,
    _payload_values,
    _require_sha256,
    _require_uuid,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionOperationInspection,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionCompareAndSetError,
    ComputerExecutionPersistenceError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

_CHALLENGE_COLUMNS_SQL = ", ".join(_CHALLENGE_COLUMNS)
_AUTHORITY_COLUMNS_SQL = ", ".join(_AUTHORITY_COLUMNS)
_OPERATION_COLUMNS_SQL = ", ".join(_OPERATION_COLUMNS)


class DirectComputerReadbackStore:
    access_challenge = direct_store.access_challenge

    def _markers(self, columns):
        return ", ".join(self._marker.format(i) for i in range(1, len(columns) + 1))

    def get_challenge(self, challenge_id: str) -> ComputerSupervisedChallenge | None:
        exact_id = _require_uuid("challenge_id", challenge_id)
        bind = self._marker.format
        row = self._row(
            f"SELECT {_CHALLENGE_COLUMNS_SQL} FROM computer_supervised_challenges WHERE "
            f"challenge_id = {bind(1)}",
            (exact_id,),
        )
        return None if row is None else _challenge_from_row(row)

    def create_authority(
        self, *, scope: TransactionScope, authority: ComputerSupervisedAuthority
    ) -> ComputerSupervisedAuthority:
        exact = direct_store.validate_new_authority(self, scope=scope, authority=authority)
        payload = exact.to_payload()
        bind = self._marker.format
        try:
            row = self._mutate(
                f"INSERT INTO computer_supervised_authorities ( {_AUTHORITY_COLUMNS_SQL} ) "
                f"VALUES ({self._markers(_AUTHORITY_COLUMNS)})",
                _payload_values(payload, _AUTHORITY_COLUMNS),
                select=(
                    f"SELECT {_AUTHORITY_COLUMNS_SQL} FROM computer_supervised_authorities WHERE "
                    f"authority_id={bind(2)}"
                ),
                select_bindings=("2",),
                deleting=False,
            )
        except self._driver_error:
            raise ComputerExecutionPersistenceError(
                "supervised authority could not be persisted exactly."
            ) from None
        persisted = _authority_from_required_row(row)
        if persisted != exact:
            raise ComputerExecutionPersistenceError(
                "supervised authority readback did not match the write."
            )
        return persisted

    def get_authority(self, authority_id: str) -> ComputerSupervisedAuthority | None:
        exact_id = _require_uuid("authority_id", authority_id)
        bind = self._marker.format
        row = self._row(
            f"SELECT {_AUTHORITY_COLUMNS_SQL} FROM computer_supervised_authorities WHERE "
            f"authority_id = {bind(1)}",
            (exact_id,),
        )
        return None if row is None else _authority_from_row(row)

    def create_intent_operation(
        self, *, scope: TransactionScope, operation: ComputerExecutionOperationRecord
    ) -> ComputerExecutionOperationRecord:
        exact = direct_store.validate_new_intent_operation(self, scope=scope, operation=operation)
        payload = exact.to_payload()
        bind = self._marker.format
        try:
            row = self._mutate(
                f"INSERT INTO computer_execution_operations ( {_OPERATION_COLUMNS_SQL} ) "
                f"VALUES ({self._markers(_OPERATION_COLUMNS)})",
                _payload_values(payload, _OPERATION_COLUMNS),
                select=(
                    f"SELECT {_OPERATION_COLUMNS_SQL} FROM computer_execution_operations WHERE "
                    f"operation_id={bind(2)}"
                ),
                select_bindings=("2",),
                deleting=False,
            )
            reserved = self._mutate(
                "INSERT INTO computer_execution_physical_resource_reservations "
                "(physical_resource_lock_id, operation_schema_id, operation_id, "
                f"reserved_at) VALUES ({bind(1)}, {bind(2)}, {bind(3)}, {bind(4)})",
                self._reservation_identity(exact),
                select=(
                    "SELECT physical_resource_lock_id, operation_schema_id, operation_id, "
                    "reserved_at FROM computer_execution_physical_resource_reservations "
                    f"WHERE physical_resource_lock_id={bind(1)}"
                ),
                select_bindings=("1",),
                deleting=False,
            )
        except self._driver_error:
            raise ComputerExecutionPersistenceError(
                "Intent reservation could not be persisted."
            ) from None
        if reserved is None or tuple(reserved.values()) != self._reservation_identity(exact):
            raise ComputerExecutionPersistenceError("Intent reservation readback differs.")
        persisted = _operation_from_required_row(row)
        if persisted != exact:
            raise ComputerExecutionPersistenceError(
                "intent operation readback did not match the write."
            )
        readback = self.get_operation(exact.operation_id)
        reservation = self.get_physical_resource_reservation(exact.physical_resource_lock_id)
        if readback != exact or reservation != self._reservation_identity(exact):
            raise ComputerExecutionPersistenceError(
                "direct computer T1 reservation readback did not match."
            )
        return readback

    def terminalize_operation(
        self,
        *,
        scope: TransactionScope,
        expected: ComputerExecutionOperationRecord,
        replacement: ComputerExecutionOperationRecord,
    ) -> ComputerExecutionOperationRecord:
        exact_expected, exact_replacement = direct_store.validate_terminal_operation_transition(
            self, scope=scope, expected=expected, replacement=replacement
        )
        bind = self._marker.format
        row = self._mutate(
            f"UPDATE computer_execution_operations SET state = {bind(1)}, "
            f"terminal_event_id = {bind(2)}, provider_outcome = {bind(3)}, "
            f"updated_at = {bind(4)} WHERE operation_id = {bind(5)} "
            f"AND state = {bind(6)} AND updated_at = {bind(7)}",
            direct_store.terminal_update_values(exact_expected, exact_replacement),
            select=(
                f"SELECT {_OPERATION_COLUMNS_SQL} FROM computer_execution_operations WHERE "
                f"operation_id={bind(5)}"
            ),
            select_bindings=("5",),
            deleting=False,
        )
        if row is None:
            raise ComputerExecutionCompareAndSetError(
                "computer execution operation is no longer current."
            )
        persisted = _operation_from_row(row)
        if persisted != exact_replacement:
            raise ComputerExecutionPersistenceError(
                "terminal operation readback did not match the write."
            )
        released = self._mutate(
            "DELETE FROM computer_execution_physical_resource_reservations WHERE "
            f"physical_resource_lock_id={bind(1)} AND operation_schema_id={bind(2)} AND "
            f"operation_id={bind(3)} AND reserved_at={bind(4)}",
            self._reservation_identity(exact_expected),
            select=(
                "SELECT operation_id FROM computer_execution_physical_resource_reservations"
                f" WHERE physical_resource_lock_id={bind(1)}"
            ),
            select_bindings=("1",),
            deleting=True,
        )
        direct_store.require_terminal_release(self, released, exact_expected, exact_replacement)
        return persisted

    def get_operation(self, operation_id: str) -> ComputerExecutionOperationRecord | None:
        exact_id = _require_uuid("operation_id", operation_id)
        bind = self._marker.format
        row = self._row(
            f"SELECT {_OPERATION_COLUMNS_SQL} FROM computer_execution_operations WHERE "
            f"operation_id = {bind(1)}",
            (exact_id,),
        )
        return None if row is None else _operation_from_row(row)

    def get_physical_resource_reservation(
        self, physical_resource_lock_id: str
    ) -> tuple[str, str, str, str] | None:
        """Read one exact owner from the common cross-profile reservation table."""
        exact_lock_id = _require_sha256("physical_resource_lock_id", physical_resource_lock_id)
        bind = self._marker.format
        try:
            row = self._row(
                "SELECT physical_resource_lock_id, operation_schema_id, operation_id, "
                "reserved_at FROM computer_execution_physical_resource_reservations WHERE "
                f"physical_resource_lock_id = {bind(1)}",
                (exact_lock_id,),
            )
        except self._driver_error as exc:
            raise ComputerExecutionPersistenceError(
                "common computer physical reservation could not be read."
            ) from exc
        return direct_store.parse_physical_resource_reservation_row(row)

    def inspect_operation(self, operation_id: str) -> ComputerExecutionOperationInspection | None:
        with self._snapshot():
            return direct_store.inspect_direct_operation(self, operation_id)

    def list_quarantining_operations(self) -> tuple[ComputerExecutionOperationRecord, ...]:
        """Enumerate diagnostic projections in canonical intent-event order."""
        with self._snapshot():
            return self._evidence_reader().list_quarantining_operations()

    def list_quarantining_physical_resource_lock_ids(self) -> tuple[str, ...]:
        """Enumerate authoritative locks in first canonical intent-event order."""
        return self._evidence_reader().list_quarantining_physical_resource_lock_ids()

    def list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
        self, *, operation: SequentialRunComputerOperationRecord
    ) -> tuple[str, ...]:
        return self._evidence_reader().list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
            operation=operation
        )

    def get_unresolved_operation_by_physical_resource_lock(
        self, physical_resource_lock_id: str
    ) -> ComputerExecutionOperationRecord | None:
        with self._snapshot():
            exact_lock = _require_sha256("physical_resource_lock_id", physical_resource_lock_id)
            return self._evidence_reader().quarantining_operation_for_physical_resource_lock(
                exact_lock, excluded_intent_event_id=None
            )

    def _require_write_scope(self, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _insert_challenge(
        self, challenge: ComputerSupervisedChallenge
    ) -> ComputerSupervisedChallenge:
        payload = challenge.to_payload()
        bind = self._marker.format
        try:
            row = self._mutate(
                f"INSERT INTO computer_supervised_challenges ( {_CHALLENGE_COLUMNS_SQL} ) "
                f"VALUES ({self._markers(_CHALLENGE_COLUMNS)})",
                _payload_values(payload, _CHALLENGE_COLUMNS),
                select=(
                    f"SELECT {_CHALLENGE_COLUMNS_SQL} FROM computer_supervised_challenges WHERE "
                    f"challenge_id={bind(2)}"
                ),
                select_bindings=("2",),
                deleting=False,
            )
        except self._driver_error:
            raise ComputerExecutionPersistenceError(
                "prepared challenge could not be persisted exactly."
            ) from None
        persisted = _challenge_from_required_row(row)
        if persisted != challenge:
            raise ComputerExecutionPersistenceError(
                "prepared challenge readback did not match the write."
            )
        return persisted

    def _replace_challenge(
        self, *, expected: ComputerSupervisedChallenge, replacement: ComputerSupervisedChallenge
    ) -> ComputerSupervisedChallenge:
        current = self.get_challenge(expected.challenge_id)
        if current != expected:
            raise ComputerExecutionCompareAndSetError("supervised challenge is no longer current.")
        bind = self._marker.format
        row = self._mutate(
            f"UPDATE computer_supervised_challenges SET state = {bind(1)}, "
            f"state_changed_at = {bind(2)}, approved_at = {bind(3)}, consumed_at = {bind(4)}, "
            f"authority_id = {bind(5)}, operation_id = {bind(6)}, invalidation_code = {bind(7)} "
            f"WHERE challenge_id = {bind(8)} AND state = {bind(9)} AND state_changed_at = {bind(10)}",
            direct_store.challenge_update_values(expected, replacement),
            select=(
                f"SELECT {_CHALLENGE_COLUMNS_SQL} FROM computer_supervised_challenges WHERE "
                f"challenge_id={bind(8)}"
            ),
            select_bindings=("8",),
            deleting=False,
        )
        if row is None:
            raise ComputerExecutionCompareAndSetError("supervised challenge is no longer current.")
        persisted = _challenge_from_row(row)
        if persisted != replacement:
            raise ComputerExecutionPersistenceError(
                "supervised challenge readback did not match the transition."
            )
        return persisted
