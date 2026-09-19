from __future__ import annotations

import base64
import hmac
import tempfile
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import branespace.app.services.agents.runs.sequential.http.owner.initial_challenge as http_initial
import branespace.app.services.agents.runs.sequential.preparation.initial.cli_approval as cli_approval
import branespace.app.services.agents.runs.sequential.preparation.initial.preparation as preparation_module
import branespace.app.services.governance.local_access.web_shell_presenter.registry as web_registry
from branespace.app.services.agents.runs.sequential.http.owner.initial_challenge import (
    abandon_prepared_local_http_sequential_run,
    apply_verified_web_local_http_sequential_run_decision,
    classify_local_http_sequential_run_initial_approval,
    consume_approved_local_http_sequential_run,
    preflight_local_http_sequential_run_start,
)
from branespace.app.services.agents.runs.sequential.http.owner.preparation import (
    prepare_memory_bound_local_http_sequential_run,
    prepare_memory_disabled_local_http_sequential_run,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.cli_approval import (
    approve_sequential_run_challenge_from_local_controlling_terminal,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    SequentialRunInitialChallengePersistenceOutcomeUnknownError,
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    LocalHttpSequentialRunPreparationReason,
    PreparedLocalHttpSequentialRun,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProof,
    WebShellPresenterSession,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
    MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_REASON,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryActiveGenerationVectorSpaceMismatch,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengePacket,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.support.agents.sequential.runtime import (
    AGENT_PROVIDER_ID,
    SequentialRuntimeFixture,
    sequential_runtime_fixture,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)
from tests.support.memory.operations.operation_plans import PROVIDER_ONE_PLUGIN_ID, _provider_id
from tests.support.secrets.recording_vault import RecordingReadWriteVault

_HANDLER_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
)
_PRIVATE_GOAL = "http-preparation-private-goal-59bde03d"
_SHELL_ORIGIN = "http://127.0.0.1:8766"
_OTHER_SHELL_ORIGIN = "http://127.0.0.1:8767"
_MEMORY_SCOPE_ID = "fixture.memory.scope.sequential.v1"
_MEMORY_RECALL_PROVIDER_ID = _provider_id(1, "recall")
_MEMORY_OBSERVE_PROVIDER_ID = _provider_id(1, "observe")


class SequentialAgentHttpPreparationTests(unittest.TestCase):
    def test_web_preparation_follows_rotation_and_owner_keeps_request_root(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
            _web_presenter(fixture) as presenter,
        ):
            root_session_id = presenter.session.presenter_session_id
            successor = presenter.registry.reissue_from_active_session(
                presenter_session_id=root_session_id,
                shell_origin=_SHELL_ORIGIN,
                actor_id=SEQUENTIAL_RUN_ACTOR_ID,
                authority_scope=_authority_scope(fixture),
                host_generation_id=(fixture.mounted_runtime.computer_resources.host_generation_id),
            )

            result = _prepare_disabled(
                fixture,
                authority_scope=_authority_scope(fixture),
                shell_origin=_SHELL_ORIGIN,
                registry=presenter.registry,
                presenter_session_id=root_session_id,
                approval_requirement="per_operation",
            )

            self.assertIs(result.state, SequentialRunInitialChallengePreparationState.PREPARED)
            prepared = result.prepared
            assert prepared is not None
            try:
                self.assertEqual(
                    prepared.prepare_result.plan.payload["presenter_session_id"],
                    root_session_id,
                )
                presenter_binding = prepared._approval_inputs()[6]
                assert presenter_binding is not None
                self.assertEqual(presenter_binding.presenter_session_id, root_session_id)
                current = presenter.registry.resolve_active_successor(
                    presenter_session_id=root_session_id,
                    shell_origin=_SHELL_ORIGIN,
                    actor_id=SEQUENTIAL_RUN_ACTOR_ID,
                    authority_scope=_authority_scope(fixture),
                    host_generation_id=(
                        fixture.mounted_runtime.computer_resources.host_generation_id
                    ),
                )
                assert current is not None
                self.assertEqual(current.presenter_session_id, successor.presenter_session_id)
            finally:
                abandon_prepared_local_http_sequential_run(prepared=prepared)

    def test_web_proof_applies_only_exact_cas_and_replay_is_inert(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary) / "uživatel-žluťoučký",
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
            _web_presenter(fixture) as presenter,
        ):
            baseline = _durable_counts(fixture.app_home)
            result = _prepare_disabled(
                fixture,
                authority_scope=_authority_scope(fixture),
                shell_origin=_SHELL_ORIGIN,
                registry=presenter.registry,
                presenter_session_id=presenter.session.presenter_session_id,
                approval_requirement="per_operation",
            )
            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.PREPARED,
            )
            self.assertIs(result.reason, LocalHttpSequentialRunPreparationReason.PREPARED)
            self.assertIs(type(result.prepared), PreparedLocalHttpSequentialRun)
            prepared = result.prepared
            assert prepared is not None
            try:
                prepared_counts = _durable_counts(fixture.app_home)
                self.assertEqual(prepared_counts[:5], baseline[:5])
                self.assertEqual(prepared_counts[5], baseline[5] + 1)
                packet = prepared.prepare_result.challenge_packet
                plan = prepared.prepare_result.plan.payload
                self.assertEqual(plan["command_origin"], "local.http")
                self.assertEqual(
                    plan["presenter_session_id"],
                    presenter.session.presenter_session_id,
                )
                self.assertEqual(
                    plan["presenter_id"],
                    "agent.run.presenter.local_web_shell.v1",
                )
                self.assertEqual(
                    plan["approval_method"],
                    "agent.run.approval.local_web_shell_explicit_action.v1",
                )
                challenge = _durable_challenge(fixture, packet)
                proof_expiry = _timestamp(challenge.payload["issued_at"]) + timedelta(seconds=1)
                expired_proof = _proof(
                    challenge=challenge,
                    session=presenter.session,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                    expires_at=_format_timestamp(proof_expiry),
                )
                presenter.clock.value = proof_expiry
                expired = apply_verified_web_local_http_sequential_run_decision(
                    prepared=prepared,
                    challenge_packet=packet,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                    presenter_proof=expired_proof,
                )
                self.assertIs(
                    expired.state,
                    SequentialRunApprovalDecisionResultState.UNAVAILABLE,
                )
                self.assertIs(
                    _durable_challenge(fixture, packet).state,
                    SequentialRunSupervisedChallengeState.PREPARED,
                )
                self.assertEqual(_durable_counts(fixture.app_home), prepared_counts)

                proof = _proof(
                    challenge=challenge,
                    session=presenter.session,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                )

                bad = apply_verified_web_local_http_sequential_run_decision(
                    prepared=prepared,
                    challenge_packet=packet,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                    presenter_proof=replace(
                        proof,
                        mac="hmac-sha256:" + ("0" * 64),
                    ),
                )
                self.assertIs(
                    bad.state,
                    SequentialRunApprovalDecisionResultState.UNAVAILABLE,
                )
                self.assertIs(
                    _durable_challenge(fixture, packet).state,
                    SequentialRunSupervisedChallengeState.PREPARED,
                )
                self.assertEqual(_durable_counts(fixture.app_home), prepared_counts)

                approved = apply_verified_web_local_http_sequential_run_decision(
                    prepared=prepared,
                    challenge_packet=packet,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                    presenter_proof=proof,
                )
                self.assertIs(
                    approved.state,
                    SequentialRunApprovalDecisionResultState.APPROVED,
                )
                self.assertIs(
                    _durable_challenge(fixture, packet).state,
                    SequentialRunSupervisedChallengeState.APPROVED,
                )
                classified = classify_local_http_sequential_run_initial_approval(
                    prepared=prepared,
                    challenge_packet=packet,
                )
                self.assertIs(
                    classified.state,
                    SequentialRunApprovalDecisionResultState.APPROVED,
                )
                self.assertEqual(_durable_counts(fixture.app_home), prepared_counts)

                replay = apply_verified_web_local_http_sequential_run_decision(
                    prepared=prepared,
                    challenge_packet=packet,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                    presenter_proof=proof,
                )
                self.assertIs(
                    replay.state,
                    SequentialRunApprovalDecisionResultState.ALREADY_DECIDED,
                )
                self.assertIs(
                    _durable_challenge(fixture, packet).state,
                    SequentialRunSupervisedChallengeState.APPROVED,
                )
                self.assertEqual(_durable_counts(fixture.app_home), prepared_counts)
                _assert_private_material_absent(self, fixture, packet)
            finally:
                abandon_prepared_local_http_sequential_run(prepared=prepared)

    def test_web_deny_replay_is_already_decided_and_inert(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
            _web_presenter(fixture) as presenter,
        ):
            result = _prepare_disabled(
                fixture,
                authority_scope=_authority_scope(fixture),
                shell_origin=_SHELL_ORIGIN,
                registry=presenter.registry,
                presenter_session_id=presenter.session.presenter_session_id,
                approval_requirement="per_operation",
            )
            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.PREPARED,
            )
            prepared = result.prepared
            assert prepared is not None
            try:
                packet = prepared.prepare_result.challenge_packet
                challenge = _durable_challenge(fixture, packet)
                proof = _proof(
                    challenge=challenge,
                    session=presenter.session,
                    decision=SequentialRunApprovalDecisionValue.DENY,
                )

                denied = apply_verified_web_local_http_sequential_run_decision(
                    prepared=prepared,
                    challenge_packet=packet,
                    decision=SequentialRunApprovalDecisionValue.DENY,
                    presenter_proof=proof,
                )
                self.assertIs(
                    denied.state,
                    SequentialRunApprovalDecisionResultState.DENIED,
                )
                durable = _durable_challenge(fixture, packet)
                self.assertIs(
                    durable.state,
                    SequentialRunSupervisedChallengeState.INVALIDATED,
                )
                self.assertIs(
                    durable.invalidation_code,
                    SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
                )
                denied_counts = _durable_counts(fixture.app_home)

                replay = apply_verified_web_local_http_sequential_run_decision(
                    prepared=prepared,
                    challenge_packet=packet,
                    decision=SequentialRunApprovalDecisionValue.DENY,
                    presenter_proof=proof,
                )
                self.assertIs(
                    replay.state,
                    SequentialRunApprovalDecisionResultState.ALREADY_DECIDED,
                )
                durable = _durable_challenge(fixture, packet)
                self.assertIs(
                    durable.state,
                    SequentialRunSupervisedChallengeState.INVALIDATED,
                )
                self.assertIs(
                    durable.invalidation_code,
                    SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
                )
                self.assertEqual(_durable_counts(fixture.app_home), denied_counts)
            finally:
                abandon_prepared_local_http_sequential_run(prepared=prepared)

    def test_web_approval_uncertainty_fences_retry_and_start(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
            _web_presenter(fixture) as presenter,
        ):
            result = _prepare_disabled(
                fixture,
                authority_scope=_authority_scope(fixture),
                shell_origin=_SHELL_ORIGIN,
                registry=presenter.registry,
                presenter_session_id=presenter.session.presenter_session_id,
                approval_requirement="per_operation",
            )
            prepared = result.prepared
            assert prepared is not None
            packet = prepared.prepare_result.challenge_packet
            challenge = _durable_challenge(fixture, packet)
            proof = _proof(
                challenge=challenge,
                session=presenter.session,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
            )
            try:
                with patch.object(
                    http_initial,
                    "apply_verified_web_sequential_run_challenge_decision_with_receipt",
                    side_effect=(SequentialRunInitialChallengePersistenceOutcomeUnknownError()),
                ) as approval_cas:
                    uncertain = apply_verified_web_local_http_sequential_run_decision(
                        prepared=prepared,
                        challenge_packet=packet,
                        decision=SequentialRunApprovalDecisionValue.APPROVE,
                        presenter_proof=proof,
                    )
                    retry = apply_verified_web_local_http_sequential_run_decision(
                        prepared=prepared,
                        challenge_packet=packet,
                        decision=SequentialRunApprovalDecisionValue.APPROVE,
                        presenter_proof=proof,
                    )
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
            finally:
                abandon_prepared_local_http_sequential_run(prepared=prepared)

    def test_null_session_cli_approval_preflights_and_consumes_without_reapproval(
        self,
    ) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary) / "uživatel-žluťoučký",
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            baseline = _durable_counts(fixture.app_home)
            result = _prepare_disabled(
                fixture,
                authority_scope=_authority_scope(fixture),
                shell_origin=None,
                registry=None,
                presenter_session_id=None,
                approval_requirement="run_delegated",
            )
            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.PREPARED,
            )
            prepared = result.prepared
            assert prepared is not None
            prepared_counts = _durable_counts(fixture.app_home)
            self.assertEqual(prepared_counts[:5], baseline[:5])
            self.assertEqual(prepared_counts[5], baseline[5] + 1)
            packet = prepared.prepare_result.challenge_packet
            plan = prepared.prepare_result.plan.payload
            self.assertEqual(plan["command_origin"], "local.http")
            self.assertIsNone(plan["presenter_session_id"])
            self.assertEqual(
                plan["presenter_id"],
                "agent.run.presenter.local_cli_controlling_tty.v1",
            )

            terminal = _PacketApprovalTerminal(packet)
            with patch.object(
                cli_approval,
                "open_local_computer_execution_controlling_terminal",
                return_value=terminal,
            ):
                approved = approve_sequential_run_challenge_from_local_controlling_terminal(
                    home=fixture.app_home,
                )
            self.assertIsNotNone(approved)
            assert approved is not None
            self.assertIs(
                approved.state,
                SequentialRunApprovalDecisionResultState.APPROVED,
            )
            self.assertEqual((terminal.read_calls, terminal.present_calls), (1, 1))
            self.assertEqual(_durable_counts(fixture.app_home), prepared_counts)

            classified = classify_local_http_sequential_run_initial_approval(
                prepared=prepared,
                challenge_packet=packet,
            )
            self.assertIs(
                classified.state,
                SequentialRunApprovalDecisionResultState.APPROVED,
            )
            preflight = preflight_local_http_sequential_run_start(
                prepared=prepared,
                challenge_packet=packet,
                verified_authority_scope=_authority_scope(fixture),
            )
            self.assertEqual(preflight.payload["command_origin"], "local.http")
            self.assertEqual(preflight.payload["challenge_id"], packet.challenge_id)
            self.assertEqual(
                preflight.payload["binding_digest"],
                prepared.prepare_result.plan.payload["agent_binding_digest"],
            )
            self.assertEqual(_durable_counts(fixture.app_home), prepared_counts)

            initialized = consume_approved_local_http_sequential_run(
                prepared=prepared,
                challenge_packet=packet,
            )
            self.assertIs(initialized.state, SequentialRunInitialChallengeState.INITIALIZED)
            self.assertIsNotNone(initialized.live_custody)
            after = _durable_counts(fixture.app_home)
            self.assertEqual(
                after[:4],
                (
                    baseline[0] + 1,
                    baseline[1] + 1,
                    baseline[2] + 1,
                    baseline[3],
                ),
            )
            with self.assertRaises(RuntimeError):
                consume_approved_local_http_sequential_run(
                    prepared=prepared,
                    challenge_packet=packet,
                )
            self.assertEqual(_durable_counts(fixture.app_home), after)
            _assert_private_material_absent(self, fixture, packet)
            assert initialized.live_custody is not None
            initialized.live_custody._revoke_before_worker_launch()

    def test_http_presenter_cross_product_and_session_refusals_are_inert(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
            ) as fixture,
        ):
            baseline = _durable_counts(fixture.app_home)
            exact_scope = _authority_scope(fixture)

            refused = _prepare_disabled(
                fixture,
                authority_scope=f"{exact_scope}.other",
                shell_origin=None,
                registry=None,
                presenter_session_id=None,
                approval_requirement="run_delegated",
            )
            _assert_unavailable(self, refused)
            self.assertEqual(_durable_counts(fixture.app_home), baseline)

            refused = _prepare_disabled(
                fixture,
                authority_scope=exact_scope,
                shell_origin=None,
                registry=None,
                presenter_session_id=None,
                approval_requirement="per_operation",
            )
            _assert_unavailable(self, refused)
            self.assertEqual(_durable_counts(fixture.app_home), baseline)

            with _web_presenter(fixture) as exact:
                for label, changes in (
                    ("origin", {"shell_origin": _OTHER_SHELL_ORIGIN}),
                    ("session", {"presenter_session_id": str(uuid4())}),
                ):
                    with self.subTest(label=label):
                        refused = _prepare_disabled(
                            fixture,
                            authority_scope=exact_scope,
                            shell_origin=changes.get("shell_origin", _SHELL_ORIGIN),
                            registry=exact.registry,
                            presenter_session_id=changes.get(
                                "presenter_session_id",
                                exact.session.presenter_session_id,
                            ),
                            approval_requirement="per_operation",
                        )
                        _assert_unavailable(self, refused)
                        self.assertEqual(_durable_counts(fixture.app_home), baseline)

            with _web_presenter(fixture, host_generation_id=str(uuid4())) as stale:
                refused = _prepare_disabled(
                    fixture,
                    authority_scope=exact_scope,
                    shell_origin=_SHELL_ORIGIN,
                    registry=stale.registry,
                    presenter_session_id=stale.session.presenter_session_id,
                    approval_requirement="per_operation",
                )
                _assert_unavailable(self, refused)
                self.assertEqual(_durable_counts(fixture.app_home), baseline)

            with _web_presenter(fixture, session_ttl_seconds=300) as short:
                refused = _prepare_disabled(
                    fixture,
                    authority_scope=exact_scope,
                    shell_origin=_SHELL_ORIGIN,
                    registry=short.registry,
                    presenter_session_id=short.session.presenter_session_id,
                    approval_requirement="per_operation",
                )
                _assert_unavailable(self, refused)
                self.assertEqual(_durable_counts(fixture.app_home), baseline)

    def test_memory_bound_http_preparation_grants_private_authority(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                memory_mode="bound",
            ) as fixture,
        ):
            result = _prepare_bound(
                fixture,
                authority_scope=_authority_scope(fixture),
            )
            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.PREPARED,
            )
            self.assertIs(result.reason, LocalHttpSequentialRunPreparationReason.PREPARED)
            prepared = result.prepared
            assert prepared is not None
            try:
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
            finally:
                abandon_prepared_local_http_sequential_run(prepared=prepared)

    def test_memory_vector_space_mismatch_has_closed_pre_dispatch_reason(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_HANDLER_SOURCE,
                goal_text=_PRIVATE_GOAL,
                memory_mode="bound",
            ) as fixture,
        ):
            baseline = _durable_counts(fixture.app_home)
            with patch.object(
                preparation_module,
                "_prepare_sequential_bound_memory",
                side_effect=_MemoryActiveGenerationVectorSpaceMismatch(
                    MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH_REASON
                ),
            ):
                mismatch = _prepare_bound(
                    fixture,
                    authority_scope=_authority_scope(fixture),
                )

            self.assertIs(
                mismatch.state,
                SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            )
            self.assertIs(
                mismatch.reason,
                LocalHttpSequentialRunPreparationReason.MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH,
            )
            self.assertIsNone(mismatch.prepared)
            self.assertEqual(_durable_counts(fixture.app_home), baseline)

            with patch.object(
                preparation_module,
                "_prepare_sequential_bound_memory",
                side_effect=_MemoryActiveGenerationPinUnavailable(
                    MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON
                ),
            ):
                generic = _prepare_bound(
                    fixture,
                    authority_scope=_authority_scope(fixture),
                )

            _assert_unavailable(self, generic)
            self.assertEqual(_durable_counts(fixture.app_home), baseline)


class _PacketApprovalTerminal:
    def __init__(self, packet: SequentialRunChallengePacket) -> None:
        self._packet = canonical_json_bytes(packet.to_transport_payload())
        self.read_calls = 0
        self.present_calls = 0

    def __enter__(self) -> _PacketApprovalTerminal:
        return self

    def __exit__(self, *_values: object) -> None:
        return None

    def read_hidden_sequential_run_challenge_packet(self) -> bytes:
        self.read_calls += 1
        return self._packet

    def present_and_confirm(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        self.present_calls += 1
        if _PRIVATE_GOAL.encode("ascii") not in display_bytes:
            raise AssertionError("standalone CLI display lost the exact goal.")
        if b"challenge_token" in display_bytes:
            raise AssertionError("standalone CLI display leaked token material.")
        if not expected_phrase.startswith(b"run ") or len(expected_phrase) != 20:
            raise AssertionError("standalone CLI approval phrase is invalid.")
        return True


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


def _prepare_bound(
    fixture: SequentialRuntimeFixture,
    *,
    authority_scope: str,
):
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


def _durable_counts(app_home: Path) -> tuple[int, int, int, int, int, int]:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        return tuple(
            connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (
                "jobs",
                "runs",
                "agent_run_sequential_delegations",
                "moves",
                "events",
                "agent_run_sequential_supervised_challenges",
            )
        )


def _assert_private_material_absent(
    test: unittest.TestCase,
    fixture: SequentialRuntimeFixture,
    packet: SequentialRunChallengePacket,
) -> None:
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        database_dump = "\n".join(connection.iterdump())
    test.assertNotIn(_PRIVATE_GOAL, database_dump)
    test.assertNotIn(
        packet.challenge_token.to_transport_value(),
        database_dump,
    )


def _assert_unavailable(test: unittest.TestCase, result: object) -> None:
    test.assertIs(
        result.state,
        SequentialRunInitialChallengePreparationState.UNAVAILABLE,
    )
    test.assertIs(result.reason, LocalHttpSequentialRunPreparationReason.UNAVAILABLE)
    test.assertIsNone(result.prepared)


def _timestamp(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _format_timestamp(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


if __name__ == "__main__":
    unittest.main()
