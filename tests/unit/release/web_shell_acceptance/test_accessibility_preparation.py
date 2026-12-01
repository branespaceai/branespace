from __future__ import annotations

import base64
import hashlib
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import fields
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests.unit.release.web_shell_acceptance.test_accessibility_review import (
    _coordinates,
    _probe,
)
from tools.web_shell.acceptance.accessibility_fixture import (
    ACCESSIBILITY_FIXTURE_SCENARIOS,
    complete_semantic_turn,
)
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext
from tools.web_shell.acceptance.semantic_ollama import SemanticScenario
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.accessibility.web_shell_accessibility_preparation import (
    COORDINATES_FILENAME,
    ORDINARY_EVIDENCE_FILENAME,
    REDUCED_EVIDENCE_FILENAME,
    AccessibilityPreparationIdentity,
    AccessibilityReviewPreparationSpec,
    _review_diagnostics,
    prepare_accessibility_review,
    prepare_accessibility_review_inputs,
)
from tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs import (
    _deliver_one_use_probe,
    _prepare_review_state,
    _run_fixed_probe_child,
    _run_review_probes,
)
from tools.web_shell.runtime_harness.runtime_launcher import TrustedLaunch


class AccessibilityPreparationTests(unittest.TestCase):
    def test_preparation_spec_has_no_url_or_caller_evidence_fields(self) -> None:
        names = tuple(item.name for item in fields(AccessibilityReviewPreparationSpec))
        self.assertNotIn("url", " ".join(names))
        self.assertNotIn("coordinates", names)
        self.assertNotIn("probe_evidence", names)
        self.assertNotIn("receipt", names)
        self.assertNotIn("manifest", names)

    def test_unsafe_review_directory_fails_before_safari_or_build_work(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            output = Path(raw).resolve()
            os.chmod(output, 0o755)
            with (
                patch(
                    "tools.web_shell.accessibility.web_shell_accessibility_preparation.capture_safari_runtime_coordinates"
                ) as safari,
                self.assertRaisesRegex(WebShellAcceptanceError, "output is unsafe"),
            ):
                prepare_accessibility_review(
                    _preparation_spec(output),
                    _validate_host=False,
                )
            safari.assert_not_called()

    def test_preparer_owns_an_empty_private_diagnostic_directory_for_each_review(self) -> None:
        with _review_diagnostics() as first:
            self.assertEqual(first.root.stat().st_mode & 0o777, 0o700)
            self.assertTrue((first.root / "00-run-started.json").is_file())
            with _review_diagnostics() as second:
                self.assertNotEqual(first.root, second.root)
                second.require_current()
            self.assertFalse(second.root.exists())
            first.require_current()
        self.assertFalse(first.root.exists())

    def test_release_cli_returns_only_content_free_digests(self) -> None:
        from tools.core_release import release

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            arguments = (
                "web-shell-prepare-accessibility-review",
                "--runtime-pin",
                "a" * 40,
                "--compatibility-lock",
                str(root / "lock"),
                "--core-wheel",
                str(root / "wheel"),
                "--core-artifact-directory",
                str(root / "artifacts"),
                "--dependency-wheelhouse",
                str(root / "wheelhouse"),
                "--shell-archive",
                str(root / "shell"),
                "--shell-compatibility",
                str(root / "compatibility"),
                "--expected-shell-compatibility-sha256",
                "sha256:" + "1" * 64,
                "--node-executable",
                str(root / "node"),
                "--npm-cli",
                str(root / "npm"),
                "--npm-cache",
                str(root / "cache"),
                "--integration-contract",
                str(root / "contract"),
                "--review-directory",
                str(root / "review"),
                "--ollama-provider-repository",
                str(root / "ollama"),
                "--openai-provider-repository",
                str(root / "openai"),
                "--public-text-link-filter-repository",
                str(root / "filter"),
                "--spatial-local-lexical-repository",
                str(root / "spatial"),
                "--agentic-engine-repository",
                str(root / "agentic"),
                "--memory-repository",
                str(root / "memory"),
                "--macos-computer-repository",
                str(root / "computer"),
            )
            identity = AccessibilityPreparationIdentity(
                coordinates_sha256="sha256:" + "2" * 64,
                ordinary_probe_evidence_sha256="sha256:" + "3" * 64,
                reduced_probe_evidence_sha256="sha256:" + "4" * 64,
                ordinary_session_sha256="sha256:" + "5" * 64,
                reduced_session_sha256="sha256:" + "6" * 64,
            )
            stdout = StringIO()
            with (
                patch.object(
                    release, "prepare_accessibility_review", return_value=identity
                ) as call,
                redirect_stdout(stdout),
            ):
                self.assertEqual(release.main(arguments), 0)
            supplied = call.call_args.args[0]
            self.assertEqual(supplied.review_directory, root / "review")
            self.assertNotIn("url", " ".join(item.name for item in fields(supplied)))
            self.assertNotIn("http", stdout.getvalue().lower())
            self.assertNotIn("url", stdout.getvalue().lower())

    def test_publishes_only_coordinates_and_two_content_free_probe_records(self) -> None:
        coordinates = _coordinates()
        with tempfile.TemporaryDirectory() as raw:
            output = Path(raw).resolve()
            os.chmod(output, 0o700)
            context = _context()

            def run_review_probes(
                _context: AcceptanceContext,
                *,
                coordinates: object,
                coordinate_path: Path,
                ordinary_output: Path,
                reduced_output: Path,
                confirm: object,
                runner: object,
            ) -> None:
                del _context, coordinate_path, confirm, runner
                ordinary_output.write_bytes(_probe(coordinates, "ordinary_motion", b"a"))
                reduced_output.write_bytes(_probe(coordinates, "reduced_motion", b"b"))
                ordinary_output.chmod(0o600)
                reduced_output.chmod(0o600)

            with (
                patch(
                    "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs."
                    "accessibility_review_coordinates",
                    return_value=coordinates,
                ),
                patch(
                    "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs._run_review_probes",
                    side_effect=run_review_probes,
                ),
            ):
                identity = prepare_accessibility_review_inputs(
                    context,
                    output,
                    _confirm_motion_setting=lambda _mode: None,
                    _probe_runner=lambda *_arguments: None,
                )

            self.assertEqual(
                {path.name for path in output.iterdir()},
                {
                    COORDINATES_FILENAME,
                    ORDINARY_EVIDENCE_FILENAME,
                    REDUCED_EVIDENCE_FILENAME,
                },
            )
            for path in output.iterdir():
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertNotIn(b"branespace_handoff", path.read_bytes())
                self.assertNotIn(b"branespace_presenter_handoff", path.read_bytes())
            self.assertNotEqual(
                identity.ordinary_session_sha256,
                identity.reduced_session_sha256,
            )
            self.assertFalse(hasattr(identity, "url"))

    def test_fresh_urls_are_delivered_once_and_never_returned(self) -> None:
        coordinates = _coordinates()
        delivered: list[str] = []

        def digest_only_runner(
            trusted_url: str,
            _coordinates_value: object,
            _motion_mode: str,
            _coordinate_path: Path,
            _output: Path,
        ) -> None:
            delivered.append(hashlib.sha256(trusted_url.encode("ascii")).hexdigest())

        first = _launch(b"a", b"b")
        second = _launch(b"c", b"d")
        for launch in (first, second):
            result = _deliver_one_use_probe(
                launch,
                session_id="session_exact-review",
                coordinates=coordinates,
                coordinate_path=Path("/private/coordinates.json"),
                motion_mode="ordinary_motion",
                output=Path("/private/probe.json"),
                runner=digest_only_runner,
            )
            self.assertIsNone(result)
        self.assertEqual(len(delivered), 2)
        self.assertNotEqual(delivered[0], delivered[1])
        self.assertNotIn("http", "".join(delivered))

    def test_two_motion_probes_use_distinct_prepared_sessions(self) -> None:
        peer = MagicMock()
        peer.observation.return_value = SimpleNamespace(
            completed_scenario_count=len(ACCESSIBILITY_FIXTURE_SCENARIOS)
        )
        workspace = MagicMock()
        workspace.prepare_ollama_agentic_profile.return_value = SimpleNamespace(
            model_id="locked-model",
            endpoint_kind="scripted_loopback",
        )
        workspace.require_quiescent.return_value = SimpleNamespace(
            orphan_child_count=0,
            orphan_listener_count=0,
        )
        first_product = MagicMock()
        second_product = MagicMock()
        first_launch = MagicMock()
        second_launch = MagicMock()
        first_product.launch = first_launch
        second_product.launch = second_launch
        first_context = MagicMock()
        second_context = MagicMock()
        first_context.__enter__.return_value = first_product
        second_context.__enter__.return_value = second_product
        workspace.launch.side_effect = (first_context, second_context)
        peer_context = MagicMock()
        peer_context.__enter__.return_value = peer
        workspace_context = MagicMock()
        workspace_context.__enter__.return_value = workspace

        with (
            patch(
                "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs._locked_inference_coordinate",
                return_value=("locked-model", "f" * 64),
            ),
            patch(
                "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs.scripted_ollama",
                return_value=peer_context,
            ),
            patch(
                "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs.installed_web_shell_workspace",
                return_value=workspace_context,
            ),
            patch(
                "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs._prepare_review_state",
                return_value=("ordinary-session", "reduced-session"),
            ),
            patch(
                "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs._deliver_one_use_probe"
            ) as deliver,
        ):
            _run_review_probes(
                _context(),
                coordinates=_coordinates(),
                coordinate_path=Path("/private/coordinates"),
                ordinary_output=Path("/private/ordinary"),
                reduced_output=Path("/private/reduced"),
                confirm=lambda _mode: None,
                runner=lambda *_arguments: None,
            )

        self.assertEqual(
            [call.kwargs["session_id"] for call in deliver.call_args_list],
            ["ordinary-session", "reduced-session"],
        )
        self.assertIs(deliver.call_args_list[0].args[0], first_launch)
        self.assertIs(deliver.call_args_list[1].args[0], second_launch)

    def test_semantic_session_requires_a_fresh_completed_turn_and_its_own_answer(self) -> None:
        turn = SemanticScenario("example", "Synthetic common subject")
        for initial, terminal, answer, reason in (
            (("completed",), "completed", turn.output, "not fresh"),
            ((), "failed", turn.output, "did not complete"),
            ((), "completed", "another answer", "did not match"),
        ):
            with self.subTest(initial=initial, terminal=terminal, reason=reason):
                ui = MagicMock()
                ui.transcript.return_value = SimpleNamespace(states=initial)
                ui.submit.return_value = len(initial)
                ui.wait_terminal.return_value = terminal
                ui.latest_output.return_value = answer
                peer = MagicMock()
                with self.assertRaisesRegex(WebShellAcceptanceError, reason):
                    complete_semantic_turn(ui, peer, turn)
                if initial:
                    ui.submit.assert_not_called()
                if terminal == "failed":
                    peer.wait_completed.assert_not_called()

    def test_review_fixture_exceeds_decoration_cap_and_returns_distinct_focuses(self) -> None:
        peer = MagicMock()
        workspace = MagicMock()
        browser = MagicMock()
        product = MagicMock()
        product_context = MagicMock()
        product_context.__enter__.return_value = product
        workspace.launch.return_value = product_context
        browser_context = MagicMock()
        browser_context.__enter__.return_value = browser
        product_ui = MagicMock()
        ui = MagicMock()
        ui.session_id.side_effect = (
            "review-session-0",
            "review-session-8",
            "review-session-8",
        )
        ui.open_new_session.side_effect = tuple(
            f"review-session-{index}" for index in range(1, len(ACCESSIBILITY_FIXTURE_SCENARIOS))
        )
        ui.transcript.return_value = SimpleNamespace(states=())
        ui.submit.return_value = 0
        ui.wait_terminal.return_value = "completed"
        ui.latest_output.side_effect = lambda: next(
            call.args[0].output
            for call in peer.enqueue.call_args_list
            if call.args[0].goal == ui.set_goal.call_args.args[0]
        )

        with (
            patch(
                "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs.safari_phase",
                return_value=browser_context,
            ),
            patch(
                "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs.ProductUi",
                return_value=product_ui,
            ),
            patch(
                "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs.AgenticUi",
                return_value=ui,
            ),
        ):
            sessions = _prepare_review_state(
                _context(),
                workspace=workspace,
                peer=peer,
            )

        self.assertEqual(sessions, ("review-session-7", "review-session-8"))
        self.assertGreater(len(ACCESSIBILITY_FIXTURE_SCENARIOS) - 2, 6)
        self.assertEqual(peer.enqueue.call_count, len(ACCESSIBILITY_FIXTURE_SCENARIOS))
        self.assertEqual(
            ui.open_new_session.call_count,
            len(ACCESSIBILITY_FIXTURE_SCENARIOS) - 1,
        )
        self.assertEqual(ui.set_goal.call_count, len(ACCESSIBILITY_FIXTURE_SCENARIOS))
        product_ui.finish_session.assert_called_once_with()

    def test_probe_child_receives_url_only_on_stdin(self) -> None:
        coordinates = _coordinates()
        trusted_url = _launch(b"e", b"f").url()
        with tempfile.TemporaryDirectory() as raw:
            output_root = Path(raw).resolve()
            os.chmod(output_root, 0o700)
            coordinate_path = output_root / COORDINATES_FILENAME
            coordinate_path.write_bytes(b"{}")
            coordinate_path.chmod(0o600)
            output = output_root / ORDINARY_EVIDENCE_FILENAME

            def run(arguments: object, **kwargs: object) -> SimpleNamespace:
                joined = "\0".join(arguments)
                environment = kwargs["environment"]
                self.assertNotIn(trusted_url, joined)
                self.assertNotIn(trusted_url, "\0".join(environment.values()))
                self.assertEqual(kwargs["input_bytes"], (trusted_url + "\n").encode("ascii"))
                output.write_bytes(_probe(coordinates, "ordinary_motion", b"c"))
                output.chmod(0o600)
                return SimpleNamespace(returncode=0)

            with patch(
                "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs.run_captured_process_result",
                side_effect=run,
            ):
                _run_fixed_probe_child(
                    trusted_url,
                    coordinates,
                    "ordinary_motion",
                    coordinate_path,
                    output,
                )

    def test_reused_output_fails_before_coordinates_or_sessions_are_prepared(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            output = Path(raw).resolve()
            os.chmod(output, 0o700)
            existing = output / "unrelated-owner-material"
            existing.write_bytes(b"owner material")
            existing.chmod(0o600)
            with (
                patch(
                    "tools.web_shell.accessibility.web_shell_accessibility_preparation_inputs."
                    "accessibility_review_coordinates"
                ) as coordinates,
                self.assertRaisesRegex(WebShellAcceptanceError, "output was reused"),
            ):
                prepare_accessibility_review_inputs(_context(), output)
            coordinates.assert_not_called()
            self.assertEqual(existing.read_bytes(), b"owner material")


def _context() -> AcceptanceContext:
    return AcceptanceContext(
        spec=SimpleNamespace(),
        lock={},
        captures={},
        artifact_snapshot=SimpleNamespace(),
        source_pins={},
        safari=SimpleNamespace(),
        diagnostics=SimpleNamespace(),
        artifact_workspace=SimpleNamespace(),
        installed_python=Path("/private/python"),
    )


def _preparation_spec(output: Path) -> AccessibilityReviewPreparationSpec:
    unavailable = output / "unavailable"
    return AccessibilityReviewPreparationSpec(
        runtime_pin="a" * 40,
        compatibility_lock=unavailable,
        core_wheel=unavailable,
        core_artifact_directory=unavailable,
        dependency_wheelhouse=unavailable,
        shell_archive=unavailable,
        shell_compatibility=unavailable,
        expected_shell_compatibility_sha256="sha256:" + "1" * 64,
        node_executable=unavailable,
        npm_cli=unavailable,
        npm_cache=unavailable,
        integration_contract=unavailable,
        review_directory=output,
        repositories={},
    )


def _launch(command_seed: bytes, presenter_seed: bytes) -> TrustedLaunch:
    command = base64.urlsafe_b64encode(command_seed * 32).decode("ascii").rstrip("=")
    presenter = base64.urlsafe_b64encode(presenter_seed * 32).decode("ascii").rstrip("=")
    return TrustedLaunch.parse(
        "http://127.0.0.1:54321/#"
        f"branespace_handoff={command}&branespace_presenter_handoff={presenter}"
    )


if __name__ == "__main__":
    unittest.main()
