from __future__ import annotations

import base64
import inspect
import json
import pickle
import sqlite3
import tempfile
import unittest
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.computer_executions import persistence
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyScope,
)
from branespace.kernel.domain.computer_execution_facts import (
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.computer_execution_supervision import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    ComputerExecutionChallengeToken,
    ComputerExecutionOperationState,
    ComputerExecutionPlan,
    ComputerSupervisedChallenge,
    ComputerSupervisedChallengeInvalidationCode,
    approve_computer_supervised_challenge,
    computer_execution_http_idempotency_request_digest,
    create_prepared_computer_supervised_challenge,
)
from branespace.kernel.domain.computer_resource_bindings import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    ComputerExecutionBinding,
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
    seal_computer_execution_binding,
    seal_computer_execution_direct_policy,
    seal_mounted_computer_resource,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from branespace.kernel.ports.computer_executions import (
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
    ComputerExecutionCompareAndSetError,
)
from branespace.kernel.ports.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
)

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
    limits = ComputerExecutionLimits(
        schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
        deadline_milliseconds=120_000,
        stdout_bytes=786_432,
        stderr_bytes=786_432,
        argument_count=128,
        argument_bytes=8_192,
        aggregate_argument_bytes=65_536,
        command_line_limit=None,
        command_line_unit="none",
        concurrency=1,
    )
    declaration = ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="local.resource.persistence_test",
        provider_principal_revision="provider-principal-persistence-test",
        display_label="Local computer",
        target_kind="local_current_host",
        platform_family="macos",
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="local.zsh",
                executable="/bin/zsh",
                executable_revision="fixture-shell-v1",
                dialect_id="posix.shell",
            ),
        ),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=ComputerResourceAffordances(
            filesystem="ambient",
            network="ambient",
            persistence="ambient",
            stdin="eof",
            pty="unsupported",
            streaming="buffered",
            background="unsupported",
            descendant_lifetime="unmanaged",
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
) -> Iterator[TransactionScope]:
    with _REAL_TRANSACTION(transactions) as scope:
        yield scope
    raise TransactionCommitOutcomeUnknownError("injected commit acknowledgement loss")


@contextmanager
def _rollback_then_report_unknown(
    transactions: SQLiteUnitOfWork,
) -> Iterator[TransactionScope]:
    try:
        with _REAL_TRANSACTION(transactions) as scope:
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


class ComputerChallengePreparationAndApprovalPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.app_home = ensure_home(Path(self._tmpdir.name) / ".branespace")
        initialize_database(self.app_home)
        (
            self.prepared,
            self.limits,
            self.policy,
            self.binding,
        ) = _prepared_challenge()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _prepare(
        self,
        challenge: ComputerSupervisedChallenge | None = None,
        *,
        now: str = ISSUED_AT,
    ) -> persistence.ComputerChallengePreparationPersistenceResult:
        return persistence.prepare_durable_challenge(
            app_home=self.app_home,
            challenge=self.prepared if challenge is None else challenge,
            now=now,
        )

    def test_helpers_accept_only_metadata_challenge_and_one_decision_instant(self) -> None:
        prepare_signature = inspect.signature(persistence.prepare_durable_challenge)
        decision_signature = inspect.signature(persistence.apply_presenter_decision)

        self.assertEqual(
            tuple(prepare_signature.parameters),
            ("app_home", "challenge", "now"),
        )
        self.assertEqual(
            tuple(decision_signature.parameters),
            ("app_home", "expected", "presenter_approved", "transitioned_at"),
        )
        self.assertTrue(
            all(
                parameter.kind is inspect.Parameter.KEYWORD_ONLY
                for parameter in prepare_signature.parameters.values()
            )
        )
        self.assertTrue(
            all(
                parameter.kind is inspect.Parameter.KEYWORD_ONLY
                for parameter in decision_signature.parameters.values()
            )
        )
        introspection = (
            f"{prepare_signature!s}\n{decision_signature!s}\n"
            f"{persistence.ComputerChallengePreparationReceipt.__slots__!r}\n"
            f"{persistence.ComputerChallengePresenterDecisionReceipt.__slots__!r}\n"
            f"{persistence.ComputerChallengePreparationPersistenceResult.__slots__!r}\n"
            f"{persistence.ComputerChallengePresenterDecisionResult.__slots__!r}"
        ).lower()
        for forbidden in ("token", "packet", "phrase", "plan", "request", "catalog"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, introspection)

    def test_prepare_commits_once_freshly_confirms_and_exposes_no_content(self) -> None:
        opened_connections: list[sqlite3.Connection] = []
        real_connect = persistence.connect_existing_database

        def tracked_connect(path: Path) -> sqlite3.Connection:
            connection = real_connect(path)
            opened_connections.append(connection)
            return connection

        with patch.object(
            persistence,
            "connect_existing_database",
            side_effect=tracked_connect,
        ):
            result = self._prepare()

        self.assertIs(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        self.assertEqual(result.receipt.challenge, self.prepared)
        self.assertEqual(len(opened_connections), 2)
        self.assertIsNot(opened_connections[0], opened_connections[1])
        for connection in opened_connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
        self.assertNotIn(CHALLENGE_ID, repr(result))
        self.assertNotIn(CHALLENGE_ID, repr(result.receipt))
        with self.assertRaises(TypeError):
            pickle.dumps(result)
        with self.assertRaises(TypeError):
            pickle.dumps(result.receipt)

        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            row = connection.execute(
                "SELECT * FROM computer_supervised_challenges WHERE challenge_id = ?",
                (CHALLENGE_ID,),
            ).fetchone()
            self.assertIsNotNone(row)
            durable_text = "\n".join(str(value) for value in row if value is not None)
        for forbidden in (
            REQUEST_EXECUTABLE_MARKER,
            REQUEST_ARGUMENT_MARKER,
            REQUEST_CWD_MARKER,
            "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, durable_text)

    def test_only_prepared_outcome_can_carry_a_preparation_receipt(self) -> None:
        prepared_result = self._prepare()
        self.assertIsNotNone(prepared_result.receipt)
        assert prepared_result.receipt is not None

        for state in (
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
            ComputerChallengePreparationState.APPROVED_EXISTS,
            ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
        ):
            with (
                self.subTest(state=state),
                self.assertRaises(TypeError),
            ):
                persistence.ComputerChallengePreparationPersistenceResult(
                    state=state,
                    receipt=prepared_result.receipt,
                )

    def test_prepare_reports_approved_exists_without_a_receipt(self) -> None:
        prepared_result = self._prepare()
        assert prepared_result.receipt is not None
        approved = persistence.apply_presenter_decision(
            app_home=self.app_home,
            expected=prepared_result.receipt.challenge,
            presenter_approved=True,
            transitioned_at=APPROVED_AT,
        )
        self.assertIs(
            approved.state,
            persistence.ComputerChallengePresenterDecisionState.APPROVED,
        )
        other, _, _, _ = _prepared_challenge(challenge_id=OTHER_CHALLENGE_ID)

        result = self._prepare(other, now=APPROVED_AT)

        self.assertIs(result.state, ComputerChallengePreparationState.APPROVED_EXISTS)
        self.assertIsNone(result.receipt)
        self.assertEqual(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            approved.receipt.challenge if approved.receipt is not None else None,
        )
        self.assertIsNone(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=OTHER_CHALLENGE_ID,
            )
        )

    def test_prepare_reports_durable_resource_quarantine_without_a_receipt(
        self,
    ) -> None:
        prepared_result = self._prepare()
        assert prepared_result.receipt is not None
        approved = persistence.apply_presenter_decision(
            app_home=self.app_home,
            expected=prepared_result.receipt.challenge,
            presenter_approved=True,
            transitioned_at=APPROVED_AT,
        )
        assert approved.receipt is not None
        t1 = persistence.persist_t1(
            app_home=self.app_home,
            approved_challenge=approved.receipt.challenge,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
            binding=self.binding,
            policy=self.policy,
            limits=self.limits,
            recorded_at=T1_AT,
            http_idempotency=_http_idempotency(approved.receipt.challenge),
        )
        self.assertIs(t1.state, persistence.ComputerExecutionT1PersistenceState.WRITTEN)
        other, _, _, _ = _prepared_challenge(challenge_id=OTHER_CHALLENGE_ID)

        result = self._prepare(other, now=T1_AT)

        self.assertIs(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.receipt)
        self.assertIsNone(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=OTHER_CHALLENGE_ID,
            )
        )

    def test_prepare_maps_active_limit_without_a_receipt(self) -> None:
        with patch.object(
            SQLiteComputerExecutionStore,
            "prepare_challenge",
            autospec=True,
            return_value=ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
                challenge=None,
            ),
        ):
            result = self._prepare()

        self.assertIs(
            result.state,
            ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
        )
        self.assertIsNone(result.receipt)

    def test_prepare_commit_acknowledgement_loss_releases_no_receipt(self) -> None:
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_commit_then_report_unknown,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            self._prepare()

        self.assertIsNone(captured.exception.quarantine_hint)
        self.assertEqual(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
        )

    def test_prepare_rollback_uncertainty_is_outcome_unknown(self) -> None:
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_rollback_then_report_unknown,
            ),
            patch.object(
                SQLiteComputerExecutionStore,
                "prepare_challenge",
                autospec=True,
                side_effect=RuntimeError("injected preparation failure"),
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            self._prepare()

        self.assertIsNone(captured.exception.quarantine_hint)
        self.assertIsNone(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            )
        )

    def test_prepare_proven_rollback_is_unavailable(self) -> None:
        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "prepare_challenge",
                autospec=True,
                side_effect=RuntimeError("injected preparation failure"),
            ),
            self.assertRaises(persistence.ComputerExecutionPersistenceUnavailableError) as captured,
        ):
            self._prepare()

        self.assertEqual(
            str(captured.exception),
            persistence.PERSISTENCE_UNAVAILABLE_REASON,
        )
        self.assertNotIn("injected", repr(captured.exception))
        self.assertIsNone(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            )
        )

    def test_prepare_fresh_readback_mismatch_is_outcome_unknown(self) -> None:
        with (
            patch.object(
                persistence,
                "read_durable_challenge",
                autospec=True,
                return_value=None,
            ),
            self.assertRaises(persistence.ComputerExecutionPersistenceOutcomeUnknownError),
        ):
            self._prepare()

        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            persisted = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            ).get_challenge(CHALLENGE_ID)
        self.assertEqual(persisted, self.prepared)

    def test_prepare_denials_reject_an_unexpected_durable_candidate(self) -> None:
        real_prepare = SQLiteComputerExecutionStore.prepare_challenge

        def misreporting_prepare(
            reported_state: ComputerChallengePreparationState,
        ) -> object:
            def persist_then_misreport(
                store: SQLiteComputerExecutionStore,
                *,
                scope: TransactionScope,
                challenge: ComputerSupervisedChallenge,
                now: str,
            ) -> ComputerChallengePreparationResult:
                persisted = real_prepare(
                    store,
                    scope=scope,
                    challenge=challenge,
                    now=now,
                )
                if persisted.state is not ComputerChallengePreparationState.PREPARED:
                    raise AssertionError("fault precondition did not persist a challenge")
                return ComputerChallengePreparationResult(
                    state=reported_state,
                    challenge=None,
                )

            return persist_then_misreport

        for index, state in enumerate(
            (
                ComputerChallengePreparationState.RESOURCE_QUARANTINED,
                ComputerChallengePreparationState.APPROVED_EXISTS,
                ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
            ),
            start=1,
        ):
            with self.subTest(state=state):
                home = ensure_home(Path(self._tmpdir.name) / f".branespace-denial-fault-{index}")
                initialize_database(home)
                candidate, _, _, _ = _prepared_challenge()

                with (
                    patch.object(
                        SQLiteComputerExecutionStore,
                        "prepare_challenge",
                        new=misreporting_prepare(state),
                    ),
                    self.assertRaises(
                        persistence.ComputerExecutionPersistenceOutcomeUnknownError
                    ) as captured,
                ):
                    persistence.prepare_durable_challenge(
                        app_home=home,
                        challenge=candidate,
                        now=ISSUED_AT,
                    )

                self.assertIsNone(captured.exception.quarantine_hint)
                self.assertEqual(
                    persistence.read_durable_challenge(
                        app_home=home,
                        challenge_id=CHALLENGE_ID,
                    ),
                    candidate,
                )

    def test_prepare_post_commit_close_failure_is_outcome_unknown(self) -> None:
        real_connect = persistence.connect_existing_database

        def close_failing_connect(path: Path) -> _CloseFailingConnection:
            return _CloseFailingConnection(real_connect(path))

        with (
            patch.object(
                persistence,
                "connect_existing_database",
                side_effect=close_failing_connect,
            ),
            self.assertRaises(persistence.ComputerExecutionPersistenceOutcomeUnknownError),
        ):
            self._prepare()

        self.assertEqual(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
        )

    def test_presenter_approval_accesses_first_then_uses_one_cas(self) -> None:
        prepared_result = self._prepare()
        assert prepared_result.receipt is not None
        events: list[str] = []
        real_access = SQLiteComputerExecutionStore.access_challenge
        real_cas = SQLiteComputerExecutionStore.compare_and_set_challenge

        def tracked_access(
            store: SQLiteComputerExecutionStore,
            *,
            scope: TransactionScope,
            challenge_id: str,
            now: str,
        ) -> ComputerSupervisedChallenge | None:
            events.append("access")
            return real_access(
                store,
                scope=scope,
                challenge_id=challenge_id,
                now=now,
            )

        def tracked_cas(
            store: SQLiteComputerExecutionStore,
            *,
            scope: TransactionScope,
            expected: ComputerSupervisedChallenge,
            replacement: ComputerSupervisedChallenge,
        ) -> ComputerSupervisedChallenge:
            events.append("cas")
            return real_cas(
                store,
                scope=scope,
                expected=expected,
                replacement=replacement,
            )

        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "access_challenge",
                new=tracked_access,
            ),
            patch.object(
                SQLiteComputerExecutionStore,
                "compare_and_set_challenge",
                new=tracked_cas,
            ),
        ):
            result = persistence.apply_presenter_decision(
                app_home=self.app_home,
                expected=prepared_result.receipt.challenge,
                presenter_approved=True,
                transitioned_at=APPROVED_AT,
            )

        self.assertEqual(events, ["access", "cas"])
        self.assertIs(
            result.state,
            persistence.ComputerChallengePresenterDecisionState.APPROVED,
        )
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        self.assertEqual(result.receipt.challenge.state.value, "approved")
        self.assertEqual(result.receipt.challenge.approved_at, APPROVED_AT)
        self.assertNotIn(CHALLENGE_ID, repr(result))
        self.assertNotIn(CHALLENGE_ID, repr(result.receipt))
        with self.assertRaises(TypeError):
            pickle.dumps(result)
        with self.assertRaises(TypeError):
            pickle.dumps(result.receipt)

    def test_presenter_denial_is_one_irreversible_metadata_only_transition(self) -> None:
        prepared_result = self._prepare()
        assert prepared_result.receipt is not None

        result = persistence.apply_presenter_decision(
            app_home=self.app_home,
            expected=prepared_result.receipt.challenge,
            presenter_approved=False,
            transitioned_at=APPROVED_AT,
        )

        self.assertIs(
            result.state,
            persistence.ComputerChallengePresenterDecisionState.PRESENTER_DENIED,
        )
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        denied = result.receipt.challenge
        self.assertEqual(denied.state.value, "invalidated")
        self.assertIs(
            denied.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
        )
        repeated = persistence.apply_presenter_decision(
            app_home=self.app_home,
            expected=prepared_result.receipt.challenge,
            presenter_approved=True,
            transitioned_at=T1_AT,
        )
        self.assertIs(
            repeated.state,
            persistence.ComputerChallengePresenterDecisionState.NOT_PREPARED,
        )
        self.assertIsNone(repeated.receipt)
        self.assertEqual(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            denied,
        )

    def test_presenter_decision_expires_before_deciding(self) -> None:
        prepared_result = self._prepare()
        assert prepared_result.receipt is not None

        result = persistence.apply_presenter_decision(
            app_home=self.app_home,
            expected=prepared_result.receipt.challenge,
            presenter_approved=True,
            transitioned_at=EXPIRES_AT,
        )

        self.assertIs(
            result.state,
            persistence.ComputerChallengePresenterDecisionState.EXPIRED,
        )
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        self.assertEqual(result.receipt.challenge.state.value, "expired")
        self.assertIs(
            result.receipt.challenge.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.EXPIRED,
        )

    def test_presenter_decision_separates_missing_and_stale_expected(self) -> None:
        missing = persistence.apply_presenter_decision(
            app_home=self.app_home,
            expected=self.prepared,
            presenter_approved=True,
            transitioned_at=APPROVED_AT,
        )
        self.assertIs(
            missing.state,
            persistence.ComputerChallengePresenterDecisionState.MISSING,
        )
        self.assertIsNone(missing.receipt)

        self._prepare()
        stale, _, _, _ = _prepared_challenge(
            challenge_id=CHALLENGE_ID,
            authority_scope=f"{AUTHORITY_SCOPE}:stale",
        )
        stale_result = persistence.apply_presenter_decision(
            app_home=self.app_home,
            expected=stale,
            presenter_approved=True,
            transitioned_at=APPROVED_AT,
        )
        self.assertIs(
            stale_result.state,
            persistence.ComputerChallengePresenterDecisionState.CAS_LOST,
        )
        self.assertIsNone(stale_result.receipt)
        self.assertEqual(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
        )

    def test_presenter_decision_reports_injected_cas_loss_after_proven_rollback(
        self,
    ) -> None:
        self._prepare()
        with patch.object(
            SQLiteComputerExecutionStore,
            "compare_and_set_challenge",
            autospec=True,
            side_effect=ComputerExecutionCompareAndSetError("injected compare-and-set loss"),
        ):
            result = persistence.apply_presenter_decision(
                app_home=self.app_home,
                expected=self.prepared,
                presenter_approved=True,
                transitioned_at=APPROVED_AT,
            )

        self.assertIs(
            result.state,
            persistence.ComputerChallengePresenterDecisionState.CAS_LOST,
        )
        self.assertIsNone(result.receipt)
        self.assertEqual(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
        )

    def test_presenter_decision_commit_acknowledgement_loss_is_unknown(self) -> None:
        self._prepare()
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_commit_then_report_unknown,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.apply_presenter_decision(
                app_home=self.app_home,
                expected=self.prepared,
                presenter_approved=True,
                transitioned_at=APPROVED_AT,
            )

        self.assertIsNone(captured.exception.quarantine_hint)
        persisted = persistence.read_durable_challenge(
            app_home=self.app_home,
            challenge_id=CHALLENGE_ID,
        )
        self.assertIsNotNone(persisted)
        assert persisted is not None
        self.assertEqual(persisted.state.value, "approved")

    def test_presenter_decision_rollback_uncertainty_is_unknown(self) -> None:
        self._prepare()
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_rollback_then_report_unknown,
            ),
            patch.object(
                SQLiteComputerExecutionStore,
                "compare_and_set_challenge",
                autospec=True,
                side_effect=ComputerExecutionCompareAndSetError("injected compare-and-set loss"),
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.apply_presenter_decision(
                app_home=self.app_home,
                expected=self.prepared,
                presenter_approved=False,
                transitioned_at=APPROVED_AT,
            )

        self.assertIsNone(captured.exception.quarantine_hint)
        self.assertEqual(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
        )

    def test_presenter_decision_fresh_readback_mismatch_is_unknown(self) -> None:
        self._prepare()
        with (
            patch.object(
                persistence,
                "read_durable_challenge",
                autospec=True,
                return_value=self.prepared,
            ),
            self.assertRaises(persistence.ComputerExecutionPersistenceOutcomeUnknownError),
        ):
            persistence.apply_presenter_decision(
                app_home=self.app_home,
                expected=self.prepared,
                presenter_approved=True,
                transitioned_at=APPROVED_AT,
            )

        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            persisted = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            ).get_challenge(CHALLENGE_ID)
        self.assertIsNotNone(persisted)
        assert persisted is not None
        self.assertEqual(persisted.state.value, "approved")

    def test_concurrent_presenter_decisions_apply_at_most_once(self) -> None:
        self._prepare()

        def decide(_: int) -> persistence.ComputerChallengePresenterDecisionResult:
            return persistence.apply_presenter_decision(
                app_home=self.app_home,
                expected=self.prepared,
                presenter_approved=True,
                transitioned_at=APPROVED_AT,
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = tuple(executor.map(decide, range(2)))

        self.assertCountEqual(
            (result.state for result in results),
            (
                persistence.ComputerChallengePresenterDecisionState.APPROVED,
                persistence.ComputerChallengePresenterDecisionState.NOT_PREPARED,
            ),
        )
        self.assertEqual(
            sum(result.receipt is not None for result in results),
            1,
        )
        persisted = persistence.read_durable_challenge(
            app_home=self.app_home,
            challenge_id=CHALLENGE_ID,
        )
        self.assertIsNotNone(persisted)
        assert persisted is not None
        self.assertEqual(persisted.state.value, "approved")

    def test_presenter_decision_requires_an_exact_boolean_without_mutation(self) -> None:
        self._prepare()

        for value in (1, 0, "yes", None):
            with (
                self.subTest(value=value),
                self.assertRaises(persistence.ComputerExecutionPersistenceUnavailableError),
            ):
                persistence.apply_presenter_decision(
                    app_home=self.app_home,
                    expected=self.prepared,
                    presenter_approved=value,  # type: ignore[arg-type]
                    transitioned_at=APPROVED_AT,
                )

        self.assertEqual(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            self.prepared,
        )


class ComputerExecutionPersistenceServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.app_home = ensure_home(Path(self._tmpdir.name) / ".branespace")
        initialize_database(self.app_home)
        (
            self.approved,
            self.limits,
            self.policy,
            self.binding,
        ) = _approved_challenge(self.app_home)
        self.idempotency = _http_idempotency(self.approved)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _persist_t1_receipt(self) -> persistence.ComputerExecutionT1WriteReceipt:
        result = persistence.persist_t1(
            app_home=self.app_home,
            approved_challenge=self.approved,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
            binding=self.binding,
            policy=self.policy,
            limits=self.limits,
            recorded_at=T1_AT,
            http_idempotency=self.idempotency,
        )
        self.assertIs(result.state, persistence.ComputerExecutionT1PersistenceState.WRITTEN)
        self.assertIsNotNone(result.receipt)
        assert result.receipt is not None
        return result.receipt

    def _persist_and_confirm_t1(
        self,
    ) -> persistence.ComputerExecutionT1Confirmation:
        return persistence.confirm_t1(
            app_home=self.app_home,
            receipt=self._persist_t1_receipt(),
        )

    def test_http_idempotency_capsule_snapshots_and_validates_inputs(self) -> None:
        scope = self.idempotency.scope
        snapshot = persistence.ComputerExecutionHttpIdempotency(
            scope=scope,
            idempotency_key=self.idempotency.idempotency_key,
            request_digest=self.idempotency.request_digest,
            now=self.idempotency.now,
            expires_at=self.idempotency.expires_at,
        )

        self.assertEqual(snapshot.scope, scope)
        self.assertIsNot(snapshot.scope, scope)
        with self.assertRaises(ValueError):
            persistence.ComputerExecutionHttpIdempotency(
                scope=scope,
                idempotency_key=self.idempotency.idempotency_key,
                request_digest=self.idempotency.request_digest,
                now="2026-07-22T12:00:02.000Z",
                expires_at=self.idempotency.expires_at,
            )
        with self.assertRaises(ValueError):
            persistence.ComputerExecutionHttpIdempotency(
                scope=scope,
                idempotency_key=self.idempotency.idempotency_key,
                request_digest=self.idempotency.request_digest,
                now=self.idempotency.now,
                expires_at=self.idempotency.now,
            )

    def test_http_t1_t2_use_fresh_readbacks_and_persist_only_bounded_metadata(
        self,
    ) -> None:
        opened_connections: list[sqlite3.Connection] = []
        real_connect = persistence.connect_existing_database

        def tracked_connect(path: Path) -> sqlite3.Connection:
            connection = real_connect(path)
            opened_connections.append(connection)
            return connection

        with patch.object(
            persistence,
            "connect_existing_database",
            side_effect=tracked_connect,
        ):
            t1 = self._persist_and_confirm_t1()
            in_progress = persistence.classify_http_duplicate(
                app_home=self.app_home,
                challenge=self.approved,
                idempotency=self.idempotency,
            )
            t2_receipt = persistence.persist_t2(
                app_home=self.app_home,
                t1=t1,
                response=_response(),
                recorded_at=T2_AT,
            )
            t2 = persistence.confirm_t2(
                app_home=self.app_home,
                receipt=t2_receipt,
            )
            completed = persistence.classify_http_duplicate(
                app_home=self.app_home,
                challenge=self.approved,
                idempotency=self.idempotency,
            )

        self.assertGreaterEqual(len(opened_connections), 6)
        self.assertEqual(
            len({id(connection) for connection in opened_connections}),
            len(opened_connections),
        )
        for connection in opened_connections:
            with (
                self.subTest(connection=id(connection)),
                self.assertRaises(sqlite3.ProgrammingError),
            ):
                connection.execute("SELECT 1")

        self.assertIs(
            in_progress.classification,
            persistence.ComputerExecutionDuplicateClassification.IN_PROGRESS,
        )
        self.assertIsNotNone(in_progress.record)
        assert in_progress.record is not None
        self.assertIs(in_progress.record.state, CommandIdempotencyRecordState.IN_PROGRESS)
        self.assertIsNone(in_progress.record.selected_provider_id)
        self.assertEqual(in_progress.record.invocation_id, OPERATION_ID)
        self.assertIsNone(in_progress.record.trace_event_id)
        self.assertIsNone(in_progress.record.trace_event_sequence)

        self.assertTrue(t2.inspection.terminal_present)
        self.assertEqual(t2.inspection.operation, t2_receipt.operation)
        self.assertIs(
            completed.classification,
            persistence.ComputerExecutionDuplicateClassification.COMPLETED,
        )
        self.assertIsNotNone(completed.record)
        assert completed.record is not None
        self.assertIs(completed.record.state, CommandIdempotencyRecordState.COMPLETED)
        self.assertIsNone(completed.record.selected_provider_id)
        self.assertEqual(completed.record.invocation_id, OPERATION_ID)
        self.assertEqual(completed.record.trace_event_id, t2_receipt.terminal_event.id)
        self.assertEqual(
            completed.record.trace_event_sequence,
            t2_receipt.terminal_event.sequence,
        )

        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            events = SQLiteEventStore(connection).list_events()
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
                    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
                ),
            )
            payloads = tuple(
                json.loads(row["payload_json"])
                for row in connection.execute("SELECT payload_json FROM events ORDER BY sequence")
            )
            self.assertTrue(all(not payload["request_content_persisted"] for payload in payloads))
            self.assertTrue(all(not payload["response_content_persisted"] for payload in payloads))

            durable_values: list[str] = []
            for table in (
                "events",
                "computer_supervised_challenges",
                "computer_supervised_authorities",
                "computer_execution_operations",
                "command_idempotency",
            ):
                for row in connection.execute(f"SELECT * FROM {table}"):
                    durable_values.extend(str(value) for value in row if value is not None)
        durable_text = "\n".join(durable_values)
        forbidden_markers = (
            REQUEST_EXECUTABLE_MARKER,
            REQUEST_ARGUMENT_MARKER,
            REQUEST_CWD_MARKER,
            STDOUT_MARKER.decode("ascii"),
            STDERR_MARKER.decode("ascii"),
            base64.b64encode(STDOUT_MARKER).decode("ascii"),
            base64.b64encode(STDERR_MARKER).decode("ascii"),
        )
        for marker in forbidden_markers:
            with self.subTest(marker=marker):
                self.assertNotIn(marker, durable_text)

    def test_expired_http_idempotency_row_classifies_absent(self) -> None:
        self._persist_and_confirm_t1()
        expired_view = _http_idempotency(
            self.approved,
            now="2026-07-24T12:00:00Z",
            expires_at="2026-07-25T12:00:00Z",
        )

        classification = persistence.classify_http_duplicate(
            app_home=self.app_home,
            challenge=self.approved,
            idempotency=expired_view,
        )

        self.assertIs(
            classification.classification,
            persistence.ComputerExecutionDuplicateClassification.ABSENT,
        )
        self.assertIsNone(classification.record)
        self.assertIsNone(classification.inspection)

    def test_t1_expiry_rolls_back_idempotency_then_persists_only_expiry(self) -> None:
        idempotency = _http_idempotency(
            self.approved,
            now=EXPIRES_AT,
            expires_at="2026-07-23T12:05:00Z",
        )

        result = persistence.persist_t1(
            app_home=self.app_home,
            approved_challenge=self.approved,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
            binding=self.binding,
            policy=self.policy,
            limits=self.limits,
            recorded_at=EXPIRES_AT,
            http_idempotency=idempotency,
        )

        self.assertIs(result.state, persistence.ComputerExecutionT1PersistenceState.EXPIRED)
        self.assertIsNone(result.receipt)
        self.assertIsNone(result.idempotency_record)
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            expired = store.get_challenge(CHALLENGE_ID)
            self.assertIsNotNone(expired)
            assert expired is not None
            self.assertEqual(expired.state.value, "expired")
            self.assertIsNone(store.get_authority(AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OPERATION_ID))
            self.assertEqual(_row_count(connection, "events"), 0)
            self.assertEqual(_row_count(connection, "command_idempotency"), 0)

    def test_cli_t1_t2_never_create_idempotency_state(self) -> None:
        cli_home = ensure_home(Path(self._tmpdir.name) / ".branespace-cli")
        initialize_database(cli_home)
        approved, limits, policy, binding = _approved_challenge(
            cli_home,
            command_origin="local.cli",
        )

        t1_result = persistence.persist_t1(
            app_home=cli_home,
            approved_challenge=approved,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
            binding=binding,
            policy=policy,
            limits=limits,
            recorded_at=T1_AT,
            http_idempotency=None,
        )
        self.assertIs(
            t1_result.state,
            persistence.ComputerExecutionT1PersistenceState.WRITTEN,
        )
        self.assertIsNotNone(t1_result.receipt)
        assert t1_result.receipt is not None
        self.assertIsNone(t1_result.receipt.idempotency_reservation)
        t1 = persistence.confirm_t1(
            app_home=cli_home,
            receipt=t1_result.receipt,
        )
        t2_receipt = persistence.persist_t2(
            app_home=cli_home,
            t1=t1,
            response=_response(),
            recorded_at=T2_AT,
        )
        self.assertIsNone(t2_receipt.completed_idempotency)
        persistence.confirm_t2(
            app_home=cli_home,
            receipt=t2_receipt,
        )

        with closing(connect_existing_database(database_path(cli_home))) as connection:
            self.assertEqual(_row_count(connection, "command_idempotency"), 0)

    def test_duplicate_race_with_missing_operation_fails_closed(self) -> None:
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            registry = SQLiteCommandIdempotencyRegistry(connection)
            with transactions.transaction():
                registry.reserve(
                    scope=self.idempotency.scope,
                    idempotency_key=self.idempotency.idempotency_key,
                    request_digest=self.idempotency.request_digest,
                    selected_provider_id=None,
                    invocation_id=OPERATION_ID,
                    now=self.idempotency.now,
                    expires_at=self.idempotency.expires_at,
                )

        with self.assertRaises(persistence.ComputerExecutionPersistenceUnavailableError):
            persistence.persist_t1(
                app_home=self.app_home,
                approved_challenge=self.approved,
                authority_id=AUTHORITY_ID,
                operation_id=OPERATION_ID,
                binding=self.binding,
                policy=self.policy,
                limits=self.limits,
                recorded_at=T1_AT,
                http_idempotency=self.idempotency,
            )

        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            self.assertEqual(store.get_challenge(CHALLENGE_ID), self.approved)
            self.assertIsNone(store.get_authority(AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OPERATION_ID))
            self.assertEqual(_row_count(connection, "events"), 0)
            self.assertEqual(_row_count(connection, "command_idempotency"), 1)

    def test_duplicate_t1_rolls_back_without_overwriting_first_admission(self) -> None:
        first = self._persist_and_confirm_t1()
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            counts_before = {
                table: _row_count(connection, table)
                for table in (
                    "events",
                    "computer_supervised_authorities",
                    "computer_execution_operations",
                    "command_idempotency",
                )
            }

        duplicate = persistence.persist_t1(
            app_home=self.app_home,
            approved_challenge=self.approved,
            authority_id=OTHER_AUTHORITY_ID,
            operation_id=OTHER_OPERATION_ID,
            binding=self.binding,
            policy=self.policy,
            limits=self.limits,
            recorded_at=T1_AT,
            http_idempotency=self.idempotency,
        )

        self.assertIs(
            duplicate.state,
            persistence.ComputerExecutionT1PersistenceState.DUPLICATE_IN_PROGRESS,
        )
        self.assertIsNone(duplicate.receipt)
        self.assertEqual(
            duplicate.idempotency_record,
            first.receipt.idempotency_reservation,
        )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            counts_after = {table: _row_count(connection, table) for table in counts_before}
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            self.assertEqual(
                store.get_challenge(CHALLENGE_ID),
                first.receipt.challenge,
            )
            self.assertIsNone(store.get_authority(OTHER_AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OTHER_OPERATION_ID))
        self.assertEqual(counts_after, counts_before)

    def test_t1_fault_after_intent_event_rolls_back_every_participant(self) -> None:
        fault_marker = "injected-t1-fault-marker"
        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "create_intent_operation",
                autospec=True,
                side_effect=RuntimeError(fault_marker),
            ),
            self.assertRaises(persistence.ComputerExecutionPersistenceUnavailableError) as captured,
        ):
            persistence.persist_t1(
                app_home=self.app_home,
                approved_challenge=self.approved,
                authority_id=AUTHORITY_ID,
                operation_id=OPERATION_ID,
                binding=self.binding,
                policy=self.policy,
                limits=self.limits,
                recorded_at=T1_AT,
                http_idempotency=self.idempotency,
            )

        self.assertNotIn(fault_marker, str(captured.exception))
        self.assertNotIn(fault_marker, repr(captured.exception))
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            self.assertEqual(store.get_challenge(CHALLENGE_ID), self.approved)
            self.assertIsNone(store.get_authority(AUTHORITY_ID))
            self.assertIsNone(store.get_operation(OPERATION_ID))
            self.assertEqual(_row_count(connection, "events"), 0)
            self.assertEqual(
                _row_count(connection, "computer_supervised_authorities"),
                0,
            )
            self.assertEqual(
                _row_count(connection, "computer_execution_operations"),
                0,
            )
            self.assertEqual(_row_count(connection, "command_idempotency"), 0)

    def test_t1_commit_acknowledgement_loss_is_unknown_with_durable_quarantine(
        self,
    ) -> None:
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_commit_then_report_unknown,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.persist_t1(
                app_home=self.app_home,
                approved_challenge=self.approved,
                authority_id=AUTHORITY_ID,
                operation_id=OPERATION_ID,
                binding=self.binding,
                policy=self.policy,
                limits=self.limits,
                recorded_at=T1_AT,
                http_idempotency=self.idempotency,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            inspection = store.inspect_operation(OPERATION_ID)
            self.assertIsNotNone(inspection)
            assert inspection is not None
            self.assertFalse(inspection.terminal_present)
            self.assertIsNotNone(inspection.quarantine)
            self.assertEqual(_row_count(connection, "events"), 1)
            idempotency = SQLiteCommandIdempotencyRegistry(connection).get(
                scope=self.idempotency.scope,
                idempotency_key=self.idempotency.idempotency_key,
            )
            self.assertIsNotNone(idempotency)
            assert idempotency is not None
            self.assertIs(idempotency.state, CommandIdempotencyRecordState.IN_PROGRESS)

    def test_t1_post_commit_close_failure_is_unknown_not_unavailable(self) -> None:
        real_connect = persistence.connect_existing_database

        def close_failing_connect(path: Path) -> _CloseFailingConnection:
            return _CloseFailingConnection(real_connect(path))

        with (
            patch.object(
                persistence,
                "connect_existing_database",
                side_effect=close_failing_connect,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.persist_t1(
                app_home=self.app_home,
                approved_challenge=self.approved,
                authority_id=AUTHORITY_ID,
                operation_id=OPERATION_ID,
                binding=self.binding,
                policy=self.policy,
                limits=self.limits,
                recorded_at=T1_AT,
                http_idempotency=self.idempotency,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            inspection = store.inspect_operation(OPERATION_ID)
            self.assertIsNotNone(inspection)
            assert inspection is not None
            self.assertFalse(inspection.terminal_present)
            self.assertIsNotNone(inspection.quarantine)

    def test_access_post_commit_close_failure_is_unknown_after_expiry(self) -> None:
        real_connect = persistence.connect_existing_database

        def close_failing_connect(path: Path) -> _CloseFailingConnection:
            return _CloseFailingConnection(real_connect(path))

        with (
            patch.object(
                persistence,
                "connect_existing_database",
                side_effect=close_failing_connect,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.access_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
                now=EXPIRES_AT,
            )

        self.assertIsNone(captured.exception.quarantine_hint)
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            expired = store.get_challenge(CHALLENGE_ID)
            self.assertIsNotNone(expired)
            assert expired is not None
            self.assertEqual(expired.state.value, "expired")

    def test_invalidation_post_commit_close_failure_is_unknown_after_write(self) -> None:
        real_connect = persistence.connect_existing_database

        def close_failing_connect(path: Path) -> _CloseFailingConnection:
            return _CloseFailingConnection(real_connect(path))

        with (
            patch.object(
                persistence,
                "connect_existing_database",
                side_effect=close_failing_connect,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.invalidate_approved_challenge(
                app_home=self.app_home,
                expected=self.approved,
                transitioned_at=T1_AT,
                invalidation_code=(ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED),
            )

        self.assertIsNone(captured.exception.quarantine_hint)
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            invalidated = store.get_challenge(CHALLENGE_ID)
            self.assertIsNotNone(invalidated)
            assert invalidated is not None
            self.assertEqual(invalidated.state.value, "invalidated")
            self.assertIs(
                invalidated.invalidation_code,
                ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
            )

    def test_approved_invalidation_cas_has_exact_fresh_readback(self) -> None:
        invalidated = persistence.invalidate_approved_challenge(
            app_home=self.app_home,
            expected=self.approved,
            transitioned_at=T1_AT,
            invalidation_code=ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
        )

        self.assertEqual(
            persistence.read_durable_challenge(
                app_home=self.app_home,
                challenge_id=CHALLENGE_ID,
            ),
            invalidated,
        )
        self.assertEqual(invalidated.state.value, "invalidated")
        self.assertIs(
            invalidated.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
        )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            self.assertEqual(_row_count(connection, "events"), 0)
            self.assertEqual(_row_count(connection, "command_idempotency"), 0)

    def test_t1_fresh_readback_failure_is_unknown_with_exact_hint(self) -> None:
        receipt = self._persist_t1_receipt()
        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "inspect_operation",
                autospec=True,
                return_value=None,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.confirm_t1(
                app_home=self.app_home,
                receipt=receipt,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )

    def test_t2_rollback_acknowledgement_loss_is_unknown_and_quarantined(self) -> None:
        t1 = self._persist_and_confirm_t1()
        fault_marker = "injected-t2-fault-marker"
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_rollback_then_report_unknown,
            ),
            patch.object(
                SQLiteCommandIdempotencyRegistry,
                "complete",
                autospec=True,
                side_effect=RuntimeError(fault_marker),
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.persist_t2(
                app_home=self.app_home,
                t1=t1,
                response=_response(),
                recorded_at=T2_AT,
            )

        self.assertNotIn(fault_marker, str(captured.exception))
        self.assertNotIn(fault_marker, repr(captured.exception))
        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            inspection = store.inspect_operation(OPERATION_ID)
            self.assertIsNotNone(inspection)
            assert inspection is not None
            self.assertIs(
                inspection.operation.state,
                ComputerExecutionOperationState.INTENT_RECORDED,
            )
            self.assertFalse(inspection.terminal_present)
            self.assertIsNotNone(inspection.quarantine)
            self.assertEqual(
                _row_count(
                    connection,
                    "events",
                    where="WHERE event_type = ?",
                    parameters=(COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,),
                ),
                0,
            )
            idempotency = SQLiteCommandIdempotencyRegistry(connection).get(
                scope=self.idempotency.scope,
                idempotency_key=self.idempotency.idempotency_key,
            )
            self.assertIsNotNone(idempotency)
            assert idempotency is not None
            self.assertIs(idempotency.state, CommandIdempotencyRecordState.IN_PROGRESS)

    def test_t2_commit_acknowledgement_loss_is_unknown_without_second_write(
        self,
    ) -> None:
        t1 = self._persist_and_confirm_t1()
        with (
            patch.object(
                SQLiteUnitOfWork,
                "transaction",
                new=_commit_then_report_unknown,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.persist_t2(
                app_home=self.app_home,
                t1=t1,
                response=_response(),
                recorded_at=T2_AT,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )
        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            inspection = store.inspect_operation(OPERATION_ID)
            self.assertIsNotNone(inspection)
            assert inspection is not None
            self.assertTrue(inspection.terminal_present)
            self.assertIsNone(inspection.quarantine)
            self.assertEqual(
                _row_count(
                    connection,
                    "events",
                    where="WHERE event_type = ?",
                    parameters=(COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,),
                ),
                1,
            )
            completed = SQLiteCommandIdempotencyRegistry(connection).get(
                scope=self.idempotency.scope,
                idempotency_key=self.idempotency.idempotency_key,
            )
            self.assertIsNotNone(completed)
            assert completed is not None
            self.assertIs(completed.state, CommandIdempotencyRecordState.COMPLETED)

    def test_t2_fresh_readback_failure_is_unknown_with_exact_hint(self) -> None:
        t1 = self._persist_and_confirm_t1()
        receipt = persistence.persist_t2(
            app_home=self.app_home,
            t1=t1,
            response=_response(),
            recorded_at=T2_AT,
        )
        with (
            patch.object(
                SQLiteComputerExecutionStore,
                "inspect_operation",
                autospec=True,
                return_value=None,
            ),
            self.assertRaises(
                persistence.ComputerExecutionPersistenceOutcomeUnknownError
            ) as captured,
        ):
            persistence.confirm_t2(
                app_home=self.app_home,
                receipt=receipt,
            )

        self.assertEqual(
            captured.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )

    def test_second_terminal_is_refused_atomically(self) -> None:
        t1 = self._persist_and_confirm_t1()
        first_terminal = persistence.persist_t2(
            app_home=self.app_home,
            t1=t1,
            response=_response(),
            recorded_at=T2_AT,
        )
        first_confirmation = persistence.confirm_t2(
            app_home=self.app_home,
            receipt=first_terminal,
        )
        self.assertTrue(first_confirmation.inspection.terminal_present)

        with self.assertRaises(
            persistence.ComputerExecutionPersistenceOutcomeUnknownError
        ) as second_terminal:
            persistence.persist_t2(
                app_home=self.app_home,
                t1=t1,
                response=_response(),
                recorded_at=T2_RETRY_AT,
            )
        self.assertEqual(
            second_terminal.exception.quarantine_hint,
            persistence.ComputerExecutionQuarantineHint(
                operation_id=OPERATION_ID,
                physical_resource_lock_id=self.binding.physical_resource_lock_id,
            ),
        )

        with closing(connect_existing_database(database_path(self.app_home))) as connection:
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            self.assertEqual(store.get_operation(OPERATION_ID), first_terminal.operation)
            self.assertEqual(
                _row_count(
                    connection,
                    "events",
                    where="WHERE event_type = ?",
                    parameters=(COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,),
                ),
                1,
            )
            completed = SQLiteCommandIdempotencyRegistry(connection).get(
                scope=self.idempotency.scope,
                idempotency_key=self.idempotency.idempotency_key,
            )
            self.assertEqual(completed, first_terminal.completed_idempotency)
            self.assertIsNotNone(completed)
            assert completed is not None
            self.assertEqual(completed.trace_event_id, first_terminal.terminal_event.id)
            self.assertEqual(
                completed.trace_event_sequence,
                first_terminal.terminal_event.sequence,
            )


if __name__ == "__main__":
    unittest.main()
