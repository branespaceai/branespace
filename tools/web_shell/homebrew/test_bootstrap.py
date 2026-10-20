"""Rendered Bash handoff tests; Apple/UID/sudo commands are inert test substitutes.

Actual signature, Gatekeeper and privileged native transaction rehearsals remain
separate. These tests run as the ordinary account and touch only their temp tree.
"""

import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.unit.release.web_shell_delivery.posix.fixtures import coordinates
from tools.web_shell.delivery.macos_installer import render_package_bootstrap
from tools.web_shell.delivery.macos_release import DeliveryError, release_coordinates

COMMAND = r"""
import json, pathlib, plistlib, shutil, subprocess, sys, tempfile
state_path = pathlib.Path(STATE_PATH)
state = json.loads(state_path.read_text())
name, args = pathlib.Path(sys.argv[0]).name, sys.argv[1:]
root_phase = pathlib.Path(state['root_phase']).exists()
with open(state['journal'], 'a') as out:
    out.write(json.dumps([name, 'root' if root_phase else 'user', args]) + '\n')
if name == 'uname': print('Darwin' if args == ['-s'] else 'arm64')
elif name == 'id': print(0 if root_phase else 501)
elif name == 'sysctl': print(1)
elif name == 'sw_vers': print('27.0.1')
elif name == 'stat':
    info = pathlib.Path(args[-1]).stat()
    if args[1] == '%z': print(info.st_size)
    elif args[1] == '%u:%l:%Lp': print(f'0:{info.st_nlink}:{info.st_mode & 0o777:o}')
    elif args[1] == '%u:%Lp': print(f'0:{info.st_mode & 0o777:o}')
    else: raise AssertionError(args)
elif name == 'mktemp':
    print(tempfile.mkdtemp(prefix='root-' if root_phase else 'user-', dir=state['root']))
elif name == 'curl':
    shutil.copyfile(state['image'], args[args.index('--output') + 1])
    print('200', end='')
elif name == 'codesign':
    if state.get('reject_root_signature') and root_phase: sys.exit(1)
elif name == 'spctl':
    if args == ['--status']: print('assessments enabled')
    else:
        if state.get('reject_root_notary') and root_phase: sys.exit(1)
        verdict = 'true' if root_phase and state.get('malformed_root_verdict') else True
        sys.stdout.buffer.write(plistlib.dumps({'assessment:verdict': verdict,
            'assessment:authority': {'assessment:authority:source': 'Notarized Developer ID'}}))
elif name == 'hdiutil':
    if args[0] == 'detach': sys.exit(0)
    mount = pathlib.Path(args[args.index('-mountpoint') + 1])
    app = mount / 'Branespace.app'
    resources = app / 'Contents/Resources/release'
    resources.mkdir(parents=True)
    (app / 'Contents/Info.plist').write_bytes(plistlib.dumps(state['plist']))
    (resources / 'shell-compatibility.json').write_text(state['record'])
    native = app / 'Contents/MacOS'
    native.mkdir()
    shutil.copyfile(state['helper'], native / 'BranespaceCLI')
    if state.get('changed_helper'): (native / 'BranespaceCLI').write_bytes(b'changed')
    (native / 'BranespaceCLI').chmod(0o755)
elif name == 'sudo':
    assert args[:3] == ['--', '/usr/bin/env', '-i'], args
    pathlib.Path(state['root_phase']).touch()
    if state.get('changed_after_elevation'):
        changed = pathlib.Path(args[-1]) / 'Contents/MacOS/BranespaceCLI'
        changed.chmod(0o700)
        with changed.open('ab') as stream: stream.write(b'changed')
    sys.exit(subprocess.run(args[1:], check=False).returncode)
elif name == 'uuidgen': print('11111111-2222-3333-4444-555555555555')
else: raise AssertionError(name)
"""

HELPER = r"""
import json, os, pathlib, shutil, sys
state = json.loads(pathlib.Path(STATE_PATH).read_text())
args = sys.argv[1:]
assert 'BRANE_UNTRUSTED_FIXTURE' not in os.environ
with open(state['journal'], 'a') as out:
    out.write(json.dumps(['native', 'root', args]) + '\n')
if args[0] == '--branespace-macos-package-image':
    shutil.copyfile(args[1], args[2]); pathlib.Path(args[2]).chmod(0o400)
    print('captured')
elif args[0] == '--branespace-macos-package-prepare-image':
    pathlib.Path(args[2]).mkdir(mode=0o755)
    if state.get('prepare_failure'): sys.exit(75)
    print('a' * 64)
elif args[0] == '--branespace-macos-package-apply':
    assert args[1] == state['root'] + '/Applications/Branespace.app'
    if state.get('apply_unknown'): sys.exit(75)
    print('installed')
else: raise AssertionError(args)
"""


@unittest.skipUnless(
    sys.platform == "darwin" and os.getuid() != 0, "ordinary macOS bootstrap tests"
)
class PackageBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state_path = self.root / "state.json"
        record, lock, digest = coordinates()
        self.release = release_coordinates(record, lock, expected_digest=digest, bundle_build=17)
        self.image = self.root / "fixture.dmg"
        self.image.write_bytes(b"inert package image")
        self.helper = self.root / "source-helper"
        self.helper.write_text(
            "#!" + sys.executable + "\nSTATE_PATH = " + repr(str(self.state_path)) + "\n" + HELPER
        )
        self.helper.chmod(0o755)
        (self.root / "Applications").mkdir(mode=0o755)
        self.state = {
            "root": str(self.root),
            "image": str(self.image),
            "helper": str(self.helper),
            "root_phase": str(self.root / "root-phase"),
            "journal": str(self.root / "journal.jsonl"),
            "record": record.decode(),
            "plist": {"CFBundleIdentifier": "ai.branespace.desktop", **self.release.plist_values()},
        }
        self.script = self.root / "package.sh"
        body = self.render()
        self.original = body
        commands = self.root / "OS commands"
        commands.mkdir()
        for prefix, names in {
            "/usr/bin/": (
                "uname",
                "id",
                "sw_vers",
                "stat",
                "mktemp",
                "curl",
                "codesign",
                "hdiutil",
                "sudo",
                "uuidgen",
            ),
            "/usr/sbin/": ("sysctl", "spctl"),
        }.items():
            for name in names:
                path = commands / name
                path.write_text(
                    "#!"
                    + sys.executable
                    + "\nSTATE_PATH = "
                    + repr(str(self.state_path))
                    + "\n"
                    + COMMAND
                )
                path.chmod(0o700)
                body = body.replace(prefix + name, shlex.quote(str(path)))
        # The shipped target is fixed. Only this test copy substitutes its path.
        self.script.write_text(body.replace("/Applications", str(self.root / "Applications")))

    def render(self, **changes):
        return render_package_bootstrap(
            **{
                "release": self.release,
                "image": self.image,
                "helper": self.helper,
                "image_url": "https://example.invalid/releases/fixture.dmg",
                "team_id": "A1B2C3D4E5",
            }
            | changes
        )

    def run_script(self, *args):
        self.state_path.write_text(json.dumps(self.state))
        return subprocess.run(
            ["/bin/bash", str(self.script), *args],
            capture_output=True,
            text=True,
            timeout=20,
            env={"PATH": "/usr/bin:/bin", "BRANE_UNTRUSTED_FIXTURE": "excluded"},
        )

    def events(self):
        path = Path(self.state["journal"])
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def assert_no_dispatch(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("native", [event[0] for event in self.events()])
        self.assertFalse((self.root / "Applications/.branespace-package-candidates").exists())

    def test_syntax_pins_and_verify_only_authenticate_helper_without_elevation(self):
        syntax = subprocess.run(
            ["/bin/bash", "-n"], input=self.original, text=True, capture_output=True
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        self.assertIn(
            "readonly HELPER_SHA256=" + hashlib.sha256(self.helper.read_bytes()).hexdigest(),
            self.original,
        )
        result = self.run_script("--verify-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        events = self.events()
        self.assertNotIn("sudo", [event[0] for event in events])
        self.assertTrue(
            any(e[0] == "codesign" and e[2][-1].endswith("/BranespacePackageGuard") for e in events)
        )

    def test_complete_handoff_rechecks_protected_helper_before_native_operations(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        events = self.events()
        native = [e for e in events if e[0] == "native"]
        self.assertEqual(
            [e[2][0] for e in native],
            [
                "--branespace-macos-package-image",
                "--branespace-macos-package-prepare-image",
                "--branespace-macos-package-apply",
            ],
        )
        first = events.index(native[0])
        self.assertTrue(any(e[0] == "codesign" and e[1] == "root" for e in events[:first]))
        self.assertTrue(
            any(e[0] == "spctl" and e[1] == "root" and "--assess" in e[2] for e in events[:first])
        )
        self.assertIn("Branespace installed.", result.stdout)
        self.assertNotIn("captured", result.stdout)
        self.assertEqual(list(self.root.glob("root-*")), [self.root / "root-phase"])

    def test_missing_minimum_os_label_refuses_before_elevation(self):
        self.state["plist"].pop("LSMinimumSystemVersion")
        self.assert_no_dispatch(self.run_script("--verify-only"))
        self.assertNotIn("sudo", [event[0] for event in self.events()])

    def test_wrong_helper_refuses_before_elevation_even_for_verify_only(self):
        self.state["changed_helper"] = True
        self.assert_no_dispatch(self.run_script("--verify-only"))
        self.assertNotIn("sudo", [event[0] for event in self.events()])

    def test_mutation_after_elevation_never_executes_the_copied_helper(self):
        self.state["changed_after_elevation"] = True
        self.assert_no_dispatch(self.run_script())

    def test_root_signature_notarization_and_typed_verdict_fail_closed(self):
        for fault in ("reject_root_signature", "reject_root_notary", "malformed_root_verdict"):
            with self.subTest(fault=fault):
                self.setUp()
                self.state[fault] = True
                self.assert_no_dispatch(self.run_script())

    def test_failed_preparation_retains_coordinate_without_application_dispatch(self):
        self.state["prepare_failure"] = True
        result = self.run_script()
        self.assertEqual(result.returncode, 75, result.stderr)
        self.assertEqual(len([e for e in self.events() if e[0] == "native"]), 2)
        self.assertTrue(
            (
                self.root
                / "Applications/.branespace-package-candidates/11111111-2222-3333-4444-555555555555/release.dmg"
            ).exists()
        )
        self.assertIn("retained", result.stderr)

    def test_uncertain_apply_is_not_retried(self):
        self.state["apply_unknown"] = True
        result = self.run_script()
        self.assertEqual(result.returncode, 75, result.stderr)
        self.assertEqual(
            len([e for e in self.events() if e[0] == "native" and e[2][0].endswith("-apply")]), 1
        )
        self.assertIn("no uncertain operation was retried", result.stderr)

    def test_renderer_refuses_nonregular_oversized_and_aliased_helpers(self):
        with self.helper.open("wb") as stream:
            stream.truncate(16 * 1024**2 + 1)
        with self.assertRaises(DeliveryError):
            self.render()
        alias = self.root / "alias"
        alias.symlink_to(self.helper)
        with self.assertRaises(OSError):
            self.render(helper=alias)
        self.helper.unlink()
        os.mkfifo(self.helper)
        with self.assertRaises(DeliveryError):
            self.render()
