from __future__ import annotations

import base64
import hmac
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace as replace
from datetime import UTC, datetime
from unittest.mock import patch

import branespace.app.services.agents.runs.sequential.http.owner.initial_challenge as http_initial
import branespace.app.services.governance.local_access.web_shell_presenter.registry as web_registry
from branespace.app.services.agents.runs.sequential.http.owner.initial_challenge import (
    abandon_prepared_local_http_sequential_run,
    apply_verified_web_local_http_sequential_run_decision,
    preflight_local_http_sequential_run_start,
)
from branespace.app.services.agents.runs.sequential.http.owner.preparation import (
    prepare_memory_bound_local_http_sequential_run,
    prepare_memory_disabled_local_http_sequential_run,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    SequentialRunInitialChallengePersistenceOutcomeUnknownError,
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    LocalHttpSequentialRunPreparationReason,
    LocalHttpSequentialRunPreparationResult,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProof,
    WebShellPresenterSession,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengePacket,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.support.agents.sequential.public_preparation import public_runtime_fixture
from tests.support.agents.sequential.runtime import (
    AGENT_PROVIDER_ID,
    SequentialRuntimeFixture,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)
from tests.support.memory.operations.operation_plans import PROVIDER_ONE_PLUGIN_ID, _provider_id
from tests.support.secrets.recording_vault import RecordingReadWriteVault

_PRIVATE_GOAL = "http-preparation-private-goal-59bde03d"
_SHELL_ORIGIN = "http://127.0.0.1:8766"
_MEMORY_SCOPE_ID = "fixture.memory.scope.sequential.v1"
_MEMORY_RECALL_PROVIDER_ID = _provider_id(1, "recall")
_MEMORY_OBSERVE_PROVIDER_ID = _provider_id(1, "observe")


def _http_fixture(subdirectory: str = "", **options):
    return public_runtime_fixture(subdirectory=subdirectory, goal_text=_PRIVATE_GOAL, **options)


def _abandon_on_exit(cleanup: ExitStack, result: LocalHttpSequentialRunPreparationResult) -> None:
    if result.prepared is not None:
        cleanup.callback(abandon_prepared_local_http_sequential_run, prepared=result.prepared)


def _prepare_web(fixture: SequentialRuntimeFixture, presenter: _WebPresenter, session_id: str):
    return _prepare_disabled(
        fixture,
        authority_scope=_authority_scope(fixture),
        shell_origin=_SHELL_ORIGIN,
        registry=presenter.registry,
        presenter_session_id=session_id,
        approval_requirement="per_operation",
    )


class SequentialAgentHttpPreparationTests(unittest.TestCase):
    def test_web_approval_uncertainty_fences_retry_and_start(self) -> None:
        with _http_fixture() as fixture, _web_presenter(fixture) as presenter:
            result = _prepare_web(fixture, presenter, presenter.session.presenter_session_id)
            with ExitStack() as cleanup:
                _abandon_on_exit(cleanup, result)
                prepared = result.prepared
                assert prepared is not None
                packet = prepared.prepare_result.challenge_packet
                challenge = _durable_challenge(fixture, packet)
                proof = _proof(
                    challenge=challenge,
                    session=presenter.session,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                )
                with patch.object(
                    http_initial,
                    "apply_verified_web_sequential_run_challenge_decision_with_receipt",
                    side_effect=(SequentialRunInitialChallengePersistenceOutcomeUnknownError()),
                ) as approval_cas:
                    approval = dict(
                        prepared=prepared,
                        challenge_packet=packet,
                        decision=SequentialRunApprovalDecisionValue.APPROVE,
                        presenter_proof=proof,
                    )
                    uncertain = apply_verified_web_local_http_sequential_run_decision(**approval)
                    retry = apply_verified_web_local_http_sequential_run_decision(**approval)
                self.assertIs(
                    uncertain.state,
                    SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN,
                )
                self.assertIs(
                    retry.state,
                    SequentialRunApprovalDecisionResultState.UNAVAILABLE,
                )
                approval_cas.assert_called_once()
                self.assertIs(
                    _durable_challenge(fixture, packet).state,
                    SequentialRunSupervisedChallengeState.PREPARED,
                )
                with self.assertRaises(RuntimeError):
                    preflight_local_http_sequential_run_start(
                        prepared=prepared,
                        challenge_packet=packet,
                        verified_authority_scope=_authority_scope(fixture),
                    )

    def test_memory_bound_http_preparation_grants_private_authority(self) -> None:
        with _http_fixture(memory_mode="bound") as fixture:
            result = _prepare_bound(fixture)
            with ExitStack() as cleanup:
                _abandon_on_exit(cleanup, result)
                self.assertIs(
                    result.state,
                    SequentialRunInitialChallengePreparationState.PREPARED,
                )
                self.assertIs(result.reason, LocalHttpSequentialRunPreparationReason.PREPARED)
                prepared = result.prepared
                assert prepared is not None
                plan = prepared.prepare_result.plan.payload
                request = prepared.prepare_result.challenge_packet.prepare_request.payload
                self.assertEqual(plan["command_origin"], "local.http")
                self.assertEqual(plan["memory_mode"], "bound")
                self.assertEqual(plan["memory_plugin_id"], PROVIDER_ONE_PLUGIN_ID)
                self.assertEqual(
                    plan["memory_recall_provider_id"],
                    _MEMORY_RECALL_PROVIDER_ID,
                )
                self.assertEqual(
                    plan["memory_observe_provider_id"],
                    _MEMORY_OBSERVE_PROVIDER_ID,
                )
                self.assertEqual(plan["memory_scope_id"], _MEMORY_SCOPE_ID)
                self.assertEqual(request["memory_mode"], "bound")
                self.assertIsNone(plan["presenter_session_id"])


class _WebPresenter:
    def __init__(
        self,
        registry: InMemoryWebShellPresenterRegistry,
        session: WebShellPresenterSession,
        clock: _UtcClock,
    ) -> None:
        self.registry = registry
        self.session = session
        self.clock = clock


class _UtcClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


@contextmanager
def _web_presenter(
    fixture: SequentialRuntimeFixture,
    *,
    host_generation_id: str | None = None,
    session_ttl_seconds: int | None = None,
):
    generation = (
        fixture.mounted_runtime.computer_resources.host_generation_id
        if host_generation_id is None
        else host_generation_id
    )
    clock = _UtcClock(datetime.now(UTC).replace(microsecond=0))
    registry = InMemoryWebShellPresenterRegistry(
        host_generation_id=generation,
        shell_origin=_SHELL_ORIGIN,
        actor_id=SEQUENTIAL_RUN_ACTOR_ID,
        authority_scope=_authority_scope(fixture),
        utc_now=clock,
    )
    try:
        if session_ttl_seconds is None:
            session = _redeem(registry, generation=generation, fixture=fixture)
        else:
            with patch.object(
                web_registry,
                "WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS",
                session_ttl_seconds,
            ):
                session = _redeem(registry, generation=generation, fixture=fixture)
        yield _WebPresenter(registry, session, clock)
    finally:
        registry.close()


def _redeem(
    registry: InMemoryWebShellPresenterRegistry,
    *,
    generation: str,
    fixture: SequentialRuntimeFixture,
) -> WebShellPresenterSession:
    return registry.redeem(
        bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
        shell_origin=_SHELL_ORIGIN,
        actor_id=SEQUENTIAL_RUN_ACTOR_ID,
        authority_scope=_authority_scope(fixture),
        host_generation_id=generation,
    )


def _proof(
    *,
    challenge: SequentialRunSupervisedChallenge,
    session: WebShellPresenterSession,
    decision: SequentialRunApprovalDecisionValue,
    expires_at: str | None = None,
) -> WebShellPresenterProof:
    unsigned: dict[str, object] = {
        "schema_id": "agent.run.web_shell_presenter_proof.v1",
        "schema_version": 1,
        "presenter_session_id": session.presenter_session_id,
        "target_kind": "run_plan",
        "target_id": challenge.challenge_id,
        "decision": decision.value,
        "target_commitment": challenge.payload["plan_commitment"],
        "fingerprint": challenge.payload["fingerprint"],
        "actor_id": challenge.payload["actor_id"],
        "authority_scope": challenge.payload["authority_scope"],
        "shell_origin": session.shell_origin,
        "presenter_nonce": challenge.payload["presenter_nonce"],
        "issued_at": challenge.payload["issued_at"],
        "expires_at": (challenge.payload["expires_at"] if expires_at is None else expires_at),
    }
    key = base64.b64decode(
        session.presenter_session_key + "=",
        altchars=b"-_",
        validate=True,
    )
    digest = hmac.digest(key, canonical_json_bytes(unsigned), "sha256")
    return WebShellPresenterProof.from_payload({**unsigned, "mac": f"hmac-sha256:{digest.hex()}"})


def _prepare_disabled(
    fixture: SequentialRuntimeFixture,
    *,
    authority_scope: str,
    shell_origin: str | None,
    registry: InMemoryWebShellPresenterRegistry | None,
    presenter_session_id: str | None,
    approval_requirement: str,
):
    return prepare_memory_disabled_local_http_sequential_run(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        runtime_scope=fixture.runtime_scope,
        vault=RecordingReadWriteVault(),
        verified_authority_scope=authority_scope,
        shell_origin=shell_origin,
        presenter_registry=registry,
        presenter_session_id=presenter_session_id,
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_INFER_PROVIDER_ID,
        model_id=RETENTION_MODEL_ID,
        resource_reference=fixture.binding.computer_binding["resource_reference"],
        computer_cwd="/tmp",
        computer_predicates=_computer_predicates(approval_requirement),
        computer_allowance=2,
        delegation_lifetime_seconds=60,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": _PRIVATE_GOAL}],
        },
    )


def _prepare_bound(fixture: SequentialRuntimeFixture):
    authority_scope = _authority_scope(fixture)
    return prepare_memory_bound_local_http_sequential_run(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=fixture.mounted_runtime,
        runtime_scope=fixture.runtime_scope,
        vault=RecordingReadWriteVault(),
        verified_authority_scope=authority_scope,
        shell_origin=None,
        presenter_registry=None,
        presenter_session_id=None,
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_INFER_PROVIDER_ID,
        model_id=RETENTION_MODEL_ID,
        memory_recall_provider_id=_MEMORY_RECALL_PROVIDER_ID,
        memory_observe_provider_id=_MEMORY_OBSERVE_PROVIDER_ID,
        memory_scope_id=_MEMORY_SCOPE_ID,
        resource_reference=fixture.binding.computer_binding["resource_reference"],
        computer_cwd="/tmp",
        computer_predicates=_computer_predicates("run_delegated"),
        computer_allowance=2,
        delegation_lifetime_seconds=60,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": _PRIVATE_GOAL}],
        },
    )


def _computer_predicates(approval_requirement: str) -> tuple[dict[str, object], ...]:
    return (
        {
            "schema_id": "computer.execute.predicate.run_delegated.v1",
            "schema_version": 1,
            "predicate_ordinal": 1,
            "approval_requirement": approval_requirement,
            "predicate_kind": "exact_executable",
            "executable": "/bin/printf",
        },
    )


def _authority_scope(fixture: SequentialRuntimeFixture) -> str:
    return f"app_home:{fixture.app_home}"


def _durable_challenge(
    fixture: SequentialRuntimeFixture,
    packet: SequentialRunChallengePacket,
) -> SequentialRunSupervisedChallenge:
    challenge = read_durable_sequential_run_challenge(
        app_home=fixture.app_home,
        challenge_id=packet.challenge_id,
    )
    if challenge is None:
        raise AssertionError("HTTP-prepared challenge disappeared.")
    return challenge


if __name__ == "__main__":
    unittest.main()
