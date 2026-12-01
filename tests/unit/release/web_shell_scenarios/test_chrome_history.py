"""Focused custody tests for the separately produced Chrome history row."""

from __future__ import annotations

import base64
import hashlib
import tempfile
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.web_shell.installed_core import capture_release_file
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.runtime_launcher import TrustedLaunch
from tools.web_shell_acceptance_phases.history_and_attachments import _create_attachment_fixtures
from tools.web_shell_browser_support import chrome_history
from tools.web_shell_browser_support.chrome_history import _ChromePhase
from tools.web_shell_browser_support.chrome_history_cold import verify
from tools.web_shell_browser_support.chrome_history_driver import (
    ChromeHistoryDriver,
    _unpack_control,
)


class ChromeHistoryTests(unittest.TestCase):
    def test_driver_limits_navigation_scripts_and_handles_to_this_session(self) -> None:
        tokens = [base64.urlsafe_b64encode(bytes([i]) * 32).decode().rstrip("=") for i in (1, 2)]
        launch = TrustedLaunch.parse(
            f"http://127.0.0.1:49153/#branespace_handoff={tokens[0]}&branespace_presenter_handoff={tokens[1]}"
        )
        process = Mock()
        driver = ChromeHistoryDriver(process, launch)
        other = ChromeHistoryDriver(Mock(), launch)
        with self.assertRaises(WebShellAcceptanceError):
            driver.navigate("http://127.0.0.1:49154/")
        with self.assertRaises(WebShellAcceptanceError):
            driver.execute_script("return document.cookie")
        with self.assertRaises(WebShellAcceptanceError):
            driver.execute_async_script("return true")
        with self.assertRaises(WebShellAcceptanceError):
            driver.click(other._element(1))
        process.stdin.write.assert_not_called()

    def test_origin_preflight_and_postcondition_must_both_finish(self) -> None:
        browser = _ChromePhase(Mock(), "sha256:" + "1" * 64, False)
        for before, after in ((False, False), (False, True), (True, False)):
            with self.subTest(before=before, after=after):
                browser._preflight_empty, browser._postcondition_empty = before, after
                with self.assertRaises(WebShellAcceptanceError):
                    browser.evidence()
        browser._preflight_empty = browser._postcondition_empty = True
        self.assertEqual(set(browser.evidence().values()), {True})
        self.assertNotIn("fresh_w3c_session", browser.evidence())

    def test_release_inputs_are_rechecked_after_three_selections_and_cold_readback(self) -> None:
        for replace_wheel in (False, True):
            with (
                self.subTest(replace_wheel=replace_wheel),
                tempfile.TemporaryDirectory() as raw,
                ExitStack() as stack,
            ):
                self._check_release_input_readback(Path(raw).resolve(), replace_wheel, stack)

    def _check_release_input_readback(
        self, root: Path, replace_wheel: bool, stack: ExitStack
    ) -> None:
        roles = ("core_wheel", "shell_archive", "compatibility_lock", "node_executable")
        paths = {role: root / role for role in roles}
        for role, path in paths.items():
            path.write_bytes(role.encode())
        captures = {role: capture_release_file(path, role=role) for role, path in paths.items()}
        pin = "a" * 40
        context = SimpleNamespace(
            spec=SimpleNamespace(runtime_pin=pin, **paths),
            captures=captures,
            source_pins={"core": {"commit": pin}},
            lock={"release": {"version": "0.1.0"}},
        )
        workspace = Mock(root=root, home=root / "home")
        workspace.launch.return_value = nullcontext(Mock())
        workspace.require_quiescent.return_value = SimpleNamespace(
            orphan_child_count=0, orphan_listener_count=0
        )
        driver = Mock()
        driver.exchange.return_value = 3
        identity = {
            "browser_context_id_sha256": "sha256:" + "1" * 64,
            "reduced_motion": False,
        }

        def cold(home, source):
            self.assertEqual((home, source), (workspace.home, root / "attachment-fixtures"))
            if replace_wheel:
                paths["core_wheel"].write_bytes(b"replacement")
            return {"material_graph_count": 3}

        def replace(name, **options):
            return stack.enter_context(patch.object(chrome_history, name, **options))

        replace("validate_qualified_host")
        replace("_require_locked_host")
        replace("installed_web_shell_workspace", return_value=nullcontext(workspace))
        replace("chrome_history_browser", return_value=nullcontext((driver, identity)))
        replace("ProductUi").return_value.finish_session.return_value = {
            "origin_storage_postcondition_empty": True
        }
        scenario = replace(
            "_exercise_history_and_attachments",
            return_value={"attachment_import_selected": True},
        )
        readback = replace("verify", side_effect=cold)
        export = replace(
            "phase_evidence",
            side_effect=lambda phase, values, **extra: dict(values, **extra),
        )
        if replace_wheel:
            with self.assertRaisesRegex(WebShellAcceptanceError, "release inputs changed"):
                chrome_history.run_chrome_history(context, playwright_archive=root / "control")
            export.assert_not_called()
        else:
            value = chrome_history.run_chrome_history(context, playwright_archive=root / "control")
            self.assertEqual(value["file_input_selection_count"], 3)
            self.assertEqual(value["material_graph_count"], 3)
            self.assertEqual(
                value["chrome_session"]["core_wheel_sha256"], captures["core_wheel"].sha256
            )
        scenario.assert_called_once()
        readback.assert_called_once()
        driver.exchange.assert_called_once_with(["file_input_selection_count"])

    def test_unselected_driver_archive_is_refused_before_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            original = root / "foreign.tgz"
            original.write_bytes(b"not the selected npm archive")
            work = root / "private"
            work.mkdir()
            with self.assertRaises(WebShellAcceptanceError):
                _unpack_control(original, work)
            self.assertEqual(list(work.iterdir()), [])

    def test_cold_proof_checks_the_observed_object_bytes_before_events(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            fixtures = _create_attachment_fixtures(root)
            obj_root = root / "home/objects/sha256"
            for file in (fixtures.image, fixtures.unsupported, fixtures.drift_image):
                digest = hashlib.sha256(file.read_bytes()).hexdigest()
                target = obj_root / digest[:2] / digest
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(file.read_bytes())
            with self.assertRaises(WebShellAcceptanceError):
                verify(root / "home", fixtures.image.parent)
            self.assertFalse((root / "home/data").exists())
