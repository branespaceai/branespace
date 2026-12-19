"""The chosen installer and revision must survive each build handoff unchanged."""

import json
import tarfile
import tempfile
import threading
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.web_shell_delivery.windows_build.fixtures import (
    COMMIT,
    release_arguments,
    sha,
    source_archive,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.chocolatey import verifier
from tools.web_shell.windows.pipeline import inputs, native, release_inputs, sources


class SelectionTests(unittest.TestCase):
    def workspace(self):
        return Path(self.enterContext(tempfile.TemporaryDirectory()))

    def source(self, root, owner, revision, architecture="x86_64"):
        return sources.prepare(
            repository=root,
            core_commit=COMMIT,
            plugins=root,
            plugins_commit="b" * 40,
            native_artifact=root,
            output=root / "output",
            installation_owner=owner,
            revision=revision,
            architecture=architecture,
        )

    def test_paired_sources_build_once_and_pass_both_native_readers(self):
        root = self.workspace()
        output = root / "output"

        pair = threading.Barrier(2, timeout=5)

        def build(args, *, cwd, report):
            if args[0] == "git":
                pair.wait()
                tarfile.open(args[-2], "w").close()
            else:
                (Path(args[-2]) / "branespace-0.1.0-py3-none-any.whl").write_bytes(b"wheel")

        def starter(_selection, path):
            pair.wait()
            path.mkdir()
            (path / "windows-starter.zip").write_bytes(b"starter")
            return {"sha256": sha(b"starter")}

        images = {f"Branespace{name}.exe": b"image" for name in ("", "Service", "Installer")}
        with (
            patch.object(sources, "verify_exact_pinned_worktree") as verify,
            patch.object(sources, "native_images", return_value=images),
            patch.object(sources, "command", side_effect=build) as command,
            patch.object(sources.starter, "capture_starter", side_effect=starter) as capture,
            patch.object(sources.wheels, "capture_wheels") as wheels,
            patch.object(
                sources, "download", side_effect=lambda url, _, path: path.write_bytes(url.encode())
            ) as download,
            patch.object(verifier, "PACKAGE_SHA256", sha(verifier.PACKAGE_URL.encode())),
        ):
            verify.side_effect = lambda *_: pair.wait()
            results = self.source(root, "both", 12)
            self.assertEqual(verify.call_count, 4)
            for start, suffix in ((0, ""), (2, " after capture")):
                self.assertCountEqual(
                    [c.args[1:] for c in verify.call_args_list[start : start + 2]],
                    [
                        (COMMIT, "Core build source" + suffix),
                        ("b" * 40, "starter build source" + suffix),
                    ],
                )
            self.assertEqual(command.call_count, 2)
            capture.assert_called_once()
            wheels.assert_called_once()
            lock = tomllib.loads((inputs.HERE / "dependencies.toml").read_text())
            pip = json.loads((inputs.HERE / "pip.json").read_bytes())
            pinned = [p["wheels"][0] for p in [*lock["packages"], pip]]
            python = sources.python_input.python_target("x86_64")
            expected = [(w["url"], w["hashes"]["sha256"]) for w in pinned]
            expected += [
                (python.url, python.sha256),
                (verifier.PACKAGE_URL, verifier.PACKAGE_SHA256),
            ]
            self.assertCountEqual([c.args[:2] for c in download.call_args_list], expected)
            shared = {}
            for owner in ("direct", "chocolatey"):
                path = output / owner
                self.assertEqual(results[owner], json.loads((path / "result.json").read_bytes()))
                files, record = native.capture_inputs(
                    path / "windows-inputs.zip",
                    results[owner]["sha256"],
                    COMMIT,
                    installation_owner=owner,
                    revision=12,
                )
                self.assertEqual(record, json.loads((path / "inputs/inputs.json").read_bytes()))
                self.assertEqual(inputs.NUGET_INPUT in files, owner == "chocolatey")
                files.pop(inputs.NUGET_INPUT, None)
                shared[owner] = files
            self.assertEqual(shared["direct"], shared["chocolatey"])

    def test_both_owners_accept_only_the_selected_revision_and_closed_inventory(self):
        for owner in ("direct", "chocolatey"):
            with self.subTest(owner=owner):
                root = self.workspace()
                archive, digest, files, record = source_archive(
                    root, installation_owner=owner, revision=9999
                )
                with patch.object(verifier, "PACKAGE_SHA256", sha(b"fixed verifier")):
                    observed = native.capture_inputs(
                        archive, digest, COMMIT, installation_owner=owner, revision=9999
                    )
                self.assertEqual(observed, (files, record))
                self.assertEqual(inputs.NUGET_INPUT in files, owner == "chocolatey")
                self.assertEqual(list(root.iterdir()), [archive])

    def test_crossed_owner_or_revision_refuses_before_native_materialization(self):
        for change in ({"installation_owner": "chocolatey"}, {"revision": 2}):
            root = self.workspace()
            archive, digest, _, _ = source_archive(root)
            with (
                self.subTest(**change),
                patch.object(native.tree, "write_tree") as write,
                patch.object(native.commands, "run_step") as run,
            ):
                with self.assertRaises(ReleaseValidationError):
                    native.prepare(
                        repository=root,
                        archive=archive,
                        expected_sha256=digest,
                        core_commit=COMMIT,
                        output=root / "unused",
                        **change,
                    )
                write.assert_not_called()
                run.assert_not_called()

    def _reject(self, owner, change):
        archive, digest, _, _ = source_archive(
            self.workspace(), installation_owner=owner, change=change
        )
        with (
            patch.object(verifier, "PACKAGE_SHA256", sha(b"fixed verifier")),
            self.assertRaises(ReleaseValidationError),
        ):
            native.capture_inputs(archive, digest, COMMIT, installation_owner=owner)

    def test_rehashed_changed_or_missing_verifier_is_refused(self):
        for alteration in ("missing", "changed", "other-name"):

            def change(files, record, alteration=alteration):
                files.pop(inputs.NUGET_INPUT)
                if alteration == "changed":
                    files[inputs.NUGET_INPUT] = b"substitute verifier"
                if alteration == "other-name":
                    files["replacement.nupkg"] = b"fixed verifier"
                record["files"] = {name: sha(raw) for name, raw in files.items()}

            with self.subTest(alteration=alteration):
                self._reject("chocolatey", change)

    def test_direct_input_cannot_smuggle_a_verifier_or_boolean_revision(self):
        for alteration in ("verifier", "boolean"):

            def change(files, record, alteration=alteration):
                if alteration == "verifier":
                    files[inputs.NUGET_INPUT] = b"fixed verifier"
                    record["files"][inputs.NUGET_INPUT] = sha(b"fixed verifier")
                else:
                    record["revision"] = True

            with self.subTest(alteration=alteration):
                self._reject("direct", change)

    def test_invalid_selection_refuses_before_source_capture_or_download(self):
        for owner, revision, arch in (
            ("other", 1, "x86_64"),
            ("direct", 0, "x86_64"),
            ("direct", 10000, "x86_64"),
            ("direct", True, "x86_64"),
            ("direct", 1.0, "x86_64"),
            ("both", 1, "arm64"),
        ):
            root = self.workspace()
            with (
                self.subTest(owner=owner, revision=revision, arch=arch),
                patch.object(sources, "verify_exact_pinned_worktree") as verify,
                patch.object(sources, "download") as download,
            ):
                with self.assertRaises(ReleaseValidationError):
                    self.source(root, owner, revision, arch)
                verify.assert_not_called()
                download.assert_not_called()
                self.assertFalse((root / "output").exists())

    def test_release_composition_cannot_change_owner_or_revision(self):
        for change in ({"installation_owner": "chocolatey"}, {"revision": 2}):
            root = self.workspace()
            arguments = release_arguments(root)
            with self.subTest(**change), patch.object(release_inputs, "build_artifact") as build:
                with self.assertRaises(ReleaseValidationError):
                    release_inputs.prepare(**arguments, output=root / "output", **change)
                build.assert_not_called()
                self.assertFalse((root / "output").exists())

    def test_only_the_fixed_nuget_url_is_admitted(self):
        inputs.public_url(verifier.PACKAGE_URL)
        for url in (
            verifier.PACKAGE_URL + "?token=secret",
            verifier.PACKAGE_URL + "#alias",
            verifier.PACKAGE_URL.replace("7.9.0", "7.8.0"),
            verifier.PACKAGE_URL.replace("api.nuget.org", "user@api.nuget.org"),
        ):
            with self.subTest(url=url), self.assertRaises(ReleaseValidationError):
                inputs.public_url(url)
