from __future__ import annotations

import inspect
import unittest

from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SEQUENTIAL_HTTP_CANCEL_REQUEST_DIGEST_PROTOCOL,
    SEQUENTIAL_HTTP_CONSTRUCTION_START_REQUEST_DIGEST_PROTOCOL,
    SEQUENTIAL_HTTP_START_REQUEST_DIGEST_PROTOCOL,
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpConstructionStartIdempotencyInput,
    SequentialHttpIdempotencyValidationError,
    SequentialHttpStartIdempotencyInput,
    sequential_http_cancel_request_digest,
    sequential_http_construction_start_request_digest,
    sequential_http_start_request_digest,
)

AUTHORITY_SCOPE = "app_home:/tmp/brane"
CHALLENGE_ID = "00000000-0000-4000-8000-000000000001"
INVOCATION_ID = "00000000-0000-4000-8000-000000000002"
JOB_ID = "00000000-0000-4000-8000-000000000020"
RUN_ID = "00000000-0000-4000-8000-000000000021"
DELEGATION_ID = "00000000-0000-4000-8000-000000000011"
BINDING_DIGEST = "sha256:" + "3" * 64
PLAN_COMMITMENT = "hmac-sha256:" + "7" * 64
CONSTRUCTION_PLAN_COMMITMENT = "hmac-sha256:" + "b" * 64
RESPONSE_CONSTRUCTION_DISPLAY_DIGEST = (
    "sha256:0352dca8868fd13da688fd8df34df181d253641ac8ac8b1c0014a83da76da78f"
)
HTTP_SINK_ADAPTER_ID = "agent.run.sequential.public_response_sink.local_http.v1"
CONTEXTUAL_EXECUTION_PROFILE = "agent.run.sequential.contextual_trusted_host.v1"


def start_payload(**changes: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "command_origin": "local.http",
        "authority_scope": AUTHORITY_SCOPE,
        "challenge_id": CHALLENGE_ID,
        "invocation_id": INVOCATION_ID,
        "execution_profile": "agent.run.sequential.trusted_host.v1",
        "binding_digest": BINDING_DIGEST,
        "plan_commitment": PLAN_COMMITMENT,
    }
    payload.update(changes)
    return payload


def construction_start_payload(**changes: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "command_origin": "local.http",
        "authority_scope": AUTHORITY_SCOPE,
        "challenge_id": CHALLENGE_ID,
        "invocation_id": INVOCATION_ID,
        "execution_profile": "agent.run.sequential.trusted_host.v1",
        "binding_digest": BINDING_DIGEST,
        "plan_commitment": CONSTRUCTION_PLAN_COMMITMENT,
        "response_construction_display_digest": RESPONSE_CONSTRUCTION_DISPLAY_DIGEST,
        "sink_adapter_id": HTTP_SINK_ADAPTER_ID,
    }
    payload.update(changes)
    return payload


def cancel_payload(**changes: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "command_origin": "local.http",
        "authority_scope": AUTHORITY_SCOPE,
        "job_id": JOB_ID,
        "run_id": RUN_ID,
        "delegation_id": DELEGATION_ID,
        "expected_delegation_revision": 7,
    }
    payload.update(changes)
    return payload


class SequentialHttpIdempotencyDomainTests(unittest.TestCase):
    def test_start_input_is_exact_closed_and_immutable(self) -> None:
        value = SequentialHttpStartIdempotencyInput(start_payload())
        contextual = SequentialHttpStartIdempotencyInput(
            start_payload(execution_profile=CONTEXTUAL_EXECUTION_PROFILE)
        )

        self.assertEqual(set(value.to_payload()), set(start_payload()))
        self.assertEqual(value.challenge_id, CHALLENGE_ID)
        self.assertEqual(value.invocation_id, INVOCATION_ID)
        self.assertEqual(contextual.execution_profile, CONTEXTUAL_EXECUTION_PROFILE)
        self.assertNotIn(AUTHORITY_SCOPE, repr(value))
        with self.assertRaises(TypeError):
            value.payload["challenge_id"] = JOB_ID  # type: ignore[index]

        for payload in (
            {**start_payload(), "goal": "must-not-enter"},
            {key: item for key, item in start_payload().items() if key != "plan_commitment"},
            start_payload(command_origin="local.cli"),
            start_payload(execution_profile="agent.run.single_move.model_only.v1"),
        ):
            with (
                self.subTest(payload=payload),
                self.assertRaises(SequentialHttpIdempotencyValidationError),
            ):
                SequentialHttpStartIdempotencyInput(payload)

    def test_construction_start_input_is_exact_closed_and_immutable(self) -> None:
        value = SequentialHttpConstructionStartIdempotencyInput(construction_start_payload())
        contextual = SequentialHttpConstructionStartIdempotencyInput(
            construction_start_payload(execution_profile=CONTEXTUAL_EXECUTION_PROFILE)
        )

        self.assertEqual(set(value.to_payload()), set(construction_start_payload()))
        self.assertEqual(contextual.execution_profile, CONTEXTUAL_EXECUTION_PROFILE)
        self.assertEqual(
            value.response_construction_display_digest,
            RESPONSE_CONSTRUCTION_DISPLAY_DIGEST,
        )
        self.assertEqual(value.sink_adapter_id, HTTP_SINK_ADAPTER_ID)
        self.assertNotIn(AUTHORITY_SCOPE, repr(value))
        with self.assertRaises(TypeError):
            value.payload["sink_adapter_id"] = "other"  # type: ignore[index]

        for payload in (
            {**construction_start_payload(), "goal": "must-not-enter"},
            {
                key: item
                for key, item in construction_start_payload().items()
                if key != "response_construction_display_digest"
            },
            construction_start_payload(command_origin="local.cli"),
            construction_start_payload(response_construction_display_digest="sha256:" + "A" * 64),
            construction_start_payload(
                sink_adapter_id="agent.run.sequential.public_response_sink.local_cli.v1"
            ),
        ):
            with (
                self.subTest(payload=payload),
                self.assertRaises(SequentialHttpIdempotencyValidationError),
            ):
                SequentialHttpConstructionStartIdempotencyInput(payload)

    def test_cancel_input_is_exact_closed_and_immutable(self) -> None:
        value = SequentialHttpCancelIdempotencyInput(cancel_payload())

        self.assertEqual(set(value.to_payload()), set(cancel_payload()))
        self.assertEqual(value.job_id, JOB_ID)
        self.assertEqual(value.expected_delegation_revision, 7)
        self.assertNotIn(AUTHORITY_SCOPE, repr(value))
        with self.assertRaises(TypeError):
            value.payload["run_id"] = JOB_ID  # type: ignore[index]

        for payload in (
            {**cancel_payload(), "idempotency_key": "must-not-enter"},
            {key: item for key, item in cancel_payload().items() if key != "delegation_id"},
            cancel_payload(command_origin="local.cli"),
            cancel_payload(expected_delegation_revision=True),
            cancel_payload(expected_delegation_revision=0),
            cancel_payload(expected_delegation_revision=1 << 63),
        ):
            with (
                self.subTest(payload=payload),
                self.assertRaises(SequentialHttpIdempotencyValidationError),
            ):
                SequentialHttpCancelIdempotencyInput(payload)

    def test_inputs_reject_noncanonical_identity_digest_commitment_and_scope(self) -> None:
        invalid_start = (
            start_payload(challenge_id="ABCDEFAB-CDEF-4ABC-8ABC-ABCDEFABCDEF"),
            start_payload(invocation_id="not-a-uuid"),
            start_payload(binding_digest="sha256:" + "A" * 64),
            start_payload(plan_commitment="hmac-sha256:" + "G" * 64),
            start_payload(authority_scope=" padded "),
            start_payload(authority_scope="x" * 8_193),
        )
        for payload in invalid_start:
            with (
                self.subTest(payload=payload),
                self.assertRaises(SequentialHttpIdempotencyValidationError),
            ):
                SequentialHttpStartIdempotencyInput(payload)

        invalid_cancel = (
            cancel_payload(job_id="ABCDEFAB-CDEF-4ABC-8ABC-ABCDEFABCDEF"),
            cancel_payload(run_id="not-a-uuid"),
            cancel_payload(delegation_id="00000000-0000-0000-0000-000000000011"),
            cancel_payload(authority_scope="x" * 8_193),
        )
        for payload in invalid_cancel:
            with (
                self.subTest(payload=payload),
                self.assertRaises(SequentialHttpIdempotencyValidationError),
            ):
                SequentialHttpCancelIdempotencyInput(payload)

    def test_exact_start_digest_vector(self) -> None:
        value = SequentialHttpStartIdempotencyInput(start_payload())

        self.assertEqual(
            sequential_http_start_request_digest(value),
            "sha256:c27b763a37b3eb9323df41aa8942d930527bd494c2fe555df5f0cebae44d7593",
        )
        self.assertEqual(
            SEQUENTIAL_HTTP_START_REQUEST_DIGEST_PROTOCOL,
            "agent.run.http_start_request_digest.sequential.v1",
        )

    def test_exact_construction_start_digest_vector(self) -> None:
        value = SequentialHttpConstructionStartIdempotencyInput(construction_start_payload())

        self.assertEqual(
            sequential_http_construction_start_request_digest(value),
            "sha256:048316e0b47ad413d75be40120d65b05b58101a6875f93a017842514dd1ce790",
        )
        self.assertEqual(
            SEQUENTIAL_HTTP_CONSTRUCTION_START_REQUEST_DIGEST_PROTOCOL,
            "agent.run.http_start_request_digest.sequential.v2",
        )

    def test_construction_start_digest_binds_construction_display_and_sink(self) -> None:
        value = SequentialHttpConstructionStartIdempotencyInput(construction_start_payload())
        baseline = sequential_http_construction_start_request_digest(value)

        for payload in (
            construction_start_payload(response_construction_display_digest="sha256:" + "4" * 64),
            construction_start_payload(plan_commitment="hmac-sha256:" + "8" * 64),
        ):
            self.assertNotEqual(
                sequential_http_construction_start_request_digest(
                    SequentialHttpConstructionStartIdempotencyInput(payload)
                ),
                baseline,
            )

        with self.assertRaises(SequentialHttpIdempotencyValidationError):
            sequential_http_construction_start_request_digest(  # type: ignore[arg-type]
                SequentialHttpStartIdempotencyInput(start_payload())
            )

    def test_exact_cancel_digest_vector(self) -> None:
        value = SequentialHttpCancelIdempotencyInput(cancel_payload())

        self.assertEqual(
            sequential_http_cancel_request_digest(value),
            "sha256:6a7cfc75814dedd25f326cab0dc19c08759d7d8d5ff4cc486fef46b04655eedf",
        )
        self.assertEqual(
            SEQUENTIAL_HTTP_CANCEL_REQUEST_DIGEST_PROTOCOL,
            "agent.run.http_cancel_request_digest.sequential.v1",
        )

    def test_digest_domains_and_every_content_free_identity_are_binding(self) -> None:
        start = SequentialHttpStartIdempotencyInput(start_payload())
        cancel = SequentialHttpCancelIdempotencyInput(cancel_payload())
        baseline_start = sequential_http_start_request_digest(start)
        baseline_cancel = sequential_http_cancel_request_digest(cancel)

        start_changes = (
            start_payload(authority_scope=AUTHORITY_SCOPE + "-other"),
            start_payload(challenge_id="00000000-0000-4000-8000-000000000003"),
            start_payload(invocation_id="00000000-0000-4000-8000-000000000004"),
            start_payload(binding_digest="sha256:" + "4" * 64),
            start_payload(plan_commitment="hmac-sha256:" + "8" * 64),
        )
        cancel_changes = (
            cancel_payload(authority_scope=AUTHORITY_SCOPE + "-other"),
            cancel_payload(job_id="00000000-0000-4000-8000-000000000022"),
            cancel_payload(run_id="00000000-0000-4000-8000-000000000023"),
            cancel_payload(delegation_id="00000000-0000-4000-8000-000000000024"),
            cancel_payload(expected_delegation_revision=8),
        )

        for payload in start_changes:
            self.assertNotEqual(
                sequential_http_start_request_digest(SequentialHttpStartIdempotencyInput(payload)),
                baseline_start,
            )
        for payload in cancel_changes:
            self.assertNotEqual(
                sequential_http_cancel_request_digest(
                    SequentialHttpCancelIdempotencyInput(payload)
                ),
                baseline_cancel,
            )
        self.assertNotEqual(baseline_start, baseline_cancel)

    def test_digest_api_has_no_goal_token_key_or_content_hash_input(self) -> None:
        start_parameters = tuple(inspect.signature(sequential_http_start_request_digest).parameters)
        construction_start_parameters = tuple(
            inspect.signature(sequential_http_construction_start_request_digest).parameters
        )
        cancel_parameters = tuple(
            inspect.signature(sequential_http_cancel_request_digest).parameters
        )

        self.assertEqual(start_parameters, ("value",))
        self.assertEqual(construction_start_parameters, ("value",))
        self.assertEqual(cancel_parameters, ("value",))
        start_text = repr(SequentialHttpStartIdempotencyInput(start_payload()).to_payload())
        construction_start_text = repr(
            SequentialHttpConstructionStartIdempotencyInput(
                construction_start_payload()
            ).to_payload()
        )
        cancel_text = repr(SequentialHttpCancelIdempotencyInput(cancel_payload()).to_payload())
        for forbidden in ("goal", "token", "idempotency_key", "content_hash"):
            self.assertNotIn(forbidden, start_text)
            self.assertNotIn(forbidden, construction_start_text)
            self.assertNotIn(forbidden, cancel_text)


if __name__ == "__main__":
    unittest.main()
