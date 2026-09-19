from __future__ import annotations

import hashlib
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_EVENT_SOURCE,
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
    ComputerExecutionIntentFact,
)
from branespace.kernel.domain.computer.executions.execution_intent_facts import (
    build_computer_execution_intent_fact,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
    create_intent_computer_execution_operation,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.execution_terminal_facts import (
    build_computer_execution_terminal_fact,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    consume_computer_supervised_challenge,
    create_prepared_computer_supervised_challenge,
    seal_computer_supervised_authority,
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
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_mounted_computer_resource,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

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


class _ComputerExecutionSQLiteFixtureMixin:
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
