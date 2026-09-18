from __future__ import annotations

import stat
import unittest
from contextlib import redirect_stdout
from dataclasses import fields
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.unit.release.web_shell_browser.test_web_shell_browser import _coordinates
from tests.unit.release.web_shell_distribution.test_web_shell_acceptance_artifact_workspace import (
    _extend_source_and_installed_closure,
    _fake_node_distribution,
)
from tests.unit.release.web_shell_distribution.web_shell_fixtures import WebShellArtifactFixture
from tools.web_shell.artifact.web_shell_artifact import validate_artifact
from tools.web_shell.artifact.web_shell_build_receipt import validate_qualified_build_receipt_bytes
from tools.web_shell.distribution import web_shell_candidate_preparation as candidate_preparation
from tools.web_shell.distribution.web_shell_candidate_preparation import (
    ARTIFACT_FILENAME,
    RECEIPT_FILENAME,
    WebShellCandidateIdentity,
    WebShellCandidatePreparationError,
    WebShellCandidatePreparationSpec,
    prepare_web_shell_candidate,
)
from tools.web_shell.legal.web_shell_legal_support import digest


class WebShellCandidatePreparationTests(unittest.TestCase):
    def test_public_spec_has_no_caller_authored_receipt_or_manifest_fields(self) -> None:
        self.assertEqual(
            tuple(item.name for item in fields(WebShellCandidatePreparationSpec)),
            (
                "runtime_pin",
                "node_executable",
                "npm_cli",
                "npm_cache",
                "output_directory",
            ),
        )

    def test_unassigned_production_legal_identity_fails_before_offline_install(self) -> None:
        with (
            patch.object(candidate_preparation.web_shell_legal, "PROJECT_LICENSE_SHA256", None),
            patch(
                "tools.web_shell.distribution.web_shell_candidate_preparation.install_locked_dependencies"
            ) as install,
            self.assertRaisesRegex(
                WebShellCandidatePreparationError,
                "legal identity is unassigned",
            ),
        ):
            prepare_web_shell_candidate(
                WebShellCandidatePreparationSpec(
                    runtime_pin="a" * 40,
                    node_executable=Path("/unreached/node"),
                    npm_cli=Path("/unreached/npm-cli.js"),
                    npm_cache=Path("/unreached/cache"),
                    output_directory=Path("/unreached/output"),
                ),
                _validate_host=False,
            )
        install.assert_not_called()

    def test_output_parent_rebinding_is_rejected(self) -> None:
        with TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            parent = root / "publication"
            displaced = root / "publication-displaced"
            parent.mkdir()
            authority = candidate_preparation._new_output_directory(parent / "candidate")
            parent.rename(displaced)
            parent.mkdir()
            with self.assertRaisesRegex(
                WebShellCandidatePreparationError,
                "output authority changed",
            ):
                candidate_preparation._require_output_authority_current(
                    authority,
                    published=False,
                )

    def test_authoritative_release_cli_accepts_only_preparation_authorities(self) -> None:
        from tools.core_release import release

        with TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            paths = {name: root / name for name in ("node", "npm-cli.js", "npm-cache", "candidate")}
            expected = WebShellCandidateIdentity(
                output_directory=paths["candidate"],
                source_commit="a" * 40,
                qualified_build_receipt_sha256="sha256:" + "1" * 64,
                archive_sha256="sha256:" + "2" * 64,
                artifact_manifest_sha256="sha256:" + "3" * 64,
            )
            with (
                patch.object(release, "prepare_web_shell_candidate", return_value=expected) as call,
                redirect_stdout(StringIO()),
            ):
                result = release.main(
                    (
                        "web-shell-prepare-candidate",
                        "--runtime-pin",
                        "a" * 40,
                        "--node-executable",
                        str(paths["node"]),
                        "--npm-cli",
                        str(paths["npm-cli.js"]),
                        "--npm-cache",
                        str(paths["npm-cache"]),
                        "--output-directory",
                        str(paths["candidate"]),
                    )
                )
            self.assertEqual(result, 0)
            supplied = call.call_args.args[0]
            self.assertEqual(
                supplied,
                WebShellCandidatePreparationSpec(
                    runtime_pin="a" * 40,
                    node_executable=paths["node"],
                    npm_cli=paths["npm-cli.js"],
                    npm_cache=paths["npm-cache"],
                    output_directory=paths["candidate"],
                ),
            )

    def test_derives_and_atomically_publishes_receipt_and_strict_archive(self) -> None:
        fixture = WebShellArtifactFixture()
        try:
            _extend_source_and_installed_closure(fixture)
            node, npm = _fake_node_distribution(fixture)
            output = fixture.root / "initial-candidate"

            identity = prepare_web_shell_candidate(
                WebShellCandidatePreparationSpec(
                    runtime_pin=fixture.source_commit,
                    node_executable=node,
                    npm_cli=npm,
                    npm_cache=fixture.npm_cache,
                    output_directory=output,
                ),
                _source_repository=fixture.source_repository,
                _project_legal_policy=fixture.project_legal_policy,
                _safari_coordinates=_coordinates(
                    safari_version="26.5.2",
                    safari_build="21624.2.5.11.8",
                ),
                _validate_host=False,
            )

            self.assertEqual(identity.output_directory, output)
            self.assertEqual(
                {path.name for path in output.iterdir()},
                {ARTIFACT_FILENAME, RECEIPT_FILENAME},
            )
            receipt_raw = (output / RECEIPT_FILENAME).read_bytes()
            receipt = validate_qualified_build_receipt_bytes(receipt_raw)
            archive = validate_artifact(output / ARTIFACT_FILENAME)
            self.assertEqual(identity.source_commit, fixture.source_commit)
            self.assertEqual(identity.qualified_build_receipt_sha256, digest(receipt_raw))
            self.assertEqual(identity.archive_sha256, archive.artifact_sha256)
            self.assertEqual(identity.artifact_manifest_sha256, archive.manifest_sha256)
            self.assertEqual(receipt["source"]["commit"], fixture.source_commit)
            self.assertEqual(
                receipt["toolchain"]["node"]["executable_sha256"], digest(node.read_bytes())
            )
            self.assertEqual(stat.S_IMODE(output.lstat().st_mode), 0o700)
            self.assertEqual(
                stat.S_IMODE((output / RECEIPT_FILENAME).lstat().st_mode),
                0o600,
            )
            self.assertEqual(
                stat.S_IMODE((output / ARTIFACT_FILENAME).lstat().st_mode),
                0o600,
            )
        finally:
            fixture.close()

    def test_existing_output_fails_before_any_offline_install_and_is_unchanged(self) -> None:
        fixture = WebShellArtifactFixture()
        try:
            node, npm = _fake_node_distribution(fixture)
            output = fixture.root / "existing"
            output.mkdir()
            marker = output / "owner-material"
            marker.write_bytes(b"keep")
            spec = WebShellCandidatePreparationSpec(
                runtime_pin=fixture.source_commit,
                node_executable=node,
                npm_cli=npm,
                npm_cache=fixture.npm_cache,
                output_directory=output,
            )
            with (
                patch.object(candidate_preparation.web_shell_legal, "PROJECT_LICENSE_SHA256", None),
                patch.object(candidate_preparation.web_shell_legal, "PROJECT_NOTICE_SHA256", None),
                patch(
                    "tools.web_shell.distribution.web_shell_candidate_preparation.install_locked_dependencies"
                ) as install,
                self.assertRaisesRegex(WebShellCandidatePreparationError, "output is unsafe"),
            ):
                prepare_web_shell_candidate(
                    spec,
                    _source_repository=fixture.source_repository,
                    _project_legal_policy=fixture.project_legal_policy,
                    _safari_coordinates=_coordinates(
                        safari_version="26.5.2",
                        safari_build="21624.2.5.11.8",
                    ),
                    _validate_host=False,
                )
            install.assert_not_called()
            self.assertEqual(marker.read_bytes(), b"keep")
        finally:
            fixture.close()

    def test_unqualified_safari_fails_without_publishing_a_partial_pair(self) -> None:
        fixture = WebShellArtifactFixture()
        try:
            _extend_source_and_installed_closure(fixture)
            node, npm = _fake_node_distribution(fixture)
            output = fixture.root / "rejected-candidate"
            with self.assertRaisesRegex(
                WebShellCandidatePreparationError,
                "Safari coordinate is not qualified",
            ):
                prepare_web_shell_candidate(
                    WebShellCandidatePreparationSpec(
                        runtime_pin=fixture.source_commit,
                        node_executable=node,
                        npm_cli=npm,
                        npm_cache=fixture.npm_cache,
                        output_directory=output,
                    ),
                    _source_repository=fixture.source_repository,
                    _project_legal_policy=fixture.project_legal_policy,
                    _safari_coordinates=_coordinates(safari_version="99.0"),
                    _validate_host=False,
                )
            self.assertFalse(output.exists())
        finally:
            fixture.close()

    def test_same_user_extra_file_is_detected_before_final_return(self) -> None:
        fixture = WebShellArtifactFixture()
        try:
            _extend_source_and_installed_closure(fixture)
            node, npm = _fake_node_distribution(fixture)
            output = fixture.root / "mutated-candidate"
            original = candidate_preparation._require_authorities_current
            call_count = 0

            def recheck_and_mutate(**kwargs: object) -> None:
                nonlocal call_count
                original(**kwargs)
                call_count += 1
                if call_count == 2:
                    extra = output / "same-user-extra"
                    extra.write_bytes(b"not release material")
                    extra.chmod(0o600)

            with (
                patch.object(
                    candidate_preparation,
                    "_require_authorities_current",
                    side_effect=recheck_and_mutate,
                ),
                self.assertRaisesRegex(
                    WebShellCandidatePreparationError,
                    "candidate inventory is unsafe",
                ),
            ):
                prepare_web_shell_candidate(
                    WebShellCandidatePreparationSpec(
                        runtime_pin=fixture.source_commit,
                        node_executable=node,
                        npm_cli=npm,
                        npm_cache=fixture.npm_cache,
                        output_directory=output,
                    ),
                    _source_repository=fixture.source_repository,
                    _project_legal_policy=fixture.project_legal_policy,
                    _safari_coordinates=_coordinates(
                        safari_version="26.5.2",
                        safari_build="21624.2.5.11.8",
                    ),
                    _validate_host=False,
                )
            self.assertEqual(call_count, 2)
            self.assertTrue((output / "same-user-extra").is_file())
        finally:
            fixture.close()


if __name__ == "__main__":
    unittest.main()
