"""Focused custody tests for the separately produced Chrome history row."""

from __future__ import annotations

import base64
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.runtime_launcher import TrustedLaunch
from tools.web_shell_acceptance_phases.history_and_attachments import _create_attachment_fixtures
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
