from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event as ThreadEvent
from threading import Thread
from unittest.mock import patch

from branespace.bootstrap.home.paths import ensure_home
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
from branespace.kernel.domain.computer_execution_facts import (
    COMPUTER_EXECUTION_EVENT_SOURCE,
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
    ComputerExecutionIntentFact,
    build_computer_execution_intent_fact,
    build_computer_execution_terminal_fact,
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
    ComputerExecutionOperationRecord,
    ComputerExecutionPlan,
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
    approve_computer_supervised_challenge,
    consume_computer_supervised_challenge,
    create_intent_computer_execution_operation,
    create_prepared_computer_supervised_challenge,
    seal_computer_supervised_authority,
    terminalize_computer_execution_operation,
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
    COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES,
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
    ComputerExecutionCompareAndSetError,
    ComputerExecutionPersistenceError,
    ComputerExecutionResourceLockedError,
)
from branespace.kernel.ports.transactions import TransactionScope, TransactionScopeError

NOW = "2026-07-22T12:00:00Z"
ONE_MINUTE_LATER = "2026-07-22T12:01:00Z"
TWO_MINUTES_LATER = "2026-07-22T12:02:00Z"
FIVE_MINUTES_LATER = "2026-07-22T12:05:00Z"

HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000001"
MANIFEST_DIGEST = "sha256:" + ("a" * 64)
ARTIFACT_REVISION = "sha256:" + ("b" * 64)

_PROVENANCE_BY_CHALLENGE_ID: dict[
    str,
    tuple[ComputerExecutionLimits, ComputerExecutionDirectPolicy, ComputerExecutionBinding],
] = {}


def _uuid(value: int) -> str:
    return f"00000000-0000-4000-8000-{value:012x}"


def _digest(value: int) -> str:
    return f"sha256:{value:064x}"


def _timestamp(value: str, *, seconds: int = 0) -> str:
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    return (parsed + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _request() -> ComputerExecutionRequest:
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": "/bin/printf",
            "arguments": ["%s", "hello"],
            "cwd": "/tmp",
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def _resource_values(
    value: int,
    *,
    physical_resource_key: str,
) -> tuple[ComputerExecutionLimits, ComputerExecutionDirectPolicy, ComputerExecutionBinding]:
    resource_key = hashlib.sha256(physical_resource_key.encode("utf-8")).hexdigest()[:16]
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
        provider_resource_id=f"local.resource.r{resource_key}",
        provider_principal_revision=f"provider-principal-{resource_key}",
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
        resource_reference=_uuid(10_000 + value),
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
        host_principal_revision=f"host-current-user-{resource_key}",
    )
    return limits, policy, binding


def _prepared_challenge(
    value: int,
    *,
    issued_at: str = NOW,
    authority_scope: str | None = None,
    physical_resource_lock_id: str | None = None,
) -> ComputerSupervisedChallenge:
    physical_resource_key = (
        f"default-{value}" if physical_resource_lock_id is None else physical_resource_lock_id
    )
    limits, policy, binding = _resource_values(
        value,
        physical_resource_key=physical_resource_key,
    )
    exact_authority_scope = (
        (
            "app_home:/tmp/brane"
            if physical_resource_lock_id is not None
            else f"app_home:/tmp/brane-{value}"
        )
        if authority_scope is None
        else authority_scope
    )
    plan = ComputerExecutionPlan(
        schema_id=COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
        profile_id=COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        challenge_id=_uuid(value),
        host_generation_id=HOST_GENERATION_ID,
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        command_origin="local.cli",
        actor_id=COMPUTER_EXECUTION_ACTOR_ID,
        authority_scope=exact_authority_scope,
        presenter_id=COMPUTER_EXECUTION_PRESENTER_ID,
        approval_method=COMPUTER_EXECUTION_APPROVAL_METHOD,
        resource_reference=_uuid(10_000 + value),
        binding_digest=binding.digest,
        policy_digest=policy.digest,
        limits_digest=limits.digest,
        issued_at=issued_at,
        expires_at=_timestamp(issued_at, seconds=300),
        warning_id=COMPUTER_EXECUTION_WARNING_ID,
        request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
        request=_request(),
    )
    challenge = create_prepared_computer_supervised_challenge(
        plan=plan,
        physical_resource_lock_id=binding.physical_resource_lock_id,
        token=ComputerExecutionChallengeToken(bytes(range(32))),
    )
    _PROVENANCE_BY_CHALLENGE_ID[challenge.challenge_id] = (limits, policy, binding)
    return challenge


class ComputerExecutionSQLiteTests(unittest.TestCase):
    def setUp(self) -> None:
        _PROVENANCE_BY_CHALLENGE_ID.clear()
        self._tmpdir = tempfile.TemporaryDirectory()
        self.app_home = ensure_home(Path(self._tmpdir.name) / ".branespace")
        initialize_database(self.app_home)
        self.connection = connect_existing_database(database_path(self.app_home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLiteComputerExecutionStore(
            self.connection,
            transactions=self.transactions,
        )
        self.events = SQLiteEventStore(self.connection)

    def tearDown(self) -> None:
        self.connection.close()
        self._tmpdir.cleanup()

    def _prepare(
        self,
        challenge: ComputerSupervisedChallenge,
        *,
        now: str | None = None,
    ) -> ComputerSupervisedChallenge:
        result = self._prepare_result(challenge, now=now)
        self.assertEqual(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertEqual(result.challenge, challenge)
        assert result.challenge is not None
        return result.challenge

    def _prepare_result(
        self,
        challenge: ComputerSupervisedChallenge,
        *,
        now: str | None = None,
    ) -> ComputerChallengePreparationResult:
        with self.transactions.transaction() as scope:
            return self.store.prepare_challenge(
                scope=scope,
                challenge=challenge,
                now=challenge.issued_at if now is None else now,
            )

    def _approve(
        self,
        challenge: ComputerSupervisedChallenge,
        *,
        now: str,
    ) -> ComputerSupervisedChallenge:
        approved = approve_computer_supervised_challenge(challenge, transitioned_at=now)
        with self.transactions.transaction() as scope:
            return self.store.compare_and_set_challenge(
                scope=scope,
                expected=challenge,
                replacement=approved,
            )

    def _record_intent(
        self,
        approved: ComputerSupervisedChallenge,
        *,
        authority_id: str,
        operation_id: str,
        recorded_at: str,
    ) -> tuple[
        ComputerSupervisedChallenge,
        ComputerSupervisedAuthority,
        ComputerExecutionOperationRecord,
        ComputerExecutionIntentFact,
    ]:
        with self.transactions.transaction() as scope:
            return self._record_intent_in_scope(
                scope=scope,
                approved=approved,
                authority_id=authority_id,
                operation_id=operation_id,
                recorded_at=recorded_at,
            )

    def _record_intent_in_scope(
        self,
        *,
        scope: TransactionScope,
        approved: ComputerSupervisedChallenge,
        authority_id: str,
        operation_id: str,
        recorded_at: str,
    ) -> tuple[
        ComputerSupervisedChallenge,
        ComputerSupervisedAuthority,
        ComputerExecutionOperationRecord,
        ComputerExecutionIntentFact,
    ]:
        consumed = consume_computer_supervised_challenge(
            approved,
            transitioned_at=recorded_at,
            authority_id=authority_id,
            operation_id=operation_id,
        )
        authority = seal_computer_supervised_authority(consumed)
        limits, policy, binding = _PROVENANCE_BY_CHALLENGE_ID[consumed.challenge_id]
        intent_fact = build_computer_execution_intent_fact(
            challenge=consumed,
            authority=authority,
            binding=binding,
            policy=policy,
            limits=limits,
            http_idempotency_request_digest=None,
            recorded_at=recorded_at,
        )
        self.store.compare_and_set_challenge(
            scope=scope,
            expected=approved,
            replacement=consumed,
        )
        self.store.create_authority(scope=scope, authority=authority)
        event = self.events.append(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload=intent_fact.payload,
        )
        operation = create_intent_computer_execution_operation(
            challenge=consumed,
            authority=authority,
            intent_event_id=event.id,
            http_idempotency_request_digest=None,
            recorded_at=recorded_at,
        )
        self.store.create_intent_operation(scope=scope, operation=operation)
        return consumed, authority, operation, intent_fact

    def _terminalize(
        self,
        operation: ComputerExecutionOperationRecord,
        intent_fact: ComputerExecutionIntentFact,
        *,
        recorded_at: str,
    ) -> tuple[ComputerExecutionOperationRecord, str]:
        _, _, binding = _PROVENANCE_BY_CHALLENGE_ID[operation.challenge_id]
        terminal_fact = build_computer_execution_terminal_fact(
            intent=intent_fact,
            intent_event_id=operation.intent_event_id,
            response=ComputerExecutionResponse.from_payload(
                {"schema_version": 1, "outcome": "launch_failed"},
                contract_id=binding.contract_id,
            ),
            recorded_at=recorded_at,
        )
        with self.transactions.transaction() as scope:
            terminal_event = self.events.append(
                event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
                actor_id=COMPUTER_EXECUTION_ACTOR_ID,
                source=COMPUTER_EXECUTION_EVENT_SOURCE,
                payload=terminal_fact.payload,
            )
            terminal = terminalize_computer_execution_operation(
                operation,
                terminal_event_id=terminal_event.id,
                provider_outcome=terminal_fact.provider_outcome,
                recorded_at=recorded_at,
            )
            persisted = self.store.terminalize_operation(
                scope=scope,
                expected=operation,
                replacement=terminal,
            )
        return persisted, terminal_event.id

    def test_schema_has_exact_three_scalar_record_tables(self) -> None:
        expected_columns = {
            "computer_supervised_challenges": {
                field.name for field in fields(ComputerSupervisedChallenge)
            },
            "computer_supervised_authorities": {
                field.name for field in fields(ComputerSupervisedAuthority)
            },
            "computer_execution_operations": {
                field.name for field in fields(ComputerExecutionOperationRecord)
            },
        }
        tables = {
            row["name"]
            for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'computer_%'"
            )
        }

        self.assertEqual(tables, set(expected_columns))
        for table, columns in expected_columns.items():
            with self.subTest(table=table):
                actual = {
                    row["name"] for row in self.connection.execute(f"PRAGMA table_info({table})")
                }
                self.assertEqual(actual, columns)
                self.assertFalse(any(column.endswith("_json") for column in actual))

        all_columns = set().union(*expected_columns.values())
        self.assertTrue(
            {
                "binding_digest",
                "policy_digest",
                "limits_digest",
                "plan_commitment",
                "request_schema_id",
                "provider_outcome",
            }
            <= all_columns
        )
        self.assertTrue(
            {
                "challenge_token",
                "token_hash",
                "request",
                "response",
                "binding",
                "policy",
                "limits",
                "quarantine",
                "executable",
                "arguments",
                "cwd",
                "stdout",
                "stderr",
                "exception",
            }.isdisjoint(all_columns)
        )

    def test_schema_has_both_required_partial_unique_indexes(self) -> None:
        challenge_indexes = {
            row["name"]: row
            for row in self.connection.execute("PRAGMA index_list(computer_supervised_challenges)")
        }
        operation_indexes = {
            row["name"]: row
            for row in self.connection.execute("PRAGMA index_list(computer_execution_operations)")
        }

        challenge = challenge_indexes["computer_supervised_challenges_active_scope_resource_uq"]
        operation = operation_indexes["computer_execution_operations_unresolved_physical_lock_uq"]
        self.assertEqual((challenge["unique"], challenge["partial"]), (1, 1))
        self.assertEqual((operation["unique"], operation["partial"]), (1, 1))

    def test_challenge_preparation_result_is_exact_and_closed(self) -> None:
        challenge = _prepared_challenge(9)
        self.assertEqual(
            tuple(field.name for field in fields(ComputerChallengePreparationResult)),
            ("state", "challenge"),
        )
        self.assertEqual(
            ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.PREPARED,
                challenge=challenge,
            ),
            ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.PREPARED,
                challenge=challenge,
            ),
        )
        for state in (
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
            ComputerChallengePreparationState.APPROVED_EXISTS,
            ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
        ):
            with self.subTest(state=state):
                result = ComputerChallengePreparationResult(
                    state=state,
                    challenge=None,
                )
                self.assertIsNone(result.challenge)
                with self.assertRaisesRegex(
                    ComputerExecutionPersistenceError,
                    "non-prepared result cannot expose a challenge",
                ):
                    ComputerChallengePreparationResult(
                        state=state,
                        challenge=challenge,
                    )

        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "prepared result requires one durable challenge",
        ):
            ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.PREPARED,
                challenge=None,
            )
        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "challenge preparation state is invalid",
        ):
            ComputerChallengePreparationResult(  # type: ignore[arg-type]
                state="resource_quarantined",
                challenge=None,
            )

    def test_writes_reject_a_foreign_or_inactive_transaction_scope(self) -> None:
        challenge = _prepared_challenge(10)
        with self.assertRaises(TransactionScopeError):
            self.store.prepare_challenge(
                scope=TransactionScope(),
                challenge=challenge,
                now=NOW,
            )
        self.assertIsNone(self.store.get_challenge(challenge.challenge_id))

        with self.transactions.transaction() as ended_scope:
            pass
        with self.assertRaises(TransactionScopeError):
            self.store.prepare_challenge(
                scope=ended_scope,
                challenge=challenge,
                now=NOW,
            )

    def test_write_scope_must_protect_the_store_connection_itself(self) -> None:
        challenge = _prepared_challenge(10_001)
        foreign_connection = connect_existing_database(database_path(self.app_home))
        self.addCleanup(foreign_connection.close)
        foreign_transactions = SQLiteUnitOfWork(foreign_connection)
        mismatched_store = SQLiteComputerExecutionStore(
            self.connection,
            transactions=foreign_transactions,
        )

        with (
            foreign_transactions.transaction() as scope,
            self.assertRaisesRegex(
                TransactionScopeError,
                "does not protect this SQLite connection",
            ),
        ):
            mismatched_store.prepare_challenge(
                scope=scope,
                challenge=challenge,
                now=NOW,
            )

        self.assertIsNone(self.store.get_challenge(challenge.challenge_id))

    def test_prepare_replaces_prepared_but_refuses_to_replace_approved(self) -> None:
        physical_lock = _digest(90)
        first = self._prepare(_prepared_challenge(11, physical_resource_lock_id=physical_lock))
        second = _prepared_challenge(
            12,
            issued_at=ONE_MINUTE_LATER,
            physical_resource_lock_id=physical_lock,
        )
        self._prepare(second)

        replaced = self.store.get_challenge(first.challenge_id)
        assert replaced is not None
        self.assertEqual(replaced.state, ComputerSupervisedChallengeState.INVALIDATED)
        self.assertEqual(
            replaced.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.REPLACED,
        )
        approved = self._approve(second, now=ONE_MINUTE_LATER)
        third = _prepared_challenge(
            13,
            issued_at=TWO_MINUTES_LATER,
            physical_resource_lock_id=physical_lock,
        )
        with self.transactions.transaction() as scope:
            result = self.store.prepare_challenge(
                scope=scope,
                challenge=third,
                now=TWO_MINUTES_LATER,
            )

        self.assertEqual(result.state, ComputerChallengePreparationState.APPROVED_EXISTS)
        self.assertIsNone(result.challenge)
        self.assertEqual(self.store.get_challenge(approved.challenge_id), approved)
        self.assertIsNone(self.store.get_challenge(third.challenge_id))

    def test_prepare_returns_resource_quarantined_for_intent_without_terminal(
        self,
    ) -> None:
        physical_resource = "intent-only-quarantine"
        approved = self._approve(
            self._prepare(
                _prepared_challenge(
                    14,
                    authority_scope="app_home:/tmp/quarantine-source",
                    physical_resource_lock_id=physical_resource,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(14_001),
            operation_id=_uuid(14_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        candidate = _prepared_challenge(
            15,
            issued_at=TWO_MINUTES_LATER,
            authority_scope="app_home:/tmp/quarantine-candidate",
            physical_resource_lock_id="intent-only-quarantine-alias",
        )
        _, _, source_binding = _PROVENANCE_BY_CHALLENGE_ID[approved.challenge_id]
        _, _, candidate_binding = _PROVENANCE_BY_CHALLENGE_ID[candidate.challenge_id]
        self.assertNotEqual(candidate.resource_reference, approved.resource_reference)
        self.assertNotEqual(
            candidate_binding.provider_resource_id,
            source_binding.provider_resource_id,
        )
        self.assertNotEqual(candidate.binding_digest, approved.binding_digest)
        self.assertEqual(
            candidate.physical_resource_lock_id,
            operation.physical_resource_lock_id,
        )
        counts_before = self.connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM computer_supervised_challenges) AS challenges,
                (SELECT COUNT(*) FROM computer_supervised_authorities) AS authorities,
                (SELECT COUNT(*) FROM computer_execution_operations) AS operations,
                (SELECT COUNT(*) FROM events) AS events
            """
        ).fetchone()

        result = self._prepare_result(candidate, now=TWO_MINUTES_LATER)

        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        counts_after = self.connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM computer_supervised_challenges) AS challenges,
                (SELECT COUNT(*) FROM computer_supervised_authorities) AS authorities,
                (SELECT COUNT(*) FROM computer_execution_operations) AS operations,
                (SELECT COUNT(*) FROM events) AS events
            """
        ).fetchone()
        self.assertEqual(dict(counts_after), dict(counts_before))

    def test_prepare_allows_resource_after_exact_terminal_proof(self) -> None:
        physical_resource = "terminal-release"
        approved = self._approve(
            self._prepare(
                _prepared_challenge(
                    16,
                    physical_resource_lock_id=physical_resource,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent = self._record_intent(
            approved,
            authority_id=_uuid(16_001),
            operation_id=_uuid(16_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self._terminalize(
            operation,
            intent,
            recorded_at=TWO_MINUTES_LATER,
        )
        candidate = _prepared_challenge(
            17,
            issued_at=TWO_MINUTES_LATER,
            authority_scope="app_home:/tmp/terminal-release-next",
            physical_resource_lock_id=physical_resource,
        )

        result = self._prepare_result(candidate, now=TWO_MINUTES_LATER)

        self.assertEqual(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertEqual(result.challenge, candidate)
        self.assertEqual(self.store.get_challenge(candidate.challenge_id), candidate)

    def test_prepare_pages_intent_and_terminal_evidence_without_losing_proof(
        self,
    ) -> None:
        three_minutes_later = _timestamp(NOW, seconds=180)
        four_minutes_later = _timestamp(NOW, seconds=240)
        first = self._approve(
            self._prepare(_prepared_challenge(160)),
            now=ONE_MINUTE_LATER,
        )
        _, _, first_operation, first_intent = self._record_intent(
            first,
            authority_id=_uuid(160_001),
            operation_id=_uuid(160_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self._terminalize(
            first_operation,
            first_intent,
            recorded_at=TWO_MINUTES_LATER,
        )
        second = self._approve(
            self._prepare(
                _prepared_challenge(
                    161,
                    issued_at=TWO_MINUTES_LATER,
                ),
                now=TWO_MINUTES_LATER,
            ),
            now=TWO_MINUTES_LATER,
        )
        _, _, second_operation, second_intent = self._record_intent(
            second,
            authority_id=_uuid(161_001),
            operation_id=_uuid(161_002),
            recorded_at=TWO_MINUTES_LATER,
        )
        self._terminalize(
            second_operation,
            second_intent,
            recorded_at=three_minutes_later,
        )

        with patch(
            "branespace.data_layer.sqlite.computer_executions.store._EVENT_EVIDENCE_PAGE_SIZE",
            1,
        ):
            third = self._approve(
                self._prepare(
                    _prepared_challenge(
                        162,
                        issued_at=three_minutes_later,
                    ),
                    now=three_minutes_later,
                ),
                now=three_minutes_later,
            )
            self._record_intent(
                third,
                authority_id=_uuid(162_001),
                operation_id=_uuid(162_002),
                recorded_at=three_minutes_later,
            )
            candidate = _prepared_challenge(
                163,
                issued_at=four_minutes_later,
            )
            result = self._prepare_result(candidate, now=four_minutes_later)

        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))

    def test_quarantine_precedes_prepared_replacement_and_preserves_existing(
        self,
    ) -> None:
        physical_resource = "prepared-precedence"
        source = self._prepare(
            _prepared_challenge(
                18,
                authority_scope="app_home:/tmp/prepared-source",
                physical_resource_lock_id=physical_resource,
            )
        )
        existing = self._prepare(
            _prepared_challenge(
                19,
                authority_scope="app_home:/tmp/prepared-existing",
                physical_resource_lock_id=physical_resource,
            )
        )
        approved_source = self._approve(source, now=ONE_MINUTE_LATER)
        self._record_intent(
            approved_source,
            authority_id=_uuid(18_001),
            operation_id=_uuid(18_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        candidate = _prepared_challenge(
            20,
            issued_at=TWO_MINUTES_LATER,
            authority_scope=existing.authority_scope,
            physical_resource_lock_id=physical_resource,
        )

        result = self._prepare_result(candidate, now=TWO_MINUTES_LATER)

        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertEqual(self.store.get_challenge(existing.challenge_id), existing)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))

    def test_quarantine_precedes_approved_tuple_and_preserves_existing(
        self,
    ) -> None:
        physical_resource = "approved-precedence"
        source = self._prepare(
            _prepared_challenge(
                23,
                authority_scope="app_home:/tmp/approved-source",
                physical_resource_lock_id=physical_resource,
            )
        )
        existing_base = self._prepare(
            _prepared_challenge(
                24,
                authority_scope="app_home:/tmp/approved-existing",
                physical_resource_lock_id=physical_resource,
            )
        )
        approved_source = self._approve(source, now=ONE_MINUTE_LATER)
        existing = self._approve(existing_base, now=ONE_MINUTE_LATER)
        self._record_intent(
            approved_source,
            authority_id=_uuid(23_001),
            operation_id=_uuid(23_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        candidate = _prepared_challenge(
            25,
            issued_at=TWO_MINUTES_LATER,
            authority_scope=existing.authority_scope,
            physical_resource_lock_id=physical_resource,
        )

        result = self._prepare_result(candidate, now=TWO_MINUTES_LATER)

        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertEqual(self.store.get_challenge(existing.challenge_id), existing)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))

    def test_prepare_expires_stale_active_state_before_quarantine_check(self) -> None:
        physical_resource = "expiry-before-quarantine"
        old_issued = "2026-07-22T11:50:00Z"
        source = self._prepare(
            _prepared_challenge(
                26,
                issued_at=old_issued,
                authority_scope="app_home:/tmp/expiry-source",
                physical_resource_lock_id=physical_resource,
            ),
            now=old_issued,
        )
        stale = self._prepare(
            _prepared_challenge(
                27,
                issued_at=old_issued,
                authority_scope="app_home:/tmp/expiry-stale",
                physical_resource_lock_id=physical_resource,
            ),
            now=old_issued,
        )
        approved_source = self._approve(
            source,
            now="2026-07-22T11:51:00Z",
        )
        self._record_intent(
            approved_source,
            authority_id=_uuid(26_001),
            operation_id=_uuid(26_002),
            recorded_at="2026-07-22T11:51:00Z",
        )
        candidate = _prepared_challenge(
            28,
            physical_resource_lock_id=physical_resource,
        )

        result = self._prepare_result(candidate, now=NOW)

        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        expired = self.store.get_challenge(stale.challenge_id)
        assert expired is not None
        self.assertEqual(expired.state, ComputerSupervisedChallengeState.EXPIRED)
        self.assertEqual(
            expired.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.EXPIRED,
        )
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))

    def test_prepare_observes_committed_intent_from_another_connection(self) -> None:
        physical_resource = "cross-connection-commit"
        source = self._approve(
            self._prepare(
                _prepared_challenge(
                    29,
                    authority_scope="app_home:/tmp/cross-connection-source",
                    physical_resource_lock_id=physical_resource,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        candidate = _prepared_challenge(
            290,
            issued_at=TWO_MINUTES_LATER,
            authority_scope="app_home:/tmp/cross-connection-candidate",
            physical_resource_lock_id=physical_resource,
        )
        worker_ready = ThreadEvent()
        start_prepare = ThreadEvent()
        begin_dispatched = ThreadEvent()
        worker_done = ThreadEvent()
        observed: dict[str, object] = {}

        def prepare_from_other_connection() -> None:
            connection = connect_existing_database(database_path(self.app_home))
            try:
                connection.set_trace_callback(
                    lambda statement: (
                        begin_dispatched.set()
                        if statement.strip().upper() == "BEGIN IMMEDIATE"
                        else None
                    )
                )
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteComputerExecutionStore(
                    connection,
                    transactions=transactions,
                )
                worker_ready.set()
                if not start_prepare.wait(5):
                    observed["error"] = RuntimeError("prepare start was not released")
                    return
                with transactions.transaction() as scope:
                    observed["result"] = store.prepare_challenge(
                        scope=scope,
                        challenge=candidate,
                        now=TWO_MINUTES_LATER,
                    )
            except BaseException as exc:
                observed["error"] = exc
            finally:
                connection.close()
                worker_done.set()

        worker = Thread(target=prepare_from_other_connection, daemon=True)
        worker.start()
        try:
            self.assertTrue(worker_ready.wait(5))
            with self.transactions.transaction() as scope:
                self._record_intent_in_scope(
                    scope=scope,
                    approved=source,
                    authority_id=_uuid(29_001),
                    operation_id=_uuid(29_002),
                    recorded_at=ONE_MINUTE_LATER,
                )
                start_prepare.set()
                self.assertTrue(begin_dispatched.wait(5))
                self.assertFalse(worker_done.wait(0.05))
        finally:
            start_prepare.set()
            worker_done.wait(5)
            worker.join(5)

        self.assertFalse(worker.is_alive())
        self.assertNotIn("error", observed)
        result = observed.get("result")
        self.assertIsInstance(result, ComputerChallengePreparationResult)
        assert isinstance(result, ComputerChallengePreparationResult)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))

    def test_prepare_ignores_rolled_back_intent_from_another_connection(self) -> None:
        physical_resource = "cross-connection-rollback"
        source = self._approve(
            self._prepare(
                _prepared_challenge(
                    291,
                    authority_scope="app_home:/tmp/cross-rollback-source",
                    physical_resource_lock_id=physical_resource,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        candidate = _prepared_challenge(
            292,
            issued_at=TWO_MINUTES_LATER,
            authority_scope="app_home:/tmp/cross-rollback-candidate",
            physical_resource_lock_id=physical_resource,
        )
        worker_ready = ThreadEvent()
        start_prepare = ThreadEvent()
        begin_dispatched = ThreadEvent()
        worker_done = ThreadEvent()
        observed: dict[str, object] = {}

        def prepare_from_other_connection() -> None:
            connection = connect_existing_database(database_path(self.app_home))
            try:
                connection.set_trace_callback(
                    lambda statement: (
                        begin_dispatched.set()
                        if statement.strip().upper() == "BEGIN IMMEDIATE"
                        else None
                    )
                )
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteComputerExecutionStore(
                    connection,
                    transactions=transactions,
                )
                worker_ready.set()
                if not start_prepare.wait(5):
                    observed["error"] = RuntimeError("prepare start was not released")
                    return
                with transactions.transaction() as scope:
                    observed["result"] = store.prepare_challenge(
                        scope=scope,
                        challenge=candidate,
                        now=TWO_MINUTES_LATER,
                    )
            except BaseException as exc:
                observed["error"] = exc
            finally:
                connection.close()
                worker_done.set()

        worker = Thread(target=prepare_from_other_connection, daemon=True)
        worker.start()
        try:
            self.assertTrue(worker_ready.wait(5))
            with (
                self.assertRaisesRegex(RuntimeError, "force T1 rollback"),
                self.transactions.transaction() as scope,
            ):
                self._record_intent_in_scope(
                    scope=scope,
                    approved=source,
                    authority_id=_uuid(291_001),
                    operation_id=_uuid(291_002),
                    recorded_at=ONE_MINUTE_LATER,
                )
                start_prepare.set()
                self.assertTrue(begin_dispatched.wait(5))
                self.assertFalse(worker_done.wait(0.05))
                raise RuntimeError("force T1 rollback")
        finally:
            start_prepare.set()
            worker_done.wait(5)
            worker.join(5)

        self.assertFalse(worker.is_alive())
        self.assertNotIn("error", observed)
        result = observed.get("result")
        self.assertIsInstance(result, ComputerChallengePreparationResult)
        assert isinstance(result, ComputerChallengePreparationResult)
        self.assertEqual(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertEqual(result.challenge, candidate)
        self.assertEqual(self.store.get_challenge(source.challenge_id), source)
        self.assertEqual(self.store.get_challenge(candidate.challenge_id), candidate)

    def test_prepare_fails_closed_without_mutation_on_malformed_intent_evidence(
        self,
    ) -> None:
        existing = self._prepare(
            _prepared_challenge(
                293,
                authority_scope="app_home:/tmp/malformed-evidence",
            )
        )
        self.events.append(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload={},
        )
        candidate = _prepared_challenge(
            294,
            issued_at=ONE_MINUTE_LATER,
            authority_scope=existing.authority_scope,
        )
        counts_before = self.connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM computer_supervised_challenges) AS challenges,
                (SELECT COUNT(*) FROM events) AS events
            """
        ).fetchone()

        with (
            self.assertRaises(ComputerExecutionPersistenceError),
            self.transactions.transaction() as scope,
        ):
            self.store.prepare_challenge(
                scope=scope,
                challenge=candidate,
                now=ONE_MINUTE_LATER,
            )

        self.assertEqual(self.store.get_challenge(existing.challenge_id), existing)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        counts_after = self.connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM computer_supervised_challenges) AS challenges,
                (SELECT COUNT(*) FROM events) AS events
            """
        ).fetchone()
        self.assertEqual(dict(counts_after), dict(counts_before))

    def test_prepare_expires_every_stale_active_state_before_insertion(self) -> None:
        old_issued = "2026-07-22T11:50:00Z"
        old_prepared = self._prepare(
            _prepared_challenge(20, issued_at=old_issued),
            now=old_issued,
        )
        old_approved_base = self._prepare(
            _prepared_challenge(21, issued_at=old_issued),
            now=old_issued,
        )
        old_approved = self._approve(
            old_approved_base,
            now="2026-07-22T11:51:00Z",
        )

        current = _prepared_challenge(22)
        self._prepare(current)

        expired_prepared = self.store.get_challenge(old_prepared.challenge_id)
        expired_approved = self.store.get_challenge(old_approved.challenge_id)
        assert expired_prepared is not None
        assert expired_approved is not None
        for expired in (expired_prepared, expired_approved):
            self.assertEqual(expired.state, ComputerSupervisedChallengeState.EXPIRED)
            self.assertEqual(
                expired.invalidation_code,
                ComputerSupervisedChallengeInvalidationCode.EXPIRED,
            )
            self.assertEqual(expired.state_changed_at, NOW)
        self.assertIsNone(expired_prepared.approved_at)
        self.assertEqual(expired_approved.approved_at, old_approved.approved_at)

    def test_access_atomically_expires_prepared_and_approved_at_boundary(self) -> None:
        prepared = self._prepare(_prepared_challenge(30))
        approved_base = self._prepare(_prepared_challenge(31))
        approved = self._approve(approved_base, now=ONE_MINUTE_LATER)

        for challenge in (prepared, approved):
            with self.subTest(state=challenge.state):
                with self.transactions.transaction() as scope:
                    accessed = self.store.access_challenge(
                        scope=scope,
                        challenge_id=challenge.challenge_id,
                        now=FIVE_MINUTES_LATER,
                    )
                assert accessed is not None
                self.assertEqual(accessed.state, ComputerSupervisedChallengeState.EXPIRED)
                self.assertEqual(
                    accessed.invalidation_code,
                    ComputerSupervisedChallengeInvalidationCode.EXPIRED,
                )

    def test_compare_and_set_supports_same_second_and_rejects_replay(self) -> None:
        prepared = self._prepare(_prepared_challenge(40))
        approved = approve_computer_supervised_challenge(
            prepared,
            transitioned_at=prepared.issued_at,
        )
        with self.transactions.transaction() as scope:
            persisted = self.store.compare_and_set_challenge(
                scope=scope,
                expected=prepared,
                replacement=approved,
            )
        self.assertEqual(persisted.state_changed_at, prepared.state_changed_at)

        with (
            self.assertRaises(ComputerExecutionCompareAndSetError),
            self.transactions.transaction() as scope,
        ):
            self.store.compare_and_set_challenge(
                scope=scope,
                expected=prepared,
                replacement=approved,
            )

    def test_database_wide_active_limit_and_replacement_at_capacity(self) -> None:
        challenges = tuple(
            _prepared_challenge(
                1_000 + index,
                authority_scope=f"app_home:/tmp/brane-{index}",
            )
            for index in range(COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES)
        )
        with self.transactions.transaction() as scope:
            for challenge in challenges:
                result = self.store.prepare_challenge(
                    scope=scope,
                    challenge=challenge,
                    now=NOW,
                )
                self.assertEqual(result.state, ComputerChallengePreparationState.PREPARED)
            blocked = self.store.prepare_challenge(
                scope=scope,
                challenge=_prepared_challenge(
                    2_000,
                    authority_scope="app_home:/tmp/over-limit",
                ),
                now=NOW,
            )
        self.assertEqual(
            blocked.state,
            ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
        )

        replaced = _prepared_challenge(
            2_001,
            issued_at=ONE_MINUTE_LATER,
            authority_scope=challenges[0].authority_scope,
            physical_resource_lock_id=challenges[0].physical_resource_lock_id,
        )
        with self.transactions.transaction() as scope:
            result = self.store.prepare_challenge(
                scope=scope,
                challenge=replaced,
                now=ONE_MINUTE_LATER,
            )
        self.assertEqual(result.state, ComputerChallengePreparationState.PREPARED)
        count = self.connection.execute(
            """
            SELECT COUNT(*) AS count
            FROM computer_supervised_challenges
            WHERE state IN ('prepared', 'approved')
            """
        ).fetchone()["count"]
        self.assertEqual(count, COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES)

    def test_intent_operation_round_trips_and_reconstructs_restart_quarantine(self) -> None:
        prepared = self._prepare(_prepared_challenge(50))
        approved = self._approve(prepared, now=ONE_MINUTE_LATER)
        _, authority, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(50_001),
            operation_id=_uuid(50_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self.assertEqual(self.store.get_authority(authority.authority_id), authority)
        self.assertEqual(self.store.get_operation(operation.operation_id), operation)

        self.connection.close()
        self.connection = connect_existing_database(database_path(self.app_home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLiteComputerExecutionStore(
            self.connection,
            transactions=self.transactions,
        )
        self.events = SQLiteEventStore(self.connection)
        unresolved = self.store.get_unresolved_operation_by_physical_resource_lock(
            operation.physical_resource_lock_id
        )
        self.assertEqual(unresolved, operation)

    def test_operation_inspection_reconstructs_exact_event_backed_provenance(self) -> None:
        prepared = self._prepare(_prepared_challenge(51))
        approved = self._approve(prepared, now=ONE_MINUTE_LATER)
        consumed, authority, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(51_001),
            operation_id=_uuid(51_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        limits, policy, binding = _PROVENANCE_BY_CHALLENGE_ID[consumed.challenge_id]

        intent_inspection = self.store.inspect_operation(operation.operation_id)
        self.assertIsNotNone(intent_inspection)
        assert intent_inspection is not None
        self.assertEqual(intent_inspection.operation, operation)
        self.assertEqual(intent_inspection.authority, authority)
        self.assertEqual(intent_inspection.binding, binding)
        self.assertEqual(intent_inspection.policy, policy)
        self.assertEqual(intent_inspection.limits, limits)
        self.assertFalse(intent_inspection.terminal_present)
        self.assertIsNotNone(intent_inspection.quarantine)
        assert intent_inspection.quarantine is not None
        self.assertEqual(
            intent_inspection.quarantine.physical_resource_lock_id,
            intent_fact.physical_resource_lock_id,
        )

        terminal, _ = self._terminalize(
            operation,
            intent_fact,
            recorded_at=TWO_MINUTES_LATER,
        )
        terminal_inspection = self.store.inspect_operation(operation.operation_id)
        self.assertIsNotNone(terminal_inspection)
        assert terminal_inspection is not None
        self.assertEqual(terminal_inspection.operation, terminal)
        self.assertTrue(terminal_inspection.terminal_present)
        self.assertIsNone(terminal_inspection.quarantine)
        self.assertIsNone(self.store.inspect_operation(_uuid(51_999)))

    def test_operation_inspection_rejects_duplicate_canonical_intent_evidence(
        self,
    ) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(52)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(52_001),
            operation_id=_uuid(52_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self._terminalize(
            operation,
            intent_fact,
            recorded_at=TWO_MINUTES_LATER,
        )
        self.events.append(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload=intent_fact.payload,
        )

        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "ambiguous canonical intent evidence",
        ):
            self.store.inspect_operation(operation.operation_id)
        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (operation.physical_resource_lock_id,),
        )

    def test_operation_inspection_rejects_duplicate_canonical_terminal_evidence(
        self,
    ) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(53)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(53_001),
            operation_id=_uuid(53_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        _, terminal_event_id = self._terminalize(
            operation,
            intent_fact,
            recorded_at=TWO_MINUTES_LATER,
        )
        terminal_event = self.events.get_event(terminal_event_id)
        assert terminal_event is not None
        self.events.append(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload=terminal_event.payload,
        )

        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "ambiguous canonical terminal evidence",
        ):
            self.store.inspect_operation(operation.operation_id)
        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (operation.physical_resource_lock_id,),
        )

    def test_intent_inspection_rejects_unprojected_terminal_evidence(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(531)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(531_001),
            operation_id=_uuid(531_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        _, _, binding = _PROVENANCE_BY_CHALLENGE_ID[operation.challenge_id]
        terminal_fact = build_computer_execution_terminal_fact(
            intent=intent_fact,
            intent_event_id=operation.intent_event_id,
            response=ComputerExecutionResponse.from_payload(
                {"schema_version": 1, "outcome": "launch_failed"},
                contract_id=binding.contract_id,
            ),
            recorded_at=TWO_MINUTES_LATER,
        )
        self.events.append(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload=terminal_fact.payload,
        )

        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "conflicting canonical terminal evidence",
        ):
            self.store.inspect_operation(operation.operation_id)
        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (operation.physical_resource_lock_id,),
        )

    def test_terminal_proof_filters_operation_before_requiring_event_actor(self) -> None:
        first_approved = self._approve(
            self._prepare(_prepared_challenge(532)),
            now=ONE_MINUTE_LATER,
        )
        _, _, first_operation, first_intent = self._record_intent(
            first_approved,
            authority_id=_uuid(532_001),
            operation_id=_uuid(532_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        first_terminal, _ = self._terminalize(
            first_operation,
            first_intent,
            recorded_at=TWO_MINUTES_LATER,
        )
        second_approved = self._approve(
            self._prepare(_prepared_challenge(533)),
            now=ONE_MINUTE_LATER,
        )
        _, _, second_operation, second_intent = self._record_intent(
            second_approved,
            authority_id=_uuid(533_001),
            operation_id=_uuid(533_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        _, _, second_binding = _PROVENANCE_BY_CHALLENGE_ID[second_operation.challenge_id]
        unrelated_terminal = build_computer_execution_terminal_fact(
            intent=second_intent,
            intent_event_id=second_operation.intent_event_id,
            response=ComputerExecutionResponse.from_payload(
                {"schema_version": 1, "outcome": "launch_failed"},
                contract_id=second_binding.contract_id,
            ),
            recorded_at=TWO_MINUTES_LATER,
        )
        self.events.append(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
            actor_id="another.actor",
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload=unrelated_terminal.payload,
        )

        inspection = self.store.inspect_operation(first_operation.operation_id)
        self.assertIsNotNone(inspection)
        assert inspection is not None
        self.assertEqual(inspection.operation, first_terminal)
        self.assertTrue(inspection.terminal_present)

    def test_terminal_proof_requires_canonical_event_sequence_after_intent(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(54)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(54_001),
            operation_id=_uuid(54_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        _, terminal_event_id = self._terminalize(
            operation,
            intent_fact,
            recorded_at=TWO_MINUTES_LATER,
        )
        terminal_event = self.events.get_event(terminal_event_id)
        assert terminal_event is not None
        self.connection.execute("DROP TRIGGER events_no_update")
        self.connection.execute(
            "UPDATE events SET sequence = ? WHERE id = ?",
            (terminal_event.sequence + 1, operation.intent_event_id),
        )
        self.connection.execute(
            """
            CREATE TRIGGER events_no_update
            BEFORE UPDATE ON events
            BEGIN
                SELECT RAISE(ABORT, 'events are append-only');
            END
            """
        )

        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "does not follow its canonical intent",
        ):
            self.store.inspect_operation(operation.operation_id)
        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (operation.physical_resource_lock_id,),
        )

    def test_intent_projection_rejects_an_invalid_canonical_fact(self) -> None:
        prepared = self._prepare(_prepared_challenge(55))
        approved = self._approve(prepared, now=ONE_MINUTE_LATER)
        consumed = consume_computer_supervised_challenge(
            approved,
            transitioned_at=ONE_MINUTE_LATER,
            authority_id=_uuid(55_001),
            operation_id=_uuid(55_002),
        )
        authority = seal_computer_supervised_authority(consumed)

        with (
            self.assertRaisesRegex(
                ComputerExecutionPersistenceError,
                "intent operation lacks its exact canonical fact",
            ),
            self.transactions.transaction() as scope,
        ):
            self.store.compare_and_set_challenge(
                scope=scope,
                expected=approved,
                replacement=consumed,
            )
            self.store.create_authority(scope=scope, authority=authority)
            invalid_intent = self.events.append(
                event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
                actor_id=COMPUTER_EXECUTION_ACTOR_ID,
                source=COMPUTER_EXECUTION_EVENT_SOURCE,
                payload={},
            )
            operation = create_intent_computer_execution_operation(
                challenge=consumed,
                authority=authority,
                intent_event_id=invalid_intent.id,
                http_idempotency_request_digest=None,
                recorded_at=ONE_MINUTE_LATER,
            )
            self.store.create_intent_operation(scope=scope, operation=operation)

        self.assertEqual(self.store.get_challenge(approved.challenge_id), approved)
        self.assertIsNone(self.store.get_authority(authority.authority_id))

    def test_terminal_projection_rejects_an_invalid_terminal_fact(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(56)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(56_001),
            operation_id=_uuid(56_002),
            recorded_at=ONE_MINUTE_LATER,
        )

        with (
            self.assertRaisesRegex(
                ComputerExecutionPersistenceError,
                "terminal operation lacks its exact canonical fact",
            ),
            self.transactions.transaction() as scope,
        ):
            invalid_terminal = self.events.append(
                event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
                actor_id=COMPUTER_EXECUTION_ACTOR_ID,
                source=COMPUTER_EXECUTION_EVENT_SOURCE,
                payload={},
            )
            replacement = terminalize_computer_execution_operation(
                operation,
                terminal_event_id=invalid_terminal.id,
                provider_outcome="launch_failed",
                recorded_at=TWO_MINUTES_LATER,
            )
            self.store.terminalize_operation(
                scope=scope,
                expected=operation,
                replacement=replacement,
            )

        self.assertEqual(self.store.get_operation(operation.operation_id), operation)
        self.assertEqual(
            self.store.get_unresolved_operation_by_physical_resource_lock(
                operation.physical_resource_lock_id
            ),
            operation,
        )

    def test_physical_resource_conflict_rolls_back_every_second_intent_write(self) -> None:
        physical_lock = _digest(777)
        first = self._approve(
            self._prepare(
                _prepared_challenge(
                    60,
                    authority_scope="app_home:/tmp/first",
                    physical_resource_lock_id=physical_lock,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        second = self._approve(
            self._prepare(
                _prepared_challenge(
                    61,
                    authority_scope="app_home:/tmp/second",
                    physical_resource_lock_id=physical_lock,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        self._record_intent(
            first,
            authority_id=_uuid(60_001),
            operation_id=_uuid(60_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        event_count_before = self.connection.execute(
            "SELECT COUNT(*) AS count FROM events"
        ).fetchone()["count"]

        consumed = consume_computer_supervised_challenge(
            second,
            transitioned_at=TWO_MINUTES_LATER,
            authority_id=_uuid(61_001),
            operation_id=_uuid(61_002),
        )
        authority = seal_computer_supervised_authority(consumed)
        limits, policy, binding = _PROVENANCE_BY_CHALLENGE_ID[consumed.challenge_id]
        intent_fact = build_computer_execution_intent_fact(
            challenge=consumed,
            authority=authority,
            binding=binding,
            policy=policy,
            limits=limits,
            http_idempotency_request_digest=None,
            recorded_at=TWO_MINUTES_LATER,
        )
        with (
            self.assertRaises(ComputerExecutionResourceLockedError),
            self.transactions.transaction() as scope,
        ):
            self.store.compare_and_set_challenge(
                scope=scope,
                expected=second,
                replacement=consumed,
            )
            self.store.create_authority(scope=scope, authority=authority)
            event = self.events.append(
                event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
                actor_id=COMPUTER_EXECUTION_ACTOR_ID,
                source=COMPUTER_EXECUTION_EVENT_SOURCE,
                payload=intent_fact.payload,
            )
            operation = create_intent_computer_execution_operation(
                challenge=consumed,
                authority=authority,
                intent_event_id=event.id,
                http_idempotency_request_digest=None,
                recorded_at=TWO_MINUTES_LATER,
            )
            self.store.create_intent_operation(scope=scope, operation=operation)

        self.assertEqual(self.store.get_challenge(second.challenge_id), second)
        self.assertIsNone(self.store.get_authority(authority.authority_id))
        self.assertIsNone(self.store.get_operation(consumed.operation_id or ""))
        event_count_after = self.connection.execute(
            "SELECT COUNT(*) AS count FROM events"
        ).fetchone()["count"]
        self.assertEqual(event_count_after, event_count_before)

    def test_terminalization_releases_the_partial_resource_lock(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(70)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, intent_fact = self._record_intent(
            approved,
            authority_id=_uuid(70_001),
            operation_id=_uuid(70_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        persisted, _ = self._terminalize(
            operation,
            intent_fact,
            recorded_at=TWO_MINUTES_LATER,
        )

        self.assertEqual(persisted.state.value, "terminal_recorded")
        self.assertIsNone(
            self.store.get_unresolved_operation_by_physical_resource_lock(
                operation.physical_resource_lock_id
            )
        )

    def test_quarantine_lists_use_canonical_locks_and_deduplicate_in_event_order(
        self,
    ) -> None:
        shared_resource = "shared-quarantine-resource"
        first = self._approve(
            self._prepare(
                _prepared_challenge(
                    701,
                    physical_resource_lock_id=shared_resource,
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        _, _, first_operation, first_intent = self._record_intent(
            first,
            authority_id=_uuid(701_001),
            operation_id=_uuid(701_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        first_terminal, _ = self._terminalize(
            first_operation,
            first_intent,
            recorded_at=TWO_MINUTES_LATER,
        )
        second = self._approve(
            self._prepare(
                _prepared_challenge(
                    702,
                    issued_at=TWO_MINUTES_LATER,
                    physical_resource_lock_id=shared_resource,
                ),
                now=TWO_MINUTES_LATER,
            ),
            now=TWO_MINUTES_LATER,
        )
        _, _, second_operation, _ = self._record_intent(
            second,
            authority_id=_uuid(702_001),
            operation_id=_uuid(702_002),
            recorded_at=TWO_MINUTES_LATER,
        )

        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (second_operation.physical_resource_lock_id,),
        )
        self.assertEqual(
            self.store.list_quarantining_operations(),
            (second_operation,),
        )

        self.connection.execute(
            """
            UPDATE computer_execution_operations
            SET provider_outcome = 'completed'
            WHERE operation_id = ?
            """,
            (first_terminal.operation_id,),
        )
        corrupt_first = self.store.get_operation(first_terminal.operation_id)
        assert corrupt_first is not None
        moved_lock = _digest(702_999)
        self.connection.execute(
            """
            UPDATE computer_execution_operations
            SET physical_resource_lock_id = ?
            WHERE operation_id = ?
            """,
            (moved_lock, second_operation.operation_id),
        )
        moved_second = self.store.get_operation(second_operation.operation_id)
        assert moved_second is not None

        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (first_intent.physical_resource_lock_id,),
        )
        self.assertNotEqual(
            first_intent.physical_resource_lock_id,
            moved_second.physical_resource_lock_id,
        )
        self.assertEqual(
            self.store.list_quarantining_operations(),
            (corrupt_first, moved_second),
        )

    def test_corrupt_terminal_projection_remains_quarantining_and_blocks_reuse(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(71)),
            now=ONE_MINUTE_LATER,
        )
        already_approved = self._approve(
            self._prepare(_prepared_challenge(72)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(71_001),
            operation_id=_uuid(71_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        invalid_terminal = self.events.append(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
            actor_id=COMPUTER_EXECUTION_ACTOR_ID,
            source=COMPUTER_EXECUTION_EVENT_SOURCE,
            payload={},
        )
        terminal = terminalize_computer_execution_operation(
            operation,
            terminal_event_id=invalid_terminal.id,
            provider_outcome="launch_failed",
            recorded_at=TWO_MINUTES_LATER,
        )
        self.connection.execute(
            """
            UPDATE computer_execution_operations
            SET state = ?, terminal_event_id = ?, provider_outcome = ?, updated_at = ?
            WHERE operation_id = ?
            """,
            (
                terminal.state.value,
                terminal.terminal_event_id,
                terminal.provider_outcome,
                terminal.updated_at,
                terminal.operation_id,
            ),
        )

        self.assertEqual(
            self.store.get_unresolved_operation_by_physical_resource_lock(
                operation.physical_resource_lock_id
            ),
            terminal,
        )

        candidate = _prepared_challenge(720)
        result = self._prepare_result(candidate, now=NOW)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        with self.assertRaises(ComputerExecutionResourceLockedError):
            self._record_intent(
                already_approved,
                authority_id=_uuid(72_001),
                operation_id=_uuid(72_002),
                recorded_at=TWO_MINUTES_LATER,
            )
        self.assertEqual(
            self.store.get_challenge(already_approved.challenge_id),
            already_approved,
        )

    def test_moved_intent_projection_remains_owned_by_its_canonical_event_lock(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(73)),
            now=ONE_MINUTE_LATER,
        )
        already_approved = self._approve(
            self._prepare(_prepared_challenge(74)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(73_001),
            operation_id=_uuid(73_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        moved_lock = _digest(73_999)
        self.assertNotEqual(moved_lock, operation.physical_resource_lock_id)
        self.connection.execute(
            """
            UPDATE computer_execution_operations
            SET physical_resource_lock_id = ?
            WHERE operation_id = ?
            """,
            (moved_lock, operation.operation_id),
        )
        moved = self.store.get_operation(operation.operation_id)
        assert moved is not None

        self.assertEqual(
            self.store.get_unresolved_operation_by_physical_resource_lock(
                operation.physical_resource_lock_id
            ),
            moved,
        )
        candidate = _prepared_challenge(740)
        result = self._prepare_result(candidate, now=NOW)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        with self.assertRaises(ComputerExecutionResourceLockedError):
            self._record_intent(
                already_approved,
                authority_id=_uuid(74_001),
                operation_id=_uuid(74_002),
                recorded_at=TWO_MINUTES_LATER,
            )
        self.assertEqual(
            self.store.get_challenge(already_approved.challenge_id),
            already_approved,
        )

    def test_deleted_intent_projection_remains_quarantining_after_restart(self) -> None:
        approved = self._approve(
            self._prepare(_prepared_challenge(75)),
            now=ONE_MINUTE_LATER,
        )
        already_approved = self._approve(
            self._prepare(_prepared_challenge(76)),
            now=ONE_MINUTE_LATER,
        )
        _, _, operation, _ = self._record_intent(
            approved,
            authority_id=_uuid(75_001),
            operation_id=_uuid(75_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        self.connection.execute("PRAGMA foreign_keys = OFF")
        self.connection.execute(
            "DELETE FROM computer_execution_operations WHERE operation_id = ?",
            (operation.operation_id,),
        )
        self.connection.execute("PRAGMA foreign_keys = ON")

        self.connection.close()
        self.connection = connect_existing_database(database_path(self.app_home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLiteComputerExecutionStore(
            self.connection,
            transactions=self.transactions,
        )
        self.events = SQLiteEventStore(self.connection)

        self.assertEqual(
            self.store.list_quarantining_physical_resource_lock_ids(),
            (operation.physical_resource_lock_id,),
        )
        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "canonical computer execution intent lacks its operation projection",
        ):
            self.store.list_quarantining_operations()
        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "canonical computer execution intent lacks its operation projection",
        ):
            self.store.get_unresolved_operation_by_physical_resource_lock(
                operation.physical_resource_lock_id
            )

        candidate = _prepared_challenge(760)
        result = self._prepare_result(candidate, now=NOW)
        self.assertEqual(
            result.state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        self.assertIsNone(result.challenge)
        self.assertIsNone(self.store.get_challenge(candidate.challenge_id))
        with self.assertRaises(ComputerExecutionPersistenceError):
            self._record_intent(
                already_approved,
                authority_id=_uuid(76_001),
                operation_id=_uuid(76_002),
                recorded_at=TWO_MINUTES_LATER,
            )
        self.assertEqual(
            self.store.get_challenge(already_approved.challenge_id),
            already_approved,
        )

    def test_corrupt_direct_sql_evidence_fails_closed_on_read(self) -> None:
        challenge = self._prepare(_prepared_challenge(80))
        self.connection.execute("PRAGMA ignore_check_constraints = ON")
        self.connection.execute(
            """
            UPDATE computer_supervised_challenges
            SET binding_digest = 'not-a-digest'
            WHERE challenge_id = ?
            """,
            (challenge.challenge_id,),
        )
        self.connection.execute("PRAGMA ignore_check_constraints = OFF")

        with self.assertRaisesRegex(
            ComputerExecutionPersistenceError,
            "durable supervised challenge is invalid",
        ):
            self.store.get_challenge(challenge.challenge_id)

    def test_invalid_timestamp_direct_write_is_rejected_by_sqlite(self) -> None:
        challenge = self._prepare(_prepared_challenge(81))
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                """
                UPDATE computer_supervised_challenges
                SET issued_at = 'not-a-time'
                WHERE challenge_id = ?
                """,
                (challenge.challenge_id,),
            )


class ComputerExecutionMigrationRestartTests(unittest.TestCase):
    def test_exact_records_survive_a_fresh_database_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_existing_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteComputerExecutionStore(connection, transactions=transactions)
                challenge = _prepared_challenge(90)
                with transactions.transaction() as scope:
                    result = store.prepare_challenge(
                        scope=scope,
                        challenge=challenge,
                        now=NOW,
                    )
                self.assertEqual(result.challenge, challenge)

            with closing(connect_existing_database(database_path(app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                store = SQLiteComputerExecutionStore(connection, transactions=transactions)
                self.assertEqual(store.get_challenge(challenge.challenge_id), challenge)


if __name__ == "__main__":
    unittest.main()
