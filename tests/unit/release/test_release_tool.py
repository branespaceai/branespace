from __future__ import annotations

import base64
import hashlib
import io
import signal
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path, PurePosixPath
from unittest.mock import Mock, call, patch

from tools import release
from tools.release_support import archives, build, identity, inputs, smoke
from tools.release_support import bundle as release_bundle
from tools.release_support import compatibility as qualified_compatibility


class ReleaseToolTests(unittest.TestCase):
    def test_parser_exposes_each_release_command_once(self) -> None:
        parser = release._build_parser()

        subparser_actions = tuple(
            action
            for action in parser._actions
            if isinstance(action, release.argparse._SubParsersAction)
        )
        self.assertEqual(len(subparser_actions), 1)
        self.assertEqual(
            tuple(subparser_actions[0].choices),
            (
                "validate",
                "non-live-tests",
                "regression",
                "build",
                "all",
                "smoke",
                "agentic-engine-tests",
                *("macos-computer-tests", "plugin-boundary-tests"),
                *("verify-rebuild", "create-core-legal", "verify-core-legal"),
                "install-dependencies",
                "install-server",
                "create-lock",
                *("run-gate", "web-shell-acceptance"),
                "create-audit",
                "verify-clean-pins",
                "create-tag-receipt",
                "verify-tag-receipt",
                "verify-lock",
                "verify-bundle",
                "bundle",
            ),
        )
        runtime_pin = "a" * 40
        self.assertEqual(
            parser.parse_args(("validate", "--runtime-pin", runtime_pin)).command,
            "validate",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "non-live-tests",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--artifact-dir",
                    "/tmp/artifacts",
                )
            ).command,
            "non-live-tests",
        )
        self.assertEqual(parser.parse_args(("regression",)).command, "regression")
        self.assertEqual(
            parser.parse_args(
                (
                    "build",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--output-dir",
                    "/tmp/release-artifacts",
                )
            ).command,
            "build",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "all",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--output-dir",
                    "/tmp/release-artifacts",
                )
            ).command,
            "all",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "smoke",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "/tmp/release-artifacts",
                )
            ).command,
            "smoke",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "agentic-engine-tests",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--openai-provider-repository",
                    "/tmp/openai",
                    "--ollama-provider-repository",
                    "/tmp/ollama",
                    "--artifact-dir",
                    "/tmp/release-artifacts",
                )
            ).command,
            "agentic-engine-tests",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "macos-computer-tests",
                    "--runtime-pin",
                    runtime_pin,
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--artifact-dir",
                    "/tmp/release-artifacts",
                )
            ).command,
            "macos-computer-tests",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "verify-rebuild",
                    "--runtime-pin",
                    runtime_pin,
                    "--compatibility-lock",
                    "/tmp/compatibility-lock.json",
                    "--dependency-wheelhouse",
                    "/tmp/wheels",
                    "--output-dir",
                    "/tmp/rebuild-artifacts",
                )
            ).command,
            "verify-rebuild",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "create-lock",
                    "--runtime-pin",
                    runtime_pin,
                    "--ollama-provider-repository",
                    "/tmp/ollama",
                    "--ollama-provider-pin",
                    "f" * 40,
                    "--openai-provider-repository",
                    "/tmp/openai",
                    "--openai-provider-pin",
                    "9" * 40,
                    "--public-text-link-filter-repository",
                    "/tmp/public-text-link-filter",
                    "--public-text-link-filter-pin",
                    "1" * 40,
                    "--agentic-engine-repository",
                    "/tmp/engine",
                    "--agentic-engine-pin",
                    "b" * 40,
                    "--memory-repository",
                    "/tmp/memory",
                    "--memory-pin",
                    "c" * 40,
                    "--macos-computer-repository",
                    "/tmp/computer",
                    "--macos-computer-pin",
                    "d" * 40,
                    "--spatial-local-lexical-repository",
                    "/tmp/spatial-local-lexical",
                    "--spatial-local-lexical-pin",
                    "3" * 40,
                    "--artifact-dir",
                    "/tmp/artifacts",
                    "--ollama-base-url",
                    "http://127.0.0.1:11434",
                    "--inference-model",
                    "qwen3.6:27b",
                    "--embedding-source-model",
                    "qwen3-embedding:4b",
                    "--embedding-target-model",
                    "qwen3-embedding:0.6b",
                    "--output",
                    "/tmp/compatibility-lock.json",
                )
            ).command,
            "create-lock",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "create-audit",
                    "--runtime-pin",
                    runtime_pin,
                    "--compatibility-lock",
                    "/tmp/compatibility-lock.json",
                    "--evidence-dir",
                    "/tmp/evidence",
                    "--ollama-provider-repository",
                    "/tmp/ollama",
                    "--openai-provider-repository",
                    "/tmp/openai",
                    "--public-text-link-filter-repository",
                    "/tmp/public-text-link-filter",
                    "--agentic-engine-repository",
                    "/tmp/engine",
                    "--memory-repository",
                    "/tmp/memory",
                    "--macos-computer-repository",
                    "/tmp/computer",
                    "--spatial-local-lexical-repository",
                    "/tmp/spatial-local-lexical",
                    "--output",
                    "/tmp/acceptance-audit.json",
                )
            ).command,
            "create-audit",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "verify-lock",
                    "--runtime-pin",
                    runtime_pin,
                    "--closeout-repository",
                    "/tmp/closeout",
                    "--closeout-pin",
                    "e" * 40,
                    "/tmp/compatibility-lock.json",
                )
            ).command,
            "verify-lock",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "verify-bundle",
                    "--runtime-pin",
                    runtime_pin,
                    "--closeout-repository",
                    "/tmp/closeout",
                    "--closeout-pin",
                    "e" * 40,
                    "--ollama-provider-repository",
                    "/tmp/ollama",
                    "--openai-provider-repository",
                    "/tmp/openai",
                    "--public-text-link-filter-repository",
                    "/tmp/public-text-link-filter",
                    "--agentic-engine-repository",
                    "/tmp/engine",
                    "--memory-repository",
                    "/tmp/memory",
                    "--macos-computer-repository",
                    "/tmp/computer",
                    "--spatial-local-lexical-repository",
                    "/tmp/spatial-local-lexical",
                    "/tmp/release-bundle",
                )
            ).command,
            "verify-bundle",
        )
        self.assertEqual(
            parser.parse_args(
                (
                    "bundle",
                    "--runtime-pin",
                    runtime_pin,
                    "--closeout-repository",
                    "/tmp/closeout",
                    "--closeout-pin",
                    "e" * 40,
                    "--compatibility-lock",
                    "/tmp/compatibility-lock.json",
                    "--artifact-dir",
                    "/tmp/artifacts",
                    "--evidence-dir",
                    "/tmp/evidence",
                    "--ollama-provider-repository",
                    "/tmp/ollama",
                    "--ollama-provider-pin",
                    "f" * 40,
                    "--openai-provider-repository",
                    "/tmp/openai",
                    "--openai-provider-pin",
                    "9" * 40,
                    "--public-text-link-filter-repository",
                    "/tmp/public-text-link-filter",
                    "--public-text-link-filter-pin",
                    "1" * 40,
                    "--agentic-engine-repository",
                    "/tmp/engine",
                    "--agentic-engine-pin",
                    "b" * 40,
                    "--memory-repository",
                    "/tmp/memory",
                    "--memory-pin",
                    "c" * 40,
                    "--macos-computer-repository",
                    "/tmp/computer",
                    "--macos-computer-pin",
                    "d" * 40,
                    "--spatial-local-lexical-repository",
                    "/tmp/spatial-local-lexical",
                    "--spatial-local-lexical-pin",
                    "3" * 40,
                    "--output-dir",
                    "/tmp/bundle",
                )
            ).command,
            "bundle",
        )

    def test_current_release_inputs_validate_without_host_gate(self) -> None:
        release.validate_release_inputs(check_host=False, check_git=False)

    def test_documented_direct_script_invocation_loads_the_release_tool(self) -> None:
        completed = subprocess.run(
            (sys.executable, "tools/release.py", "--help"),
            cwd=identity.REPOSITORY_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("Validate, build, and smoke-test", completed.stdout)

    def test_compatibility_lock_rejects_a_different_core_runtime_pin(self) -> None:
        runtime_pin = "a" * 40
        lock = {"source_pins": {"core": {"commit": "b" * 40}}}
        with (
            patch.object(qualified_compatibility, "validate_release_inputs"),
            patch.object(qualified_compatibility, "validate_closeout_derivation"),
            patch.object(
                qualified_compatibility,
                "load_compatibility_lock",
                return_value=lock,
            ),
            patch.object(qualified_compatibility, "_require_four_role_coordinates"),
            self.assertRaisesRegex(
                release.ReleaseValidationError,
                "Core pin does not match",
            ),
        ):
            qualified_compatibility.validate_release_compatibility_lock(
                Path("/tmp/compatibility-lock.json"),
                runtime_pin=runtime_pin,
                closeout=release_bundle.BundleRepository(
                    "closeout", Path("/tmp/closeout"), "e" * 40
                ),
            )

    def test_complete_bundle_rejects_a_different_core_runtime_pin(self) -> None:
        runtime_pin = "a" * 40
        lock = {"source_pins": {"core": {"commit": "b" * 40}}}
        with (
            patch.object(qualified_compatibility, "validate_release_inputs"),
            patch.object(
                qualified_compatibility,
                "verify_qualified_release_bundle",
                return_value=lock,
            ),
            patch.object(qualified_compatibility, "_require_four_role_coordinates"),
            self.assertRaisesRegex(
                release.ReleaseValidationError,
                "Core pin does not match",
            ),
        ):
            qualified_compatibility.verify_release_bundle(
                Path("/tmp/release-bundle"),
                runtime_pin=runtime_pin,
                closeout=release_bundle.BundleRepository(
                    "closeout", Path("/tmp/closeout"), "e" * 40
                ),
                ollama_provider_repository=Path("/tmp/ollama"),
                openai_provider_repository=Path("/tmp/openai"),
                public_text_link_filter_repository=Path("/tmp/public-text-link-filter"),
                agentic_engine_repository=Path("/tmp/engine"),
                memory_repository=Path("/tmp/memory"),
                macos_computer_repository=Path("/tmp/computer"),
                spatial_local_lexical_repository=Path("/tmp/spatial-local-lexical"),
            )

    def test_qualified_bundle_runs_a_full_content_check_last(self) -> None:
        runtime_pin = "a" * 40
        lock = {"source_pins": {"core": {"commit": runtime_pin}}}
        with (
            patch.object(qualified_compatibility, "validate_release_inputs"),
            patch.object(
                qualified_compatibility,
                "verify_qualified_release_bundle",
                return_value=lock,
            ),
            patch.object(qualified_compatibility, "_require_four_role_coordinates"),
            patch.object(
                qualified_compatibility,
                "verify_bundle",
                side_effect=qualified_compatibility.CompatibilityLockError("raced bytes"),
            ),
            self.assertRaisesRegex(release.ReleaseValidationError, "changed during qualification"),
        ):
            qualified_compatibility.verify_release_bundle(
                Path("/tmp/release-bundle"),
                runtime_pin=runtime_pin,
                closeout=release_bundle.BundleRepository(
                    "closeout", Path("/tmp/closeout"), "e" * 40
                ),
                ollama_provider_repository=Path("/tmp/ollama"),
                openai_provider_repository=Path("/tmp/openai"),
                public_text_link_filter_repository=Path("/tmp/public-text-link-filter"),
                agentic_engine_repository=Path("/tmp/engine"),
                memory_repository=Path("/tmp/memory"),
                macos_computer_repository=Path("/tmp/computer"),
                spatial_local_lexical_repository=Path("/tmp/spatial-local-lexical"),
            )

    def test_bundle_constructor_rejects_an_external_explicit_pin_mismatch(self) -> None:
        runtime_pin = "a" * 40
        lock = {
            "source_pins": {
                "core": {"commit": runtime_pin},
                "ollama_provider": {"commit": "1" * 40},
                "openai_provider": {"commit": "9" * 40},
                "public_text_link_filter": {"commit": "2" * 40},
                "agentic_engine": {"commit": "b" * 40},
                "memory": {"commit": "c" * 40},
                "macos_computer_resource": {"commit": "d" * 40},
                "spatial_local_lexical": {"commit": "3" * 40},
            }
        }
        with (
            patch.object(release_bundle, "validate_release_inputs"),
            patch.object(release_bundle, "_load_lock", return_value=(lock, b"{}")),
            self.assertRaisesRegex(release.ReleaseValidationError, "agentic_engine source pin"),
        ):
            release_bundle.construct_release_bundle(
                Path("/tmp/output"),
                runtime_pin=runtime_pin,
                compatibility_lock=Path("/tmp/lock"),
                artifact_directory=Path("/tmp/artifacts"),
                evidence_directory=Path("/tmp/evidence"),
                closeout=release_bundle.BundleRepository(
                    "closeout", Path("/tmp/closeout"), "f" * 40
                ),
                ollama_provider=release_bundle.BundleRepository(
                    "ollama_provider", Path("/tmp/ollama"), "1" * 40
                ),
                openai_provider=release_bundle.BundleRepository(
                    "openai_provider", Path("/tmp/openai"), "9" * 40
                ),
                public_text_link_filter=release_bundle.BundleRepository(
                    "public_text_link_filter",
                    Path("/tmp/public-text-link-filter"),
                    "2" * 40,
                ),
                agentic_engine=release_bundle.BundleRepository(
                    "agentic_engine", Path("/tmp/engine"), "e" * 40
                ),
                memory=release_bundle.BundleRepository("memory", Path("/tmp/memory"), "c" * 40),
                macos_computer=release_bundle.BundleRepository(
                    "macos_computer_resource", Path("/tmp/computer"), "d" * 40
                ),
                spatial_local_lexical=release_bundle.BundleRepository(
                    "spatial_local_lexical",
                    Path("/tmp/spatial-local-lexical"),
                    "3" * 40,
                ),
            )

    def test_bundle_constructor_rejects_ancestor_path_collisions(self) -> None:
        lock = {
            "catalogs": {
                "core": {"bundle_path": "catalogs/core"},
                "agentic_engine": {"bundle_path": "catalogs/agentic-engine"},
                "memory": {"bundle_path": "catalogs/memory"},
                "macos_computer_resource": {"bundle_path": "catalogs/computer"},
            },
            "dependency_locks": {
                "server": {"bundle_path": "locks/server.toml"},
                "dev": {"bundle_path": "locks/dev.toml"},
            },
            "artifacts": {
                "wheel": {"bundle_path": "catalogs/core/core.whl"},
                "sdist": {"bundle_path": "artifacts/core.tar.gz"},
            },
            "operator_documents": {},
        }

        with self.assertRaisesRegex(release.ReleaseValidationError, "overlap by ancestry"):
            release_bundle._validate_bundle_path_topology(lock)

    def test_bundle_inputs_must_be_outside_every_source_repository(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            repository = Path(temporary).resolve()
            nested = repository / "ignored-artifacts"
            nested.mkdir()

            with self.assertRaisesRegex(
                release.ReleaseValidationError,
                "outside every source repository",
            ):
                release_bundle._canonical_external_input_directory(
                    nested,
                    label="artifact",
                    forbidden_roots=(repository,),
                )

    def test_closeout_rejects_a_runtime_change_between_r_and_k(self) -> None:
        closeout = release_bundle.BundleRepository("closeout", Path("/tmp/closeout"), "e" * 40)
        runtime_pin = "a" * 40
        stable = ("100644", "blob", "1" * 40)
        runtime_entries = {"branespace/app/cli/main/__init__.py": stable}
        closeout_entries = {
            "branespace/app/cli/main/__init__.py": ("100644", "blob", "2" * 40),
            "locks/compatibility-lock.json": ("100644", "blob", "3" * 40),
            "docs/release/0.1.0rc1-acceptance-audit.json": (
                "100644",
                "blob",
                "4" * 40,
            ),
        }

        with (
            patch.object(release_bundle, "validate_clean_repository_pin"),
            patch.object(
                release_bundle,
                "_raw_commit_coordinates",
                side_effect=(("5" * 40, ()), ("6" * 40, (runtime_pin,))),
            ),
            patch.object(
                release_bundle,
                "_raw_tree_entries",
                side_effect=(runtime_entries, closeout_entries),
            ),
            self.assertRaisesRegex(release.ReleaseValidationError, "closeout allowlist"),
        ):
            release_bundle.validate_closeout_derivation(closeout, runtime_pin=runtime_pin)

    def test_manifest_catalog_staging_uses_only_declared_pinned_bytes(self) -> None:
        manifest = (
            b'{"id":"ai.branespace.fixture","version":"1.0.0",'
            b'"runtime_artifacts":["runtime.py"],"migrations":[]}'
        )
        locked = {
            "plugin_id": "ai.branespace.fixture",
            "plugin_version": "1.0.0",
            "source_manifest_sha256": f"sha256:{hashlib.sha256(manifest).hexdigest()}",
        }

        def read_pinned(
            _repository: release_bundle.BundleRepository,
            relative: object,
        ) -> bytes:
            values = {
                "plugin.json": manifest,
                "runtime.py": b"PINNED = True\n",
            }
            return values[str(relative)]

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "catalog"
            with patch.object(release_bundle, "_read_pinned_file", side_effect=read_pinned):
                release_bundle._stage_manifest_plugin(
                    repository=release_bundle.BundleRepository(
                        "fixture", Path("/unused"), "a" * 40
                    ),
                    source_root=PurePosixPath("."),
                    destination=destination,
                    expected_plugin_id="ai.branespace.fixture",
                    locked_plugin=locked,
                    seen_ids=set(),
                )

            self.assertEqual(
                tuple(
                    sorted(
                        path.relative_to(destination).as_posix() for path in destination.rglob("*")
                    )
                ),
                ("plugin.json", "runtime.py"),
            )
            self.assertEqual((destination / "runtime.py").read_bytes(), b"PINNED = True\n")

    def test_git_release_snapshot_reads_the_exact_commit(self) -> None:
        runtime_pin = subprocess.run(
            ("git", "rev-parse", "HEAD"),
            cwd=identity.REPOSITORY_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

        payloads = archives.release_source_payloads_from_git(runtime_pin)

        expected_init = subprocess.run(
            ("git", "show", f"{runtime_pin}:branespace/__init__.py"),
            cwd=identity.REPOSITORY_ROOT,
            capture_output=True,
            check=True,
        ).stdout
        self.assertEqual(payloads["branespace/__init__.py"], expected_init)
        self.assertIn("pyproject.toml", payloads)
        self.assertFalse(any(name.startswith("tests/") for name in payloads))

    def test_qualified_host_error_reports_expected_and_found_host(self) -> None:
        with (
            patch.object(inputs.sys, "platform", "linux"),
            patch.object(inputs.platform, "machine", return_value="x86_64"),
            self.assertRaises(release.ReleaseValidationError) as raised,
        ):
            inputs.validate_qualified_host()

        self.assertIn("darwin/arm64/CPython 3.14.5", str(raised.exception))
        self.assertIn("linux/x86_64/CPython", str(raised.exception))

    def test_qualified_host_requires_exact_macos_release_and_build(self) -> None:
        with (
            patch.object(
                inputs.platform,
                "mac_ver",
                return_value=("26.5.1", ("", "", ""), "arm64"),
            ),
            patch.object(inputs, "_macos_build_version", return_value="25F83"),
            self.assertRaises(release.ReleaseValidationError) as raised,
        ):
            inputs.validate_qualified_host()

        self.assertIn("macOS 26.5.2 build 25F84", str(raised.exception))
        self.assertIn("macOS 26.5.1 build 25F83", str(raised.exception))

    def test_qualified_host_accepts_the_exact_recorded_coordinates(self) -> None:
        with (
            patch.object(
                inputs.platform,
                "mac_ver",
                return_value=("26.5.2", ("", "", ""), "arm64"),
            ),
            patch.object(inputs, "_macos_build_version", return_value="25F84"),
        ):
            inputs.validate_qualified_host()

    def test_regression_host_does_not_claim_exact_macos_qualification(self) -> None:
        with (
            patch.object(inputs.sys, "platform", "darwin"),
            patch.object(inputs.sys, "version_info", (3, 14, 5)),
            patch.object(inputs.platform, "machine", return_value="arm64"),
            patch.object(
                inputs,
                "_macos_build_version",
                side_effect=AssertionError("regression must not inspect the exact build"),
            ),
        ):
            inputs.validate_regression_host()

    def test_lock_validator_accepts_one_hash_bound_universal_wheel(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            lock = Path(temporary) / "pylock.example.toml"
            self._write_example_lock(lock)

            inputs.validate_lock(lock, expected_versions={"example": "1.0.0"})

    def test_lock_validator_rejects_a_non_sha256_hash(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            lock = Path(temporary) / "pylock.example.toml"
            self._write_example_lock(lock, digest="not-a-digest")

            with self.assertRaisesRegex(release.ReleaseValidationError, "wheel hash"):
                inputs.validate_lock(lock, expected_versions={"example": "1.0.0"})

    def test_lock_validator_rejects_an_untrusted_wheel_origin(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            lock = Path(temporary) / "pylock.example.toml"
            self._write_example_lock(
                lock,
                url="https://downloads.example.invalid/example-1.0.0-py3-none-any.whl",
            )

            with self.assertRaisesRegex(release.ReleaseValidationError, "wheel URL"):
                inputs.validate_lock(lock, expected_versions={"example": "1.0.0"})

    def test_release_source_staging_is_a_package_only_whitelist(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "source"

            archives.stage_release_source(destination)

            migrations = tuple(
                sorted(
                    path.name
                    for path in (destination / "branespace/data_layer/sqlite/migrations").glob(
                        "*.sql"
                    )
                )
            )
            self.assertEqual(migrations, identity.EXPECTED_MIGRATIONS)
            self.assertTrue((destination / "branespace/release_identity/__init__.py").is_file())
            self.assertFalse((destination / "tests").exists())
            self.assertFalse(any(path.name == ".DS_Store" for path in destination.rglob("*")))

    def test_reproducible_build_environment_overrides_caller_timestamp(self) -> None:
        with patch.dict(build.os.environ, {"SOURCE_DATE_EPOCH": "1"}):
            environment = build._reproducible_build_environment()

        self.assertEqual(
            environment["SOURCE_DATE_EPOCH"],
            str(identity.SOURCE_DATE_EPOCH),
        )
        self.assertEqual(environment["PYTHONDONTWRITEBYTECODE"], "1")

    def test_sdist_normalization_removes_archive_metadata_variance(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            first = directory / "first.tar.gz"
            second = directory / "second.tar.gz"
            self._write_example_sdist(first, mtime=1, uid=10)
            self._write_example_sdist(second, mtime=2, uid=20)

            build._normalize_sdist(first)
            build._normalize_sdist(second)

            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_archive_member_contract_rejects_any_unexpected_payload(self) -> None:
        archives._require_exact_archive_members(
            ("branespace/__init__.py", "dist-info/METADATA"),
            expected={"branespace/__init__.py", "dist-info/METADATA"},
            archive_name="fixture.whl",
        )

        with self.assertRaisesRegex(release.ReleaseValidationError, "unexpected=.*payload.py"):
            archives._require_exact_archive_members(
                (
                    "branespace/__init__.py",
                    "dist-info/METADATA",
                    "payload.py",
                ),
                expected={"branespace/__init__.py", "dist-info/METADATA"},
                archive_name="fixture.whl",
            )

    def test_entry_point_contract_is_semantic_and_exact(self) -> None:
        archives._validate_entry_points(
            b"[console_scripts]\nbranespace = branespace.app.cli.main:main\n",
            context="fixture",
        )

        misleading_substring = (
            b"[console_scripts]\n"
            b"attacker = attacker:main\n"
            b"# branespace = branespace.app.cli.main:main\n"
        )
        with self.assertRaisesRegex(release.ReleaseValidationError, "release contract"):
            archives._validate_entry_points(misleading_substring, context="fixture")

    def test_wheel_record_authenticates_every_exact_member(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            wheel = Path(temporary) / "fixture.whl"
            record_name = "fixture.dist-info/RECORD"
            payload_name = "branespace/__init__.py"
            payload = b"expected\n"
            record = self._wheel_record(
                {payload_name: payload},
                record_name=record_name,
            )
            with zipfile.ZipFile(wheel, mode="w") as archive:
                archive.writestr(payload_name, payload)
                archive.writestr(record_name, record)

            with zipfile.ZipFile(wheel) as archive:
                archives._validate_wheel_record(
                    archive,
                    record_name=record_name,
                    expected_members={payload_name, record_name},
                )

            with zipfile.ZipFile(wheel, mode="w") as archive:
                archive.writestr(payload_name, b"tampered\n")
                archive.writestr(record_name, record)
            with (
                zipfile.ZipFile(wheel) as archive,
                self.assertRaisesRegex(release.ReleaseValidationError, "does not authenticate"),
            ):
                archives._validate_wheel_record(
                    archive,
                    record_name=record_name,
                    expected_members={payload_name, record_name},
                )

    def test_archive_source_payload_must_match_the_release_source_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = directory / "source.py"
            source.write_bytes(b"expected\n")
            wheel = directory / "fixture.whl"
            with zipfile.ZipFile(wheel, mode="w") as archive:
                archive.writestr("branespace/source.py", b"tampered\n")

            with (
                zipfile.ZipFile(wheel) as archive,
                self.assertRaisesRegex(release.ReleaseValidationError, "differs at"),
            ):
                archives._validate_zip_source_payload(
                    archive,
                    expected_sources={"branespace/source.py": source.read_bytes()},
                    archive_name=wheel.name,
                )

    def test_installed_server_status_requires_the_exact_healthy_blank_node(self) -> None:
        payload = self._blank_status_payload()

        smoke._validate_installed_server_status(payload)
        payload["checks"].pop()

        with self.assertRaisesRegex(release.ReleaseValidationError, "missing=.*active"):
            smoke._validate_installed_server_status(payload)

    def test_installed_server_openapi_requires_the_wheel_version(self) -> None:
        smoke._validate_installed_server_openapi({"info": {"version": release.CORE_VERSION}})

        with self.assertRaisesRegex(release.ReleaseValidationError, release.CORE_VERSION):
            smoke._validate_installed_server_openapi({"info": {"version": "0.0.0"}})

    def test_installed_server_smoke_uses_reserved_loopback_and_clean_home(self) -> None:
        process = Mock()
        branespace = Path("/clean/venv/bin/branespace")
        home = Path("/clean/node-home")
        cwd = Path("/clean/smoke")
        environment = {"PYTHONDONTWRITEBYTECODE": "1"}
        with (
            patch.object(smoke, "_reserve_loopback_port", return_value=43123),
            patch.object(smoke.subprocess, "Popen", return_value=process) as popen,
            patch.object(
                smoke,
                "_poll_loopback_json",
                side_effect=(
                    self._blank_status_payload(),
                    {"info": {"version": release.CORE_VERSION}},
                ),
            ) as poll,
            patch.object(smoke, "_terminate_installed_server") as terminate,
        ):
            smoke._smoke_installed_server(
                branespace=branespace,
                home=home,
                cwd=cwd,
                environment=environment,
            )

        popen.assert_called_once_with(
            (
                str(branespace),
                "serve",
                "--home",
                str(home),
                "--host",
                "127.0.0.1",
                "--port",
                "43123",
            ),
            cwd=cwd,
            env={**environment, "PYTHONUNBUFFERED": "1"},
            stdout=smoke.subprocess.PIPE,
            stderr=smoke.subprocess.STDOUT,
            text=True,
        )
        self.assertEqual(
            poll.call_args_list,
            [
                call(
                    process=process,
                    url="http://127.0.0.1:43123/api/v1/status",
                    label="status",
                ),
                call(
                    process=process,
                    url="http://127.0.0.1:43123/openapi.json",
                    label="OpenAPI",
                ),
            ],
        )
        terminate.assert_called_once_with(process)

    def test_installed_server_shutdown_requires_graceful_lifecycle_evidence(self) -> None:
        process = Mock()
        process.poll.return_value = None
        process.communicate.return_value = (
            "Application shutdown complete.\nFinished server process [123]\n",
            None,
        )
        process.returncode = -signal.SIGTERM

        smoke._terminate_installed_server(process)

        process.terminate.assert_called_once_with()
        process.kill.assert_not_called()

    def test_repeated_build_proof_rejects_any_artifact_byte_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            first_root = directory / "first"
            second_root = directory / "second"
            first_root.mkdir()
            second_root.mkdir()
            first = tuple(first_root / name for name in ("core.whl", "core.tar.gz"))
            second = tuple(second_root / name for name in ("core.whl", "core.tar.gz"))
            for path in (*first, *second):
                path.write_bytes(path.name.encode("ascii"))

            build._require_reproducible_artifacts(first, second)
            second[0].write_bytes(b"different")

            with self.assertRaisesRegex(
                release.ReleaseValidationError,
                "not byte-for-byte reproducible",
            ):
                build._require_reproducible_artifacts(first, second)

    def test_ci_runs_only_the_discarded_unqualified_artifact_regression(self) -> None:
        workflow = (identity.REPOSITORY_ROOT / ".github/workflows/ci.yml").read_text(
            encoding="utf-8"
        )

        self.assertIn("timeout-minutes: 240", workflow)
        self.assertIn("python tools/release.py regression", workflow)
        self.assertNotIn("python tools/release.py all", workflow)
        self.assertNotIn("actions/upload-artifact", workflow)

    def test_checksum_validation_detects_artifact_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            wheel = directory / "branespace.whl"
            sdist = directory / "branespace.tar.gz"
            checksums = directory / "SHA256SUMS"
            wheel.write_bytes(b"wheel")
            sdist.write_bytes(b"sdist")
            archives.write_checksums(checksums, (sdist, wheel))
            artifacts = identity.ReleaseArtifacts(directory, wheel, sdist, checksums)

            archives.validate_checksums(artifacts)
            wheel.write_bytes(b"tampered")

            with self.assertRaisesRegex(release.ReleaseValidationError, "SHA256SUMS"):
                archives.validate_checksums(artifacts)

    @staticmethod
    def _write_example_lock(
        path: Path,
        *,
        digest: str = "a" * 64,
        url: str = (
            "https://files.pythonhosted.org/packages/example/example-1.0.0-py3-none-any.whl"
        ),
    ) -> None:
        path.write_text(
            "\n".join(
                (
                    'lock-version = "1.0"',
                    'created-by = "pip"',
                    "",
                    "[[packages]]",
                    'name = "example"',
                    'version = "1.0.0"',
                    "",
                    "[[packages.wheels]]",
                    'name = "example-1.0.0-py3-none-any.whl"',
                    f'url = "{url}"',
                    "",
                    "[packages.wheels.hashes]",
                    f'sha256 = "{digest}"',
                    "",
                )
            ),
            encoding="utf-8",
        )

    @staticmethod
    def _write_example_sdist(path: Path, *, mtime: int, uid: int) -> None:
        with tarfile.open(path, mode="w:gz") as archive:
            directory = tarfile.TarInfo("example-0.1.0")
            directory.type = tarfile.DIRTYPE
            directory.mode = 0o700
            directory.mtime = mtime
            directory.uid = uid
            directory.gid = uid
            archive.addfile(directory)

            contents = b"example\n"
            member = tarfile.TarInfo("example-0.1.0/example.txt")
            member.mode = 0o600
            member.mtime = mtime
            member.uid = uid
            member.gid = uid
            member.size = len(contents)
            archive.addfile(member, io.BytesIO(contents))

    @staticmethod
    def _wheel_record(payloads: dict[str, bytes], *, record_name: str) -> bytes:
        lines = []
        for name, contents in payloads.items():
            digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=")
            lines.append(f"{name},sha256={digest.decode('ascii')},{len(contents)}\n")
        lines.append(f"{record_name},,\n")
        return "".join(lines).encode("utf-8")

    @staticmethod
    def _blank_status_payload() -> dict[str, object]:
        return {
            "healthy": True,
            "checks": [
                {"name": name, "state": "pass", "detail": detail}
                for name, detail in identity.EXPECTED_BLANK_STATUS_CHECKS.items()
            ],
        }


if __name__ == "__main__":
    unittest.main()
