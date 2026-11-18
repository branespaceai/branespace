"""Native finite delegation CAS and constant-size Move-prefix reads."""

from __future__ import annotations

import json
from uuid import RFC_4122, UUID

from pyodbc import Connection, Error

from branespace.data_layer.sqlserver.database.mutations import mutate_returning
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.data_layer.transactions.phase import repository_write
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_DELEGATION_SCHEMA_ID,
    SEQUENTIAL_RUN_DELEGATION_SCHEMA_VERSION,
    SequentialRunDelegation,
    SequentialRunDelegationState,
    SequentialRunDelegationValidationError,
    require_sequential_run_delegation_replacement,
    validate_sequential_run_delegation_payload,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    to_json_compatible,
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


class SQLServerSequentialRunDelegationStore:
    def __init__(
        self, connection: Connection, *, transactions: SQLServerUnitOfWork | None = None
    ) -> None:
        self._connection = connection
        self._transactions = transactions

    def create(
        self, *, scope: TransactionScope, delegation: SequentialRunDelegation
    ) -> SequentialRunDelegation:
        self._require_write_scope(scope)
        exact = _revalidate_delegation(delegation)
        exact = SequentialRunDelegation.from_payload(exact.to_payload())
        if (
            exact.state is not SequentialRunDelegationState.ACTIVE
            or exact.revision != 1
            or exact.allowance_reserved != 0
            or (exact.next_allowance_ordinal != 1)
            or (exact.active_operation_id is not None)
            or (exact.terminal_at is not None)
            or (exact.terminal_reason is not None)
            or (exact.state_changed_at != exact.scope.consumed_at)
        ):
            raise SequentialRunDelegationPersistenceError(
                "new delegation must be the exact active initial record."
            )
        values = _record_values(exact)
        with repository_write(self, scope, history_unchanged=True,
                              prompt_unchanged=("catalog", "authorization")):
            try:
                row = mutate_returning(
                    self._connection,
                    self._transactions,
                    (
                        "INSERT INTO agent_run_sequential_delegations (schema_id, schema_version, "
                        "delegation_id, challenge_id, invocation_id, job_id, run_id, "
                        "delegation_scope_json, delegation_scope_digest, state, revision, "
                        "allowance_reserved, next_allowance_ordinal, active_operation_id, "
                        "state_changed_at, terminal_at, terminal_reason) VALUES (%(1)s, %(2)s, "
                        "%(3)s, %(4)s, %(5)s, %(6)s, %(7)s, %(8)s, %(9)s, %(10)s, %(11)s, %(12)s, "
                        "%(13)s, %(14)s, %(15)s, %(16)s, %(17)s)"
                    ),
                    values,
                    select=(
                        "SELECT schema_id, schema_version, delegation_id, challenge_id, "
                        "invocation_id, job_id, run_id, delegation_scope_json, "
                        "delegation_scope_digest, state, revision, allowance_reserved, "
                        "next_allowance_ordinal, active_operation_id, state_changed_at, "
                        "terminal_at, terminal_reason FROM agent_run_sequential_delegations "
                        "WHERE delegation_id=%(3)s"
                    ),
                    select_bindings=("3",),
                    deleting=False,
                )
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
            row = native_row(
                self._connection,
                (
                    "SELECT schema_id, schema_version, delegation_id, challenge_id, "
                    "invocation_id, job_id, run_id, delegation_scope_json, "
                    "delegation_scope_digest, state, revision, allowance_reserved, "
                    "next_allowance_ordinal, active_operation_id, state_changed_at, "
                    "terminal_at, terminal_reason FROM agent_run_sequential_delegations WHERE "
                    "delegation_id = %(1)s"
                ),
                (exact_id,),
            )
        except Error as exc:
            raise SequentialRunDelegationPersistenceError(
                "sequential Run delegation could not be read."
            ) from exc
        return None if row is None else _record_from_row(row)

    def get_move_prefix(self, run_id: str) -> SequentialRunMovePrefixSummary | None:
        exact_id = _require_uuid("run_id", run_id)
        try:
            row = native_row(
                self._connection,
                (
                    "SELECT delegation_id, run_id, move_count, last_move_id, last_move_state "
                    "FROM agent_run_sequential_move_prefixes WHERE run_id = %(1)s"
                ),
                (exact_id,),
            )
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
        with repository_write(self, scope, history_unchanged=True,
                              prompt_unchanged=("catalog", "authorization")):
            try:
                row = mutate_returning(
                    self._connection,
                    self._transactions,
                    (
                        "UPDATE agent_run_sequential_delegations SET state = %(1)s, revision = "
                        "%(2)s, allowance_reserved = %(3)s, next_allowance_ordinal = %(4)s, "
                        "active_operation_id = %(5)s, state_changed_at = %(6)s, terminal_at = "
                        "%(7)s, terminal_reason = %(8)s WHERE delegation_id = %(9)s AND revision = "
                        "%(10)s AND state = %(11)s"
                    ),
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
                    select=(
                        "SELECT schema_id, schema_version, delegation_id, challenge_id, "
                        "invocation_id, job_id, run_id, delegation_scope_json, "
                        "delegation_scope_digest, state, revision, allowance_reserved, "
                        "next_allowance_ordinal, active_operation_id, state_changed_at, "
                        "terminal_at, terminal_reason FROM agent_run_sequential_delegations "
                        "WHERE delegation_id=%(9)s"
                    ),
                    select_bindings=("9",),
                    deleting=False,
                )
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
        self._transactions.require_active_for_connection(scope, connection=self._connection)


def _record_values(record: SequentialRunDelegation) -> tuple[object, ...]:
    try:
        scope_json = json.dumps(
            to_json_compatible(record.scope.payload),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError, RecursionError) as exc:
        raise SequentialRunDelegationPersistenceError(
            "delegation scope could not be encoded canonically."
        ) from exc
    return (
        SEQUENTIAL_RUN_DELEGATION_SCHEMA_ID,
        SEQUENTIAL_RUN_DELEGATION_SCHEMA_VERSION,
        record.delegation_id,
        record.scope.challenge_id,
        record.scope.invocation_id,
        record.scope.job_id,
        record.scope.run_id,
        scope_json,
        record.delegation_scope_digest,
        record.state.value,
        record.revision,
        record.allowance_reserved,
        record.next_allowance_ordinal,
        record.active_operation_id,
        record.state_changed_at,
        record.terminal_at,
        None if record.terminal_reason is None else record.terminal_reason.value,
    )


def _record_from_required_row(row: dict | None) -> SequentialRunDelegation:
    if row is None:
        raise SequentialRunDelegationPersistenceError(
            "delegation write returned no durable record."
        )
    return _record_from_row(row)


def _record_from_row(row: dict) -> SequentialRunDelegation:
    try:
        scope = json.loads(
            row["delegation_scope_json"], object_pairs_hook=json_object_without_duplicate_keys
        )
        payload = {
            "schema_id": row["schema_id"],
            "schema_version": row["schema_version"],
            "scope": scope,
            "delegation_scope_digest": row["delegation_scope_digest"],
            "state": row["state"],
            "revision": row["revision"],
            "allowance_reserved": row["allowance_reserved"],
            "next_allowance_ordinal": row["next_allowance_ordinal"],
            "active_operation_id": row["active_operation_id"],
            "state_changed_at": row["state_changed_at"],
            "terminal_at": row["terminal_at"],
            "terminal_reason": row["terminal_reason"],
        }
        result = SequentialRunDelegation.from_payload(payload)
        for name in ("delegation_id", "challenge_id", "invocation_id", "job_id", "run_id"):
            if row[name] != result.scope.payload[name]:
                raise ValueError("indexed delegation identity differs")
        return result
    except (
        SequentialRunDelegationValidationError,
        IndexError,
        KeyError,
        TypeError,
        ValueError,
    ) as exc:
        raise SequentialRunDelegationPersistenceError(
            "durable sequential Run delegation is invalid."
        ) from exc


def _revalidate_delegation(value: object) -> SequentialRunDelegation:
    if type(value) is not SequentialRunDelegation:
        raise SequentialRunDelegationPersistenceError(
            "sequential Run delegation is not an exact domain value."
        )
    try:
        validate_sequential_run_delegation_payload(value.to_payload())
    except SequentialRunDelegationValidationError as exc:
        raise SequentialRunDelegationPersistenceError(
            "sequential Run delegation is not exact."
        ) from exc
    return value


def _require_exact_replacement(*, current, replacement) -> None:
    try:
        require_sequential_run_delegation_replacement(current=current, replacement=replacement)
    except SequentialRunDelegationValidationError as exc:
        raise SequentialRunDelegationPersistenceError(str(exc)) from exc


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise SequentialRunDelegationPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SequentialRunDelegationPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise SequentialRunDelegationPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    return value
