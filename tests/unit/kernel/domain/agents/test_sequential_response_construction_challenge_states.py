from __future__ import annotations

import copy
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as construction,
)
from branespace.kernel.domain.agents.construction import (
    sequential_response_construction_challenge_custody as custody_module,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_custody import (
    SequentialRunResponseConstructionChallengeTokenCustody,
    SequentialRunResponseConstructionConsumedChallengeClaim,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
    SequentialRunResponseConstructionApprovalDecision,
    SequentialRunResponseConstructionDisplayedPlan,
    SequentialRunResponseConstructionPrepareRequest,
    build_sequential_run_response_construction_prepare_result,
    new_sequential_run_response_construction_challenge_packet,
    sequential_run_response_construction_cli_approval_phrase,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID,
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    approve_sequential_run_response_construction_challenge,
    consume_sequential_run_response_construction_challenge,
    decide_sequential_run_response_construction_challenge_verified_web,
    deny_sequential_run_response_construction_challenge,
    expire_sequential_run_response_construction_challenge,
    invalidate_sequential_run_response_construction_challenge,
    new_prepared_sequential_run_response_construction_challenge,
    parse_sequential_run_response_construction_supervised_challenge,
    validate_sequential_run_response_construction_approval_result_challenge,
    validate_sequential_run_response_construction_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
    SequentialRunChallengeTokenCustody,
    SequentialRunChallengeValidationError,
    SequentialRunConsumedChallengeClaim,
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    new_sequential_run_approval_decision_result,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from tests.support.computer.resources.descriptors import _descriptor

_TOKEN_TEXT = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_NONCE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_DIGEST_3 = "sha256:" + ("3" * 64)
_DIGEST_4 = "sha256:" + ("4" * 64)
_DIGEST_5 = "sha256:" + ("5" * 64)
_DIGEST_6 = "sha256:" + ("6" * 64)
_DIGEST_7 = "sha256:" + ("7" * 64)
_DIGEST_8 = "sha256:" + ("8" * 64)
_DIGEST_9 = "sha256:" + ("9" * 64)


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _request() -> dict[str, object]:
    return {"schema_version": 1, "goal": [{"type": "text", "text": "vector"}]}


def _predicates() -> list[dict[str, object]]:
    return [
        {
            "schema_id": "computer.execute.predicate.run_delegated.v1",
            "schema_version": 1,
            "predicate_ordinal": 1,
            "approval_requirement": "run_delegated",
            "predicate_kind": "exact_executable",
            "executable": "/bin/printf",
        }
    ]


def _selection() -> construction.AgentRunSequentialResponseConstructionSelection:
    return construction.AgentRunSequentialResponseConstructionSelection(
        {
            "schema_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID
            ),
            "schema_version": 1,
            "operator_provider_ids": ["com.example.response.redact"],
        }
    )


def _display(
    *,
    command_origin: str = "local.cli",
    runtime_revision: str = _DIGEST_9,
) -> construction.AgentRunSequentialResponseConstructionDisplay:
    selection = _selection()
    sink_adapter_id = {
        "local.cli": (construction.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID),
        "local.http": (
            construction.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID
        ),
    }[command_origin]
    return construction.AgentRunSequentialResponseConstructionDisplay(
        {
            "schema_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_DISPLAY_SCHEMA_ID
            ),
            "schema_version": 1,
            "profile_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_EXPLICIT_PROFILE_ID
            ),
            "profile_revision": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION
            ),
            "selection": selection.payload,
            "selection_digest": (
                construction.agent_run_sequential_response_construction_selection_digest(selection)
            ),
            "source_adapter_id": construction.AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID,
            "source_response_schema_id": "agent.run.sequential.response.v1",
            "construction_port_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID
            ),
            "subject_id": construction.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
            "operator_capability_name": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
            ),
            "operator_contract_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
            ),
            "operator_contract_digest": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST
            ),
            "operator_request_schema_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID
            ),
            "operator_response_schema_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID
            ),
            "stages": [
                {
                    "ordinal": 1,
                    "provider_id": "com.example.response.redact",
                    "provider_plugin_id": "com.example.redaction",
                    "capability_name": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
                    ),
                    "risk_class": "high",
                    "activated_manifest_digest": _DIGEST_7,
                    "runtime_artifact_revision": runtime_revision,
                    "steward_plugin_id": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID
                    ),
                    "contract_id": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
                    ),
                    "contract_digest": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST
                    ),
                    "handler_shape": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_HANDLER_SHAPE
                    ),
                    "configuration_digest": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST
                    ),
                }
            ],
            "execution_location": "local_same_process",
            "mediated_nested_effects": "none",
            "containment": "none",
            "purpose": construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PURPOSE,
            "gate_id": construction.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
            "sink_contract_id": (
                construction.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID
            ),
            "sink_adapter_id": sink_adapter_id,
            "command_result_schema_id": (
                construction.AGENT_RUN_SEQUENTIAL_CONSTRUCTED_COMMAND_RESULT_SCHEMA_ID
            ),
            "failure_policy": "withhold",
            "fallback_policy": "none",
            "retry_policy": "none",
        }
    )


def _prepare_request(
    *,
    presenter_session_id: str | None = None,
) -> SequentialRunResponseConstructionPrepareRequest:
    return SequentialRunResponseConstructionPrepareRequest(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 2,
            "agent_provider_id": "agent.example",
            "model_provider_id": "model.example",
            "model_id": "example-model",
            "presenter_session_id": presenter_session_id,
            "memory_mode": "bound",
            "memory_recall_provider_id": "memory.recall.example",
            "memory_observe_provider_id": "memory.observe.example",
            "memory_scope_id": "memory.scope.example",
            "resource_reference": _id(5),
            "computer_cwd": "/tmp",
            "computer_predicates": _predicates(),
            "computer_allowance": 2,
            "delegation_lifetime_seconds": 600,
            "request": _request(),
            "response_construction_selection": _selection().payload,
        }
    )


def _plan_payload(
    *,
    descriptor_digest: str,
    command_origin: str = "local.cli",
    presenter_id: str = SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    approval_method: str = SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    presenter_session_id: str | None = None,
) -> dict[str, object]:
    display = _display(command_origin=command_origin)
    return {
        "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
        "schema_version": 2,
        "execution_profile": "agent.run.sequential.trusted_host.v1",
        "challenge_id": _id(1),
        "invocation_id": _id(2),
        "host_generation_id": _id(4),
        "command_name": "kernel.agent_runs.invoke",
        "command_origin": command_origin,
        "actor_id": "local.node.operator",
        "authority_scope": "app_home:/tmp/brane",
        "presenter_id": presenter_id,
        "approval_method": approval_method,
        "warning_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
        "presenter_nonce": _NONCE,
        "presenter_session_id": presenter_session_id,
        "agent_worker_trust_class": "trusted_local_plugin",
        "agent_worker_containment": "none",
        "agent_provider_id": "agent.example",
        "agent_provider_plugin_id": "plugin.agent.example",
        "agent_runtime_artifact_revision": _DIGEST_1,
        "model_provider_id": "model.example",
        "model_provider_plugin_id": "plugin.model.example",
        "model_id": "example-model",
        "model_provider_class": "cloud_api",
        "model_data_egress_class": "external_provider",
        "memory_mode": "bound",
        "memory_plugin_id": "plugin.memory.example",
        "memory_recall_provider_id": "memory.recall.example",
        "memory_observe_provider_id": "memory.observe.example",
        "memory_scope_id": "memory.scope.example",
        "resource_reference": _id(5),
        "resource_descriptor_digest": descriptor_digest,
        "principal_class": "current_user",
        "computer_cwd": "/tmp",
        "computer_predicates": _predicates(),
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "concurrency": 1,
        "agent_binding_digest": _DIGEST_3,
        "computer_binding_digest": _DIGEST_4,
        "policy_digest": _DIGEST_5,
        "limits_digest": _DIGEST_6,
        "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
        "issued_at": "2026-07-26T12:00:00Z",
        "challenge_expires_at": "2026-07-26T12:05:00Z",
        "request_schema_id": "agent.run.request.v1",
        "request": _request(),
        "response_construction": display.payload,
        "response_construction_display_digest": (
            construction.agent_run_sequential_response_construction_display_digest(display)
        ),
    }


def _fixture(
    *,
    command_origin: str = "local.cli",
    presenter_id: str = SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    approval_method: str = SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    presenter_session_id: str | None = None,
):
    descriptor = _descriptor()
    packet = new_sequential_run_response_construction_challenge_packet(
        challenge_id=_id(1),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=_prepare_request(presenter_session_id=presenter_session_id),
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN_TEXT),
    )
    plan = SequentialRunResponseConstructionDisplayedPlan(
        _plan_payload(
            descriptor_digest=descriptor.descriptor_digest,
            command_origin=command_origin,
            presenter_id=presenter_id,
            approval_method=approval_method,
            presenter_session_id=presenter_session_id,
        )
    )
    result = build_sequential_run_response_construction_prepare_result(packet, plan)
    challenge = new_prepared_sequential_run_response_construction_challenge(
        result,
        physical_resource_lock_id=_DIGEST_2,
    )
    return packet, plan, result, challenge


class SequentialResponseConstructionChallengeStateTests(unittest.TestCase):
    def test_prepared_challenge_is_exact_content_free_v2_state(self) -> None:
        _, _, result, challenge = _fixture()

        self.assertEqual(
            challenge.payload["schema_id"],
            SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID,
        )
        self.assertEqual(challenge.payload["schema_version"], 2)
        self.assertEqual(challenge.state, SequentialRunSupervisedChallengeState.PREPARED)
        self.assertEqual(
            challenge.payload["response_construction_display_digest"],
            construction.agent_run_sequential_response_construction_display_digest(
                construction.AgentRunSequentialResponseConstructionDisplay(
                    challenge.payload["response_construction"]
                )
            ),
        )
        validate_sequential_run_response_construction_challenge_prepare_result(
            challenge,
            prepare_result=result,
        )
        parsed = parse_sequential_run_response_construction_supervised_challenge(challenge.payload)
        self.assertEqual(parsed.payload, challenge.payload)
        for forbidden in (
            "challenge_token",
            "request",
            "computer_cwd",
            "computer_predicates",
            "response",
            "disclosure",
            "configuration",
        ):
            self.assertNotIn(forbidden, challenge.payload)

        old_codes = {item.value for item in SequentialRunSupervisedChallengeInvalidationCode}
        new_codes = {
            item.value
            for item in SequentialRunResponseConstructionSupervisedChallengeInvalidationCode
        }
        self.assertEqual(new_codes, old_codes | {"response_construction_changed"})

        malformed = dict(challenge.payload)
        malformed["extra"] = "forbidden"
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunResponseConstructionSupervisedChallenge(malformed)
        malformed = dict(challenge.payload)
        malformed["schema_version"] = 1
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunResponseConstructionSupervisedChallenge(malformed)
        malformed = dict(challenge.payload)
        malformed["warning_id"] = "agent.run.warning.trusted_host_delegation.v1"
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunResponseConstructionSupervisedChallenge(malformed)
        malformed = dict(challenge.payload)
        malformed["response_construction_display_digest"] = _DIGEST_1
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunResponseConstructionSupervisedChallenge(malformed)

    def test_approval_and_consumption_reject_valid_but_changed_construction(self) -> None:
        packet, _, result, prepared = _fixture()
        decision = SequentialRunResponseConstructionApprovalDecision(
            challenge_packet=packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
        )
        alternate_display = _display(runtime_revision=_DIGEST_8)
        changed_payload = dict(prepared.payload)
        changed_payload["response_construction"] = alternate_display.payload
        changed_payload["response_construction_display_digest"] = (
            construction.agent_run_sequential_response_construction_display_digest(
                alternate_display
            )
        )
        changed_prepared = SequentialRunResponseConstructionSupervisedChallenge(changed_payload)
        with self.assertRaises(SequentialRunChallengeValidationError):
            approve_sequential_run_response_construction_challenge(
                changed_prepared,
                prepare_result=result,
                decision=decision,
                approval_phrase=(
                    sequential_run_response_construction_cli_approval_phrase(result.plan_commitment)
                ),
                transitioned_at="2026-07-26T12:00:01Z",
            )

        approved = approve_sequential_run_response_construction_challenge(
            prepared,
            prepare_result=result,
            decision=decision,
            approval_phrase=sequential_run_response_construction_cli_approval_phrase(
                result.plan_commitment
            ),
            transitioned_at="2026-07-26T12:00:01Z",
        )
        approval_result = new_sequential_run_approval_decision_result(
            challenge_id=approved.challenge_id,
            state=SequentialRunApprovalDecisionResultState.APPROVED,
        )
        validate_sequential_run_response_construction_approval_result_challenge(
            approval_result,
            challenge=approved,
        )
        invalidated_approved = invalidate_sequential_run_response_construction_challenge(
            approved,
            invalidation_code=(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED
            ),
            transitioned_at="2026-07-26T12:00:02Z",
        )
        self.assertEqual(
            invalidated_approved.payload["approved_at"],
            "2026-07-26T12:00:01Z",
        )
        self.assertEqual(
            invalidated_approved.invalidation_code,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
        )

        changed_payload = dict(approved.payload)
        changed_payload["response_construction"] = alternate_display.payload
        changed_payload["response_construction_display_digest"] = (
            construction.agent_run_sequential_response_construction_display_digest(
                alternate_display
            )
        )
        changed_approved = SequentialRunResponseConstructionSupervisedChallenge(changed_payload)
        with self.assertRaises(SequentialRunChallengeValidationError):
            consume_sequential_run_response_construction_challenge(
                changed_approved,
                prepare_result=result,
                job_id=_id(20),
                run_id=_id(21),
                delegation_id=_id(22),
                transitioned_at="2026-07-26T12:00:02Z",
            )

        consumed = consume_sequential_run_response_construction_challenge(
            approved,
            prepare_result=result,
            job_id=_id(20),
            run_id=_id(21),
            delegation_id=_id(22),
            transitioned_at="2026-07-26T12:00:02Z",
        )
        self.assertEqual(consumed.state, SequentialRunSupervisedChallengeState.CONSUMED)
        with self.assertRaises(SequentialRunChallengeValidationError):
            consume_sequential_run_response_construction_challenge(
                consumed,
                prepare_result=result,
                job_id=_id(30),
                run_id=_id(31),
                delegation_id=_id(32),
                transitioned_at="2026-07-26T12:00:03Z",
            )

    def test_exact_v2_token_custody_transfers_once_without_token_disclosure(self) -> None:
        packet, _, result, prepared = _fixture()
        custody = SequentialRunResponseConstructionChallengeTokenCustody(
            prepare_result=result,
            prepared_challenge=prepared,
        )
        custody.validate_snapshot(prepared)
        approved = approve_sequential_run_response_construction_challenge(
            prepared,
            prepare_result=result,
            decision=SequentialRunResponseConstructionApprovalDecision(
                challenge_packet=packet,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
            ),
            approval_phrase=sequential_run_response_construction_cli_approval_phrase(
                result.plan_commitment
            ),
            transitioned_at="2026-07-26T12:00:01Z",
        )
        consumed = consume_sequential_run_response_construction_challenge(
            approved,
            prepare_result=result,
            job_id=_id(20),
            run_id=_id(21),
            delegation_id=_id(22),
            transitioned_at="2026-07-26T12:00:02Z",
        )

        claim = custody.claim_consumed(consumed)

        self.assertIs(type(claim), SequentialRunResponseConstructionConsumedChallengeClaim)
        self.assertIs(claim.challenge, consumed)
        self.assertIs(claim.prepare_result, result)
        self.assertEqual(claim.challenge_token_transport_value, _TOKEN_TEXT)
        self.assertTrue(custody.claimed)
        self.assertNotIn(_TOKEN_TEXT, repr(custody))
        self.assertNotIn(_TOKEN_TEXT, repr(claim))
        for value in (custody, claim):
            for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                with (
                    self.subTest(value=type(value).__name__, operation=operation.__name__),
                    self.assertRaises(TypeError),
                ):
                    operation(value)
        with self.assertRaises(SequentialRunChallengeValidationError):
            custody.claim_consumed(consumed)
        with self.assertRaises(SequentialRunChallengeValidationError):
            _ = custody.prepare_result
        with self.assertRaises(SequentialRunChallengeValidationError):
            _ = custody.challenge_id
        self.assertIsNone(custody._prepare_result)
        self.assertIsNone(custody._prepared_challenge)

    def test_exact_v2_token_custody_rejects_wrong_state_and_cross_family_values(self) -> None:
        _, _, result, prepared = _fixture()
        custody = SequentialRunResponseConstructionChallengeTokenCustody(
            prepare_result=result,
            prepared_challenge=prepared,
        )
        with self.assertRaises(SequentialRunChallengeValidationError):
            custody.claim_consumed(prepared)
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunResponseConstructionChallengeTokenCustody(
                prepare_result=object(),  # type: ignore[arg-type]
                prepared_challenge=prepared,
            )
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunResponseConstructionChallengeTokenCustody(
                prepare_result=result,
                prepared_challenge=object(),  # type: ignore[arg-type]
            )
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunChallengeTokenCustody(
                prepare_result=result,  # type: ignore[arg-type]
                prepared_challenge=prepared,  # type: ignore[arg-type]
            )
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunConsumedChallengeClaim(
                challenge=prepared,  # type: ignore[arg-type]
                prepare_result=result,  # type: ignore[arg-type]
            )
        v1_result = object.__new__(SequentialRunPrepareResult)
        v1_challenge = object.__new__(SequentialRunSupervisedChallenge)
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunResponseConstructionChallengeTokenCustody(
                prepare_result=v1_result,  # type: ignore[arg-type]
                prepared_challenge=v1_challenge,  # type: ignore[arg-type]
            )
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunResponseConstructionConsumedChallengeClaim(
                challenge=v1_challenge,  # type: ignore[arg-type]
                prepare_result=v1_result,  # type: ignore[arg-type]
            )

    def test_exact_v2_token_custody_rejects_cross_thread_access(self) -> None:
        custody, consumed = _consumable_v2_token_custody()

        def attempt_foreign_access() -> tuple[type[Exception], ...]:
            failures: list[type[Exception]] = []
            for operation in (
                lambda: custody.challenge_id,
                lambda: custody.prepare_result,
                lambda: custody.claimed,
                lambda: custody.validate_snapshot(consumed),
                lambda: custody.claim_consumed(consumed),
            ):
                try:
                    operation()
                except Exception as error:
                    failures.append(type(error))
            return tuple(failures)

        with ThreadPoolExecutor(max_workers=1) as executor:
            failures = executor.submit(attempt_foreign_access).result()

        self.assertEqual(failures, (RuntimeError,) * 5)
        self.assertFalse(custody.claimed)
        self.assertEqual(
            custody.claim_consumed(consumed).challenge_token_transport_value,
            _TOKEN_TEXT,
        )

    def test_exact_v2_token_custody_serializes_claims_to_one_winner(self) -> None:
        owner_identity = 987654321
        with patch.object(custody_module, "get_ident", return_value=owner_identity):
            custody, consumed = _consumable_v2_token_custody()
            barrier = Barrier(2)

            def claim() -> object:
                barrier.wait()
                try:
                    return custody.claim_consumed(consumed)
                except Exception as error:
                    return error

            with ThreadPoolExecutor(max_workers=2) as executor:
                results = tuple(executor.map(lambda _: claim(), range(2)))

            claims = tuple(result for result in results if not isinstance(result, Exception))
            failures = tuple(result for result in results if isinstance(result, Exception))
            self.assertEqual(len(claims), 1)
            self.assertEqual(len(failures), 1)
            self.assertIsInstance(failures[0], SequentialRunChallengeValidationError)
            self.assertTrue(custody.claimed)

    def test_deny_expire_and_construction_invalidation_are_terminal(self) -> None:
        packet, _, result, prepared = _fixture()
        denied = deny_sequential_run_response_construction_challenge(
            prepared,
            prepare_result=result,
            decision=SequentialRunResponseConstructionApprovalDecision(
                challenge_packet=packet,
                decision=SequentialRunApprovalDecisionValue.DENY,
            ),
            transitioned_at="2026-07-26T12:00:01Z",
        )
        self.assertEqual(
            denied.invalidation_code,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
        )
        denied_result = new_sequential_run_approval_decision_result(
            challenge_id=denied.challenge_id,
            state=SequentialRunApprovalDecisionResultState.DENIED,
        )
        validate_sequential_run_response_construction_approval_result_challenge(
            denied_result,
            challenge=denied,
        )

        changed = invalidate_sequential_run_response_construction_challenge(
            prepared,
            invalidation_code=(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED
            ),
            transitioned_at="2026-07-26T12:00:01Z",
        )
        self.assertEqual(
            changed.invalidation_code,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
        )
        self.assertIsNone(changed.payload["approved_at"])
        with self.assertRaises(SequentialRunChallengeValidationError):
            invalidate_sequential_run_response_construction_challenge(
                changed,
                invalidation_code=(
                    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.REPLACED
                ),
                transitioned_at="2026-07-26T12:00:02Z",
            )

        with self.assertRaises(SequentialRunChallengeValidationError):
            expire_sequential_run_response_construction_challenge(
                prepared,
                transitioned_at="2026-07-26T12:04:59Z",
            )
        expired = expire_sequential_run_response_construction_challenge(
            prepared,
            transitioned_at="2026-07-26T12:05:00Z",
        )
        self.assertEqual(expired.state, SequentialRunSupervisedChallengeState.EXPIRED)

    def test_verified_web_transition_reuses_the_exact_v1_decision_value(self) -> None:
        session_id = _id(14)
        _, _, result, prepared = _fixture(
            command_origin="local.http",
            presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
            approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
            presenter_session_id=session_id,
        )
        approved = decide_sequential_run_response_construction_challenge_verified_web(
            prepared,
            prepare_result=result,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
            transitioned_at="2026-07-26T12:00:01Z",
        )
        self.assertEqual(approved.state, SequentialRunSupervisedChallengeState.APPROVED)

        _, _, result, prepared = _fixture(
            command_origin="local.http",
            presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
            approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
            presenter_session_id=session_id,
        )
        denied = decide_sequential_run_response_construction_challenge_verified_web(
            prepared,
            prepare_result=result,
            decision=SequentialRunApprovalDecisionValue.DENY,
            transitioned_at="2026-07-26T12:00:01Z",
        )
        self.assertEqual(
            denied.invalidation_code,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
        )


def _consumable_v2_token_custody() -> tuple[
    SequentialRunResponseConstructionChallengeTokenCustody,
    SequentialRunResponseConstructionSupervisedChallenge,
]:
    packet, _, result, prepared = _fixture()
    custody = SequentialRunResponseConstructionChallengeTokenCustody(
        prepare_result=result,
        prepared_challenge=prepared,
    )
    approved = approve_sequential_run_response_construction_challenge(
        prepared,
        prepare_result=result,
        decision=SequentialRunResponseConstructionApprovalDecision(
            challenge_packet=packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
        ),
        approval_phrase=sequential_run_response_construction_cli_approval_phrase(
            result.plan_commitment
        ),
        transitioned_at="2026-07-26T12:00:01Z",
    )
    return custody, consume_sequential_run_response_construction_challenge(
        approved,
        prepare_result=result,
        job_id=_id(20),
        run_id=_id(21),
        delegation_id=_id(22),
        transitioned_at="2026-07-26T12:00:02Z",
    )


if __name__ == "__main__":
    unittest.main()
