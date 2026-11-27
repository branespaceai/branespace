"""Oracle adapter for content-free ADR-123/v2 ADR-125 Run challenges."""

from __future__ import annotations

from datetime import datetime

from oracledb import Connection, Error

from branespace.data_layer.common.agent_custody.graph_sets.challenge_preparation import (
    preparation_program,
    prepare_unopposed,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.oracle.computer.challenge_coordination import (
    OracleDirectChallengeParticipant,
)
from branespace.data_layer.oracle.database.mutations import mutate_returning
from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.data_layer.oracle.sequential import challenge_records as _preparation_records
from branespace.data_layer.oracle.sequential.challenge_records import (
    _challenge_from_row_or_none,
    payload_values,
    require_timestamp,
    require_uuid,
    revalidate_challenge,
)
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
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
    {SequentialRunSupervisedChallengeState.PREPARED, SequentialRunSupervisedChallengeState.APPROVED}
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


class OracleSequentialRunChallengeStore:
    def __init__(self, connection: Connection, *, transactions: OracleUnitOfWork) -> None:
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
            rows = native_rows(
                self._connection,
                "SELECT 'direct' AS profile, challenge_id FROM computer_supervised_challenges WHERE "
                "DBMS_LOB.COMPARE(authority_scope, :1)=0 AND physical_resource_lock_id = :2 AND state IN "
                "('prepared', 'approved') UNION ALL SELECT 'sequential' AS profile, challenge_id FROM "
                "agent_run_sequential_supervised_challenges WHERE DBMS_LOB.COMPARE(authority_scope, :3)=0 AND "
                "physical_resource_lock_id = :4 AND state IN ('prepared', 'approved') FETCH FIRST 2 ROWS ONLY",
                (
                    authority_scope,
                    physical_resource_lock_id,
                    authority_scope,
                    physical_resource_lock_id,
                ),
                clob_parameters=("1", "3"),
            )
            if len(rows) > 1:
                raise SequentialRunChallengePersistenceError(
                    "Shared active challenge identity is ambiguous."
                )
            if not rows:
                return None
            profile, challenge_id = (rows[0]["profile"], rows[0]["challenge_id"])
            if profile not in {"direct", "sequential"}:
                raise SequentialRunChallengePersistenceError(
                    "Shared active challenge profile is invalid."
                )
            return (profile, require_uuid("challenge_id", challenge_id))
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
        if (
            not require_timestamp("issued_at", exact.payload["issued_at"])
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
            dialect="oracle",
            implementations=_PREPARATION_PROGRAM,
            records=_preparation_records,
        )
        if result is not NotImplemented:
            return result
        self._active_count()
        self._expire_stale_challenges(scope=scope, now=now, now_value=now_value)
        direct = OracleDirectChallengeParticipant(self._connection, transactions=self._transactions)
        try:
            if (
                exact.payload["physical_resource_lock_id"]
                in direct.list_quarantining_physical_resource_lock_ids()
            ):
                return SequentialRunChallengePreparationResult(
                    state=SequentialRunChallengePreparationState.RESOURCE_QUARANTINED,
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
                state=SequentialRunChallengePreparationState.APPROVED_EXISTS, challenge=None
            )
        if sequential_existing is not None:
            try:
                replacement = _invalidate_replaced_challenge(
                    sequential_existing, transitioned_at=now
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
                    invalidation_code=ComputerSupervisedChallengeInvalidationCode.REPLACED,
                )
                direct.compare_and_set_challenge(
                    scope=scope, expected=direct_existing, replacement=direct_replacement
                )
            except Exception as exc:
                raise SequentialRunChallengePersistenceError(
                    "prepared direct challenge cannot be replaced safely."
                ) from exc
        if self._active_count() >= SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES:
            return SequentialRunChallengePreparationResult(
                state=SequentialRunChallengePreparationState.ACTIVE_LIMIT_REACHED, challenge=None
            )
        persisted = self._insert(exact)
        return SequentialRunChallengePreparationResult(
            state=SequentialRunChallengePreparationState.PREPARED, challenge=persisted
        )

    def get(self, challenge_id: str) -> SequentialRunDurableSupervisedChallenge | None:
        exact_id = require_uuid("challenge_id", challenge_id)
        row = native_row(
            self._connection,
            "SELECT schema_id, schema_version, challenge_id, invocation_id, execution_profile, state, "
            "actor_id, command_name, command_origin, authority_scope, presenter_id, approval_method, "
            "warning_id, presenter_nonce, presenter_session_id, host_generation_id, agent_provider_id, "
            "agent_provider_plugin_id, agent_runtime_artifact_revision, model_provider_id, "
            "model_provider_plugin_id, model_id, model_provider_class, model_data_egress_class, "
            "memory_mode, memory_plugin_id, memory_recall_provider_id, memory_observe_provider_id, "
            "memory_scope_id, resource_reference, resource_descriptor_digest, principal_class, "
            "agent_binding_digest, computer_binding_digest, physical_resource_lock_id, policy_digest, "
            "limits_digest, predicate_count, computer_output_flow_id, concurrency, plan_commitment, "
            "fingerprint, request_schema_id, computer_allowance, delegation_lifetime_seconds, issued_at, "
            "expires_at, state_changed_at, approved_at, consumed_at, job_id, run_id, delegation_id, "
            "invalidation_code, response_construction_json, response_construction_display_digest, "
            "remote_channel_json FROM agent_run_sequential_supervised_challenges WHERE challenge_id = :1",
            (exact_id,),
        )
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
        self, *, scope: TransactionScope, challenge_id: str, now: str
    ) -> SequentialRunDurableSupervisedChallenge | None:
        self._require_write_scope(scope)
        now_value = require_timestamp("now", now)
        current = self.get(challenge_id)
        if current is None or current.state not in _ACTIVE_STATES:
            return current
        if now_value < require_timestamp("expires_at", current.payload["expires_at"]):
            return current
        try:
            expired = _expire_challenge(current, transitioned_at=now)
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
            return self._replace(expected=exact_expected, replacement=exact_replacement)

    def _expire_stale_challenges(
        self, *, scope: TransactionScope, now: str, now_value: datetime
    ) -> None:
        rows = native_rows(
            self._connection,
            "SELECT challenge_id FROM agent_run_sequential_supervised_challenges WHERE state IN "
            "('prepared', 'approved') AND expires_at <= :1 ORDER BY expires_at, challenge_id FETCH FIRST :2"
            " ROWS ONLY",
            (now, SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES + 1),
        )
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
                expected=current, replacement=_expire_challenge(current, transitioned_at=now)
            )
        direct = OracleDirectChallengeParticipant(self._connection, transactions=self._transactions)
        direct_rows = native_rows(
            self._connection,
            "SELECT challenge_id FROM computer_supervised_challenges WHERE state IN ('prepared', "
            "'approved') AND expires_at <= :1 ORDER BY expires_at, challenge_id FETCH FIRST :2 ROWS ONLY",
            (now, SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES + 1),
        )
        if len(direct_rows) > SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES:
            raise SequentialRunChallengePersistenceError(
                "active direct challenge cardinality exceeds its limit."
            )
        for row in direct_rows:
            try:
                direct.access_challenge(scope=scope, challenge_id=row["challenge_id"], now=now)
            except Exception as exc:
                raise SequentialRunChallengePersistenceError(
                    "stale direct challenge cannot expire safely."
                ) from exc

    def _active_for_tuple(
        self, *, authority_scope: str, physical_resource_lock_id: str
    ) -> SequentialRunDurableSupervisedChallenge | None:
        rows = native_rows(
            self._connection,
            "SELECT schema_id, schema_version, challenge_id, invocation_id, execution_profile, state, "
            "actor_id, command_name, command_origin, authority_scope, presenter_id, approval_method, "
            "warning_id, presenter_nonce, presenter_session_id, host_generation_id, agent_provider_id, "
            "agent_provider_plugin_id, agent_runtime_artifact_revision, model_provider_id, "
            "model_provider_plugin_id, model_id, model_provider_class, model_data_egress_class, "
            "memory_mode, memory_plugin_id, memory_recall_provider_id, memory_observe_provider_id, "
            "memory_scope_id, resource_reference, resource_descriptor_digest, principal_class, "
            "agent_binding_digest, computer_binding_digest, physical_resource_lock_id, policy_digest, "
            "limits_digest, predicate_count, computer_output_flow_id, concurrency, plan_commitment, "
            "fingerprint, request_schema_id, computer_allowance, delegation_lifetime_seconds, issued_at, "
            "expires_at, state_changed_at, approved_at, consumed_at, job_id, run_id, delegation_id, "
            "invalidation_code, response_construction_json, response_construction_display_digest, "
            "remote_channel_json FROM agent_run_sequential_supervised_challenges WHERE "
            "DBMS_LOB.COMPARE(authority_scope, :1)=0 AND physical_resource_lock_id = :2 AND state IN "
            "('prepared', 'approved') FETCH FIRST 2 ROWS ONLY",
            (authority_scope, physical_resource_lock_id),
            clob_parameters=("1",),
        )
        if len(rows) > 1:
            del rows
            raise SequentialRunChallengePersistenceError(
                "active initial Run challenge tuple is ambiguous."
            )
        if not rows:
            return None
        challenge = _challenge_from_row_or_none(rows[0])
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
        direct: OracleDirectChallengeParticipant,
    ) -> ComputerSupervisedChallenge | None:
        rows = native_rows(
            self._connection,
            "SELECT challenge_id FROM computer_supervised_challenges WHERE "
            "DBMS_LOB.COMPARE(authority_scope, :1)=0 AND physical_resource_lock_id = :2 AND state IN "
            "('prepared', 'approved') FETCH FIRST 2 ROWS ONLY",
            (authority_scope, physical_resource_lock_id),
            clob_parameters=("1",),
        )
        if len(rows) > 1:
            raise SequentialRunChallengePersistenceError(
                "active direct challenge tuple is ambiguous."
            )
        return None if not rows else direct.get_challenge(rows[0]["challenge_id"])

    def _active_count(self) -> int:
        row = native_row(
            self._connection,
            "SELECT (SELECT COUNT(*) FROM computer_supervised_challenges WHERE state IN ('prepared', "
            "'approved')) + (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges WHERE state IN"
            " ('prepared', 'approved')) AS active_count FROM dual",
            None,
        )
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
        self, challenge: SequentialRunDurableSupervisedChallenge
    ) -> SequentialRunDurableSupervisedChallenge:
        try:
            row = mutate_returning(
                self._connection,
                self._transactions,
                "INSERT INTO agent_run_sequential_supervised_challenges ( schema_id, schema_version, "
                "challenge_id, invocation_id, execution_profile, state, actor_id, command_name, command_origin,"
                " authority_scope, presenter_id, approval_method, warning_id, presenter_nonce, "
                "presenter_session_id, host_generation_id, agent_provider_id, agent_provider_plugin_id, "
                "agent_runtime_artifact_revision, model_provider_id, model_provider_plugin_id, model_id, "
                "model_provider_class, model_data_egress_class, memory_mode, memory_plugin_id, "
                "memory_recall_provider_id, memory_observe_provider_id, memory_scope_id, resource_reference, "
                "resource_descriptor_digest, principal_class, agent_binding_digest, computer_binding_digest, "
                "physical_resource_lock_id, policy_digest, limits_digest, predicate_count, "
                "computer_output_flow_id, concurrency, plan_commitment, fingerprint, request_schema_id, "
                "computer_allowance, delegation_lifetime_seconds, issued_at, expires_at, state_changed_at, "
                "approved_at, consumed_at, job_id, run_id, delegation_id, invalidation_code, "
                "response_construction_json, response_construction_display_digest, remote_channel_json ) VALUES"
                " (:1, :2, :3, :4, :5, :6, :7, :8, :9, :10, :11, :12, :13, :14, :15, :16, :17, :18, :19, :20, "
                ":21, :22, :23, :24, :25, :26, :27, :28, :29, :30, :31, :32, :33, :34, :35, :36, :37, :38, :39,"
                " :40, :41, :42, :43, :44, :45, :46, :47, :48, :49, :50, :51, :52, :53, :54, :55, :56, :57)",
                payload_values(challenge.payload),
                select=(
                    "SELECT schema_id, schema_version, challenge_id, invocation_id, execution_profile, "
                    "state, actor_id, command_name, command_origin, authority_scope, presenter_id, "
                    "approval_method, warning_id, presenter_nonce, presenter_session_id, "
                    "host_generation_id, agent_provider_id, agent_provider_plugin_id, "
                    "agent_runtime_artifact_revision, model_provider_id, model_provider_plugin_id, "
                    "model_id, model_provider_class, model_data_egress_class, memory_mode, "
                    "memory_plugin_id, memory_recall_provider_id, memory_observe_provider_id, "
                    "memory_scope_id, resource_reference, resource_descriptor_digest, principal_class, "
                    "agent_binding_digest, computer_binding_digest, physical_resource_lock_id, "
                    "policy_digest, limits_digest, predicate_count, computer_output_flow_id, concurrency,"
                    " plan_commitment, fingerprint, request_schema_id, computer_allowance, "
                    "delegation_lifetime_seconds, issued_at, expires_at, state_changed_at, approved_at, "
                    "consumed_at, job_id, run_id, delegation_id, invalidation_code, "
                    "response_construction_json, response_construction_display_digest, "
                    "remote_channel_json FROM agent_run_sequential_supervised_challenges WHERE "
                    "challenge_id=:3"
                ),
                select_bindings=("3",),
            )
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
        values = tuple(replacement.payload[column] for column in _MUTABLE_COLUMNS)
        try:
            row = mutate_returning(
                self._connection,
                self._transactions,
                "UPDATE agent_run_sequential_supervised_challenges SET state = :1, state_changed_at = :2, "
                "approved_at = :3, consumed_at = :4, job_id = :5, run_id = :6, delegation_id = :7, "
                "invalidation_code = :8 WHERE challenge_id = :9 AND state = :10 AND state_changed_at = :11",
                (
                    *values,
                    expected.challenge_id,
                    expected.state.value,
                    expected.payload["state_changed_at"],
                ),
                select=(
                    "SELECT schema_id, schema_version, challenge_id, invocation_id, execution_profile, "
                    "state, actor_id, command_name, command_origin, authority_scope, presenter_id, "
                    "approval_method, warning_id, presenter_nonce, presenter_session_id, "
                    "host_generation_id, agent_provider_id, agent_provider_plugin_id, "
                    "agent_runtime_artifact_revision, model_provider_id, model_provider_plugin_id, "
                    "model_id, model_provider_class, model_data_egress_class, memory_mode, "
                    "memory_plugin_id, memory_recall_provider_id, memory_observe_provider_id, "
                    "memory_scope_id, resource_reference, resource_descriptor_digest, principal_class, "
                    "agent_binding_digest, computer_binding_digest, physical_resource_lock_id, "
                    "policy_digest, limits_digest, predicate_count, computer_output_flow_id, concurrency,"
                    " plan_commitment, fingerprint, request_schema_id, computer_allowance, "
                    "delegation_lifetime_seconds, issued_at, expires_at, state_changed_at, approved_at, "
                    "consumed_at, job_id, run_id, delegation_id, invalidation_code, "
                    "response_construction_json, response_construction_display_digest, "
                    "remote_channel_json FROM agent_run_sequential_supervised_challenges WHERE "
                    "challenge_id=:9"
                ),
                select_bindings=("9",),
            )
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
            "replacement.state_changed_at", replacement.payload["state_changed_at"]
        ) < require_timestamp("expected.state_changed_at", expected.payload["state_changed_at"]):
            raise SequentialRunChallengePersistenceError(
                "initial Run challenge transition time regressed."
            )

    def _require_write_scope(self, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)


def _expire_challenge(
    challenge: SequentialRunDurableSupervisedChallenge, *, transitioned_at: str
) -> SequentialRunDurableSupervisedChallenge:
    if type(challenge) is SequentialRunSupervisedChallenge:
        return expire_sequential_run_challenge(challenge, transitioned_at=transitioned_at)
    if type(challenge) is SequentialRunResponseConstructionSupervisedChallenge:
        return expire_sequential_run_response_construction_challenge(
            challenge, transitioned_at=transitioned_at
        )
    raise SequentialRunChallengePersistenceError("initial Run challenge family is unsupported.")


def _invalidate_replaced_challenge(
    challenge: SequentialRunDurableSupervisedChallenge, *, transitioned_at: str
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
            invalidation_code=SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.REPLACED,
            transitioned_at=transitioned_at,
        )
    raise SequentialRunChallengePersistenceError("initial Run challenge family is unsupported.")


_PREPARATION_PROGRAM = preparation_program(
    globals(),
    "oracle",
    OracleSequentialRunChallengeStore,
    Error,
    _preparation_records,
)
