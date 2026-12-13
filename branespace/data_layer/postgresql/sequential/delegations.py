"""Native finite delegation CAS and constant-size Move-prefix reads."""

from __future__ import annotations

from psycopg import Connection, Error

from branespace.data_layer.common.sequential.delegations import (
    _record_from_required_row,
    _record_from_row,
    _record_values,
    _require_exact_replacement,
    _require_uuid,
    _revalidate_delegation,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.extensions.runtime import (
    MoveState,
)
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationCompareAndSetError,
    SequentialRunDelegationPersistenceError,
    SequentialRunMovePrefixSummary,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

_COLUMNS = (
    "schema_id",
    "schema_version",
    "delegation_id",
    "challenge_id",
    "invocation_id",
    "job_id",
    "run_id",
    "delegation_scope_json",
    "delegation_scope_digest",
    "state",
    "revision",
    "allowance_reserved",
    "next_allowance_ordinal",
    "active_operation_id",
    "state_changed_at",
    "terminal_at",
    "terminal_reason",
)
_COLUMNS_SQL = ",\n                ".join(_COLUMNS)


class PostgreSQLSequentialRunDelegationStore:
    def __init__(
        self,
        connection: Connection,
        *,
        transactions: PostgreSQLUnitOfWork | None = None,
    ) -> None:
        self._connection = connection
        self._transactions = transactions

    def create(
        self,
        *,
        scope: TransactionScope,
        delegation: SequentialRunDelegation,
    ) -> SequentialRunDelegation:
        self._require_write_scope(scope)
        exact = _revalidate_delegation(delegation)
        exact = SequentialRunDelegation.from_payload(exact.to_payload())
        if (
            exact.state is not SequentialRunDelegationState.ACTIVE
            or exact.revision != 1
            or exact.allowance_reserved != 0
            or exact.next_allowance_ordinal != 1
            or exact.active_operation_id is not None
            or exact.terminal_at is not None
            or exact.terminal_reason is not None
            or exact.state_changed_at != exact.scope.consumed_at
        ):
            raise SequentialRunDelegationPersistenceError(
                "new delegation must be the exact active initial record."
            )
        values = _record_values(exact)
        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            try:
                row = self._connection.execute(
                    f"""
                    INSERT INTO agent_run_sequential_delegations ({_COLUMNS_SQL})
                    VALUES ({", ".join("%s" for _ in _COLUMNS)})
                    RETURNING {_COLUMNS_SQL}
                    """,
                    values,
                ).fetchone()
            except Error as exc:
                raise SequentialRunDelegationPersistenceError(
                    "sequential Run delegation could not be persisted exactly."
                ) from exc
            persisted = _record_from_required_row(row)
            if persisted != exact:
                raise SequentialRunDelegationPersistenceError(
                    "sequential Run delegation readback did not match the write."
                )
            return persisted

    def get(self, delegation_id: str) -> SequentialRunDelegation | None:
        exact_id = _require_uuid("delegation_id", delegation_id)
        try:
            row = self._connection.execute(
                f"""
                SELECT {_COLUMNS_SQL}
                FROM agent_run_sequential_delegations
                WHERE delegation_id = %s
                """,
                (exact_id,),
            ).fetchone()
        except Error as exc:
            raise SequentialRunDelegationPersistenceError(
                "sequential Run delegation could not be read."
            ) from exc
        return None if row is None else _record_from_row(row)

    def get_move_prefix(self, run_id: str) -> SequentialRunMovePrefixSummary | None:
        exact_id = _require_uuid("run_id", run_id)
        try:
            row = self._connection.execute(
                """
                SELECT delegation_id, run_id, move_count, last_move_id, last_move_state
                FROM agent_run_sequential_move_prefixes
                WHERE run_id = %s
                """,
                (exact_id,),
            ).fetchone()
        except Error as exc:
            raise SequentialRunDelegationPersistenceError(
                "sequential Move prefix could not be read."
            ) from exc
        if row is None:
            return None
        try:
            state = None if row["last_move_state"] is None else MoveState(row["last_move_state"])
            return SequentialRunMovePrefixSummary(
                delegation_id=row["delegation_id"],
                run_id=row["run_id"],
                move_count=row["move_count"],
                last_move_id=row["last_move_id"],
                last_move_state=state,
            )
        except (TypeError, ValueError) as exc:
            raise SequentialRunDelegationPersistenceError(
                "durable sequential Move prefix is invalid."
            ) from exc

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected_revision: int,
        expected_state: SequentialRunDelegationState,
        replacement: SequentialRunDelegation,
    ) -> SequentialRunDelegation:
        self._require_write_scope(scope)
        if type(expected_revision) is not int or expected_revision < 1:
            raise SequentialRunDelegationPersistenceError(
                "expected delegation revision must be positive."
            )
        if not isinstance(expected_state, SequentialRunDelegationState):
            raise SequentialRunDelegationPersistenceError("expected delegation state is invalid.")
        exact = _revalidate_delegation(replacement)
        current = self.get(exact.delegation_id)
        if (
            current is None
            or current.revision != expected_revision
            or current.state is not expected_state
        ):
            raise SequentialRunDelegationCompareAndSetError(
                "sequential Run delegation compare-and-set lost."
            )
        _require_exact_replacement(current=current, replacement=exact)
        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            try:
                row = self._connection.execute(
                    """
                    UPDATE agent_run_sequential_delegations
                    SET state = %s,
                        revision = %s,
                        allowance_reserved = %s,
                        next_allowance_ordinal = %s,
                        active_operation_id = %s,
                        state_changed_at = %s,
                        terminal_at = %s,
                        terminal_reason = %s
                    WHERE delegation_id = %s
                      AND revision = %s
                      AND state = %s
                    RETURNING
                        schema_id, schema_version, delegation_id, challenge_id,
                        invocation_id, job_id, run_id, delegation_scope_json,
                        delegation_scope_digest, state, revision, allowance_reserved,
                        next_allowance_ordinal, active_operation_id, state_changed_at,
                        terminal_at, terminal_reason
                    """,
                    (
                        exact.state.value,
                        exact.revision,
                        exact.allowance_reserved,
                        exact.next_allowance_ordinal,
                        exact.active_operation_id,
                        exact.state_changed_at,
                        exact.terminal_at,
                        None if exact.terminal_reason is None else exact.terminal_reason.value,
                        exact.delegation_id,
                        expected_revision,
                        expected_state.value,
                    ),
                ).fetchone()
            except Error as exc:
                raise SequentialRunDelegationPersistenceError(
                    "sequential Run delegation replacement was rejected."
                ) from exc
            if row is None:
                raise SequentialRunDelegationCompareAndSetError(
                    "sequential Run delegation compare-and-set lost."
                )
            persisted = _record_from_required_row(row)
            if persisted != exact:
                raise SequentialRunDelegationPersistenceError(
                    "sequential Run delegation replacement readback did not match."
                )
            return persisted

    def _require_write_scope(self, scope: TransactionScope) -> None:
        if self._transactions is None:
            raise SequentialRunDelegationPersistenceError(
                "delegation store is not configured for writes."
            )
        self._transactions.require_active_for_connection(
            scope,
            connection=self._connection,
        )
