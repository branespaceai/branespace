from __future__ import annotations

import hashlib
import unittest
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential import (
    response_construction_initial_challenge_presenter as presenter_module,
)
from branespace.app.services.agent_runs.sequential.initial_challenge_presenter import (
    render_sequential_run_initial_challenge,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_challenge_presenter import (
    LocalSequentialRunResponseConstructionInitialChallengePresenter,
    render_sequential_run_response_construction_initial_challenge,
)
from branespace.kernel.domain.agents.sequential_response_construction_challenge_plans import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT,
    sequential_run_response_construction_cli_approval_phrase,
)
from tests.unit.kernel.domain.agents.test_sequential_response_construction_challenge_plans import (
    _TOKEN as _V2_TOKEN,
)
from tests.unit.kernel.domain.agents.test_sequential_response_construction_challenge_plans import (
    _fixture as _v2_fixture,
)
from tests.unit.kernel.domain.agents.test_sequential_run_challenges import (
    _fixture as _v1_fixture,
)

_CONSTRUCTION_SCALAR_FIELDS = (
    "schema_id",
    "schema_version",
    "profile_id",
    "profile_revision",
    "selection_digest",
    "source_adapter_id",
    "source_response_schema_id",
    "construction_port_id",
    "subject_id",
    "operator_capability_name",
    "operator_contract_id",
    "operator_contract_digest",
    "operator_request_schema_id",
    "operator_response_schema_id",
    "execution_location",
    "mediated_nested_effects",
    "containment",
    "purpose",
    "gate_id",
    "sink_contract_id",
    "sink_adapter_id",
    "command_result_schema_id",
    "failure_policy",
    "fallback_policy",
    "retry_policy",
)
_STAGE_SCALAR_FIELDS = (
    "ordinal",
    "provider_id",
    "provider_plugin_id",
    "capability_name",
    "risk_class",
    "activated_manifest_digest",
    "runtime_artifact_revision",
    "steward_plugin_id",
    "contract_id",
    "contract_digest",
    "handler_shape",
    "configuration_digest",
)


class _RecordingTerminal:
    def __init__(self, *, result: object = True) -> None:
        self.result = result
        self.display_bytes: bytes | None = None
        self.expected_phrase: bytes | None = None

    def __enter__(self) -> _RecordingTerminal:
        return self

    def __exit__(self, *values: object) -> None:
        del values

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> object:
        self.display_bytes = display_bytes
        self.expected_phrase = expected_phrase
        return self.result


class SequentialResponseConstructionInitialChallengePresenterTests(unittest.TestCase):
    def test_exact_v2_display_is_byte_pinned_ascii_and_token_free(self) -> None:
        prepare_result = _v2_fixture()[2]

        display, phrase = render_sequential_run_response_construction_initial_challenge(
            prepare_result
        )

        self.assertTrue(display.isascii())
        self.assertTrue(
            display.startswith(
                SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT.encode("ascii") + b"\n"
            )
        )
        self.assertEqual(
            phrase,
            sequential_run_response_construction_cli_approval_phrase(
                prepare_result.plan_commitment
            ).encode("ascii"),
        )
        self.assertNotIn(_V2_TOKEN.encode("ascii"), display)
        self.assertNotIn(b"challenge_token", display)
        self.assertEqual(len(display), 13_704)
        self.assertEqual(
            hashlib.sha256(display).hexdigest(),
            "9d267e711606b0f09547016ee0b16b02e0ba35178d7449a02a297a57f4bf7d7a",
        )

    def test_every_construction_stage_and_destination_scalar_is_explicit(self) -> None:
        prepare_result = _v2_fixture()[2]

        display, _ = render_sequential_run_response_construction_initial_challenge(prepare_result)

        for field_name in _CONSTRUCTION_SCALAR_FIELDS:
            with self.subTest(field_name=field_name):
                self.assertIn(
                    f"plan.response_construction.{field_name} = ".encode("ascii"),
                    display,
                )
        self.assertIn(
            b"plan.response_construction.selection.operator_provider_ids[0] = ",
            display,
        )
        self.assertIn(
            b"plan.response_construction.selection.operator_provider_ids[1] = ",
            display,
        )
        for ordinal in range(2):
            for field_name in _STAGE_SCALAR_FIELDS:
                with self.subTest(ordinal=ordinal, field_name=field_name):
                    self.assertIn(
                        (f"plan.response_construction.stages[{ordinal}].{field_name} = ").encode(
                            "ascii"
                        ),
                        display,
                    )
        for explicit_destination in (
            b"automatic_computer_result_destination = ",
            b"response_construction_gate = ",
            b"public_response_sink_contract = ",
            b"public_response_sink_adapter = ",
            b"public_response_command_result_schema = ",
        ):
            with self.subTest(explicit_destination=explicit_destination):
                self.assertIn(explicit_destination, display)

    def test_presenter_uses_only_the_exact_v2_display_and_phrase(self) -> None:
        prepare_result = _v2_fixture()[2]
        expected = render_sequential_run_response_construction_initial_challenge(prepare_result)
        terminal = _RecordingTerminal()

        with patch.object(
            presenter_module,
            "open_local_computer_execution_controlling_terminal",
            return_value=terminal,
        ):
            approved = LocalSequentialRunResponseConstructionInitialChallengePresenter().present(
                prepare_result
            )

        self.assertTrue(approved)
        self.assertEqual((terminal.display_bytes, terminal.expected_phrase), expected)

    def test_presenter_rejects_non_boolean_terminal_result_without_private_text(self) -> None:
        prepare_result = _v2_fixture()[2]
        terminal = _RecordingTerminal(result="PRIVATE_TERMINAL_SENTINEL")

        with (
            patch.object(
                presenter_module,
                "open_local_computer_execution_controlling_terminal",
                return_value=terminal,
            ),
            self.assertRaisesRegex(
                TypeError,
                "controlling-terminal approval result is invalid",
            ) as raised,
        ):
            LocalSequentialRunResponseConstructionInitialChallengePresenter().present(
                prepare_result
            )

        self.assertNotIn("PRIVATE_TERMINAL_SENTINEL", str(raised.exception))

    def test_v1_presenter_bytes_remain_pinned(self) -> None:
        prepare_result = _v1_fixture()[2]

        display, phrase = render_sequential_run_initial_challenge(prepare_result)

        self.assertEqual(len(display), 7_488)
        self.assertEqual(
            hashlib.sha256(display).hexdigest(),
            "811ce5a6e14717586943efac6012d4de9edb3e62595f9003dd94042d65453b3a",
        )
        self.assertEqual(phrase, b"run 83a9b805370461fb")


if __name__ == "__main__":
    unittest.main()
