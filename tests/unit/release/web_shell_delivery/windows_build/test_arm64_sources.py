"""Keep the native ARM64 source path separate from the existing x64 channel."""

import hashlib
import io
import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.web_shell_delivery.windows_runtime.test_python_input import image
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_wheel import _locked_coordinates
from tools.web_shell.windows.arm64 import native_sources, wheelhouse
from tools.web_shell.windows.pipeline import assemble, inputs


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class Arm64SourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.original = (inputs.HERE / "dependencies.toml").read_bytes()
        selected = _locked_coordinates(self.original, include_bundled_pip=False)
        public = json.loads(Path(wheelhouse.__file__).with_name("public-wheels.json").read_bytes())
        self.rows = {}
        for name, row in selected.items():
            version, filename, sha, url = row
            if name in public:
                info = public[name]
                filename, sha, url = info["filename"], info["sha256"], info["url"]
            elif name in {"cryptography", "psycopg-binary"}:
                filename = filename.replace("win_amd64", "win_arm64")
                sha, url = digest(filename.encode()), f"file:///fixture/{filename}"
            self.rows[name] = (version, filename, sha, url)

    def lock_bytes(self, rows):
        result = ['lock-version = "1.0"']
        for name, (version, filename, sha, url) in rows.items():
            result.append(f'[[packages]]\nname = "{name}"\nversion = "{version}"')
            result.append(f'[[packages.wheels]]\nname = "{filename}"\nurl = "{url}"')
            result.append(f'[packages.wheels.hashes]\nsha256 = "{sha}"')
        return ("\n".join(result) + "\n").encode()

    def test_complete_locked_dependency_closure_rejects_omitted_crossed_and_replaced_inputs(self):
        path = self.root / "arm.toml"
        raw = self.lock_bytes(self.rows)
        path.write_bytes(raw)
        self.assertEqual(wheelhouse.selected_lock(path, digest(raw), self.original), raw)
        baseline = _locked_coordinates(self.original, include_bundled_pip=False)
        version, filename, sha, url = self.rows["psycopg-binary"]
        for name, replacement in (
            ("psycopg-binary", None),
            ("psycopg-binary", (version, filename.replace("cp314-cp314", "cp311-abi3"), sha, url)),
            ("psycopg-binary", (version, filename.replace("cp314-cp314", "cp315-cp314"), sha, url)),
            ("cryptography", baseline["cryptography"]),
            ("cffi", baseline["cffi"]),
            ("psycopg", (*self.rows["psycopg"][:2], "d" * 64, self.rows["psycopg"][3])),
        ):
            with self.subTest(name=name):
                rows = dict(self.rows)
                if replacement is None:
                    del rows[name]
                else:
                    rows[name] = replacement
                altered = self.lock_bytes(rows)
                path.write_bytes(altered)
                with self.assertRaises(ReleaseValidationError):
                    wheelhouse.selected_lock(path, digest(altered), self.original)
        path.write_bytes(raw)
        with self.assertRaises(ReleaseValidationError):
            wheelhouse.selected_lock(path, "0" * 64, self.original)

    def test_mixed_image_inside_correctly_named_and_hashed_wheel_is_refused(self):
        path = self.root / "fixture-1-cp314-cp314-win_arm64.whl"
        for machine, allowed in ((0xAA64, True), (0x8664, False), (0xA641, False)):
            with self.subTest(machine=machine):
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w") as archive:
                    archive.writestr("pkg/core.pyd", image(machine=0xAA64))
                    archive.writestr("pkg/dependency.dll", image(machine=machine))
                raw = buf.getvalue()
                path.write_bytes(raw)
                if allowed:
                    self.assertEqual(wheelhouse.capture_native_wheel(path, digest(raw)), raw)
                else:
                    with self.assertRaises(ReleaseValidationError):
                        wheelhouse.capture_native_wheel(path, digest(raw))

    def test_native_build_preserves_the_archived_desktop_icon(self):
        repository = inputs.HERE.parents[3]
        commit = subprocess.check_output(
            ["git", "-C", repository, "rev-parse", "HEAD"], text=True
        ).strip()
        name = "launchers/Branespace.ico"
        original = subprocess.check_output(
            ["git", "-C", repository, "show", f"{commit}:tools/web_shell/windows/{name}"]
        )
        output = self.root.resolve() / "native"
        result = native_sources.stage(repository, commit, output)
        self.assertEqual(digest((output / name).read_bytes()), digest(original))
        self.assertEqual(result["sources_lf_sha256"][name], digest(original))

    def test_arm64_never_uses_legacy_signed_images_or_server_browser_observation(self):
        self.assertEqual(
            inputs.build_selection("direct", 2), {"installation_owner": "direct", "revision": 2}
        )
        self.assertEqual(inputs.build_selection("direct", 2, "arm64")["architecture"], "arm64")
        with self.assertRaises(ReleaseValidationError):
            inputs.build_selection("chocolatey", 2, "arm64")
        with (
            self.assertRaisesRegex(ReleaseValidationError, "signed native input"),
            patch.object(inputs, "HERE", self.root),
        ):
            inputs.native_selection(self.root, "arm64")
        with self.assertRaisesRegex(ReleaseValidationError, "own observed target"):
            assemble.prepare(
                repository=self.root,
                core_commit="0" * 40,
                source_archive=self.root,
                source_sha256="0" * 64,
                prepared_archive=self.root,
                prepared_sha256="0" * 64,
                release_archive=self.root,
                release_sha256="0" * 64,
                compatibility_sha256="sha256:" + "0" * 64,
                output=self.root / "unwritten",
                architecture="arm64",
            )
        self.assertFalse((self.root / "unwritten").exists())
