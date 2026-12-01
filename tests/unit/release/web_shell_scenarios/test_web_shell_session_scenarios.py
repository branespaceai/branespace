from __future__ import annotations

import hashlib
import tempfile
import unittest
import zlib
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.acceptance.agentic_ui import AgenticUi, Transcript
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_acceptance_phases import durable_sessions as durable_phase
from tools.web_shell_acceptance_phases import (
    history_and_attachments as history_phase,
)
from tools.web_shell_acceptance_phases.durable_sessions import (
    _exercise_durable_sessions,
)
from tools.web_shell_acceptance_phases.history_and_attachments import (
    _exercise_history_and_attachments,
)

SESSION_ID = "11111111-1111-4111-8111-111111111111"
SESSION_EVIDENCE = {
    "session_id_sha256": "sha256:" + ("1" * 64),
    "fresh_w3c_session": True,
    "origin_storage_preflight_empty": True,
    "origin_cache_storage_preflight_empty": True,
    "origin_storage_postcondition_empty": True,
    "origin_cache_storage_postcondition_empty": True,
    "reduced_motion": False,
}


def _transcript(states: tuple[str, ...]) -> Transcript:
    return Transcript(
        user=tuple(f"user-{index}" for index in range(len(states))),
        assistant=tuple(f"assistant-{index}" for index in range(len(states))),
        states=states,
    )


def _state_result(expected: set[str], **_kwargs: object) -> str:
    if len(expected) != 1:
        raise AssertionError("scenario expected an exact state")
    return next(iter(expected))


class DurableSessionScenarioTests(unittest.TestCase):
    def test_every_mutation_is_one_ui_intent_and_restart_never_redispatches(self) -> None:
        original = _transcript(("completed",))
        reconciled = _transcript(("completed", "completed"))
        cancelled = _transcript(("completed", "completed", "cancelled"))
        unknown = _transcript(("completed", "completed", "cancelled", "outcome_unknown"))
        ui = MagicMock(spec=AgenticUi)
        ui.wait_session.return_value = SESSION_ID
        ui.submit.side_effect = [0, 1, 2, 3]
        ui.wait_latest_state.side_effect = _state_result
        ui.wait_terminal.return_value = "cancelled"
        ui.transcript.side_effect = [
            original,
            original,
            original,
            original,
            original,
            reconciled,
            reconciled,
            cancelled,
        ]
        ui.active_title.return_value = "Acceptance durable session"
        ui.turn_mutation_count.return_value = 1

        restarted = MagicMock(spec=AgenticUi)
        restarted.wait_session.return_value = SESSION_ID
        restarted.wait_latest_state.side_effect = _state_result
        restarted.transcript.side_effect = [unknown, unknown]
        hard_restart = MagicMock(return_value=restarted)

        with patch(
            "tools.web_shell_acceptance_phases.durable_sessions.secrets.token_hex",
            side_effect=(f"{index:032x}" for index in range(1, 5)),
        ):
            observations = _exercise_durable_sessions(
                ui,
                hard_restart=hard_restart,
            )

        title = ui.rename_active.call_args.args[0]
        ui.archive_active.assert_called_once_with(title)
        ui.restore_archived.assert_called_once_with(title, session_id=SESSION_ID)
        self.assertEqual(ui.wait_latest_state.call_args_list[1].args, ({"completed"},))
        self.assertEqual(ui.wait_latest_state.call_args_list[1].kwargs, {"previous_turn_count": 0})
        ui.close_active.assert_called_once_with(title)
        self.assertEqual(ui.submit.call_count, 4)
        self.assertEqual(ui.stop_active_turn.call_count, 1)
        ui.reload_running_turn_at_computer_review.assert_called_once_with(SESSION_ID)
        ui.wait_terminal.assert_called_once_with(previous_turn_count=2)
        ui.resume_empty_queue.assert_called_once_with(after="cancelled")
        self.assertEqual(ui.install_lost_turn_response_fault.call_count, 1)
        hard_restart.assert_called_once_with(SESSION_ID)
        self.assertEqual(observations["ambiguous_mutation_attempt_count"], 1)
        self.assertEqual(observations["ambiguous_redispatch_count"], 0)
        self.assertEqual(observations["hard_restart_redispatch_count"], 0)

        for terminal in ("completed", "failed", "outcome_unknown"):
            with self.subTest(terminal=terminal):
                ui.reset_mock()
                hard_restart.reset_mock()
                ui.submit.side_effect = [0, 1, 2]
                ui.transcript.side_effect = [original] * 5 + [reconciled] * 2
                ui.wait_terminal.return_value = terminal
                with self.assertRaisesRegex(WebShellAcceptanceError, "did not settle as cancelled"):
                    _exercise_durable_sessions(ui, hard_restart=hard_restart)
                self.assertEqual(ui.submit.call_count, 3)
                ui.reload_running_turn_at_computer_review.assert_called_once_with(SESSION_ID)
                ui.stop_active_turn.assert_called_once_with()
                hard_restart.assert_not_called()

    def test_run_owns_fresh_product_loss_relaunch_and_closed_evidence(self) -> None:
        workspace = MagicMock()
        cleanup = SimpleNamespace(orphan_child_count=0, orphan_listener_count=0)
        workspace.require_quiescent.return_value = cleanup
        first = MagicMock()
        second = MagicMock()
        first.launch = SimpleNamespace()
        second.launch = SimpleNamespace()
        first.force_core_loss.return_value = cleanup
        workspace.launch.side_effect = [first, second]
        browser = SimpleNamespace(driver=MagicMock())
        first_ui = MagicMock()
        second_ui = MagicMock()
        first_ui.finish_session.return_value = SESSION_EVIDENCE
        second_ui.finish_session.return_value = SESSION_EVIDENCE
        product_ui = MagicMock(side_effect=[first_ui, second_ui])

        def exercise(_ui: AgenticUi, *, hard_restart):  # type: ignore[no-untyped-def]
            self.assertIsInstance(hard_restart(SESSION_ID), AgenticUi)
            return {"scenario_complete": True}

        with (
            patch.object(
                durable_phase,
                "installed_web_shell_workspace",
                return_value=nullcontext(workspace),
            ),
            patch.object(
                durable_phase,
                "safari_phase",
                return_value=nullcontext(browser),
            ),
            patch.object(durable_phase, "ProductUi", product_ui),
            patch.object(durable_phase, "_exercise_durable_sessions", side_effect=exercise),
        ):
            evidence = durable_phase.run(SimpleNamespace())  # type: ignore[arg-type]

        workspace.prepare_ollama_agentic_profile.assert_called_once_with()
        self.assertEqual(workspace.launch.call_count, 2)
        first.force_core_loss.assert_called_once_with()
        second.close.assert_called_once_with()
        self.assertEqual(workspace.require_quiescent.call_count, 2)
        self.assertEqual(evidence["phase_id"], "durable_sessions")
        self.assertEqual(evidence["webdriver_sessions"], [SESSION_EVIDENCE])


class HistoryAttachmentScenarioTests(unittest.TestCase):
    def test_conjunction_and_negative_paths_fail_without_silent_fallback(self) -> None:
        marker = "BRANE-" + ("a" * 32)
        failed = _transcript(
            (
                "completed",
                "completed",
                "completed",
                "completed",
                "completed",
                "failed",
                "failed",
            )
        )
        ui = MagicMock(spec=AgenticUi)
        ui.wait_session.return_value = SESSION_ID
        ui.send_disabled.side_effect = [True, True, True, False]
        ui.submit.side_effect = [0, 1, 2, 3, 4, 5, 6]
        ui.wait_latest_state.side_effect = _state_result
        ui.latest_output.side_effect = [
            marker,
            marker,
            marker,
            "image.png",
            "UNAVAILABLE",
        ]
        ui.history_grant_conjunction_visible.return_value = True
        ui.history_revoke_separation_visible.return_value = True
        ui.attachment_contract_visible.return_value = True
        ui.turn_attachment_names.side_effect = [
            ("image.png",),
            ("image.png", "unsupported.txt"),
            ("image.png", "unsupported.txt", "drift.png"),
        ]
        ui.output_count.side_effect = [4, 4, 4]
        ui.transcript.side_effect = [failed, failed]
        corrupt = MagicMock()

        with (
            tempfile.TemporaryDirectory() as raw,
            patch(
                "tools.web_shell_acceptance_phases.history_and_attachments.secrets.token_hex",
                return_value="a" * 32,
            ),
        ):
            root = Path(raw).resolve()
            image = root / "image.png"
            unsupported = root / "unsupported.txt"
            drift = root / "drift.png"
            image.write_bytes(b"image")
            unsupported.write_bytes(b"unsupported")
            drift.write_bytes(b"drift")
            observations = _exercise_history_and_attachments(
                ui,
                image=image,
                unsupported=unsupported,
                drift_image=drift,
                corrupt_drift_object=corrupt,
            )

        self.assertEqual(ui.authorize.call_count, 3)
        self.assertEqual(ui.submit.call_count, 7)
        ui.resume_empty_queue.assert_called_once_with(after="failed")
        ui.set_transcript_artifact_context.assert_called_once_with(
            display_name="image.png",
            include=False,
        )
        corrupt.assert_called_once_with()
        self.assertEqual(observations["prior_attachment_reuse_count"], 1)
        self.assertEqual(observations["silent_attachment_fallback_count"], 0)
        encoded = canonical_json_bytes(observations)
        self.assertNotIn(marker.encode(), encoded)
        self.assertNotIn(b"image.png", encoded)

    def test_run_owns_private_fixtures_object_drift_and_closed_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            home = root / "home"
            home.mkdir()
            workspace = MagicMock(root=root, home=home)
            cleanup = SimpleNamespace(orphan_child_count=0, orphan_listener_count=0)
            workspace.require_quiescent.return_value = cleanup
            product = MagicMock()
            product.launch = SimpleNamespace()
            product.__enter__.return_value = product
            product.__exit__.return_value = False
            workspace.launch.return_value = product
            browser = SimpleNamespace(driver=MagicMock())
            product_ui = MagicMock()
            product_ui.finish_session.return_value = SESSION_EVIDENCE

            def exercise(
                _ui: AgenticUi,
                *,
                image: Path,
                unsupported: Path,
                drift_image: Path,
                corrupt_drift_object,
            ) -> dict[str, object]:
                self.assertTrue(image.is_file())
                self.assertTrue(unsupported.is_file())
                value = drift_image.read_bytes()
                # Reject an already-unreadable image masquerading as a stored digest failure.
                self.assertNotEqual(value, image.read_bytes())
                self.assertTrue(value.startswith(b"\x89PNG\r\n\x1a\n"))
                index = value.index(b"IDAT")
                length = int.from_bytes(value[index - 4 : index], "big")
                chunk = value[index : index + 4 + length]
                checksum = value[index + len(chunk) : index + len(chunk) + 4]
                self.assertEqual(zlib.crc32(chunk), int.from_bytes(checksum, "big"))
                self.assertEqual(zlib.decompress(chunk[4:]), b"\x00\xff\xff")
                object_id = hashlib.sha256(value).hexdigest()
                target = home / "objects" / "sha256" / object_id[:2] / object_id
                target.parent.mkdir(parents=True)
                target.write_bytes(value)
                corrupt_drift_object()
                self.assertEqual(target.read_bytes(), b"\x00" * len(value))
                return {"scenario_complete": True}

            with (
                patch.object(
                    history_phase,
                    "installed_web_shell_workspace",
                    return_value=nullcontext(workspace),
                ),
                patch.object(
                    history_phase,
                    "safari_phase",
                    return_value=nullcontext(browser),
                ),
                patch.object(history_phase, "ProductUi", return_value=product_ui),
                patch.object(
                    history_phase,
                    "_exercise_history_and_attachments",
                    side_effect=exercise,
                ),
            ):
                evidence = history_phase.run(SimpleNamespace())  # type: ignore[arg-type]

        workspace.prepare_ollama_agentic_profile.assert_called_once_with()
        workspace.require_quiescent.assert_called_once_with()
        self.assertEqual(evidence["phase_id"], "history_and_attachments")
        self.assertEqual(evidence["webdriver_sessions"], [SESSION_EVIDENCE])


if __name__ == "__main__":
    unittest.main()
