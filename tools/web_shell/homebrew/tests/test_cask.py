"""Rendered released-Homebrew hooks, without installation or publication."""

import hashlib
import json
import subprocess
import tempfile
import unittest
from dataclasses import asdict, replace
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
        release = self.inputs["release"]
        self.assertIn(f'  version "{release.version},{release.bundle_build}"\n', cask)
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

    def test_production_cask_uses_only_the_matching_protected_app_and_stapled_image(self):
        selected = dict(self.inputs)
        release = selected["release"]
        # A production recipe publishes only a stable application version.
        release = selected["release"] = replace(release, version="0.1.0")
        root = selected["image"].parent.resolve()
        selected.update(
            image_url=f"https://branespace.ai/downloads/0.1.0/macos-{release.os_version}/"
            f"{release.architecture}/{release.bundle_build}/homebrew/Branespace.dmg"
        )

        def facts(raw):
            return {"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}

        def record(name, value):
            path = root / name
            path.write_text(json.dumps(value))
            return path

        distribution = record(
            "distribution.json",
            {
                "schema": "branespace.application_distribution.v1",
                "origin": "https://branespace.ai",
                "channel": "production",
                "track": "stable",
                "platform": "macos",
                "architecture": release.architecture,
                "installation_owner": "homebrew",
                "version": release.version,
                "revision": release.bundle_build,
                "compatibility_sha256": release.compatibility_sha256,
            },
        )
        submitted = facts(b"selected before stapling")
        package = {
            "schema": "branespace.macos_package_preparation.v1",
            "installation_owner": "homebrew",
            "distribution_sha256": facts(distribution.read_bytes())["sha256"],
            "release": asdict(release),
            "package_helper": {**facts(selected["helper"].read_bytes()), "mode": 0o755},
            "image_sha256": submitted["sha256"],
            "image_size": submitted["size"],
            "notarization": "not_submitted",
            "signing": {"team_id": selected["team_id"]},
            "release_qualified": False,
            "publication_eligible": False,
        }
        notary = record(
            "accepted.json",
            {
                "state": "stapled_verified",
                "status": "Accepted",
                "id": "e6929f26-28c1-4b82-ac40-c6a0809ed91f",
                "issue_count": 0,
                "team_id": selected["team_id"],
                "image": facts(selected["image"].read_bytes()),
                "submitted_image": submitted,
                "submitted_image_sha256": submitted["sha256"],
                "release_qualified": False,
                "publication_eligible": False,
            },
        )
        selected.update(
            package=record("package.json", package), notary=notary, distribution=distribution
        )
        self.assertIn('version "0.1.0,17"', render_cask(**selected))
        for change in (
            {"installation_owner": "direct"},
            {"image_sha256": "a" * 64},
            {"package_helper": {**package["package_helper"], "sha256": "a" * 64}},
            {"package_helper": {**package["package_helper"], "mode": 0o777}},
            {"distribution_sha256": "a" * 64},
        ):
            with self.subTest(change=change):
                record("package.json", package | change)
                with self.assertRaises(DeliveryError):
                    render_cask(**selected)
        record("package.json", package)
        with self.assertRaises(DeliveryError):
            render_cask(
                **(selected | {"image_url": selected["image_url"].replace("/homebrew/", "/")})
            )
        alias = root / "selected.json"
        alias.symlink_to(distribution)
        with self.assertRaises(DeliveryError):
            render_cask(**(selected | {"distribution": alias}))
        selected["package"].chmod(0o666)
        with self.assertRaises(DeliveryError):
            render_cask(**selected)

    def test_unknown_action_and_ambiguous_bootstrap_are_rejected(self):
        with self.assertRaises(DeliveryError):
            root_script("", "attach")
        with self.assertRaises(DeliveryError):
            root_script(render_package_bootstrap(**self.inputs), "restart")
