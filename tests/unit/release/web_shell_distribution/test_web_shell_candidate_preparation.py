from __future__ import annotations

import copy
import json
import stat
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import fields, replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.runtime.web_shell.runtime_support import FEATURES, RuntimeHost
from tests.unit.release.web_shell_browser.test_web_shell_browser import _coordinates
from tests.unit.release.web_shell_distribution.test_web_shell_acceptance_artifact_workspace import (
    _extend_source_and_installed_closure,
    _fake_node_distribution,
)
from tests.unit.release.web_shell_distribution.web_shell_fixtures import WebShellArtifactFixture
from tools.web_shell.artifact.web_shell_artifact import validate_artifact
from tools.web_shell.artifact.web_shell_build_receipt import (
    validate_qualified_build_receipt_bytes,
)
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
                "support_profile",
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
                    safari_version="27.0.1",
                    safari_build="22625.1.29.11.28",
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
                        safari_version="27.0.1",
                        safari_build="22625.1.29.11.28",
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
                        safari_version="27.0.1",
                        safari_build="22625.1.29.11.28",
                    ),
                    _validate_host=False,
                )
            self.assertEqual(call_count, 2)
            self.assertTrue((output / "same-user-extra").is_file())
        finally:
            fixture.close()


def _v2_profile():
    return {
        "architecture": "arm64",
        "python": {"implementation": "cpython", "version": "3.14.5"},
        "operating_system": {
            "name": "macos",
            "versions": {"minimum": "27.0", "maximum_exclusive": "28.0"},
        },
        "service": {"manager": "launchd", "scope": "user-login"},
        "browser": {
            "name": "safari",
            "versions": {"minimum": "27.0", "maximum_exclusive": "28.0"},
            "required_features": list(FEATURES),
        },
    }


def _profile_digest(profile):
    return digest(
        json.dumps(profile, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    )


class V2CandidatePreparationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.host = RuntimeHost("macos", "27.0.1", "arm64", "CPython", "3.14.5")
        self.safari = _coordinates(
            safari_version="27.0.1",
            safari_build="22623.1.2",
            safaridriver_version="Included with Safari 27.0.1",
        )

    def _fixture(self):
        fixture = WebShellArtifactFixture()
        self.addCleanup(fixture.close)
        _extend_source_and_installed_closure(fixture)
        node, npm = _fake_node_distribution(fixture)
        return fixture, WebShellCandidatePreparationSpec(
            runtime_pin=fixture.source_commit,
            node_executable=node,
            npm_cli=npm,
            npm_cache=fixture.npm_cache,
            output_directory=fixture.root / "v2-candidate",
            support_profile=_v2_profile(),
        )

    def _prepare(self, fixture, spec):
        return prepare_web_shell_candidate(
            spec,
            _source_repository=fixture.source_repository,
            _project_legal_policy=fixture.project_legal_policy,
            _safari_coordinates=self.safari,
        )

    def test_derives_v2_candidate_from_current_observations_and_pinned_profile(self) -> None:
        fixture, spec = self._fixture()
        with (
            patch.object(candidate_preparation, "current_host", return_value=self.host),
            patch.object(candidate_preparation, "validate_qualified_host") as legacy,
        ):
            identity = self._prepare(fixture, spec)
        legacy.assert_not_called()
        manifest = json.loads(
            validate_artifact(spec.output_directory / ARTIFACT_FILENAME).manifest_bytes
        )
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(
            manifest["support"]["profile_sha256"],
            _profile_digest(spec.support_profile),
        )
        self.assertEqual(manifest["support"]["operating_systems"][0]["version"], "27.0.1")
        self.assertEqual(manifest["support"]["browsers"][0]["version"], "27.0.1")
        self.assertEqual(manifest["server"]["runtime"]["version"], "3.14.5")
        receipt = validate_qualified_build_receipt_bytes(
            (identity.output_directory / RECEIPT_FILENAME).read_bytes()
        )
        self.assertEqual(receipt["toolchain"]["architecture"], "arm64")
        self.assertEqual(receipt["toolchain"]["platform"], "darwin")

    def test_outside_profile_and_unimplemented_observers_fail_before_install(self) -> None:
        fixture, spec = self._fixture()
        for change in ("os", "browser-range", "browser-kind", "python"):
            profile = copy.deepcopy(spec.support_profile)
            if change == "os":
                profile["operating_system"]["versions"]["minimum"] = "27.1"
            elif change == "browser-range":
                profile["browser"]["versions"]["minimum"] = "27.1"
            elif change == "browser-kind":
                profile["browser"]["name"] = "chrome"
            else:
                profile["python"]["version"] = "3.14.6"
            with (
                self.subTest(change=change),
                patch.object(candidate_preparation, "current_host", return_value=self.host),
                patch.object(candidate_preparation, "install_locked_dependencies") as install,
                self.assertRaises(WebShellCandidatePreparationError),
            ):
                self._prepare(fixture, replace(spec, support_profile=profile))
            install.assert_not_called()
            self.assertFalse(spec.output_directory.exists())

    def test_node_cpu_must_match_observed_runtime_cpu(self) -> None:
        fixture, spec = self._fixture()
        spec.node_executable.write_text(
            spec.node_executable.read_text().replace(
                '"architecture":"arm64"', '"architecture":"x64"'
            )
        )
        with (
            patch.object(candidate_preparation, "current_host", return_value=self.host),
            patch.object(candidate_preparation, "install_locked_dependencies") as install,
            self.assertRaisesRegex(WebShellCandidatePreparationError, "Node and runtime host"),
        ):
            self._prepare(fixture, spec)
        install.assert_not_called()
        self.assertFalse(spec.output_directory.exists())

    def test_intel_profile_preserves_native_and_node_architecture_spellings(self) -> None:
        fixture, spec = self._fixture()
        spec.support_profile["architecture"] = "x86_64"
        spec.node_executable.write_text(
            spec.node_executable.read_text().replace(
                '"architecture":"arm64"', '"architecture":"x64"'
            )
        )
        with patch.object(
            candidate_preparation,
            "current_host",
            return_value=replace(self.host, architecture="x86_64"),
        ):
            self._prepare(fixture, spec)
        manifest = json.loads(
            validate_artifact(spec.output_directory / ARTIFACT_FILENAME).manifest_bytes
        )
        self.assertEqual(manifest["server"]["runtime"]["architecture"], "x86_64")
        receipt = validate_qualified_build_receipt_bytes(
            (spec.output_directory / RECEIPT_FILENAME).read_bytes()
        )
        self.assertEqual(receipt["toolchain"]["architecture"], "x64")

    def test_changed_host_observation_blocks_publication_even_inside_support_bounds(self) -> None:
        fixture, spec = self._fixture()
        changed = replace(self.host, os_version="27.0.2")
        with (
            patch.object(candidate_preparation, "current_host", side_effect=[self.host, changed]),
            self.assertRaisesRegex(WebShellCandidatePreparationError, "observations changed"),
        ):
            self._prepare(fixture, spec)
        self.assertFalse(spec.output_directory.exists())

    def test_declared_profile_is_snapshotted_before_build(self) -> None:
        fixture, spec = self._fixture()
        original_profile = copy.deepcopy(spec.support_profile)
        original_build = candidate_preparation.run_locked_build

        def build_and_change_caller_value(**kwargs):
            spec.support_profile["operating_system"]["versions"]["maximum_exclusive"] = "99.0"
            return original_build(**kwargs)

        with (
            patch.object(candidate_preparation, "current_host", return_value=self.host),
            patch.object(
                candidate_preparation, "run_locked_build", side_effect=build_and_change_caller_value
            ),
        ):
            self._prepare(fixture, spec)
        manifest = json.loads(
            validate_artifact(spec.output_directory / ARTIFACT_FILENAME).manifest_bytes
        )
        self.assertEqual(manifest["support"]["profile_sha256"], _profile_digest(original_profile))

    def test_both_cli_entrypoints_accept_closed_support_profile(self) -> None:
        from tools.core_release import release

        profile = _v2_profile()
        identity = WebShellCandidateIdentity(
            output_directory=Path("/unused/candidate"),
            source_commit="a" * 40,
            qualified_build_receipt_sha256="sha256:" + "1" * 64,
            archive_sha256="sha256:" + "2" * 64,
            artifact_manifest_sha256="sha256:" + "3" * 64,
        )
        common = [
            "--runtime-pin",
            "a" * 40,
            "--node-executable",
            "/unused/node",
            "--npm-cli",
            "/unused/npm-cli.js",
            "--npm-cache",
            "/unused/cache",
            "--output-directory",
            "/unused/candidate",
            "--support-profile-json",
        ]
        for module, prefix in (
            (release, ["web-shell-prepare-candidate"]),
            (candidate_preparation, []),
        ):
            with (
                self.subTest(entrypoint=module.__name__),
                patch.object(
                    module, "prepare_web_shell_candidate", return_value=identity
                ) as prepare,
                redirect_stdout(StringIO()),
            ):
                self.assertEqual(module.main([*prefix, *common, json.dumps(profile)]), 0)
            self.assertEqual(prepare.call_args.args[0].support_profile, profile)
            with (
                self.subTest(invalid_entrypoint=module.__name__),
                patch.object(module, "prepare_web_shell_candidate") as prepare,
                redirect_stderr(StringIO()),
                self.assertRaises(SystemExit) as caught,
            ):
                module.main(
                    [*prefix, *common, json.dumps({**profile, "unverified_override": True})]
                )
            self.assertEqual(caught.exception.code, 2)
            prepare.assert_not_called()


if __name__ == "__main__":
    unittest.main()
