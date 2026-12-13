"""PostgreSQL adapter for content-free ADR-123/v2 ADR-125 Run challenges."""

from __future__ import annotations

from datetime import datetime

from psycopg import Connection, Error

from branespace.data_layer.common.agent_custody.graph_sets.challenge_preparation import (
    preparation_program,
    prepare_unopposed,
)
from branespace.data_layer.common.sequential import challenge_records as _preparation_records
from branespace.data_layer.common.sequential.challenge_records import (
    CHALLENGE_COLUMNS,
    CHALLENGE_COLUMNS_SQL,
    _challenge_from_row_or_none,
    payload_values,
    require_timestamp,
    require_uuid,
    revalidate_challenge,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.postgresql.computer.challenge_coordination import (
    PostgreSQLDirectChallengeParticipant,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    expire_sequential_run_response_construction_challenge,
    invalidate_sequential_run_response_construction_challenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeValidationError,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    expire_sequential_run_challenge,
    invalidate_sequential_run_challenge,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    invalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeInvalidationCode,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES,
    SequentialRunChallengeCompareAndSetError,
    SequentialRunChallengePersistenceError,
    SequentialRunChallengePreparationResult,
    SequentialRunChallengePreparationState,
    SequentialRunDurableSupervisedChallenge,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

_ACTIVE_STATES = frozenset(
    {
        SequentialRunSupervisedChallengeState.PREPARED,
        SequentialRunSupervisedChallengeState.APPROVED,
    }
)
_MUTABLE_COLUMNS = (
    "state",
    "state_changed_at",
    "approved_at",
    "consumed_at",
    "job_id",
    "run_id",
    "delegation_id",
    "invalidation_code",
)


def placeholders(columns: tuple[str, ...] = CHALLENGE_COLUMNS) -> str:
    return ", ".join("%s" for _ in columns)


class PostgreSQLSequentialRunChallengeStore:
    def __init__(
        self,
        connection: Connection,
        *,
        transactions: PostgreSQLUnitOfWork,
    ) -> None:
        self._connection = connection
        self._transactions = transactions

    def active_identity_for_tuple(self, *, authority_scope, physical_resource_lock_id):
        if any(
            type(value) is not str or not value
            for value in (authority_scope, physical_resource_lock_id)
        ):
            raise SequentialRunChallengePersistenceError(
                "Shared challenge identity input is invalid."
            )
        try:
            rows = self._connection.execute(
                """
                SELECT 'direct' AS profile, challenge_id
                FROM computer_supervised_challenges
                WHERE authority_scope = %s AND physical_resource_lock_id = %s
                  AND state IN ('prepared', 'approved')
                UNION ALL
                SELECT 'sequential' AS profile, challenge_id
                FROM agent_run_sequential_supervised_challenges
                WHERE authority_scope = %s AND physical_resource_lock_id = %s
                  AND state IN ('prepared', 'approved')
                LIMIT 2
                """,
                (
                    authority_scope,
                    physical_resource_lock_id,
                    authority_scope,
                    physical_resource_lock_id,
                ),
            ).fetchall()
            if len(rows) > 1:
                raise SequentialRunChallengePersistenceError(
                    "Shared active challenge identity is ambiguous."
                )
            if not rows:
                return None
            profile, challenge_id = rows[0]["profile"], rows[0]["challenge_id"]
            if profile not in {"direct", "sequential"}:
                raise SequentialRunChallengePersistenceError(
                    "Shared active challenge profile is invalid."
                )
            return profile, require_uuid("challenge_id", challenge_id)
        except (Error, ValueError) as exc:
            raise SequentialRunChallengePersistenceError(
                "Shared active challenge identity is unavailable."
            ) from exc

    def prepare(
        self,
        *,
        scope: TransactionScope,
        challenge: SequentialRunDurableSupervisedChallenge,
        now: str,
    ) -> SequentialRunChallengePreparationResult:
        self._require_write_scope(scope)
        exact = revalidate_challenge(challenge)
        if exact.state is not SequentialRunSupervisedChallengeState.PREPARED:
            raise SequentialRunChallengePersistenceError(
                "only a prepared initial Run challenge can be inserted."
            )
        now_value = require_timestamp("now", now)
        if not (
            require_timestamp("issued_at", exact.payload["issued_at"])
            <= now_value
            < require_timestamp("expires_at", exact.payload["expires_at"])
        ):
            raise SequentialRunChallengePersistenceError(
                "new initial Run challenge is not active at preparation."
            )

        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            return self._prepare_current(scope=scope, exact=exact, now=now, now_value=now_value)

    def _prepare_current(self, *, scope, exact, now, now_value):
        result = prepare_unopposed(
            self,
            scope,
            exact,
            dialect="postgresql",
            implementations=_PREPARATION_PROGRAM,
            records=_preparation_records,
        )
        if result is not NotImplemented:
            return result

        self._active_count()

        self._expire_stale_challenges(
            scope=scope,
            now=now,
            now_value=now_value,
        )
        direct = PostgreSQLDirectChallengeParticipant(
            self._connection,
            transactions=self._transactions,
        )
        try:
            if (
                exact.payload["physical_resource_lock_id"]
                in direct.list_quarantining_physical_resource_lock_ids()
            ):
                return SequentialRunChallengePreparationResult(
                    state=(SequentialRunChallengePreparationState.RESOURCE_QUARANTINED),
                    challenge=None,
                )
        except Exception as exc:
            raise SequentialRunChallengePersistenceError(
                "computer resource quarantine could not be proven."
            ) from exc

        sequential_existing = self._active_for_tuple(
            authority_scope=exact.payload["authority_scope"],
            physical_resource_lock_id=exact.payload["physical_resource_lock_id"],
        )
        direct_existing = self._active_direct_for_tuple(
            authority_scope=exact.payload["authority_scope"],
            physical_resource_lock_id=exact.payload["physical_resource_lock_id"],
            direct=direct,
        )
        existing_states = tuple(
            candidate.state
            for candidate in (sequential_existing, direct_existing)
            if candidate is not None
        )
        if len(existing_states) > 1:
            raise SequentialRunChallengePersistenceError(
                "active challenge tuple is ambiguous across profiles."
            )
        if existing_states and existing_states[0].value == "approved":
            return SequentialRunChallengePreparationResult(
                state=SequentialRunChallengePreparationState.APPROVED_EXISTS,
                challenge=None,
            )
        if sequential_existing is not None:
            try:
                replacement = _invalidate_replaced_challenge(
                    sequential_existing,
                    transitioned_at=now,
                )
                self._replace(expected=sequential_existing, replacement=replacement)
            except SequentialRunChallengeValidationError as exc:
                raise SequentialRunChallengePersistenceError(
                    "prepared initial Run challenge cannot be replaced safely."
                ) from exc
        if direct_existing is not None:
            try:
                direct_replacement = invalidate_computer_supervised_challenge(
                    direct_existing,
                    transitioned_at=now,
                    invalidation_code=(ComputerSupervisedChallengeInvalidationCode.REPLACED),
                )
                direct.compare_and_set_challenge(
                    scope=scope,
                    expected=direct_existing,
                    replacement=direct_replacement,
                )
            except Exception as exc:
                raise SequentialRunChallengePersistenceError(
                    "prepared direct challenge cannot be replaced safely."
                ) from exc

        if self._active_count() >= SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES:
            return SequentialRunChallengePreparationResult(
                state=SequentialRunChallengePreparationState.ACTIVE_LIMIT_REACHED,
                challenge=None,
            )
        persisted = self._insert(exact)
        return SequentialRunChallengePreparationResult(
            state=SequentialRunChallengePreparationState.PREPARED,
            challenge=persisted,
        )

    def get(
        self,
        challenge_id: str,
    ) -> SequentialRunDurableSupervisedChallenge | None:
        exact_id = require_uuid("challenge_id", challenge_id)
        row = self._connection.execute(
            f"""
            SELECT {CHALLENGE_COLUMNS_SQL}
            FROM agent_run_sequential_supervised_challenges
            WHERE challenge_id = %s
            """,
            (exact_id,),
        ).fetchone()
        if row is None:
            return None
        challenge = _challenge_from_row_or_none(row)
        del row
        if challenge is None:
            raise SequentialRunChallengePersistenceError(
                "durable initial Run challenge is invalid."
            ) from None
        return challenge

    def access(
        self,
        *,
        scope: TransactionScope,
        challenge_id: str,
        now: str,
    ) -> SequentialRunDurableSupervisedChallenge | None:
        self._require_write_scope(scope)
        now_value = require_timestamp("now", now)
        current = self.get(challenge_id)
        if current is None or current.state not in _ACTIVE_STATES:
            return current
        if now_value < require_timestamp("expires_at", current.payload["expires_at"]):
            return current
        try:
            expired = _expire_challenge(
                current,
                transitioned_at=now,
            )
        except SequentialRunChallengeValidationError as exc:
            raise SequentialRunChallengePersistenceError(
                "active initial Run challenge cannot expire safely."
            ) from exc
        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            return self._replace(expected=current, replacement=expired)

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected: SequentialRunDurableSupervisedChallenge,
        replacement: SequentialRunDurableSupervisedChallenge,
    ) -> SequentialRunDurableSupervisedChallenge:
        self._require_write_scope(scope)
        exact_expected = revalidate_challenge(expected)
        exact_replacement = revalidate_challenge(replacement)
        self._require_exact_transition(exact_expected, exact_replacement)
        with repository_write(
            self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
        ):
            return self._replace(
                expected=exact_expected,
                replacement=exact_replacement,
            )

    def _expire_stale_challenges(
        self,
        *,
        scope: TransactionScope,
        now: str,
        now_value: datetime,
    ) -> None:
        rows = self._connection.execute(
            """
            SELECT challenge_id
            FROM agent_run_sequential_supervised_challenges
            WHERE state IN ('prepared', 'approved')
              AND expires_at <= %s
            ORDER BY expires_at, challenge_id
            LIMIT %s
            """,
            (now, SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES + 1),
        ).fetchall()
        if len(rows) > SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES:
            raise SequentialRunChallengePersistenceError(
                "active initial Run challenge cardinality exceeds its limit."
            )
        for row in rows:
            current = self.get(row["challenge_id"])
            if current is None or now_value < require_timestamp(
                "expires_at", current.payload["expires_at"]
            ):
                raise SequentialRunChallengePersistenceError(
                    "stale initial Run challenge selection is inconsistent."
                )
            self._replace(
                expected=current,
                replacement=_expire_challenge(
                    current,
                    transitioned_at=now,
                ),
            )

        direct = PostgreSQLDirectChallengeParticipant(
            self._connection,
            transactions=self._transactions,
        )
        direct_rows = self._connection.execute(
            """
            SELECT challenge_id
            FROM computer_supervised_challenges
            WHERE state IN ('prepared', 'approved')
              AND expires_at <= %s
            ORDER BY expires_at, challenge_id
            LIMIT %s
            """,
            (now, SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES + 1),
        ).fetchall()
        if len(direct_rows) > SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES:
            raise SequentialRunChallengePersistenceError(
                "active direct challenge cardinality exceeds its limit."
            )
        for row in direct_rows:
            try:
                direct.access_challenge(
                    scope=scope,
                    challenge_id=row["challenge_id"],
                    now=now,
                )
            except Exception as exc:
                raise SequentialRunChallengePersistenceError(
                    "stale direct challenge cannot expire safely."
                ) from exc

    def _active_for_tuple(
        self,
        *,
        authority_scope: str,
        physical_resource_lock_id: str,
    ) -> SequentialRunDurableSupervisedChallenge | None:
        rows = self._connection.execute(
            f"""
            SELECT {CHALLENGE_COLUMNS_SQL}
            FROM agent_run_sequential_supervised_challenges
            WHERE authority_scope = %s
              AND physical_resource_lock_id = %s
              AND state IN ('prepared', 'approved')
            LIMIT 2
            """,
            (authority_scope, physical_resource_lock_id),
        ).fetchall()
        if len(rows) > 1:
            rows.clear()
            del rows
            raise SequentialRunChallengePersistenceError(
                "active initial Run challenge tuple is ambiguous."
            )
        if not rows:
            return None
        challenge = _challenge_from_row_or_none(rows[0])
        rows.clear()
        del rows
        if challenge is None:
            raise SequentialRunChallengePersistenceError(
                "durable initial Run challenge is invalid."
            ) from None
        return challenge

    def _active_direct_for_tuple(
        self,
        *,
        authority_scope: str,
        physical_resource_lock_id: str,
        direct: PostgreSQLDirectChallengeParticipant,
    ) -> ComputerSupervisedChallenge | None:
        rows = self._connection.execute(
            """
            SELECT challenge_id
            FROM computer_supervised_challenges
            WHERE authority_scope = %s
              AND physical_resource_lock_id = %s
              AND state IN ('prepared', 'approved')
            LIMIT 2
            """,
            (authority_scope, physical_resource_lock_id),
        ).fetchall()
        if len(rows) > 1:
            raise SequentialRunChallengePersistenceError(
                "active direct challenge tuple is ambiguous."
            )
        return None if not rows else direct.get_challenge(rows[0]["challenge_id"])

    def _active_count(self) -> int:
        row = self._connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM computer_supervised_challenges
                    WHERE state IN ('prepared', 'approved'))
                + (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
                    WHERE state IN ('prepared', 'approved')) AS active_count
            """
        ).fetchone()
        if row is None or type(row["active_count"]) is not int:
            raise SequentialRunChallengePersistenceError(
                "active supervised challenge cardinality is unavailable."
            )
        count = row["active_count"]
        if not 0 <= count <= SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES:
            raise SequentialRunChallengePersistenceError(
                "active supervised challenge cardinality exceeds its limit."
            )
        return count

    def _insert(
        self,
        challenge: SequentialRunDurableSupervisedChallenge,
    ) -> SequentialRunDurableSupervisedChallenge:
        try:
            row = self._connection.execute(
                f"""
                INSERT INTO agent_run_sequential_supervised_challenges (
                    {CHALLENGE_COLUMNS_SQL}
                ) VALUES ({placeholders()})
                RETURNING {CHALLENGE_COLUMNS_SQL}
                """,
                payload_values(challenge.payload),
            ).fetchone()
        except Error:
            raise SequentialRunChallengePersistenceError(
                "prepared initial Run challenge could not be persisted exactly."
            ) from None
        if row is None:
            raise SequentialRunChallengePersistenceError(
                "initial Run challenge write returned no row."
            )
        persisted = _challenge_from_row_or_none(row)
        del row
        if persisted is None:
            raise SequentialRunChallengePersistenceError(
                "durable initial Run challenge is invalid."
            ) from None
        if persisted != challenge:
            raise SequentialRunChallengePersistenceError(
                "prepared initial Run challenge readback differs from its write."
            )
        return persisted

    def _replace(
        self,
        *,
        expected: SequentialRunDurableSupervisedChallenge,
        replacement: SequentialRunDurableSupervisedChallenge,
    ) -> SequentialRunDurableSupervisedChallenge:
        current = self.get(expected.challenge_id)
        if current != expected:
            raise SequentialRunChallengeCompareAndSetError(
                "initial Run challenge is no longer current."
            )
        assignments = ",\n                ".join(f"{column} = %s" for column in _MUTABLE_COLUMNS)
        values = tuple(replacement.payload[column] for column in _MUTABLE_COLUMNS)
        try:
            row = self._connection.execute(
                f"""
                UPDATE agent_run_sequential_supervised_challenges
                SET {assignments}
                WHERE challenge_id = %s
                  AND state = %s
                  AND state_changed_at = %s
                RETURNING {CHALLENGE_COLUMNS_SQL}
                """,
                (
                    *values,
                    expected.challenge_id,
                    expected.state.value,
                    expected.payload["state_changed_at"],
                ),
            ).fetchone()
        except Error as exc:
            raise SequentialRunChallengePersistenceError(
                "initial Run challenge transition violated durable invariants."
            ) from exc
        if row is None:
            raise SequentialRunChallengeCompareAndSetError(
                "initial Run challenge is no longer current."
            )
        persisted = _challenge_from_row_or_none(row)
        del row
        if persisted is None:
            raise SequentialRunChallengePersistenceError(
                "durable initial Run challenge is invalid."
            ) from None
        if persisted != replacement:
            raise SequentialRunChallengePersistenceError(
                "initial Run challenge transition readback is inexact."
            )
        return persisted

    def _require_exact_transition(
        self,
        expected: SequentialRunDurableSupervisedChallenge,
        replacement: SequentialRunDurableSupervisedChallenge,
    ) -> None:
        if type(expected) is not type(replacement):
            raise SequentialRunChallengePersistenceError(
                "initial Run challenge transition changed contract family."
            )
        immutable_fields = tuple(
            field_name for field_name in expected.payload if field_name not in _MUTABLE_COLUMNS
        )
        if any(
            expected.payload[field_name] != replacement.payload[field_name]
            for field_name in immutable_fields
        ):
            raise SequentialRunChallengePersistenceError(
                "initial Run challenge transition changed immutable fields."
            )
        allowed = {
            SequentialRunSupervisedChallengeState.PREPARED: {
                SequentialRunSupervisedChallengeState.APPROVED,
                SequentialRunSupervisedChallengeState.EXPIRED,
                SequentialRunSupervisedChallengeState.INVALIDATED,
            },
            SequentialRunSupervisedChallengeState.APPROVED: {
                SequentialRunSupervisedChallengeState.CONSUMED,
                SequentialRunSupervisedChallengeState.EXPIRED,
                SequentialRunSupervisedChallengeState.INVALIDATED,
            },
        }
        if replacement.state not in allowed.get(expected.state, set()):
            raise SequentialRunChallengePersistenceError(
                "initial Run challenge transition is not admitted."
            )
        if require_timestamp(
            "replacement.state_changed_at",
            replacement.payload["state_changed_at"],
        ) < require_timestamp(
            "expected.state_changed_at",
            expected.payload["state_changed_at"],
        ):
            raise SequentialRunChallengePersistenceError(
                "initial Run challenge transition time regressed."
            )

    def _require_write_scope(self, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(
            scope,
            connection=self._connection,
        )


def _expire_challenge(
    challenge: SequentialRunDurableSupervisedChallenge,
    *,
    transitioned_at: str,
) -> SequentialRunDurableSupervisedChallenge:
    if type(challenge) is SequentialRunSupervisedChallenge:
        return expire_sequential_run_challenge(
            challenge,
            transitioned_at=transitioned_at,
        )
    if type(challenge) is SequentialRunResponseConstructionSupervisedChallenge:
        return expire_sequential_run_response_construction_challenge(
            challenge,
            transitioned_at=transitioned_at,
        )
    raise SequentialRunChallengePersistenceError("initial Run challenge family is unsupported.")


def _invalidate_replaced_challenge(
    challenge: SequentialRunDurableSupervisedChallenge,
    *,
    transitioned_at: str,
) -> SequentialRunDurableSupervisedChallenge:
    if type(challenge) is SequentialRunSupervisedChallenge:
        return invalidate_sequential_run_challenge(
            challenge,
            invalidation_code=SequentialRunSupervisedChallengeInvalidationCode.REPLACED,
            transitioned_at=transitioned_at,
        )
    if type(challenge) is SequentialRunResponseConstructionSupervisedChallenge:
        return invalidate_sequential_run_response_construction_challenge(
            challenge,
            invalidation_code=(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.REPLACED
            ),
            transitioned_at=transitioned_at,
        )
    raise SequentialRunChallengePersistenceError("initial Run challenge family is unsupported.")


_PREPARATION_PROGRAM = preparation_program(
    globals(),
    "postgresql",
    PostgreSQLSequentialRunChallengeStore,
    Error,
    _preparation_records,
)
