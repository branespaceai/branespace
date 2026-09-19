from __future__ import annotations

import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from unittest.mock import patch

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContractValidationError,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.admission import (
    sequential_run_challenge_custody as custody_module,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SequentialRunApprovalDecision,
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
    SequentialRunChallengeTokenCustody,
    SequentialRunChallengeValidationError,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    approve_sequential_run_challenge,
    build_sequential_run_prepare_result,
    consume_sequential_run_challenge,
    expire_sequential_run_challenge,
    generate_sequential_run_presenter_nonce,
    invalidate_sequential_run_challenge,
    new_prepared_sequential_run_challenge,
    new_sequential_run_approval_decision_result,
    new_sequential_run_challenge_packet,
    parse_sequential_run_approval_decision,
    parse_sequential_run_prepare_result,
    sequential_run_cli_approval_phrase,
    sequential_run_plan_commitment,
    sequential_run_plan_commitment_matches,
    sequential_run_plan_fingerprint,
    validate_sequential_run_approval_decision_result_challenge,
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
from tests.support.computer.resources.descriptors import _descriptor

_TOKEN_TEXT = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_NONCE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_DIGEST_3 = "sha256:" + ("3" * 64)
_DIGEST_4 = "sha256:" + ("4" * 64)
_DIGEST_5 = "sha256:" + ("5" * 64)
_DIGEST_6 = "sha256:" + ("6" * 64)


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _request() -> dict[str, object]:
    return {"schema_version": 1, "goal": [{"type": "text", "text": "vector"}]}


def _conversation_metadata() -> dict[str, object]:
    return {
        "branespace.conversation_turn.v1": {
            "schema_version": 1,
            "turn_id": _id(11),
            "conversation_id": _id(12),
            "preset_id": "preset_" + ("1" * 32),
            "preset_revision": "rev_" + ("2" * 32),
            "conversation_authority_agent_provider_id": "agent.example",
            "conversation_authority_agent_provider_plugin_id": "plugin.agent.example",
            "accepted_event_id": _id(13),
            "claimed_generation_id": _id(14),
        },
        "branespace.conversation_context.v1": {
            "schema_version": 1,
            "truncated": False,
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": "Earlier request"}],
                },
                {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Earlier response"}],
                },
            ],
        },
        "branespace.operation_workspace.v1": {
            "schema_version": 1,
            "working_directory": "/tmp/conversation/work",
            "input_directory": "/tmp/conversation/inputs",
            "output_directory": "/tmp/conversation/outputs",
            "input_files": ["01-input.txt"],
            "output_limits": {
                "max_files": 4,
                "max_file_bytes": 786_432,
                "max_aggregate_bytes": 2_097_152,
            },
        },
    }


def _attachment() -> dict[str, object]:
    return {
        "type": "artifact",
        "artifact_id": _id(21),
        "artifact_version_id": _id(22),
        "content_object_id": ("2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"),
        "display_name": "input.txt",
        "media_type": "text/plain",
        "size_bytes": 5,
        "encoding": "base64",
        "data": "aGVsbG8=",
    }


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


def _prepare_request(*, presenter_session_id: str | None = None) -> SequentialRunPrepareRequest:
    return SequentialRunPrepareRequest(
        {
            "schema_id": SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 1,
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
    return {
        "schema_id": SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
        "schema_version": 1,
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
        "warning_id": SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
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
    }


def _fixture():
    descriptor = _descriptor()
    token = SequentialRunChallengeToken.from_transport_value(_TOKEN_TEXT)
    prepare = _prepare_request()
    packet = new_sequential_run_challenge_packet(
        challenge_id=_id(1),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=prepare,
        challenge_token=token,
    )
    plan = SequentialRunDisplayedPlan(_plan_payload(descriptor_digest=descriptor.descriptor_digest))
    result = build_sequential_run_prepare_result(packet, plan)
    challenge = new_prepared_sequential_run_challenge(
        result,
        physical_resource_lock_id=_DIGEST_2,
    )
    return packet, plan, result, challenge


class SequentialRunChallengeTests(unittest.TestCase):
    def test_displayed_plan_accepts_current_profiles_for_exact_conversation_shapes(
        self,
    ) -> None:
        cases = (
            (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
                AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID,
                False,
                False,
            ),
            (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
                AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID,
                False,
                True,
            ),
        )
        for execution_profile, request_schema_id, has_attachments, contextual_profile in cases:
            with self.subTest(execution_profile=execution_profile):
                payload = _plan_payload(descriptor_digest=_DIGEST_2)
                payload["execution_profile"] = execution_profile
                payload["request_schema_id"] = request_schema_id
                payload["computer_cwd"] = "/tmp/conversation/work"
                request = {
                    **_request(),
                    "metadata": _conversation_metadata(),
                }
                if has_attachments:
                    request["attachments"] = [_attachment()]
                payload["request"] = request

                plan = SequentialRunDisplayedPlan(payload)

                self.assertEqual(plan.payload["execution_profile"], execution_profile)

                mismatched = deepcopy(payload)
                mismatched["request_schema_id"] = (
                    AGENT_RUN_SEQUENTIAL_CONVERSATION_REQUEST_SCHEMA_ID
                    if contextual_profile
                    else AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_REQUEST_SCHEMA_ID
                )
                with self.assertRaisesRegex(
                    SequentialRunChallengeValidationError,
                    "request, request_schema_id, and execution_profile differ",
                ):
                    SequentialRunDisplayedPlan(mismatched)

    def test_prepare_accepts_exact_bounded_conversation_metadata(self) -> None:
        payload = dict(_prepare_request().payload)
        payload["computer_cwd"] = "/tmp/conversation/work"
        payload["request"] = {
            **_request(),
            "metadata": _conversation_metadata(),
        }

        prepared = SequentialRunPrepareRequest(payload)

        self.assertEqual(
            prepared.payload["request"]["metadata"],
            _conversation_metadata(),
        )
        sequential_request = AgentRunRequest.from_sequential_payload(prepared.payload["request"])
        self.assertEqual(sequential_request.payload, prepared.payload["request"])
        with self.assertRaisesRegex(AgentRunContractValidationError, "metadata must be an empty"):
            AgentRunRequest.from_payload(prepared.payload["request"])
        with self.assertRaises(TypeError):
            prepared.payload["request"]["metadata"][  # type: ignore[index]
                "branespace.conversation_context.v1"
            ]["truncated"] = True  # type: ignore[index]
        self.assertIsInstance(
            prepared.payload["request"]["metadata"][  # type: ignore[index]
                "branespace.conversation_context.v1"
            ]["messages"],
            FrozenJsonArray,
        )
        self.assertIsInstance(
            prepared.payload["request"]["metadata"][  # type: ignore[index]
                "branespace.operation_workspace.v1"
            ]["input_files"],
            FrozenJsonArray,
        )

    def test_prepare_rejects_widened_conversation_metadata(self) -> None:
        payload = dict(_prepare_request().payload)
        metadata = _conversation_metadata()
        metadata["ambient"] = {"not": "authorized"}
        payload["request"] = {**_request(), "metadata": metadata}

        with self.assertRaisesRegex(
            SequentialRunChallengeValidationError,
            "conversation metadata fields",
        ):
            SequentialRunPrepareRequest(payload)

    def test_prepare_rejects_operation_workspace_outside_the_approved_cwd(self) -> None:
        payload = dict(_prepare_request().payload)
        metadata = _conversation_metadata()
        payload["request"] = {**_request(), "metadata": metadata}

        with self.assertRaisesRegex(
            SequentialRunChallengeValidationError,
            "workspace and approved computer working directory differ",
        ):
            SequentialRunPrepareRequest(payload)

    def test_prepare_rejects_noncanonical_or_unrelated_workspace_paths(self) -> None:
        cases = (
            ("working_directory", "/tmp/conversation/work\x00"),
            ("working_directory", "tmp/conversation/work"),
            ("working_directory", "/tmp/conversation/../conversation/work"),
            ("input_directory", "/tmp/unrelated/inputs"),
            ("output_directory", "/tmp/unrelated/outputs"),
        )
        for field_name, value in cases:
            with self.subTest(field_name=field_name, value=value):
                payload = dict(_prepare_request().payload)
                payload["computer_cwd"] = "/tmp/conversation/work"
                metadata = deepcopy(_conversation_metadata())
                workspace = metadata["branespace.operation_workspace.v1"]
                workspace[field_name] = value  # type: ignore[index]
                payload["request"] = {**_request(), "metadata": metadata}

                with self.assertRaises(SequentialRunChallengeValidationError):
                    SequentialRunPrepareRequest(payload)

    def test_fixed_plan_commitment_vector(self) -> None:
        plan = SequentialRunDisplayedPlan(_plan_payload(descriptor_digest=_DIGEST_2))
        commitment = sequential_run_plan_commitment(
            plan,
            challenge_token=_TOKEN_TEXT,
        )
        expected = "hmac-sha256:785152fd64bebc85c713c969a339f95c64dda4d946df8c5a68b714b7c6edb367"
        self.assertEqual(commitment, expected)
        self.assertEqual(sequential_run_plan_fingerprint(commitment), "785152fd64bebc85")
        self.assertEqual(sequential_run_cli_approval_phrase(commitment), "run 785152fd64bebc85")
        self.assertTrue(
            sequential_run_plan_commitment_matches(
                plan,
                challenge_token=_TOKEN_TEXT,
                plan_commitment=expected,
            )
        )

    def test_token_and_nonce_are_canonical_redacted_and_nonserializable(self) -> None:
        token = SequentialRunChallengeToken.generate(lambda count: bytes(range(count)))
        self.assertEqual(token.to_transport_value(), _TOKEN_TEXT)
        self.assertNotIn(_TOKEN_TEXT, repr(token))
        self.assertEqual(str(token), "<redacted>")
        with self.assertRaises(TypeError):
            pickle.dumps(token)
        self.assertEqual(
            generate_sequential_run_presenter_nonce(lambda count: bytes(count)),
            _NONCE,
        )
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunChallengeToken.from_transport_value(_TOKEN_TEXT + "=")

    def test_packet_prepare_result_and_durable_record_are_exact_and_correlated(self) -> None:
        packet, _, result, challenge = _fixture()
        parsed = parse_sequential_run_prepare_result(result.to_transport_payload())
        self.assertEqual(parsed.plan_commitment, result.plan_commitment)
        self.assertEqual(parsed.challenge_packet.challenge_token, packet.challenge_token)
        validate_sequential_run_challenge_prepare_result(
            challenge,
            prepare_result=result,
        )
        self.assertEqual(challenge.state, SequentialRunSupervisedChallengeState.PREPARED)
        self.assertNotIn("challenge_token", challenge.payload)
        self.assertNotIn("request", challenge.payload)
        self.assertNotIn("computer_cwd", challenge.payload)
        self.assertNotIn("computer_predicates", challenge.payload)
        self.assertNotIn(_TOKEN_TEXT, repr(result))

        forged = dict(challenge.payload)
        forged["agent_binding_digest"] = _DIGEST_1
        with self.assertRaises(SequentialRunChallengeValidationError):
            validate_sequential_run_challenge_prepare_result(
                SequentialRunSupervisedChallenge(forged),
                prepare_result=result,
            )

    def test_cli_approval_consumption_and_custody_are_one_use(self) -> None:
        packet, _, result, prepared = _fixture()
        custody = SequentialRunChallengeTokenCustody(
            prepare_result=result,
            prepared_challenge=prepared,
        )
        decision = SequentialRunApprovalDecision(
            challenge_packet=packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
        )
        approved = approve_sequential_run_challenge(
            prepared,
            prepare_result=result,
            decision=decision,
            approval_phrase=sequential_run_cli_approval_phrase(result.plan_commitment),
            transitioned_at="2026-07-26T12:00:01Z",
        )
        other_packet = new_sequential_run_challenge_packet(
            challenge_id=packet.challenge_id,
            safe_computer_resource_descriptor=packet.safe_computer_resource_descriptor,
            prepare_request=packet.prepare_request,
            challenge_token=SequentialRunChallengeToken(bytes(range(32, 64))),
        )
        other_result = build_sequential_run_prepare_result(other_packet, result.plan)
        with self.assertRaises(SequentialRunChallengeValidationError):
            consume_sequential_run_challenge(
                approved,
                prepare_result=other_result,
                job_id=_id(20),
                run_id=_id(21),
                delegation_id=_id(22),
                transitioned_at="2026-07-26T12:00:02Z",
            )
        consumed = consume_sequential_run_challenge(
            approved,
            prepare_result=result,
            job_id=_id(20),
            run_id=_id(21),
            delegation_id=_id(22),
            transitioned_at="2026-07-26T12:00:02Z",
        )
        claim = custody.claim_consumed(consumed)
        self.assertEqual(claim.challenge_token_transport_value, _TOKEN_TEXT)
        self.assertTrue(custody.claimed)
        with self.assertRaises(SequentialRunChallengeValidationError):
            custody.claim_consumed(consumed)
        with self.assertRaises(TypeError):
            pickle.dumps(claim)
        with self.assertRaises(SequentialRunChallengeValidationError):
            consume_sequential_run_challenge(
                consumed,
                prepare_result=result,
                job_id=_id(30),
                run_id=_id(31),
                delegation_id=_id(32),
                transitioned_at="2026-07-26T12:00:03Z",
            )

    def test_token_custody_rejects_every_cross_thread_access_before_owner_claim(self) -> None:
        custody, consumed = _consumable_token_custody()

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

    def test_token_custody_serializes_concurrent_claims_to_exactly_one_winner(self) -> None:
        owner_identity = 987654321
        with patch.object(custody_module, "get_ident", return_value=owner_identity):
            custody, consumed = _consumable_token_custody()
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
            self.assertIsInstance(
                failures[0],
                SequentialRunChallengeValidationError,
            )
            self.assertTrue(custody.claimed)

    def test_wrong_exact_phrase_and_deny_invalidate_without_launch_ids(self) -> None:
        packet, _, result, prepared = _fixture()
        approve = SequentialRunApprovalDecision(
            challenge_packet=packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
        )
        denied = approve_sequential_run_challenge(
            prepared,
            prepare_result=result,
            decision=approve,
            approval_phrase=sequential_run_cli_approval_phrase(result.plan_commitment) + " ",
            transitioned_at="2026-07-26T12:00:01Z",
        )
        self.assertEqual(
            denied.invalidation_code,
            SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
        )
        self.assertIsNone(denied.payload["job_id"])
        self.assertEqual(prepared.state, SequentialRunSupervisedChallengeState.PREPARED)
        denied_result = new_sequential_run_approval_decision_result(
            challenge_id=denied.challenge_id,
            state=SequentialRunApprovalDecisionResultState.DENIED,
        )
        validate_sequential_run_approval_decision_result_challenge(
            denied_result,
            challenge=denied,
        )
        with self.assertRaises(SequentialRunChallengeValidationError):
            validate_sequential_run_approval_decision_result_challenge(
                denied_result,
                challenge=prepared,
            )

    def test_expiry_and_invalidation_have_exact_terminal_grammar(self) -> None:
        _, _, _, prepared = _fixture()
        with self.assertRaises(SequentialRunChallengeValidationError):
            expire_sequential_run_challenge(
                prepared,
                transitioned_at="2026-07-26T12:04:59Z",
            )
        expired = expire_sequential_run_challenge(
            prepared,
            transitioned_at="2026-07-26T12:05:00Z",
        )
        self.assertEqual(expired.state, SequentialRunSupervisedChallengeState.EXPIRED)
        with self.assertRaises(SequentialRunChallengeValidationError):
            invalidate_sequential_run_challenge(
                prepared,
                invalidation_code=(
                    SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
                ),
                transitioned_at="2026-07-26T12:05:00Z",
            )
        invalidated = invalidate_sequential_run_challenge(
            prepared,
            invalidation_code=(
                SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
            ),
            transitioned_at="2026-07-26T12:00:01Z",
        )
        self.assertEqual(
            invalidated.invalidation_code,
            SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
        )

    def test_closed_fields_and_memory_nullability_reject(self) -> None:
        prepare = dict(_prepare_request().payload)
        prepare["extra"] = "forbidden"
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunPrepareRequest(prepare)
        prepare = dict(_prepare_request().payload)
        prepare["memory_observe_provider_id"] = None
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunPrepareRequest(prepare)

        plan = _plan_payload(descriptor_digest=_DIGEST_2)
        plan["challenge_expires_at"] = "2026-07-26T12:05:01Z"
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunDisplayedPlan(plan)
        same_owner = _plan_payload(descriptor_digest=_DIGEST_2)
        same_owner["model_provider_plugin_id"] = same_owner["agent_provider_plugin_id"]
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunDisplayedPlan(same_owner)

    def test_web_nullable_shape_is_closed_but_web_proof_is_not_implemented(self) -> None:
        session_id = _id(14)
        plan = SequentialRunDisplayedPlan(
            _plan_payload(
                descriptor_digest=_DIGEST_2,
                command_origin="local.http",
                presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
                approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
                presenter_session_id=session_id,
            )
        )
        self.assertEqual(plan.payload["presenter_session_id"], session_id)
        descriptor = _descriptor()
        packet = new_sequential_run_challenge_packet(
            challenge_id=_id(1),
            safe_computer_resource_descriptor=descriptor,
            prepare_request=_prepare_request(presenter_session_id=session_id),
            challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN_TEXT),
        )
        decision_payload = {
            "schema_id": SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
            "schema_version": 1,
            "challenge_packet": packet.to_transport_payload(),
            "decision": "approve",
            "presenter_proof": {"schema_id": "not-implemented"},
        }
        with self.assertRaises(SequentialRunChallengeValidationError):
            parse_sequential_run_approval_decision(decision_payload)


def _consumable_token_custody() -> tuple[
    SequentialRunChallengeTokenCustody,
    SequentialRunSupervisedChallenge,
]:
    packet, _, result, prepared = _fixture()
    custody = SequentialRunChallengeTokenCustody(
        prepare_result=result,
        prepared_challenge=prepared,
    )
    approved = approve_sequential_run_challenge(
        prepared,
        prepare_result=result,
        decision=SequentialRunApprovalDecision(
            challenge_packet=packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
        ),
        approval_phrase=sequential_run_cli_approval_phrase(result.plan_commitment),
        transitioned_at="2026-07-26T12:00:01Z",
    )
    return custody, consume_sequential_run_challenge(
        approved,
        prepare_result=result,
        job_id=_id(20),
        run_id=_id(21),
        delegation_id=_id(22),
        transitioned_at="2026-07-26T12:00:02Z",
    )


if __name__ == "__main__":
    unittest.main()
