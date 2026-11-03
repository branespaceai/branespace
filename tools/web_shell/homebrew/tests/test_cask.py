"""Rendered released-Homebrew hooks, without installation or publication."""

import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.unit.release.web_shell_delivery.posix.fixtures import coordinates
from tools.web_shell.delivery.macos_installer import render_package_bootstrap
from tools.web_shell.delivery.macos_release import DeliveryError, release_coordinates
from tools.web_shell.homebrew.delivery.cask import render_cask, root_script


class StockCaskTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        image, helper = root / "release.dmg", root / "helper"
        image.write_bytes(b"inert image")
        helper.write_bytes(b"inert native helper")
        record, lock, digest = coordinates()
        self.inputs = dict(
            release=release_coordinates(record, lock, expected_digest=digest, bundle_build=17),
            image=image,
            image_url="https://example.invalid/releases/brane.dmg",
            team_id="A1B2C3D4E5",
            helper=helper,
        )

    def test_cask_is_valid_ruby_and_uses_supported_declarative_temp_hooks(self):
        cask = render_cask(**self.inputs)
        result = subprocess.run(
            ["/usr/bin/ruby", "-c"], input=cask, text=True, capture_output=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('sha256 "' + hashlib.sha256(b"inert image").hexdigest() + '"', cask)
        self.assertIn("postflight_steps do", cask)
        self.assertIn("uninstall_preflight_steps do", cask)
        self.assertEqual(cask.count('"{{temp}}"'), 2)
        self.assertIn("stage_only true", cask)
        self.assertNotIn("run_on_upgrade", cask)
        self.assertNotIn("artifact ", cask)
        self.assertNotIn('  app "', cask)

    def test_privileged_hooks_capture_and_authenticate_before_dispatch(self):
        bootstrap = render_package_bootstrap(**self.inputs)
        for action in ("detach", "attach"):
            body = root_script(bootstrap, action)
            result = subprocess.run(
                ["/bin/bash", "-n"], input=body, text=True, capture_output=True, timeout=10
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('/usr/sbin/chown -RhP 0:0 "$captured_app"', body)
            self.assertNotIn("source_image", body)
            self.assertNotIn("--branespace-macos-package-image", body)
            self.assertNotIn("--branespace-macos-package-apply", body)
            self.assertLess(
                body.index('"$helper" --branespace-macos-package-stage'),
                body.index(f'"$helper" --branespace-homebrew-{action}'),
            )
            self.assertLess(
                body.index('"$helper" || exit 75'),
                body.index('"$helper" --branespace-macos-package-stage'),
            )
            self.assertIn("Update Homebrew to 7.0.10", body)

    def test_unknown_action_and_ambiguous_bootstrap_are_rejected(self):
        with self.assertRaises(DeliveryError):
            root_script("", "attach")
        with self.assertRaises(DeliveryError):
            root_script(render_package_bootstrap(**self.inputs), "restart")
