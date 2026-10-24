"""The chosen installer and revision must survive each build handoff unchanged."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.web_shell_delivery.windows_build import test_inputs, test_release_inputs
from tests.unit.release.web_shell_delivery.windows_build.test_inputs import COMMIT, sha
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.chocolatey import verifier
from tools.web_shell.windows.pipeline import inputs, native, release_inputs, sources


class SelectionTests(unittest.TestCase):
    def test_both_owners_accept_only_the_selected_revision_and_closed_inventory(self):
        for owner in ("direct", "chocolatey"):
            with self.subTest(owner=owner), tempfile.TemporaryDirectory() as temporary:
                archive, digest, files, record = test_inputs.BuildInputTests().fixture(
                    Path(temporary), installation_owner=owner, revision=9999
                )
                with patch.object(verifier, "PACKAGE_SHA256", sha(b"fixed verifier")):
                    observed = native.capture_inputs(
                        archive, digest, COMMIT, installation_owner=owner, revision=9999
                    )
                self.assertEqual(observed, (files, record))
                self.assertEqual(inputs.NUGET_INPUT in files, owner == "chocolatey")
                self.assertEqual(list(Path(temporary).iterdir()), [archive])

    def test_crossed_owner_or_revision_refuses_before_native_materialization(self):
        for owner, revision in (("chocolatey", 1), ("direct", 2)):
            with (
                self.subTest(owner=owner, revision=revision),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                archive, digest, _, _ = test_inputs.BuildInputTests().fixture(root)
                with (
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
                            installation_owner=owner,
                            revision=revision,
                        )
                    write.assert_not_called()
                    run.assert_not_called()

    def test_rehashed_changed_or_missing_verifier_is_refused(self):
        for alteration in ("missing", "changed", "other-name"):

            def change(files, record, alteration=alteration):
                files.pop(inputs.NUGET_INPUT)
                if alteration == "changed":
                    files[inputs.NUGET_INPUT] = b"substitute verifier"
                if alteration == "other-name":
                    files["replacement.nupkg"] = b"fixed verifier"
                record["files"] = {name: sha(raw) for name, raw in files.items()}

            with self.subTest(alteration=alteration), tempfile.TemporaryDirectory() as temporary:
                archive, digest, _, _ = test_inputs.BuildInputTests().fixture(
                    Path(temporary), installation_owner="chocolatey", change=change
                )
                with (
                    patch.object(verifier, "PACKAGE_SHA256", sha(b"fixed verifier")),
                    self.assertRaises(ReleaseValidationError),
                ):
                    native.capture_inputs(archive, digest, COMMIT, installation_owner="chocolatey")

    def test_direct_input_cannot_smuggle_a_verifier_or_boolean_revision(self):
        for alteration in ("verifier", "boolean"):

            def change(files, record, alteration=alteration):
                if alteration == "verifier":
                    files[inputs.NUGET_INPUT] = b"fixed verifier"
                    record["files"][inputs.NUGET_INPUT] = sha(b"fixed verifier")
                else:
                    record["revision"] = True

            with self.subTest(alteration=alteration), tempfile.TemporaryDirectory() as temporary:
                archive, digest, _, _ = test_inputs.BuildInputTests().fixture(
                    Path(temporary), change=change
                )
                with self.assertRaises(ReleaseValidationError):
                    native.capture_inputs(archive, digest, COMMIT)

    def test_invalid_selection_refuses_before_source_capture_or_download(self):
        for owner, revision in (
            ("other", 1),
            ("direct", 0),
            ("direct", 10000),
            ("direct", True),
            ("direct", 1.0),
        ):
            with (
                self.subTest(owner=owner, revision=revision),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                with (
                    patch.object(sources, "verify_exact_pinned_worktree") as verify,
                    patch.object(sources, "download") as download,
                ):
                    with self.assertRaises(ReleaseValidationError):
                        sources.prepare(
                            repository=root,
                            core_commit=COMMIT,
                            plugins=root,
                            plugins_commit=COMMIT,
                            native_artifact=root,
                            output=root / "output",
                            installation_owner=owner,
                            revision=revision,
                        )
                    verify.assert_not_called()
                    download.assert_not_called()
                self.assertFalse((root / "output").exists())

    def test_release_composition_cannot_change_owner_or_revision(self):
        for owner, revision in (("chocolatey", 1), ("direct", 2)):
            with (
                self.subTest(owner=owner, revision=revision),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                arguments = test_release_inputs.ReleaseInputTests().fixture(root)
                with patch.object(release_inputs, "build_artifact") as build:
                    with self.assertRaises(ReleaseValidationError):
                        release_inputs.prepare(
                            **arguments,
                            output=root / "output",
                            installation_owner=owner,
                            revision=revision,
                        )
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
