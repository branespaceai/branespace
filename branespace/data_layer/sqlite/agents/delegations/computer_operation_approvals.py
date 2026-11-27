"""SQLite persistence for content-free ADR-123 operation approvals."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from uuid import RFC_4122, UUID

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalState,
    SequentialComputerOperationApprovalValidationError,
    approve_sequential_computer_operation_approval,
    consume_sequential_computer_operation_approval,
    deny_sequential_computer_operation_approval,
    expire_sequential_computer_operation_approval,
    invalidate_sequential_computer_operation_approval,
    validate_sequential_computer_operation_approval_payload,
)
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalActiveError,
    SequentialComputerOperationApprovalCompareAndSetError,
    SequentialComputerOperationApprovalPersistenceError,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionPersistenceError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

_TABLE = "agent_run_sequential_computer_operation_approvals"
_PAYLOAD_COLUMNS = (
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
_COLUMNS = (*_PAYLOAD_COLUMNS, "remote_channel_json", "presenter_decision_proof_digest")
_COLUMNS_SQL = ",\n                ".join(_COLUMNS)
_EXPECTED_WHERE_SQL = "\n                  AND ".join(f"{column} IS ?" for column in _COLUMNS)


class SQLiteSequentialComputerOperationApprovalStore:
    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        transactions: SQLiteUnitOfWork | None = None,
    ) -> None:
        self._connection = connection
        self._transactions = transactions
        self._delegations = SQLiteSequentialRunDelegationStore(connection)

    def create_prepared(
        self,
        *,
        scope: TransactionScope,
        approval: SequentialComputerOperationApproval,
    ) -> SequentialComputerOperationApproval:
        self._require_write_scope(scope)
        exact = _revalidate_approval(approval)
        if exact.state is not SequentialComputerOperationApprovalState.PREPARED:
            raise SequentialComputerOperationApprovalPersistenceError(
                "only a prepared computer operation approval can be created."
            )
        delegation = self._delegations.get(exact.payload["delegation_id"])
        if delegation is None or not _approval_matches_t0_delegation(
            exact,
            delegation,
        ):
            raise SequentialComputerOperationApprovalPersistenceError(
                "prepared computer operation approval does not match live T0 authority."
            )
        self._require_t0_physical_resource_available(delegation)
        existing = self.get_nonterminal_for_run(exact.payload["run_id"])
        if existing is not None:
            raise SequentialComputerOperationApprovalActiveError(
                "Run already has a nonterminal computer operation approval."
            )
        try:
            with repository_write(self, scope):
                row = self._connection.execute(
                    f"""
                    INSERT INTO {_TABLE} ({_COLUMNS_SQL})
                    VALUES ({", ".join("?" for _ in _COLUMNS)})
                    RETURNING {_COLUMNS_SQL}
                    """,
                    _record_values(exact),
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            if self.get_nonterminal_for_run(exact.payload["run_id"]) is not None:
                raise SequentialComputerOperationApprovalActiveError(
                    "Run already has a nonterminal computer operation approval."
                ) from exc
            raise SequentialComputerOperationApprovalPersistenceError(
                "prepared computer operation approval could not be persisted exactly."
            ) from exc
        except sqlite3.Error as exc:
            raise SequentialComputerOperationApprovalPersistenceError(
                "prepared computer operation approval could not be persisted."
            ) from exc
        persisted = _record_from_required_row(row)
        if persisted != exact:
            raise SequentialComputerOperationApprovalPersistenceError(
                "prepared computer operation approval RETURNING readback did not match."
            )
        return self._require_fresh_readback(exact)

    def get_by_id(
        self,
        approval_id: str,
    ) -> SequentialComputerOperationApproval | None:
        exact_id = _require_uuid("approval_id", approval_id)
        try:
            row = self._connection.execute(
                f"""
                SELECT {_COLUMNS_SQL}
                FROM {_TABLE}
                WHERE approval_id = ?
                """,
                (exact_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer operation approval could not be read."
            ) from exc
        return None if row is None else _record_from_row(row)

    def get_nonterminal_for_run(
        self,
        run_id: str,
    ) -> SequentialComputerOperationApproval | None:
        exact_id = _require_uuid("run_id", run_id)
        try:
            rows = self._connection.execute(
                f"""
                SELECT {_COLUMNS_SQL}
                FROM {_TABLE}
                WHERE run_id = ? AND state IN ('prepared', 'approved')
                ORDER BY issued_at, approval_id
                LIMIT 2
                """,
                (exact_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            raise SequentialComputerOperationApprovalPersistenceError(
                "nonterminal computer operation approval could not be read."
            ) from exc
        if len(rows) > 1:
            raise SequentialComputerOperationApprovalPersistenceError(
                "Run has ambiguous nonterminal computer operation approvals."
            )
        return None if not rows else _record_from_row(rows[0])

    def access_by_id(
        self,
        *,
        scope: TransactionScope,
        approval_id: str,
        observed_at: str,
    ) -> SequentialComputerOperationApproval | None:
        self._require_write_scope(scope)
        observed = _timestamp("observed_at", observed_at)
        current = self.get_by_id(approval_id)
        if current is None:
            return None
        if observed < _timestamp("state_changed_at", current.payload["state_changed_at"]):
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer operation approval access time moved backwards."
            )
        if current.state in {
            SequentialComputerOperationApprovalState.PREPARED,
            SequentialComputerOperationApprovalState.APPROVED,
        } and observed >= _timestamp("expires_at", current.payload["expires_at"]):
            try:
                expired = expire_sequential_computer_operation_approval(
                    current,
                    transitioned_at=observed_at,
                )
            except SequentialComputerOperationApprovalValidationError as exc:
                raise SequentialComputerOperationApprovalPersistenceError(
                    "computer operation approval could not expire exactly at access."
                ) from exc
            return self._compare_and_set(scope=scope, expected=current, replacement=expired)
        return self._require_fresh_readback(current)

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: SequentialComputerOperationApproval,
        replacement: SequentialComputerOperationApproval,
    ) -> SequentialComputerOperationApproval:
        self._require_write_scope(scope)
        exact_expected = _revalidate_approval(expected)
        exact_replacement = _revalidate_approval(replacement)
        if exact_replacement.state is SequentialComputerOperationApprovalState.CONSUMED:
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer T1 must use consume_in_current_transaction."
            )
        if (
            exact_replacement.invalidation_code
            is SequentialComputerOperationApprovalInvalidationCode.RUN_CANCELLED
        ):
            raise SequentialComputerOperationApprovalPersistenceError(
                "cancellation must use its transaction-scoped invalidation operation."
            )
        _require_exact_transition(
            expected=exact_expected,
            replacement=exact_replacement,
        )
        return self._compare_and_set(
            scope=scope,
            expected=exact_expected,
            replacement=exact_replacement,
        )

    def consume_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        expected: SequentialComputerOperationApproval,
        transitioned_at: str,
    ) -> SequentialComputerOperationApproval:
        self._require_write_scope(scope)
        exact_expected = _revalidate_approval(expected)
        try:
            replacement = consume_sequential_computer_operation_approval(
                exact_expected,
                transitioned_at=transitioned_at,
            )
        except SequentialComputerOperationApprovalValidationError as exc:
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer operation approval cannot be consumed for T1."
            ) from exc
        return self._compare_and_set(
            scope=scope,
            expected=exact_expected,
            replacement=replacement,
        )

    def invalidate_for_cancellation_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        run_id: str,
        transitioned_at: str,
    ) -> SequentialComputerOperationApproval | None:
        self._require_write_scope(scope)
        current = self.get_nonterminal_for_run(run_id)
        if current is None:
            return None
        try:
            replacement = invalidate_sequential_computer_operation_approval(
                current,
                invalidation_code=(
                    SequentialComputerOperationApprovalInvalidationCode.RUN_CANCELLED
                ),
                transitioned_at=transitioned_at,
            )
        except SequentialComputerOperationApprovalValidationError as exc:
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer operation approval cannot be invalidated for cancellation."
            ) from exc
        return self._compare_and_set(
            scope=scope,
            expected=current,
            replacement=replacement,
        )

    def _compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: SequentialComputerOperationApproval,
        replacement: SequentialComputerOperationApproval,
    ) -> SequentialComputerOperationApproval:
        current = self.get_by_id(expected.approval_id)
        if current != expected:
            raise SequentialComputerOperationApprovalCompareAndSetError(
                "computer operation approval is no longer current."
            )
        try:
            with repository_write(self, scope):
                row = self._connection.execute(
                    f"""
                    UPDATE {_TABLE}
                    SET state = ?,
                        state_changed_at = ?,
                        approved_at = ?,
                        consumed_at = ?,
                        invalidation_code = ?,
                        presenter_decision_proof_digest = ?
                    WHERE {_EXPECTED_WHERE_SQL}
                    RETURNING {_COLUMNS_SQL}
                    """,
                    (
                        replacement.state.value,
                        replacement.payload["state_changed_at"],
                        replacement.payload["approved_at"],
                        replacement.payload["consumed_at"],
                        replacement.payload["invalidation_code"],
                        replacement.payload.get("presenter_decision_proof_digest"),
                        *_record_values(expected),
                    ),
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer operation approval transition was rejected."
            ) from exc
        except sqlite3.Error as exc:
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer operation approval transition could not be persisted."
            ) from exc
        if row is None:
            raise SequentialComputerOperationApprovalCompareAndSetError(
                "computer operation approval compare-and-set lost."
            )
        persisted = _record_from_required_row(row)
        if persisted != replacement:
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer operation approval RETURNING readback did not match."
            )
        return self._require_fresh_readback(replacement)

    def _require_fresh_readback(
        self,
        expected: SequentialComputerOperationApproval,
    ) -> SequentialComputerOperationApproval:
        readback = self.get_by_id(expected.approval_id)
        if readback != expected:
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer operation approval fresh readback did not match."
            )
        assert readback is not None
        return readback

    def _require_write_scope(self, scope: TransactionScope) -> None:
        if self._transactions is None:
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer operation approval store is not configured for writes."
            )
        self._transactions.require_active_for_connection(
            scope,
            connection=self._connection,
        )

    def _require_t0_physical_resource_available(
        self,
        delegation: SequentialRunDelegation,
    ) -> None:
        """Predicate the shared lock and canonical quarantine inside T0."""

        assert self._transactions is not None
        lock_id = delegation.scope.payload["physical_resource_lock_id"]
        try:
            quarantining = SQLiteComputerExecutionStore(
                self._connection,
                transactions=self._transactions,
            ).list_quarantining_physical_resource_lock_ids()
        except (ComputerExecutionPersistenceError, sqlite3.Error) as exc:
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer resource quarantine could not be proven at T0."
            ) from exc
        if lock_id in quarantining:
            raise SequentialComputerOperationApprovalPersistenceError(
                "computer resource is reserved or quarantined at T0."
            )


def _record_values(
    record: SequentialComputerOperationApproval,
) -> tuple[object, ...]:
    from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

    context = record.payload.get("remote_channel")
    return (
        *(record.payload[column] for column in _PAYLOAD_COLUMNS),
        None if context is None else canonical_json_bytes(context).decode("utf-8"),
        record.payload.get("presenter_decision_proof_digest"),
    )


def _record_from_required_row(
    row: sqlite3.Row | None,
) -> SequentialComputerOperationApproval:
    if row is None:
        raise SequentialComputerOperationApprovalPersistenceError(
            "computer operation approval write returned no record."
        )
    return _record_from_row(row)


def _record_from_row(row: sqlite3.Row) -> SequentialComputerOperationApproval:
    try:
        import json

        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

        payload = {column: row[column] for column in _PAYLOAD_COLUMNS}
        if row["remote_channel_json"] is not None:
            context = json.loads(row["remote_channel_json"])
            if canonical_json_bytes(context).decode("utf-8") != row["remote_channel_json"]:
                raise ValueError
            payload.update(
                remote_channel=context,
                presenter_decision_proof_digest=row["presenter_decision_proof_digest"],
            )
        elif row["presenter_decision_proof_digest"] is not None:
            raise ValueError
        return SequentialComputerOperationApproval.from_payload(payload)
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise SequentialComputerOperationApprovalPersistenceError(
            "durable computer operation approval is invalid."
        ) from exc


def _revalidate_approval(value: object) -> SequentialComputerOperationApproval:
    if type(value) is not SequentialComputerOperationApproval:
        raise SequentialComputerOperationApprovalPersistenceError(
            "computer operation approval is not an exact domain value."
        )
    try:
        payload = validate_sequential_computer_operation_approval_payload(value.payload)
        snapshot = SequentialComputerOperationApproval.from_payload(payload)
    except SequentialComputerOperationApprovalValidationError as exc:
        raise SequentialComputerOperationApprovalPersistenceError(
            "computer operation approval is invalid."
        ) from exc
    if snapshot != value:
        raise SequentialComputerOperationApprovalPersistenceError(
            "computer operation approval failed exact revalidation."
        )
    return value


def _require_exact_transition(
    *,
    expected: SequentialComputerOperationApproval,
    replacement: SequentialComputerOperationApproval,
) -> None:
    try:
        if replacement.state is SequentialComputerOperationApprovalState.APPROVED:
            derived = approve_sequential_computer_operation_approval(
                expected,
                approval_id=expected.approval_id,
                approval_plan_commitment=expected.payload["approval_plan_commitment"],
                presenter_nonce=expected.payload["presenter_nonce"],
                transitioned_at=replacement.payload["state_changed_at"],
                _remote_proof=replacement.payload.get("presenter_decision_proof_digest"),
            )
        elif replacement.state is SequentialComputerOperationApprovalState.EXPIRED:
            derived = expire_sequential_computer_operation_approval(
                expected,
                transitioned_at=replacement.payload["state_changed_at"],
            )
        elif replacement.state is SequentialComputerOperationApprovalState.INVALIDATED:
            code = replacement.invalidation_code
            if code is SequentialComputerOperationApprovalInvalidationCode.PRESENTER_DENIED:
                derived = deny_sequential_computer_operation_approval(
                    expected,
                    approval_id=expected.approval_id,
                    approval_plan_commitment=expected.payload["approval_plan_commitment"],
                    presenter_nonce=expected.payload["presenter_nonce"],
                    transitioned_at=replacement.payload["state_changed_at"],
                    _remote_proof=replacement.payload.get("presenter_decision_proof_digest"),
                )
            elif code is not None:
                derived = invalidate_sequential_computer_operation_approval(
                    expected,
                    invalidation_code=code,
                    transitioned_at=replacement.payload["state_changed_at"],
                )
            else:
                raise SequentialComputerOperationApprovalValidationError(
                    "invalidated approval lacks an invalidation code."
                )
        else:
            raise SequentialComputerOperationApprovalValidationError(
                "computer operation approval transition target is unsupported."
            )
    except SequentialComputerOperationApprovalValidationError as exc:
        raise SequentialComputerOperationApprovalPersistenceError(
            "computer operation approval transition is not exact."
        ) from exc
    if derived != replacement:
        raise SequentialComputerOperationApprovalPersistenceError(
            "computer operation approval is not the exact next state."
        )


def _approval_matches_t0_delegation(
    approval: SequentialComputerOperationApproval,
    delegation: SequentialRunDelegation,
) -> bool:
    payload = approval.payload
    scope = delegation.scope.payload
    try:
        issued = _timestamp("issued_at", payload["issued_at"])
        expires = _timestamp("expires_at", payload["expires_at"])
        changed = _timestamp("state_changed_at", delegation.state_changed_at)
        delegation_expires = _timestamp("delegation expires_at", scope["expires_at"])
    except SequentialComputerOperationApprovalPersistenceError:
        return False
    return (
        delegation.state is SequentialRunDelegationState.ACTIVE
        and delegation.active_operation_id is None
        and delegation.allowance_reserved < delegation.scope.allowance_total
        and payload["invocation_id"] == scope["invocation_id"]
        and payload["job_id"] == scope["job_id"]
        and payload["run_id"] == scope["run_id"]
        and payload["delegation_id"] == scope["delegation_id"]
        and payload.get("remote_channel") == scope.get("remote_channel")
        and payload["expected_delegation_revision"] == delegation.revision
        and payload["prospective_allowance_ordinal"] == delegation.next_allowance_ordinal
        and payload["predicate_ordinal"] <= scope["predicate_count"]
        and changed <= issued < delegation_expires
        and expires <= delegation_expires
    )


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise SequentialComputerOperationApprovalPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SequentialComputerOperationApprovalPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise SequentialComputerOperationApprovalPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    return value


def _timestamp(field_name: str, value: object) -> datetime:
    if type(value) is not str:
        raise SequentialComputerOperationApprovalPersistenceError(
            f"{field_name} must be a canonical UTC-seconds timestamp."
        )
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError as exc:
        raise SequentialComputerOperationApprovalPersistenceError(
            f"{field_name} must be a canonical UTC-seconds timestamp."
        ) from exc
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise SequentialComputerOperationApprovalPersistenceError(
            f"{field_name} must be a canonical UTC-seconds timestamp."
        )
    return parsed
