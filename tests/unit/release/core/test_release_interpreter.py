from __future__ import annotations

import hashlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path, PurePosixPath
from unittest.mock import Mock, call, patch

from tools.core_release import release
from tools.release_dependency_install import environment as install_environment
from tools.release_lock_creation.git_capture import ExactRepository
from tools.release_support import (
    archives,
    build,
    environment,
    external_tests,
    identity,
    non_live,
    smoke,
)
from tools.release_support.identity import REPOSITORY_ROOT, ReleaseValidationError


class ReleaseInterpreterAuthorityTests(unittest.TestCase):
    def test_qualified_release_command_rejects_an_ambient_interpreter(self) -> None:
        completed = _run_release("-B")

        self.assertEqual(completed.returncode, 2, completed.stderr)
        self.assertIn("requires an interpreter launched with -I -S -B", completed.stderr)

    def test_qualified_release_command_accepts_the_isolated_interpreter_boundary(self) -> None:
        completed = _run_release("-I", "-S", "-B")

        self.assertEqual(completed.returncode, 2, completed.stderr)
        self.assertNotIn("requires an interpreter launched with -I -S -B", completed.stderr)
        self.assertIn("release error:", completed.stderr)


class QualifiedReleaseCommandTests(unittest.TestCase):
    def test_external_suite_requires_a_standalone_checkout_or_its_exact_monorepo_project(self):
        canonical = external_tests._canonical_external_repository
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / ".git").mkdir()
            (root / "tests").mkdir()
            project = root / "agentic_engine"
            (project / "tests").mkdir(parents=True)
            self.assertEqual(canonical(root, role="agentic_engine"), root)
            self.assertEqual(canonical(project, role="agentic_engine"), project)
            with self.assertRaises(ReleaseValidationError):
                canonical(project, role="memory")
            with (
                patch.object(external_tests, "REPOSITORY_ROOT", root),
                self.assertRaises(ReleaseValidationError),
            ):
                canonical(project, role="agentic_engine")
            alias = root / "alias"
            alias.symlink_to(project, target_is_directory=True)
            with self.assertRaises(ReleaseValidationError):
                canonical(alias, role="agentic_engine")

    def test_external_suite_refuses_symlinked_git_and_test_directories(self):
        for name in (".git", "agentic_engine/.git", "agentic_engine/tests"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                project = root / "agentic_engine"
                (project / "tests").mkdir(parents=True)
                (root / ".git").mkdir()
                (root / "foreign").mkdir()
                target = root / name
                if target.exists():
                    target.rmdir()
                target.symlink_to(root / "foreign", target_is_directory=True)
                with self.assertRaises(ReleaseValidationError):
                    external_tests._canonical_external_repository(project, role="agentic_engine")

    def test_repository_owned_external_verifier_commands_and_environments(self) -> None:
        runtime_pin = "a" * 40
        repository = Path("/private/tmp/external-repository")
        openai_repository = Path("/private/tmp/openai-provider")
        ollama_repository = Path("/private/tmp/ollama-provider")
        qualified = Mock(
            python=Path("/qualified/python"),
            environment={
                "HOME": "/private/tmp/private-home",
                "PATH": "/usr/bin:/bin",
                "PYTHONDONTWRITEBYTECODE": "1",
                "BRANESPACE_CORE_COMMIT": "ambient",
                "BRANESPACE_CORE_ROOT": "/ambient/core",
                "BRANESPACE_REPO": "/ambient/repository",
                "BRANESPACE_OPENAI_PROVIDER_REPOSITORY": "/ambient/openai",
                "BRANESPACE_OLLAMA_PROVIDER_REPOSITORY": "/ambient/ollama",
                "BRANESPACE_CORE_CATALOG_ROOT": "/ambient/catalog",
                "PYTHONHOME": "/ambient/python-home",
                "PYTHONPATH": "/ambient/python-path",
                "HTTPS_PROXY": "https://secret-proxy.invalid",
                "OPENAI_API_KEY": "secret",
                "GIT_SSH_COMMAND": "unsafe",
            },
        )
        installed = Mock(python=Path("/installed/python"))
        catalog = Mock(root=Path("/private/tmp/exact-core-contract-catalog"))

        def canonical(path: Path, *, role: str) -> Path:
            if role == "agentic_engine":
                return repository
            return Path(path)

        with (
            patch.dict(
                os.environ,
                {external_tests.AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER_ENV: "5"},
                clear=True,
            ),
            patch.object(external_tests, "validate_release_inputs") as validate,
            patch.object(
                external_tests,
                "_canonical_external_repository",
                side_effect=canonical,
            ),
            patch.object(external_tests, "_require_repository_verifier"),
            patch.object(
                external_tests,
                "qualified_dev_environment",
                return_value=nullcontext(qualified),
            ),
            patch.object(
                external_tests,
                "qualified_artifact_dev_environment",
                return_value=nullcontext(installed),
            ),
            patch.object(
                external_tests,
                "_materialize_core_contract_catalog",
                return_value=catalog,
            ) as materialize,
            patch.object(external_tests, "run_command") as run,
            redirect_stderr(io.StringIO()) as progress,
        ):
            external_tests.run_agentic_engine_test_suite(
                runtime_pin=runtime_pin,
                dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
                artifact_directory=Path("/private/tmp/artifacts"),
                openai_provider_repository=openai_repository,
                ollama_provider_repository=ollama_repository,
            )

        self.assertEqual(
            validate.call_args_list,
            [call(runtime_pin=runtime_pin), call(runtime_pin=runtime_pin)],
        )
        materialize.assert_called_once()
        self.assertEqual(
            materialize.call_args.kwargs["specifications"],
            external_tests._AGENTIC_CORE_CONTRACTS,
        )
        commands = [item.args[0] for item in run.call_args_list]
        self.assertEqual(
            commands,
            [
                (
                    "/installed/python",
                    "-I",
                    "-B",
                    "scripts/verify.py",
                    "--core-commit",
                    runtime_pin,
                    "--openai-provider-repository",
                    str(openai_repository),
                    "--ollama-provider-repository",
                    str(ollama_repository),
                ),
                (
                    "/installed/python",
                    "-I",
                    "-B",
                    "scripts/verify.py",
                    "--installed-core",
                    "--core-contract-catalog",
                    str(catalog.root),
                    "--openai-provider-repository",
                    str(openai_repository),
                    "--ollama-provider-repository",
                    str(ollama_repository),
                ),
            ],
        )
        self.assertEqual(
            [item.kwargs["timeout_seconds"] for item in run.call_args_list],
            [3_300, 3_300],
        )
        self.assertEqual(
            sum(item.kwargs["timeout_seconds"] for item in run.call_args_list)
            + external_tests._REPOSITORY_VERIFIER_ENVELOPE_SECONDS,
            external_tests._REPOSITORY_VERIFIER_GATE_TIMEOUT_SECONDS,
        )
        for call_item in run.call_args_list:
            self.assertEqual(call_item.kwargs["cwd"], repository)
            self.assertEqual(call_item.kwargs["child_umask"], 0o077)
            self.assertTrue(call_item.kwargs["stream_output"])
            child = call_item.kwargs["environment"]
            self.assertEqual(child["PATH"], "/usr/bin:/bin")
            self.assertEqual(
                child[external_tests.AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER_ENV],
                "5",
            )
            for forbidden in (
                "BRANESPACE_CORE_COMMIT",
                "BRANESPACE_CORE_ROOT",
                "BRANESPACE_OPENAI_PROVIDER_REPOSITORY",
                "BRANESPACE_OLLAMA_PROVIDER_REPOSITORY",
                "BRANESPACE_CORE_CATALOG_ROOT",
                "PYTHONHOME",
                "PYTHONPATH",
                "HTTPS_PROXY",
                "OPENAI_API_KEY",
                "GIT_SSH_COMMAND",
            ):
                self.assertNotIn(forbidden, child)
        self.assertEqual(
            run.call_args_list[0].kwargs["environment"]["BRANESPACE_REPO"],
            str(REPOSITORY_ROOT.resolve(strict=True)),
        )
        self.assertNotIn(
            "BRANESPACE_REPO",
            run.call_args_list[1].kwargs["environment"],
        )
        self.assertEqual(
            progress.getvalue().splitlines(),
            [
                "branespace-release-external-phase-v1 phase=source_verifier state=start",
                "branespace-release-external-phase-v1 phase=source_verifier state=passed",
                "branespace-release-external-phase-v1 phase=installed_verifier state=start",
                "branespace-release-external-phase-v1 phase=installed_verifier state=passed",
            ],
        )
        self.assertGreaterEqual(qualified.require_current.call_count, 5)
        self.assertEqual(installed.require_current.call_count, 4)
        self.assertEqual(catalog.require_current.call_count, 4)

    def test_macos_verifier_uses_only_installed_core_and_exact_catalog_env(self) -> None:
        runtime_pin = "a" * 40
        repository = Path("/private/tmp/macos-computer")
        qualified = Mock(
            python=Path("/qualified/python"),
            environment={
                "HOME": "/private/tmp/private-home",
                "PATH": "/usr/bin:/bin",
                "PYTHONDONTWRITEBYTECODE": "1",
                "BRANESPACE_REPO": "/ambient/core",
                "PYTHONPATH": "/ambient/source",
                "HTTP_PROXY": "http://secret-proxy.invalid",
            },
        )
        installed = Mock(python=Path("/installed/python"))
        catalog = Mock(root=Path("/private/tmp/computer-contract-catalog"))
        with (
            patch.object(external_tests, "validate_release_inputs"),
            patch.object(
                external_tests,
                "_canonical_external_repository",
                return_value=repository,
            ),
            patch.object(external_tests, "_require_repository_verifier"),
            patch.object(
                external_tests,
                "qualified_dev_environment",
                return_value=nullcontext(qualified),
            ),
            patch.object(
                external_tests,
                "qualified_artifact_dev_environment",
                return_value=nullcontext(installed),
            ),
            patch.object(
                external_tests,
                "_materialize_core_contract_catalog",
                return_value=catalog,
            ) as materialize,
            patch.object(external_tests, "run_command") as run,
        ):
            external_tests.run_macos_computer_test_suite(
                runtime_pin=runtime_pin,
                dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
                artifact_directory=Path("/private/tmp/artifacts"),
            )

        materialize.assert_called_once()
        self.assertEqual(
            materialize.call_args.kwargs["specifications"],
            external_tests._MACOS_CORE_CONTRACTS,
        )
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs["timeout_seconds"], 6_600)
        self.assertEqual(
            run.call_args.kwargs["timeout_seconds"]
            + external_tests._REPOSITORY_VERIFIER_ENVELOPE_SECONDS,
            external_tests._REPOSITORY_VERIFIER_GATE_TIMEOUT_SECONDS,
        )
        self.assertEqual(
            run.call_args.args[0],
            (
                "/installed/python",
                "-I",
                "-B",
                "scripts/verify.py",
                "--installed-core",
            ),
        )
        child = run.call_args.kwargs["environment"]
        self.assertEqual(
            child[external_tests.MACOS_CORE_CATALOG_ROOT_ENV],
            str(catalog.root),
        )
        self.assertNotIn("BRANESPACE_REPO", child)
        self.assertNotIn("PYTHONPATH", child)
        self.assertNotIn("HTTP_PROXY", child)

    def test_contract_catalog_is_exact_private_and_rejects_physical_drift(self) -> None:
        specifications = external_tests._AGENTIC_CORE_CONTRACTS
        source_by_path = {
            specification.source: (REPOSITORY_ROOT / specification.source).read_bytes()
            for specification in specifications
        }

        def pinned(repository: ExactRepository, relative: PurePosixPath) -> Mock:
            self.assertEqual(repository.commit, "a" * 40)
            self.assertEqual(repository.root, REPOSITORY_ROOT.resolve(strict=True))
            return Mock(contents=source_by_path[relative], executable=False)

        with (
            tempfile.TemporaryDirectory() as temporary,
            self.assertRaisesRegex(ReleaseValidationError, "specification is invalid"),
        ):
            external_tests._materialize_core_contract_catalog(
                Path(temporary).resolve() / "catalog",
                runtime_pin="a" * 40,
                specifications=tuple(reversed(specifications)),
            )

        macos_specifications = external_tests._MACOS_CORE_CONTRACTS
        macos_source = {
            specification.source: (REPOSITORY_ROOT / specification.source).read_bytes()
            for specification in macos_specifications
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / "catalog"
            with patch.object(
                external_tests,
                "read_pinned_file",
                side_effect=lambda _repository, relative: Mock(
                    contents=macos_source[relative],
                    executable=False,
                ),
            ):
                macos_catalog = external_tests._materialize_core_contract_catalog(
                    root,
                    runtime_pin="a" * 40,
                    specifications=macos_specifications,
                )
            self.assertEqual(
                {path.relative_to(root).as_posix() for path in root.rglob("*")},
                {
                    "core.computer_resources",
                    "core.computer_resources/plugin.json",
                },
            )
            macos_catalog.require_current()

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / "catalog"
            with patch.object(external_tests, "read_pinned_file", side_effect=pinned):
                catalog = external_tests._materialize_core_contract_catalog(
                    root,
                    runtime_pin="a" * 40,
                    specifications=specifications,
                )
            self.assertEqual(
                {path.relative_to(root).as_posix() for path in root.rglob("*")},
                {
                    "core.models",
                    "core.models/plugin.json",
                    "core.agent_runtime",
                    "core.agent_runtime/plugin.json",
                    "core.tools",
                    "core.tools/plugin.json",
                    "core.context_assembly",
                    "core.context_assembly/plugin.json",
                },
            )
            self.assertEqual(root.stat().st_mode & 0o777, 0o700)
            for specification in specifications:
                directory = root / specification.directory
                manifest = directory / "plugin.json"
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
                self.assertEqual(manifest.stat().st_mode & 0o777, 0o600)
                self.assertEqual(manifest.read_bytes(), source_by_path[specification.source])
            catalog.require_current()
            (root / "extra.json").write_bytes(b"{}\n")
            with self.assertRaisesRegex(ReleaseValidationError, "inventory changed"):
                catalog.require_current()

        tamper_cases = ("bytes", "mode", "missing", "symlink")
        for tamper in tamper_cases:
            with self.subTest(tamper=tamper), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve() / "catalog"
                with patch.object(external_tests, "read_pinned_file", side_effect=pinned):
                    catalog = external_tests._materialize_core_contract_catalog(
                        root,
                        runtime_pin="a" * 40,
                        specifications=specifications,
                    )
                target = root / "core.models" / "plugin.json"
                if tamper == "bytes":
                    target.write_bytes(b"{}\n")
                    target.chmod(0o600)
                elif tamper == "mode":
                    target.chmod(0o644)
                else:
                    target.unlink()
                    if tamper == "symlink":
                        target.symlink_to(root / "core.agent_runtime" / "plugin.json")
                with self.assertRaisesRegex(ReleaseValidationError, "catalog .* changed"):
                    catalog.require_current()

        with (
            patch.dict(
                os.environ,
                {external_tests.AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER_ENV: "4"},
                clear=True,
            ),
            self.assertRaisesRegex(ReleaseValidationError, "multiplier is invalid"),
        ):
            external_tests._agentic_engine_timeout_multiplier()

    def test_dev_environment_reuses_one_wheelhouse_snapshot(self) -> None:
        wheelhouse = Mock()
        qualified = environment.QualifiedDevEnvironment(
            python=Path("/qualified/python"),
            environment={},
            dependency_wheelhouse=Path("/qualified/wheels"),
            dependency_lock_bytes=b"lock\n",
            wheelhouse_snapshot=wheelhouse,
        )
        with (
            patch.object(environment, "_dependency_lock_bytes", return_value=b"lock\n"),
            patch.object(
                environment,
                "authenticate_python",
                return_value=qualified.python,
            ) as authenticate,
        ):
            qualified.require_current()

        self.assertIs(authenticate.call_args.kwargs["locked_wheelhouse"], wheelhouse)
        with (
            patch.object(environment, "_dependency_lock_bytes", return_value=b"changed\n"),
            self.assertRaisesRegex(release.ReleaseValidationError, "lock changed"),
        ):
            qualified.require_current()

    def test_non_live_runs_exact_inventory_fast_and_extended_argv(self) -> None:
        runtime_pin = "a" * 40
        private_home = Path("/private/tmp/qualified-non-live-home")
        qualified_environment = {
            "HOME": str(private_home),
            "LANG": "C",
            "LC_ALL": "C",
            "PATH": "/usr/bin:/bin",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHASHSEED": "0",
            "PYTHONNOUSERSITE": "1",
            "RUFF_NO_CACHE": "1",
            "TMPDIR": str(private_home / "tmp"),
            "XDG_CACHE_HOME": str(private_home / ".cache"),
            "XDG_CONFIG_HOME": str(private_home / ".config"),
            "XDG_DATA_HOME": str(private_home / ".local/share"),
            "GIT_CONFIG_COUNT": "5",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "OPENAI_API_KEY": "must-not-cross-test-boundary",
            "PYTHONPATH": "/private/tmp/ambient-source",
            "VIRTUAL_ENV": "/private/tmp/ambient-venv",
            "BRANESPACE_RUN_LIVE_TESTS": "1",
        }
        qualified = Mock(python=Path(sys.executable), environment=qualified_environment)
        installed = Mock(python=Path("/qualified/artifact-dev/bin/python"))
        events: list[str] = []
        qualified.require_current.side_effect = lambda: events.append("qualified")
        installed.require_current.side_effect = lambda: events.append("installed")
        with (
            patch.object(non_live, "validate_release_inputs") as validate,
            patch.object(non_live, "run_command") as run,
            patch.object(non_live, "qualified_dev_environment") as release_environment,
            patch.object(
                non_live,
                "qualified_artifact_dev_environment",
            ) as artifact_environment,
        ):
            release_environment.return_value.__enter__.return_value = qualified
            artifact_environment.return_value.__enter__.return_value = installed
            run.side_effect = lambda *_args, **_kwargs: events.append("run")
            with redirect_stderr(io.StringIO()) as progress:
                non_live.run_non_live_release_tests(
                    runtime_pin=runtime_pin,
                    dependency_wheelhouse=Path("/tmp/wheels"),
                    artifact_directory=Path("/tmp/artifacts"),
                )

        self.assertEqual(
            [item.args[0] for item in run.call_args_list],
            [
                (str(installed.python), "-B", "tools/repository/test_tiers.py", "validate"),
                (
                    str(installed.python),
                    "-B",
                    "tools/repository/test_tiers.py",
                    "run",
                    "fast",
                    "-v",
                    "--parallel",
                ),
                (
                    str(installed.python),
                    "-B",
                    "tools/repository/test_tiers.py",
                    "run",
                    "extended",
                    "-v",
                    "--parallel",
                ),
            ],
        )
        expected_environment = {
            key: qualified_environment[key]
            for key in (
                "HOME",
                "LANG",
                "LC_ALL",
                "PATH",
                "PIP_DISABLE_PIP_VERSION_CHECK",
                "PYTHONDONTWRITEBYTECODE",
                "PYTHONHASHSEED",
                "PYTHONNOUSERSITE",
                "RUFF_NO_CACHE",
                "TMPDIR",
                "XDG_CACHE_HOME",
                "XDG_CONFIG_HOME",
                "XDG_DATA_HOME",
            )
        }
        self.assertEqual(
            [item.kwargs["environment"] for item in run.call_args_list],
            [expected_environment] * 3,
        )
        self.assertEqual(
            [item.kwargs["child_umask"] for item in run.call_args_list],
            [0o022] * 3,
        )
        phase_timeouts = [item.kwargs["timeout_seconds"] for item in run.call_args_list]
        self.assertEqual(phase_timeouts, [900, 1800, 18000])
        self.assertEqual(
            sum(phase_timeouts) + non_live.AGGREGATE_ENVELOPE_SECONDS,
            non_live.CORE_NON_LIVE_GATE_TIMEOUT_SECONDS,
        )
        self.assertEqual(
            [item.kwargs["stream_output"] for item in run.call_args_list],
            [True] * 3,
        )
        self.assertEqual(
            progress.getvalue().splitlines(),
            [
                "branespace-release-phase-v1 phase=inventory state=start timeout_seconds=900",
                "branespace-release-phase-v1 phase=inventory state=passed",
                "branespace-release-phase-v1 phase=fast state=start timeout_seconds=1800",
                "branespace-release-phase-v1 phase=fast state=passed",
                "branespace-release-phase-v1 phase=extended state=start timeout_seconds=18000",
                "branespace-release-phase-v1 phase=extended state=passed",
            ],
        )
        self.assertNotIn("GIT_NO_REPLACE_OBJECTS", expected_environment)
        self.assertNotIn("OPENAI_API_KEY", expected_environment)
        self.assertNotIn("PYTHONPATH", expected_environment)
        self.assertNotIn("VIRTUAL_ENV", expected_environment)
        self.assertNotIn("BRANESPACE_RUN_LIVE_TESTS", expected_environment)
        self.assertEqual(
            validate.call_args_list,
            [call(runtime_pin=runtime_pin), call(runtime_pin=runtime_pin)],
        )
        self.assertEqual(qualified.require_current.call_count, 6)
        self.assertEqual(installed.require_current.call_count, 6)
        self.assertEqual(
            events,
            [
                "qualified",
                "installed",
                "run",
                "installed",
                "qualified",
                "qualified",
                "installed",
                "run",
                "installed",
                "qualified",
                "qualified",
                "installed",
                "run",
                "installed",
                "qualified",
            ],
        )

        cases = (
            (ReleaseValidationError("release build command timed out"), "timeout"),
            (ReleaseValidationError("command failed with 7: PRIVATE-ARGV"), "nonzero"),
            (
                ReleaseValidationError("release build command stdout exceeded its bound"),
                "output_limit",
            ),
            (ReleaseValidationError("release build command left a descendant process"), "custody"),
            (ReleaseValidationError("PRIVATE-RUNNER-DETAIL"), "runner"),
            (KeyboardInterrupt("PRIVATE-INTERRUPTION"), "interrupted"),
        )

        for failure, expected in cases:
            with self.subTest(failure=type(failure).__name__, expected=expected):
                self.assertEqual(non_live._phase_failure_classification(failure), expected)

    def test_build_uses_runtime_snapshot_and_rechecks_before_publish(self) -> None:
        runtime_pin = "a" * 40
        snapshot = {"pyproject.toml": b"exact committed bytes"}
        expected = Mock()
        with (
            patch.object(build, "validate_release_inputs") as validate,
            patch.object(
                build,
                "release_source_payloads_from_git",
                return_value=snapshot,
            ) as load_snapshot,
            patch.object(build, "qualified_dev_environment") as release_environment,
            patch.object(build, "_build_artifacts", return_value=expected) as build_artifacts,
        ):
            release_environment.return_value.__enter__.return_value = Mock()
            found = build.build_release_artifacts(
                Path("/tmp/branespace-release-fixture"),
                runtime_pin=runtime_pin,
                build_profile=identity.BuildProfile.HOTFIX_5,
                dependency_wheelhouse=Path("/tmp/wheels"),
            )
            build_artifacts.call_args.kwargs["before_publish"]()

        self.assertIs(found, expected)
        load_snapshot.assert_called_once_with(runtime_pin)
        self.assertEqual(
            validate.call_args_list,
            [call(runtime_pin=runtime_pin, build_profile=identity.BuildProfile.HOTFIX_5)] * 2,
        )
        self.assertIs(build_artifacts.call_args.kwargs["source_payloads"], snapshot)

    def test_qualified_builder_uses_isolated_exact_python(self) -> None:
        qualified = Mock(
            python=Path("/qualified/venv/bin/python"),
            environment={"PATH": "/usr/bin:/bin"},
        )
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary) / "work"
            with (
                patch.object(
                    build,
                    "stage_release_source",
                    side_effect=lambda path, **kwargs: path.mkdir(),
                ),
                patch.object(build, "run_command") as run,
                patch.object(build, "_select_and_validate_artifacts", return_value=Mock()),
            ):
                build._build_artifact_set(work, source_payloads={}, qualified=qualified)

        self.assertEqual(
            run.call_args.args[0][:4],
            ("/qualified/venv/bin/python", "-I", "-B", "-c"),
        )
        self.assertIn("os.umask(0o022)", run.call_args.args[0][4])
        self.assertEqual(run.call_args.args[0][5], "--no-isolation")
        self.assertEqual(qualified.require_current.call_count, 2)
        self._assert_staged_source_and_artifact_digests_ignore_parent_umask()

    def _assert_staged_source_and_artifact_digests_ignore_parent_umask(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            invalid_destination = Path(temporary) / "invalid"
            with self.assertRaisesRegex(
                release.ReleaseValidationError,
                "unsafe release source path",
            ):
                archives.stage_release_source(
                    invalid_destination,
                    source_payloads={"branespace/invalid\0.py": b""},
                )
            self.assertFalse(invalid_destination.exists())

        payloads = {
            "README.md": b"readme\n",
            "branespace/__init__.py": b"VERSION = 'test'\n",
            "branespace/nested/module.py": b"VALUE = 1\n",
            "pyproject.toml": b"[build-system]\n",
        }
        mode_inventories: list[dict[str, int]] = []
        artifact_digests: list[tuple[str, str]] = []

        def synthetic_builder(arguments: tuple[str, ...], **_kwargs: object) -> None:
            source = Path(arguments[-1])
            output = Path(arguments[arguments.index("--outdir") + 1])
            paths = (source, *sorted(source.rglob("*"), key=lambda path: path.as_posix()))
            modes = {
                "." if path == source else path.relative_to(source).as_posix(): (
                    path.stat().st_mode & 0o777
                )
                for path in paths
            }
            mode_inventories.append(modes)
            identity = b"\0".join(
                (
                    relative.encode("utf-8")
                    + b":"
                    + f"{modes[relative]:04o}".encode("ascii")
                    + b":"
                    + (
                        b"directory"
                        if (source / relative).is_dir() or relative == "."
                        else (source / relative).read_bytes()
                    )
                )
                for relative in sorted(modes)
            )
            digest = hashlib.sha256(identity).digest()
            (output / "core.whl").write_bytes(b"wheel:" + digest)
            (output / "core.tar.gz").write_bytes(b"sdist:" + digest)

        def select_artifacts(directory: Path, **_kwargs: object) -> tuple[Path, Path]:
            return directory / "core.whl", directory / "core.tar.gz"

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for label, mask in (("permissive", 0o022), ("restrictive", 0o077)):
                previous = os.umask(mask)
                try:
                    with (
                        patch.object(build, "run_command", side_effect=synthetic_builder),
                        patch.object(
                            build,
                            "_select_and_validate_artifacts",
                            side_effect=select_artifacts,
                        ),
                    ):
                        artifacts = build._build_artifact_set(
                            root / label,
                            source_payloads=payloads,
                        )
                finally:
                    os.umask(previous)
                artifact_digests.append(
                    tuple(hashlib.sha256(path.read_bytes()).hexdigest() for path in artifacts)
                )

        self.assertEqual(mode_inventories[0], mode_inventories[1])
        self.assertEqual(
            mode_inventories[0],
            {
                ".": 0o755,
                "README.md": 0o644,
                "branespace": 0o755,
                "branespace/__init__.py": 0o644,
                "branespace/nested": 0o755,
                "branespace/nested/module.py": 0o644,
                "pyproject.toml": 0o644,
            },
        )
        self.assertEqual(artifact_digests[0], artifact_digests[1])

        real_payloads = build.release_source_payloads()
        real_digests: list[tuple[str, str]] = []
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for label, mask in (("permissive", 0o022), ("restrictive", 0o077)):
                previous = os.umask(mask)
                try:
                    with redirect_stdout(io.StringIO()):
                        artifacts = build._build_artifact_set(
                            root / label,
                            source_payloads=real_payloads,
                        )
                finally:
                    os.umask(previous)
                real_digests.append(
                    tuple(hashlib.sha256(path.read_bytes()).hexdigest() for path in artifacts)
                )
        self.assertEqual(real_digests[0], real_digests[1])

    def test_build_rejects_output_inside_runtime_r(self) -> None:
        with (
            patch.object(build, "validate_release_inputs"),
            self.assertRaisesRegex(
                release.ReleaseValidationError,
                "outside the runtime repository",
            ),
        ):
            build.build_release_artifacts(
                identity.REPOSITORY_ROOT / "dist/qualified",
                runtime_pin="a" * 40,
                dependency_wheelhouse=Path("/tmp/wheels"),
            )

    def test_artifact_publication_normalizes_every_file_to_private_mode(self) -> None:
        def build_set(work: Path, **_kwargs: object) -> tuple[Path, Path]:
            work.mkdir(parents=True)
            wheel = work / f"branespace-{release.CORE_VERSION}-py3-none-any.whl"
            sdist = work / f"branespace-{release.CORE_VERSION}.tar.gz"
            wheel.write_bytes(b"wheel")
            sdist.write_bytes(b"sdist")
            wheel.chmod(0o644)
            sdist.chmod(0o644)
            return wheel, sdist

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary).resolve() / "artifacts"
            with (
                patch.object(build, "_validate_build_environment"),
                patch.object(build, "_build_artifact_set", side_effect=build_set),
                patch.object(build, "_require_reproducible_artifacts"),
                patch.object(build, "_validate_artifact_output"),
            ):
                artifacts = build._build_artifacts(output, source_payloads={})

            for path in (artifacts.wheel, artifacts.sdist, artifacts.checksums):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_smoke_rejects_artifacts_inside_runtime_r(self) -> None:
        directory = identity.REPOSITORY_ROOT / "dist/qualified"
        artifacts = identity.ReleaseArtifacts(
            directory,
            directory / "core.whl",
            directory / "core.tar.gz",
            directory / "SHA256SUMS",
        )
        with (
            patch.object(smoke, "validate_release_inputs"),
            self.assertRaisesRegex(
                release.ReleaseValidationError,
                "outside the runtime repository",
            ),
        ):
            smoke.smoke_fresh_install(
                artifacts,
                runtime_pin="a" * 40,
                dependency_wheelhouse=Path("/tmp/wheels"),
            )

    def test_qualified_smoke_uses_the_offline_server_installer(self) -> None:
        runtime_pin = "a" * 40
        artifacts = identity.ReleaseArtifacts(
            Path("/private/tmp/artifacts"),
            Path("/private/tmp/artifacts/core.whl"),
            Path("/private/tmp/artifacts/core.tar.gz"),
            Path("/private/tmp/artifacts/SHA256SUMS"),
        )
        qualified = Mock(
            python=Path("/private/tmp/dev/bin/python"),
            environment={"PATH": "/usr/bin:/bin"},
        )
        with (
            patch.object(smoke, "validate_release_inputs"),
            patch.object(
                smoke,
                "release_source_payloads_from_git",
                return_value={"branespace/__init__.py": b"exact"},
            ),
            patch.object(smoke, "_validate_smoke_artifacts") as validate_artifacts,
            patch.object(smoke, "qualified_dev_environment") as release_environment,
            patch.object(smoke, "_create_without_pip_environment") as create_environment,
            patch.object(smoke, "qualified_server_smoke_environment") as install,
            patch.object(smoke, "_exercise_qualified_install") as exercise,
        ):
            release_environment.return_value.__enter__.return_value = qualified
            install.return_value.__enter__.side_effect = lambda: install.call_args.kwargs["python"]
            smoke.smoke_fresh_install(
                artifacts,
                runtime_pin=runtime_pin,
                build_profile=identity.BuildProfile.HOTFIX_5,
                dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
            )

        self.assertEqual(validate_artifacts.call_count, 2)
        created = create_environment.call_args.args[0]
        self.assertEqual(created.name, "venv")
        install.assert_called_once_with(
            runtime_pin=runtime_pin,
            build_profile=identity.BuildProfile.HOTFIX_5,
            dependency_wheelhouse=Path("/private/tmp/wheelhouse"),
            artifact_directory=artifacts.directory,
            python=created / "bin/python",
        )
        self.assertEqual(exercise.call_args.kwargs["python"], created / "bin/python")

    def test_qualified_smoke_creates_a_without_pip_private_environment(self) -> None:
        qualified = Mock(
            python=Path("/private/tmp/dev/bin/python"),
            environment={"PATH": "/usr/bin:/bin"},
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            target = root / "venv"
            base_python = Path("/qualified/base/python3.14")
            with (
                patch.object(
                    smoke,
                    "qualified_base_executable",
                    return_value=base_python,
                ) as base,
                patch.object(smoke, "run_command") as run,
            ):
                smoke._create_without_pip_environment(
                    target,
                    cwd=root,
                    qualified=qualified,
                )

        arguments = run.call_args.args[0]
        self.assertEqual(arguments[:5], (str(base_python), "-I", "-S", "-B", "-c"))
        self.assertIn("os.umask(0o077)", arguments[5])
        self.assertIn("--without-pip", arguments[5])
        self.assertEqual(arguments[6], str(target))
        self.assertEqual(qualified.require_current.call_count, 2)
        self.assertEqual(base.call_count, 2)

    def test_pristine_environment_rejects_a_dev_launcher_creation_record(self) -> None:
        candidate = Path("/private/tmp/server-venv")
        reference = Path("/private/tmp/reference/server-venv")
        identity_value = (1, 2, 0o100600, 3, 4, 1, 100, 5, 6, 0)
        candidate_entry = install_environment._Entry(
            "pyvenv.cfg",
            "file",
            identity_value,
            (
                f"command = /private/tmp/dev-venv/bin/python -m venv --without-pip {candidate}\n"
            ).encode(),
            (),
        )
        reference_entry = install_environment._Entry(
            "pyvenv.cfg",
            "file",
            identity_value,
            (
                "command = /Library/Frameworks/Python.framework/Versions/3.14/bin/"
                f"python3.14 -m venv --without-pip {reference}\n"
            ).encode(),
            (),
        )

        with self.assertRaisesRegex(release.ReleaseValidationError, "bytes are not pristine"):
            install_environment._compare_fresh_entries(
                (candidate_entry,),
                (reference_entry,),
                prefix=candidate,
                reference=reference,
            )


def _run_release(*interpreter_flags: str) -> subprocess.CompletedProcess[str]:
    environment = {
        "LANG": "C",
        "LC_ALL": "C",
        "PATH": "/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": "/tmp",
    }
    return subprocess.run(
        (
            sys.executable,
            *interpreter_flags,
            "tools/core_release/release.py",
            "validate",
            "--runtime-pin",
            "a" * 40,
        ),
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


if __name__ == "__main__":
    unittest.main()
