from __future__ import annotations

import base64
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from branespace.app.services.computer_executions.persistence import operations as persistence
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    computer_execution_http_idempotency_request_digest,
    create_prepared_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengeToken,
    ComputerExecutionPlan,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
    seal_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    seal_computer_execution_direct_policy,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_mounted_computer_resource,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
)
from tests.support.computer.resources.descriptors import _declaration, _limits

ISSUED_AT = "2026-07-22T12:00:00Z"
APPROVED_AT = "2026-07-22T12:00:01Z"
T1_AT = "2026-07-22T12:00:02Z"
T2_AT = "2026-07-22T12:00:03Z"
T2_RETRY_AT = "2026-07-22T12:00:04Z"
EXPIRES_AT = "2026-07-22T12:05:00Z"
IDEMPOTENCY_EXPIRES_AT = "2026-07-23T12:00:02Z"

HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000001"
CHALLENGE_ID = "00000000-0000-4000-8000-000000000002"
RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000003"
AUTHORITY_ID = "00000000-0000-4000-8000-000000000004"
OPERATION_ID = "00000000-0000-4000-8000-000000000005"
OTHER_AUTHORITY_ID = "00000000-0000-4000-8000-000000000006"
OTHER_OPERATION_ID = "00000000-0000-4000-8000-000000000007"
OTHER_CHALLENGE_ID = "00000000-0000-4000-8000-000000000008"

MANIFEST_DIGEST = "sha256:" + ("a" * 64)
ARTIFACT_REVISION = "sha256:" + ("b" * 64)
AUTHORITY_SCOPE = "bearer:computer-execution-persistence-fixture"
IDEMPOTENCY_KEY = "computer-execution-request-1"

REQUEST_EXECUTABLE_MARKER = "/tmp/brane-request-executable-marker"
REQUEST_ARGUMENT_MARKER = "brane-request-argument-marker"
REQUEST_CWD_MARKER = "/tmp/brane-request-cwd-marker"
STDOUT_MARKER = b"brane-response-stdout-marker"
STDERR_MARKER = b"brane-response-stderr-marker"


def _stream(data: bytes) -> dict[str, object]:
    return {
        "data_base64": base64.b64encode(data).decode("ascii"),
        "byte_count": len(data),
        "complete": True,
    }


def _response() -> ComputerExecutionResponse:
    return ComputerExecutionResponse.from_payload(
        {
            "schema_version": 1,
            "outcome": "completed",
            "termination": {"kind": "exit_code", "code": 0},
            "stdout": _stream(STDOUT_MARKER),
            "stderr": _stream(STDERR_MARKER),
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def _resource_values() -> tuple[
    ComputerExecutionLimits,
    ComputerExecutionDirectPolicy,
    ComputerExecutionBinding,
]:
    limits = _limits()
    declaration = _declaration(
        provider_resource_id="local.resource.persistence_test",
        provider_principal_revision="provider-principal-persistence-test",
        display_label="Local computer",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="local.zsh",
                executable="/bin/zsh",
                executable_revision="fixture-shell-v1",
                dialect_id="posix.shell",
            ),
        ),
        limits=limits,
    )
    mounted = seal_mounted_computer_resource(
        host_generation_id=HOST_GENERATION_ID,
        declaration=declaration,
        resource_reference=RESOURCE_REFERENCE,
        provider_id="computer.local",
        provider_plugin_id="ai.branespace.computer.local",
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class="critical",
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=ARTIFACT_REVISION,
        contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        runtime_sidecar_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        runtime_sidecar_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        runtime_sidecar_contract_digest=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST),
        argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        host_platform_family="macos",
        host_platform_release=declaration.platform_release,
        host_platform_build=declaration.platform_build,
        host_architecture=declaration.architecture,
    )
    policy = seal_computer_execution_direct_policy(limits=limits)
    binding = seal_computer_execution_binding(
        mounted_resource=mounted,
        policy=policy,
        host_principal_revision="host-current-user-persistence-test",
    )
    return limits, policy, binding


def _prepared_challenge(
    *,
    command_origin: str = "local.http",
    challenge_id: str = CHALLENGE_ID,
    authority_scope: str = AUTHORITY_SCOPE,
) -> tuple[
    ComputerSupervisedChallenge,
    ComputerExecutionLimits,
    ComputerExecutionDirectPolicy,
    ComputerExecutionBinding,
]:
    limits, policy, binding = _resource_values()
    plan = ComputerExecutionPlan(
        schema_id=COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
        profile_id=COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        challenge_id=challenge_id,
        host_generation_id=HOST_GENERATION_ID,
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        command_origin=command_origin,
        actor_id=COMPUTER_EXECUTION_ACTOR_ID,
        authority_scope=authority_scope,
        presenter_id=COMPUTER_EXECUTION_PRESENTER_ID,
        approval_method=COMPUTER_EXECUTION_APPROVAL_METHOD,
        resource_reference=RESOURCE_REFERENCE,
        binding_digest=binding.digest,
        policy_digest=policy.digest,
        limits_digest=limits.digest,
        issued_at=ISSUED_AT,
        expires_at=EXPIRES_AT,
        warning_id=COMPUTER_EXECUTION_WARNING_ID,
        request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
        request=ComputerExecutionRequest.from_payload(
            {
                "schema_version": 1,
                "executable": REQUEST_EXECUTABLE_MARKER,
                "arguments": [REQUEST_ARGUMENT_MARKER, "ordinary-argument"],
                "cwd": REQUEST_CWD_MARKER,
            },
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        ),
    )
    prepared = create_prepared_computer_supervised_challenge(
        plan=plan,
        physical_resource_lock_id=binding.physical_resource_lock_id,
        token=ComputerExecutionChallengeToken(bytes(range(32))),
    )
    return prepared, limits, policy, binding


def _approved_challenge(
    app_home: Path,
    *,
    command_origin: str = "local.http",
) -> tuple[
    ComputerSupervisedChallenge,
    ComputerExecutionLimits,
    ComputerExecutionDirectPolicy,
    ComputerExecutionBinding,
]:
    prepared, limits, policy, binding = _prepared_challenge(
        command_origin=command_origin,
    )
    approved = approve_computer_supervised_challenge(
        prepared,
        transitioned_at=APPROVED_AT,
    )
    with closing(connect_existing_database(database_path(app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        store = SQLiteComputerExecutionStore(connection, transactions=transactions)
        with transactions.transaction() as scope:
            preparation = store.prepare_challenge(
                scope=scope,
                challenge=prepared,
                now=ISSUED_AT,
            )
            if preparation.challenge != prepared:
                raise AssertionError("prepared challenge was not persisted exactly")
            persisted = store.compare_and_set_challenge(
                scope=scope,
                expected=prepared,
                replacement=approved,
            )
    if persisted != approved:
        raise AssertionError("approved challenge was not persisted exactly")
    return approved, limits, policy, binding


def _http_idempotency(
    challenge: ComputerSupervisedChallenge,
    *,
    now: str = T1_AT,
    expires_at: str = IDEMPOTENCY_EXPIRES_AT,
) -> persistence.ComputerExecutionHttpIdempotency:
    scope = CommandIdempotencyScope(
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        command_origin="local.http",
        authority_scope=challenge.authority_scope,
        profile_namespace=COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    )
    request_digest = computer_execution_http_idempotency_request_digest(
        binding_digest=challenge.binding_digest,
        challenge_id=challenge.challenge_id,
        plan_commitment=challenge.plan_commitment,
        request_schema_id=challenge.request_schema_id,
        authority_scope=challenge.authority_scope,
    )
    return persistence.ComputerExecutionHttpIdempotency(
        scope=scope,
        idempotency_key=IDEMPOTENCY_KEY,
        request_digest=request_digest,
        now=now,
        expires_at=expires_at,
    )


class _ApprovedExecutionMixin:
    def _arrange_approval(self) -> None:
        self.approved, self.limits, self.policy, self.binding = _approved_challenge(self.app_home)
        self.idempotency = _http_idempotency(self.approved)

    def _connection(self):
        return closing(connect_existing_database(database_path(self.app_home)))

    def _fresh_provider(self) -> SQLiteConversationStorageProvider:
        return SQLiteConversationStorageProvider(database_path(self.app_home))

    def _persist_t1(
        self,
        idempotency: persistence.ComputerExecutionHttpIdempotency,
        *,
        authority_id: str = AUTHORITY_ID,
        operation_id: str = OPERATION_ID,
        recorded_at: str = T1_AT,
    ) -> persistence.ComputerExecutionT1PersistenceResult:
        return persistence.persist_t1(
            storage_provider=self._fresh_provider(),
            app_home=self.app_home,
            approved_challenge=self.approved,
            authority_id=authority_id,
            operation_id=operation_id,
            binding=self.binding,
            policy=self.policy,
            limits=self.limits,
            recorded_at=recorded_at,
            http_idempotency=idempotency,
        )

    def _persist_t1_receipt(self) -> persistence.ComputerExecutionT1WriteReceipt:
        result = self._persist_t1(self.idempotency)
        self.assertIs(result.state, persistence.ComputerExecutionT1PersistenceState.WRITTEN)
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        return result.receipt

    def _persist_and_confirm_t1(self) -> persistence.ComputerExecutionT1Confirmation:
        return persistence.confirm_t1(
            storage_provider=self._fresh_provider(),
            app_home=self.app_home,
            receipt=self._persist_t1_receipt(),
        )

    def _persist_t2(
        self, t1: persistence.ComputerExecutionT1Confirmation, *, recorded_at: str = T2_AT
    ) -> persistence.ComputerExecutionT2WriteReceipt:
        return persistence.persist_t2(
            storage_provider=self._fresh_provider(),
            app_home=self.app_home,
            t1=t1,
            response=_response(),
            recorded_at=recorded_at,
        )

    def _assert_quarantine_hint(
        self, error: persistence.ComputerExecutionPersistenceOutcomeUnknownError
    ) -> None:
        self.assertEqual(
            error.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )


def _store(connection: sqlite3.Connection) -> SQLiteComputerExecutionStore:
    return SQLiteComputerExecutionStore(connection, transactions=SQLiteUnitOfWork(connection))


def _terminal_event_count(connection: sqlite3.Connection) -> int:
    return _row_count(
        connection,
        "events",
        where="WHERE event_type = ?",
        parameters=(COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,),
    )


def _row_count(
    connection: sqlite3.Connection,
    table: str,
    *,
    where: str = "",
    parameters: tuple[object, ...] = (),
) -> int:
    row = connection.execute(
        f"SELECT COUNT(*) AS row_count FROM {table} {where}",
        parameters,
    ).fetchone()
    if row is None:
        raise AssertionError(f"count query returned no row for {table}")
    return int(row["row_count"])


_REAL_TRANSACTION = SQLiteUnitOfWork.transaction


@contextmanager
def _commit_then_report_unknown(
    transactions: SQLiteUnitOfWork,
    **options,
) -> Iterator[TransactionScope]:
    with _REAL_TRANSACTION(transactions, **options) as scope:
        yield scope
    raise TransactionCommitOutcomeUnknownError("injected commit acknowledgement loss")


@contextmanager
def _rollback_then_report_unknown(
    transactions: SQLiteUnitOfWork,
    **options,
) -> Iterator[TransactionScope]:
    try:
        with _REAL_TRANSACTION(transactions, **options) as scope:
            yield scope
    except RuntimeError as exc:
        raise TransactionRollbackOutcomeUnknownError(
            "injected rollback acknowledgement loss"
        ) from exc


class _CloseFailingConnection:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def __getattr__(self, name: str) -> object:
        return getattr(self._connection, name)

    def close(self) -> None:
        self._connection.close()
        raise RuntimeError("injected close failure")
