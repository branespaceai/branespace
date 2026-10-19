"""Composed same-user service workflows against native package registration."""

import json
import subprocess
import sys
from pathlib import Path

from .fixtures import NativePackageFixture


class PackageRegistrationWorkflowTests(NativePackageFixture):
    def probe(self, scenario):
        user = self.user_home()
        root = Path(__file__).resolve().parents[3]
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));"
                "runpy.run_module('tests.system.package_lifecycle.registration_probe',run_name='__main__')",
                str(root),
                str(self.application),
                str(user),
                scenario,
            ],
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            preexec_fn=self.as_user(10001),
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout)

    def test_registration_and_removal_publish_in_the_correct_order(self):
        self.assertEqual(self.probe("ordinary"), {"state": "removed", "starts": 1})
        self.assertEqual(list(self.registry.iterdir()), [])

    def test_private_write_failure_keeps_preparation_and_explicit_install_can_finish(self):
        self.assertEqual(self.probe("private_write_failure"), {"state": "removed", "starts": 1})

    def test_unconfirmed_startup_enable_is_not_marked_active(self):
        self.assertEqual(self.probe("enable_failure"), {"state": "removed", "starts": 1})

    def test_unconfirmed_disable_retains_registration_until_explicit_removal_finishes(self):
        self.assertEqual(self.probe("disable_failure"), {"state": "removed", "starts": 1})

    def test_interrupted_retirement_is_visible_and_normal_disable_finishes_it(self):
        self.assertEqual(self.probe("retirement_failure"), {"state": "removed", "starts": 1})
        self.assertEqual(list(self.registry.iterdir()), [])

    def test_lost_removal_acknowledgment_retains_intent_and_normal_disable_finishes(self):
        self.assertEqual(self.probe("removal_ack_lost"), {"state": "removed", "starts": 1})
        self.assertEqual(list(self.registry.iterdir()), [])

    def test_private_status_cleanup_failure_does_not_block_new_explicit_install(self):
        self.assertEqual(self.probe("private_cleanup_failure"), {"state": "removed", "starts": 2})
        self.assertEqual(list(self.registry.iterdir()), [])

    def test_partial_preparation_finishes_only_on_explicit_install(self):
        self.assertEqual(self.probe("partial_prepare"), {"state": "removed", "starts": 1})
        self.assertEqual(list(self.registry.iterdir()), [])

    def test_partial_activation_is_visible_and_normal_enable_finishes_it(self):
        self.assertEqual(self.probe("partial_activate"), {"state": "removed", "starts": 1})
        self.assertEqual(list(self.registry.iterdir()), [])

    def test_partial_retirement_retains_intent_and_normal_disable_finishes_it(self):
        self.assertEqual(self.probe("partial_retire"), {"state": "removed", "starts": 1})
        self.assertEqual(list(self.registry.iterdir()), [])

    def test_start_and_login_cannot_launch_a_missing_shared_registration(self):
        self.assertEqual(self.probe("unregistered_start"), {"state": "blocked", "starts": 0})

    def test_missing_root_initialized_inventory_cannot_enable_startup(self):
        self.registry.rmdir()
        self.assertEqual(self.probe("missing_registry"), {"state": "blocked", "starts": 0})

    def test_saved_selection_hash_cannot_adopt_another_release(self):
        self.assertEqual(self.probe("selection_changed"), {"state": "removed", "starts": 1})
