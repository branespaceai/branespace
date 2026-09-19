from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from contextlib import ExitStack, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from tests.support.release.diagnostics import (
    assert_bytecode_disabled,
    assert_descendant_streaming_and_nested_diagnostics,
    assert_nonzero_timeout_diagnostics,
    assert_stalled_popen_deadlines,
)
from tools.compatibility.compatibility_lock import canonical_json_bytes
from tools.release_foundation import process as foundation_process
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_bytes
from tools.release_foundation.python_environment import LockedWheel
from tools.release_gate_runner import execution, publication
from tools.release_gate_runner import gates as release_gates
from tools.release_gate_runner.coordinates import (
    MAX_DIRECT_GATE_TIMEOUT_SECONDS,
    InputSnapshot,
    RolePaths,
    digest,
    load_input_snapshot,
    procedure_timeout,
    render_command,
)
from tools.release_gate_runner.execution import (
    authenticate_python,
    private_gate_home,
    sanitized_environment,
)
from tools.release_gate_runner.gates import run_direct_acceptance_gate
from tools.release_gate_runner.publication import (
    FinalInventory,
    direct_evidence_bytes,
    load_final_inventory,
    open_private_evidence_directory,
    pending_name_for,
    publish_record,
    recover_existing_record,
    target_name_for,
)
from tools.release_support.identity import DEV_LOCK_SHA256, DEV_LOCKED_VERSIONS
from tools.repository.repository_paths import REPOSITORY_ROOT

PIN = "a" * 40
OTHER_PINS = (
    "b" * 40,
    "c" * 40,
    "d" * 40,
    "e" * 40,
    "f" * 40,
    "1" * 40,
    "2" * 40,
)
GATE_ID = "adr_corpus"
ARTIFACT_GATE_ID = "artifact_install_smoke"
FINAL_GATE_ID = "pre_closeout_clean_source_worktrees"


class DirectGateRunnerTests(unittest.TestCase):
    def test_success_derives_canonical_evidence_and_closes_private_resources(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _RunnerFixture(Path(temporary), gate_id=GATE_ID)
            observed: dict[str, object] = {}

            def run(arguments: object, **kwargs: object) -> None:
                observed["arguments"] = arguments
                observed.update(kwargs)

            with _patched_runner(fixture.snapshot, run_process=run):
                output = run_direct_acceptance_gate(**fixture.arguments)

            value = json.loads(output.read_bytes())
            self.assertEqual(output, fixture.evidence / f"{GATE_ID}.json")
            self.assertEqual(value["result"], "passed")
            self.assertEqual(value["exit_code"], 0)
            self.assertEqual(value["required_checks_run"], 1)
            self.assertEqual(value["required_checks_passed"], 1)
            self.assertEqual(
                value["generic_details"],
                {
                    "schema_id": "branespace.release_generic_gate_details.v1",
                    "procedure_id": f"branespace.release.gate.{GATE_ID}.v1",
                    "derivation": "direct",
                },
            )
            self.assertNotIn("command", value)
            environment = observed["environment"]
            self.assertEqual(environment["PATH"], "/usr/bin:/bin")
            self.assertEqual(environment["PYTHONDONTWRITEBYTECODE"], "1")
            self.assertNotIn("BRANESPACE_CORE_ROOT", environment)
            self.assertNotIn("BRANESPACE_REPO", environment)
            self.assertNotIn("OPENAI_API_KEY", environment)
            self.assertFalse(Path(environment["HOME"]).exists())
            self.assertEqual(observed["diagnostics"].root, fixture.diagnostics)
            self.assertEqual(set(path.name for path in fixture.evidence.iterdir()), {output.name})
            self.assertNotIn("diagnostic", json.dumps(value))

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _RunnerFixture(Path(temporary), gate_id=GATE_ID)
            recovered = fixture.evidence / f"{GATE_ID}.json"
            run = Mock()
            with (
                _patched_runner(fixture.snapshot, run_process=run),
                patch(
                    "tools.release_gate_runner.gates.recover_existing_record",
                    return_value=recovered,
                ),
            ):
                output = run_direct_acceptance_gate(**fixture.arguments)
            self.assertEqual(output, recovered)
            run.assert_not_called()
            self.assertEqual(list(fixture.diagnostics.iterdir()), [])

    def test_failure_and_interruption_close_descriptor_without_masking(self) -> None:
        for failure in (
            ReleaseValidationError("gate failed"),
            KeyboardInterrupt("operator interrupted"),
        ):
            with (
                self.subTest(failure=type(failure).__name__),
                tempfile.TemporaryDirectory() as temp,
            ):
                fixture = _RunnerFixture(Path(temp), gate_id=GATE_ID)
                with (
                    _patched_runner(fixture.snapshot, run_process=Mock(side_effect=failure)),
                    self.assertRaises(type(failure)),
                ):
                    run_direct_acceptance_gate(**fixture.arguments)
                self.assertEqual(list(fixture.evidence.iterdir()), [])

    def test_repository_owned_verifier_gate_environment_suppresses_core_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _RunnerFixture(
                Path(temporary),
                gate_id="agentic_engine_test_suite",
                working_role="agentic_engine",
            )
            observed: dict[str, str] = {}

            def run(arguments: object, **kwargs: object) -> None:
                del arguments
                observed.update(kwargs["environment"])

            with (
                patch.dict(
                    os.environ,
                    {
                        "BRANESPACE_CORE_ROOT": "/ambient/core",
                        "BRANESPACE_REPO": "/ambient/repository",
                    },
                ),
                patch(
                    "tools.release_gate_runner.gates.request_loopback_json",
                    return_value=Mock(value={"models": [{"name": "PRIVATE-MODEL"}]}),
                ),
                patch("sys.stderr", new_callable=io.StringIO) as warning,
                _patched_runner(fixture.snapshot, run_process=run),
            ):
                run_direct_acceptance_gate(**fixture.arguments)

            self.assertNotIn("BRANESPACE_CORE_ROOT", observed)
            self.assertNotIn("BRANESPACE_REPO", observed)
            self.assertEqual(
                observed["BRANESPACE_AGENTIC_ENGINE_TEST_TIMEOUT_MULTIPLIER"],
                "5",
            )
            self.assertIn("fixed 5x", warning.getvalue())
            self.assertNotIn("PRIVATE-MODEL", warning.getvalue())
            quiet_environment: dict[str, str] = {}
            with (
                patch.object(
                    release_gates,
                    "request_loopback_json",
                    return_value=Mock(value={"models": []}),
                ),
                patch("sys.stderr", new_callable=io.StringIO) as quiet_warning,
            ):
                release_gates._apply_agentic_engine_contention_policy(
                    gate_id="agentic_engine_test_suite",
                    lock={"ollama": {"base_url": "http://127.0.0.1:11434"}},
                    environment=quiet_environment,
                )
            self.assertEqual(quiet_environment, {})
            self.assertEqual(quiet_warning.getvalue(), "")

            roles = RolePaths(
                core_runtime=REPOSITORY_ROOT.resolve(strict=True),
                ollama_provider=Path("/locked/ollama"),
                openai_provider=Path("/locked/openai"),
                public_text_link_filter=Path("/locked/public-text"),
                spatial_local_lexical=Path("/locked/spatial"),
                agentic_engine=Path("/locked/agentic"),
                memory=Path("/locked/memory"),
                macos_computer=Path("/locked/computer"),
            )
            self.assertEqual(
                roles.pinned_roles(
                    gate_id="agentic_engine_test_suite",
                    working_role="agentic_engine",
                    final_gate=False,
                ),
                (
                    "core_runtime",
                    "agentic_engine",
                    "openai_provider",
                    "ollama_provider",
                ),
            )
            ambient = {
                "PATH": "/usr/bin:/bin",
                "BRANESPACE_CORE_COMMIT": "ambient",
                "BRANESPACE_CORE_ROOT": "/ambient/core",
                "BRANESPACE_REPO": "/ambient/repository",
                "PYTHONHOME": "/ambient/python-home",
                "PYTHONPATH": "/ambient/python-path",
            }
            for gate_id, working_role in (
                ("agentic_engine_test_suite", "agentic_engine"),
                ("macos_computer_test_suite", "macos_computer"),
                ("memory_test_suite", "memory"),
            ):
                with self.subTest(gate_id=gate_id):
                    child = release_gates._gate_process_environment(
                        ambient,
                        gate_id=gate_id,
                        roles=roles,
                        working_role=working_role,
                    )
                    self.assertEqual(child, {"PATH": "/usr/bin:/bin"})
            ordinary = release_gates._gate_process_environment(
                ambient,
                gate_id="ordinary_external_suite",
                roles=roles,
                working_role="memory",
            )
            exact_core = str(roles.core_runtime)
            self.assertEqual(ordinary["BRANESPACE_CORE_ROOT"], exact_core)
            self.assertEqual(ordinary["BRANESPACE_REPO"], exact_core)

    def test_repository_owned_verifier_gates_use_installed_core_and_keep_pins_current(
        self,
    ) -> None:
        cases = (
            (
                "ollama_provider_test_suite",
                "ollama_provider",
                "ollama_provider_repository",
                OTHER_PINS[0],
            ),
            (
                "openai_provider_test_suite",
                "openai_provider",
                "openai_provider_repository",
                OTHER_PINS[1],
            ),
            (
                "memory_test_suite",
                "memory",
                "memory_repository",
                OTHER_PINS[4],
            ),
        )
        for gate_id, role, repository_argument, expected_pin in cases:
            with self.subTest(gate_id=gate_id), tempfile.TemporaryDirectory() as temporary:
                fixture = _RunnerFixture(
                    Path(temporary),
                    gate_id=gate_id,
                    working_role=role,
                )
                artifacts = fixture.root / "artifacts"
                artifacts.mkdir()
                fixture.arguments["artifact_directory"] = artifacts
                base_home = fixture.root / "base-home"
                base_environment = {
                    "HOME": str(base_home),
                    "PATH": "/usr/bin:/bin",
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "BRANESPACE_CORE_ROOT": "/ambient/core",
                    "BRANESPACE_REPO": "/ambient/repository",
                }
                installed_python = fixture.root / "artifact-python"
                qualified = Mock(python=Path(sys.executable).absolute())
                installed = Mock(python=installed_python)
                materialized = fixture.root / f"materialized-{role}"
                materialize = Mock(return_value=materialized)
                repository_current = Mock()
                checkout_current = Mock()
                artifact_snapshot = Mock()
                run = Mock()

                with (
                    _patched_runner(fixture.snapshot, run_process=run),
                    patch(
                        "tools.release_gate_runner.gates.sanitized_environment",
                        return_value=base_environment,
                    ),
                    patch(
                        "tools.release_gate_runner.gates.require_repositories_current",
                        repository_current,
                    ),
                    patch(
                        "tools.release_gate_runner.source_custody.require_repository_pin",
                        checkout_current,
                    ),
                    patch(
                        "tools.release_gate_runner.gates.materialize_pinned_checkout",
                        materialize,
                    ),
                    patch(
                        "tools.release_gate_runner.gates.inspect_core_artifacts",
                        return_value=artifact_snapshot,
                    ),
                    patch("tools.release_gate_runner.gates.validate_core_artifacts_current"),
                    patch(
                        "tools.release_gate_runner.gates.qualified_dev_environment",
                        return_value=nullcontext(qualified),
                    ) as dev_environment,
                    patch(
                        "tools.release_gate_runner.gates.qualified_artifact_dev_environment",
                        return_value=nullcontext(installed),
                    ) as artifact_environment,
                ):
                    run_direct_acceptance_gate(**fixture.arguments)

                run.assert_called_once()
                process_call = run.call_args
                self.assertEqual(
                    process_call.args[0],
                    (
                        str(installed_python),
                        "-I",
                        "-B",
                        "scripts/verify.py",
                        "--installed-core",
                    ),
                )
                self.assertEqual(process_call.kwargs["cwd"], materialized)
                process_environment = process_call.kwargs["environment"]
                self.assertNotIn("BRANESPACE_CORE_ROOT", process_environment)
                self.assertNotIn("BRANESPACE_REPO", process_environment)
                self.assertEqual(process_environment["HOME"], str(base_home))
                materialize.assert_called_once_with(
                    fixture.arguments[repository_argument],
                    expected_commit=expected_pin,
                    role=role,
                    workspace=base_home,
                    environment=base_environment,
                )
                self.assertGreaterEqual(repository_current.call_count, 2)
                for current_call in repository_current.call_args_list:
                    self.assertEqual(
                        current_call.kwargs["role_names"],
                        ("core_runtime", role),
                    )
                    self.assertEqual(current_call.kwargs["runtime_pin"], PIN)
                self.assertGreaterEqual(checkout_current.call_count, 1)
                for current_call in checkout_current.call_args_list:
                    self.assertEqual(current_call.args, (materialized,))
                    self.assertEqual(current_call.kwargs["expected"], expected_pin)
                    self.assertEqual(current_call.kwargs["environment"], base_environment)
                dev_environment.assert_called_once_with(fixture.wheelhouse)
                artifact_environment.assert_called_once_with(
                    runtime_pin=PIN,
                    dependency_wheelhouse=fixture.wheelhouse,
                    artifact_directory=artifacts,
                    root=base_home,
                    qualified=qualified,
                )
                installed.require_current.assert_called()

    def test_foreign_target_collision_is_never_deleted_or_executed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _RunnerFixture(Path(temporary), gate_id=GATE_ID)
            target = fixture.evidence / f"{GATE_ID}.json"
            target.write_bytes(b"foreign-private-output\n")
            os.chmod(target, 0o600)
            run = Mock()
            with (
                _patched_runner(fixture.snapshot, run_process=run),
                self.assertRaisesRegex(ReleaseValidationError, "validation failed"),
            ):
                run_direct_acceptance_gate(**fixture.arguments)
            run.assert_not_called()
            self.assertEqual(target.read_bytes(), b"foreign-private-output\n")

    def test_directory_and_input_races_publish_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _RunnerFixture(Path(temporary), gate_id=GATE_ID)
            moved = fixture.root / "moved-evidence"

            def replace_directory(*args: object, **kwargs: object) -> None:
                del args, kwargs
                fixture.evidence.rename(moved)
                fixture.evidence.mkdir(mode=0o700)

            with (
                _patched_runner(fixture.snapshot, run_process=replace_directory),
                self.assertRaisesRegex(ReleaseValidationError, "directory changed"),
            ):
                run_direct_acceptance_gate(**fixture.arguments)
            self.assertEqual(list(moved.iterdir()), [])
            self.assertEqual(list(fixture.evidence.iterdir()), [])

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _RunnerFixture(Path(temporary), gate_id=GATE_ID)
            changed = InputSnapshot(
                {**fixture.snapshot.lock, "changed": True},
                b"changed-lock\n",
                fixture.snapshot.procedures,
                fixture.snapshot.procedure_bytes,
            )
            with (
                _patched_runner(
                    fixture.snapshot,
                    run_process=Mock(),
                    snapshots=[fixture.snapshot, changed],
                ),
                self.assertRaisesRegex(ReleaseValidationError, "inputs changed"),
            ):
                run_direct_acceptance_gate(**fixture.arguments)
            self.assertEqual(list(fixture.evidence.iterdir()), [])

    def test_final_gate_accounts_for_pending_and_target_during_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _RunnerFixture(Path(temporary), gate_id=FINAL_GATE_ID)
            final = FinalInventory(
                {},
                datetime.now(UTC) - timedelta(seconds=5),
            )
            allowed: list[frozenset[str]] = []

            def inventory(*args: object, **kwargs: object) -> FinalInventory:
                del args
                allowed.append(kwargs.get("allowed_final_names", frozenset()))
                return final

            with (
                _patched_runner(fixture.snapshot, run_process=Mock()),
                patch.object(release_gates, "load_final_inventory", side_effect=inventory),
            ):
                output = run_direct_acceptance_gate(**fixture.arguments)

            pending = pending_name_for(FINAL_GATE_ID)
            target = target_name_for(FINAL_GATE_ID)
            self.assertEqual(output.name, target)
            self.assertIn(frozenset(), allowed)
            self.assertIn(frozenset({pending}), allowed)
            self.assertIn(frozenset({pending, target}), allowed)
            self.assertIn(frozenset({target}), allowed)
            self.assertEqual(set(path.name for path in fixture.evidence.iterdir()), {target})

    def test_optional_placeholders_are_exact(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _RunnerFixture(Path(temporary), gate_id=GATE_ID)
            fixture.arguments["artifact_directory"] = fixture.root
            with (
                _patched_runner(fixture.snapshot, run_process=Mock()),
                self.assertRaisesRegex(ReleaseValidationError, "optional placeholder"),
            ):
                run_direct_acceptance_gate(**fixture.arguments)

    def test_artifact_consumer_is_lock_bound_through_evidence_publication(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _RunnerFixture(Path(temporary), gate_id=ARTIFACT_GATE_ID)
            artifacts = fixture.root / "artifacts"
            artifacts.mkdir()
            fixture.arguments["artifact_directory"] = artifacts
            artifact_snapshot = Mock()
            current = Mock()
            with (
                _patched_runner(fixture.snapshot, run_process=Mock()),
                patch(
                    "tools.release_gate_runner.gates.inspect_core_artifacts",
                    return_value=artifact_snapshot,
                ) as inspect,
                patch(
                    "tools.release_gate_runner.gates.validate_core_artifacts_current",
                    current,
                ),
            ):
                run_direct_acceptance_gate(**fixture.arguments)

            inspect.assert_called_once_with(
                artifacts,
                runtime_pin=PIN,
                compatibility_lock=fixture.snapshot.lock,
            )
            self.assertGreaterEqual(current.call_count, 4)
            for artifact_call in current.call_args_list:
                self.assertIs(artifact_call.args[0], artifact_snapshot)
                self.assertEqual(artifact_call.kwargs["runtime_pin"], PIN)
                self.assertEqual(
                    artifact_call.kwargs["compatibility_lock"],
                    fixture.snapshot.lock,
                )

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _RunnerFixture(Path(temporary), gate_id=ARTIFACT_GATE_ID)
            artifacts = fixture.root / "artifacts"
            artifacts.mkdir()
            fixture.arguments["artifact_directory"] = artifacts
            run = Mock()
            with (
                _patched_runner(fixture.snapshot, run_process=run),
                patch(
                    "tools.release_gate_runner.gates.inspect_core_artifacts",
                    side_effect=ReleaseValidationError("artifact differs from L"),
                ),
                self.assertRaisesRegex(ReleaseValidationError, "differs from L"),
            ):
                run_direct_acceptance_gate(**fixture.arguments)
            run.assert_not_called()

        with tempfile.TemporaryDirectory() as temporary:
            fixture = _RunnerFixture(Path(temporary), gate_id=ARTIFACT_GATE_ID)
            artifacts = fixture.root / "artifacts"
            artifacts.mkdir()
            fixture.arguments["artifact_directory"] = artifacts
            pending = fixture.evidence / pending_name_for(ARTIFACT_GATE_ID)
            pending.write_bytes(_evidence_contents(fixture.snapshot, gate_id=ARTIFACT_GATE_ID))
            os.chmod(pending, 0o600)
            run = Mock()
            with (
                _patched_runner(fixture.snapshot, run_process=run),
                patch(
                    "tools.release_gate_runner.gates.inspect_core_artifacts",
                    return_value=Mock(),
                ),
                patch(
                    "tools.release_gate_runner.gates.validate_core_artifacts_current",
                    side_effect=ReleaseValidationError("artifact changed during recovery"),
                ),
                self.assertRaisesRegex(ReleaseValidationError, "during recovery"),
            ):
                run_direct_acceptance_gate(**fixture.arguments)
            run.assert_not_called()
            self.assertTrue(pending.exists())
            self.assertFalse((fixture.evidence / target_name_for(ARTIFACT_GATE_ID)).exists())


class DirectGateCoordinatesTests(unittest.TestCase):
    def test_registry_digest_mismatch_and_shell_operators_fail_closed(self) -> None:
        lock = _lock_fixture()
        procedures = _procedures_fixture(GATE_ID)
        lock_bytes = canonical_json_bytes(lock)
        procedure_bytes = canonical_json_bytes(procedures)
        with (
            patch(
                "tools.release_gate_runner.coordinates.read_stable_regular_file",
                side_effect=[lock_bytes, procedure_bytes, lock_bytes, procedure_bytes],
            ),
            patch(
                "tools.release_gate_runner.coordinates.load_compatibility_lock",
                return_value=lock,
            ),
            patch(
                "tools.release_gate_runner.coordinates.load_acceptance_procedures",
                return_value=procedures,
            ),
            self.assertRaisesRegex(ReleaseValidationError, "does not match"),
        ):
            load_input_snapshot(Path("/qualified/lock.json"))

        placeholders = {
            "runtime_python": "/qualified/python",
            "runtime_pin": PIN,
        }
        for command in (
            "{runtime_python} -B -c pass && /usr/bin/true",
            "{runtime_python} -B -c pass; /usr/bin/true",
            "{runtime_python} -B -c {unknown}",
            "{runtime_python}/suffix -B -c pass",
            "{runtime_python} -B tools/core_release/release.py validate --runtime-pin {runtime_pin}",
            "{runtime_python} -S -I -B tools/core_release/release.py validate --runtime-pin {runtime_pin}",
        ):
            with self.subTest(command=command), self.assertRaises(ReleaseValidationError):
                render_command(
                    command,
                    placeholders=placeholders,
                    expected_python=Path("/qualified/python"),
                )

        self.assertEqual(
            procedure_timeout({"timeout_seconds": MAX_DIRECT_GATE_TIMEOUT_SECONDS}),
            21_600,
        )
        with self.assertRaisesRegex(ReleaseValidationError, "registry-owned timeout"):
            procedure_timeout({"timeout_seconds": MAX_DIRECT_GATE_TIMEOUT_SECONDS + 1})


class DirectGateExecutionTests(unittest.TestCase):
    def test_dev_environment_admits_only_the_exact_locked_setuptools_pth(self) -> None:
        def wheel(name: str, members: dict[str, bytes]) -> LockedWheel:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, mode="w") as archive:
                for path, contents in members.items():
                    archive.writestr(path, contents)
            contents = buffer.getvalue()
            return LockedWheel(
                filename=f"{name}-1.0-py3-none-any.whl",
                version="1.0",
                sha256=hashlib.sha256(contents).hexdigest(),
                contents=contents,
            )

        setuptools = wheel(
            "setuptools",
            {"distutils-precedence.pth": b"import _distutils_hack\n"},
        )
        with patch.object(execution, "validate_site_packages_inventory") as validate:
            execution._validate_site_packages(
                Path("/qualified/site-packages"),
                expected={"setuptools": "1.0"},
                wheels={"setuptools": setuptools},
            )
        self.assertEqual(
            validate.call_args.kwargs["allowed_locked_pth"],
            frozenset({"distutils-precedence.pth"}),
        )

        rogue = wheel("rogue", {"rogue.pth": b"# archive-authenticated but unapproved\n"})
        with self.assertRaisesRegex(ReleaseValidationError, "development locked .pth policy"):
            execution._validate_site_packages(
                Path("/qualified/site-packages"),
                expected={"setuptools": "1.0", "rogue": "1.0"},
                wheels={"setuptools": setuptools, "rogue": rogue},
            )

    def test_python_authentication_rejects_true_and_exec_wrapper(self) -> None:
        lock = _lock_fixture()
        with private_gate_home() as home:
            environment = sanitized_environment(home)
            launcher = Path(sys.executable).absolute()
            snapshot = execution._EnvironmentSnapshot(
                launcher=execution._LauncherSnapshot(launcher, (1,), (2,)),
                prefix=Path(sys.prefix).absolute(),
                base_prefix=Path(sys.base_prefix).absolute(),
                site_packages=home,
                pyvenv_config=b"qualified\n",
            )
            response = json.dumps(
                {
                    "implementation": "cpython",
                    "version": ".".join(map(str, sys.version_info[:3])),
                    "executable": str(launcher),
                    "prefix": str(snapshot.prefix),
                    "base_prefix": str(snapshot.base_prefix),
                    "flags": [1, 0, 1, 1],
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            order: list[str] = []
            with (
                patch.object(
                    execution,
                    "_environment_snapshot",
                    side_effect=lambda *args, **kwargs: order.append("filesystem") or snapshot,
                ),
                patch.object(
                    execution,
                    "inspect_locked_wheelhouse",
                    side_effect=lambda *args, **kwargs: order.append("wheelhouse") or {},
                ),
                patch.object(
                    execution,
                    "_validate_site_packages",
                    side_effect=lambda *args, **kwargs: order.append("site"),
                ),
                patch.object(execution, "_installed_dev_wheels", return_value={}),
                patch.object(
                    execution,
                    "validate_locked_wheelhouse_current",
                    side_effect=lambda *args, **kwargs: order.append("wheelhouse-current"),
                ),
                patch.object(
                    execution,
                    "run_captured_process",
                    side_effect=lambda *args, **kwargs: order.append("process") or response,
                ),
            ):
                authenticated = authenticate_python(
                    launcher,
                    lock=lock,
                    environment=environment,
                    require_current_runtime=True,
                    expected_distributions=DEV_LOCKED_VERSIONS,
                    dependency_wheelhouse=home,
                    dependency_lock_bytes=b"lock\n",
                )
            self.assertEqual(authenticated, Path(sys.executable).absolute())
            self.assertEqual(
                order,
                [
                    "filesystem",
                    "wheelhouse",
                    "site",
                    "process",
                    "filesystem",
                    "wheelhouse-current",
                    "site",
                ],
            )
            with self.assertRaisesRegex(ReleaseValidationError, "authority interpreter"):
                authenticate_python(
                    Path("/usr/bin/true"),
                    lock=lock,
                    environment=environment,
                    require_current_runtime=True,
                    expected_distributions=DEV_LOCKED_VERSIONS,
                    dependency_wheelhouse=home,
                    dependency_lock_bytes=b"lock\n",
                )
            wrapper = home / "python-wrapper"
            wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
            os.chmod(wrapper, 0o700)
            with self.assertRaisesRegex(ReleaseValidationError, "authority interpreter"):
                authenticate_python(
                    wrapper,
                    lock=lock,
                    environment=environment,
                    require_current_runtime=True,
                    expected_distributions=DEV_LOCKED_VERSIONS,
                    dependency_wheelhouse=home,
                    dependency_lock_bytes=b"lock\n",
                )

    def test_sanitized_environment_ignores_ambient_path_and_secrets(self) -> None:
        with (
            private_gate_home() as home,
            patch.dict(
                os.environ,
                {"PATH": "/malicious/bin", "OPENAI_API_KEY": "private"},
            ),
        ):
            environment = sanitized_environment(home)
        self.assertEqual(environment["PATH"], "/usr/bin:/bin")
        self.assertEqual(environment["GIT_NO_REPLACE_OBJECTS"], "1")
        self.assertNotIn("OPENAI_API_KEY", environment)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            diagnostics = root / "diagnostics"
            with self.assertRaisesRegex(ReleaseValidationError, "outside gate roots"):
                release_gates._require_distinct_input_roots(
                    roles=RolePaths(
                        root / "core",
                        root / "ollama",
                        root / "openai",
                        root / "public-text-link-filter",
                        root / "spatial-local-lexical",
                        root / "agentic",
                        root / "memory",
                        root / "computer",
                    ),
                    evidence_directory=root / "evidence",
                    diagnostic_directory=diagnostics,
                    dependency_wheelhouse=root / "wheelhouse",
                    python_environment=root / "python",
                    compatibility_lock=diagnostics / "compatibility-lock.json",
                    artifact_directory=root / "artifacts",
                    verified_rebuild_directory=root / "rebuild",
                )

    def test_nonzero_and_timeout_diagnostics_are_sanitized_and_groups_drain(self) -> None:
        assert_nonzero_timeout_diagnostics(self, gate_id=GATE_ID)

    def test_success_with_lingering_descendant_is_killed_and_cannot_mint_pass(self) -> None:
        assert_descendant_streaming_and_nested_diagnostics(
            self,
            gate_id=GATE_ID,
            repository_root=REPOSITORY_ROOT,
        )

    def test_stalled_and_after_deadline_popen_are_never_published(self) -> None:
        assert_stalled_popen_deadlines(self, gate_id=GATE_ID)

    def test_late_captured_popen_owns_duplicate_fd_until_spawn_returns(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        cleaned = threading.Event()
        descriptors: list[int] = []

        def stalled(*args: object, **kwargs: object) -> _FakeProcess:
            del args
            descriptors.append(kwargs["stdin"])
            entered.set()
            release.wait(2)
            return _FakeProcess()

        with (
            patch.object(foundation_process.subprocess, "Popen", side_effect=stalled),
            patch.object(
                foundation_process,
                "_abort_retained_process",
                side_effect=lambda *args, **kwargs: cleaned.set(),
            ),
        ):
            with self.assertRaisesRegex(
                ReleaseValidationError, "process acquisition outcome is unknown"
            ):
                run_captured_process_bytes(
                    ("/qualified/git",),
                    cwd=Path("/tmp"),
                    environment={},
                    timeout_seconds=0.05,  # type: ignore[arg-type]
                    label="capture",
                    input_bytes=b"private input",
                )
            self.assertTrue(entered.is_set())
            os.fstat(descriptors[0])
            release.set()
            self.assertTrue(cleaned.wait(5))
        with self.assertRaises(OSError):
            os.fstat(descriptors[0])

    def test_bytecode_is_disabled_for_real_child(self) -> None:
        assert_bytecode_disabled(self, gate_id=GATE_ID)


class DirectGatePublicationTests(unittest.TestCase):
    def test_pending_and_linked_crash_states_recover_without_rerunning(self) -> None:
        for linked in (False, True):
            with self.subTest(linked=linked), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve() / "evidence"
                root.mkdir(mode=0o700)
                snapshot = _snapshot(GATE_ID)
                contents = _evidence_contents(snapshot, gate_id=GATE_ID)
                pending = root / pending_name_for(GATE_ID)
                pending.write_bytes(contents)
                os.chmod(pending, 0o600)
                if linked:
                    os.link(pending, root / target_name_for(GATE_ID))
                opened, descriptor = open_private_evidence_directory(root)
                try:
                    recovered = recover_existing_record(
                        opened,
                        descriptor,
                        gate_id=GATE_ID,
                        lock=snapshot.lock,
                        procedures=snapshot.procedures,
                        final_inventory=None,
                        require_current=lambda _: None,
                    )
                finally:
                    os.close(descriptor)
                self.assertEqual(recovered, root / target_name_for(GATE_ID))
                self.assertFalse(pending.exists())
                self.assertEqual((root / target_name_for(GATE_ID)).read_bytes(), contents)
                self.assertEqual(
                    (root / target_name_for(GATE_ID)).stat().st_nlink,
                    1,
                )

        for linked, fail_at in ((False, 2), (False, 3), (True, 2)):
            with (
                self.subTest(linked=linked, fail_at=fail_at),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary).resolve() / "evidence"
                root.mkdir(mode=0o700)
                snapshot = _snapshot(GATE_ID)
                contents = _evidence_contents(snapshot, gate_id=GATE_ID)
                pending = root / pending_name_for(GATE_ID)
                target = root / target_name_for(GATE_ID)
                pending.write_bytes(contents)
                os.chmod(pending, 0o600)
                if linked:
                    os.link(pending, target)
                calls = 0

                def fail_current(_: frozenset[str], fail_on: int = fail_at) -> None:
                    nonlocal calls
                    calls += 1
                    if calls == fail_on:
                        raise ReleaseValidationError("currentness failed during recovery")

                opened, descriptor = open_private_evidence_directory(root)
                try:
                    with self.assertRaisesRegex(ReleaseValidationError, "currentness failed"):
                        recover_existing_record(
                            opened,
                            descriptor,
                            gate_id=GATE_ID,
                            lock=snapshot.lock,
                            procedures=snapshot.procedures,
                            final_inventory=None,
                            require_current=fail_current,
                        )
                finally:
                    os.close(descriptor)
                self.assertEqual(calls, fail_at)
                self.assertTrue(pending.exists())
                self.assertFalse(target.exists())
                self.assertEqual(pending.read_bytes(), contents)
                self.assertEqual(pending.stat().st_nlink, 1)

    def test_stage_race_rolls_back_owned_files_without_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / "evidence"
            root.mkdir(mode=0o700)
            snapshot = _snapshot(GATE_ID)
            contents = _evidence_contents(snapshot, gate_id=GATE_ID)
            opened, descriptor = open_private_evidence_directory(root)

            def mutate(allowed: frozenset[str]) -> None:
                if pending_name_for(GATE_ID) in allowed:
                    os.chmod(root / pending_name_for(GATE_ID), 0o644)

            try:
                with self.assertRaisesRegex(ReleaseValidationError, "unsafe"):
                    publish_record(
                        opened,
                        descriptor,
                        gate_id=GATE_ID,
                        contents=contents,
                        lock=snapshot.lock,
                        procedures=snapshot.procedures,
                        final_inventory=None,
                        require_current=mutate,
                    )
            finally:
                os.close(descriptor)
            self.assertEqual(list(root.iterdir()), [])

    def test_exact_47_other_evidence_inventory_and_future_interval_are_enforced(self) -> None:
        names = tuple(f"gate_{index:02d}" for index in range(47))
        all_names = (*names, FINAL_GATE_ID)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / "evidence"
            root.mkdir(mode=0o700)
            for gate_id in names:
                path = root / f"{gate_id}.json"
                path.write_bytes(b"{}\n")
                os.chmod(path, 0o600)
            _, descriptor = open_private_evidence_directory(root)
            try:
                with (
                    patch.object(publication, "acceptance_gate_names", return_value=all_names),
                    patch.object(
                        publication,
                        "validate_record",
                        return_value={"completed_at_utc": "2026-08-08T12:00:00Z"},
                    ),
                ):
                    inventory = load_final_inventory(
                        descriptor,
                        lock={},
                        procedures={},
                    )
                self.assertEqual(len(inventory.records), 47)
            finally:
                os.close(descriptor)

        snapshot = _snapshot(FINAL_GATE_ID)
        future = FinalInventory({}, datetime.now(UTC) + timedelta(hours=1))
        now = datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
        with self.assertRaisesRegex(ReleaseValidationError, "did not start"):
            direct_evidence_bytes(
                gate_id=FINAL_GATE_ID,
                procedure=snapshot.procedures["procedures"][FINAL_GATE_ID],
                lock=snapshot.lock,
                started_at_utc=now,
                completed_at_utc=now,
                final_inventory=future,
            )


class _RunnerFixture:
    def __init__(
        self,
        root: Path,
        *,
        gate_id: str,
        working_role: str = "core_runtime",
    ) -> None:
        self.root = root.resolve()
        self.evidence = self.root / "evidence"
        self.evidence.mkdir(mode=0o700)
        self.diagnostics = self.root / "diagnostics"
        self.diagnostics.mkdir(mode=0o700)
        self.wheelhouse = self.root / "wheelhouse"
        self.wheelhouse.mkdir(mode=0o700)
        self.lock = self.root / "compatibility-lock.json"
        self.lock.write_bytes(b"{}\n")
        repositories = [
            self.root / name
            for name in (
                "ollama",
                "openai",
                "public-text-link-filter",
                "agentic",
                "memory",
                "computer",
                "spatial-local-lexical",
            )
        ]
        for repository in repositories:
            repository.mkdir()
        self.snapshot = _snapshot(gate_id, working_role=working_role)
        self.arguments: dict[str, object] = {
            "gate_id": gate_id,
            "compatibility_lock": self.lock,
            "evidence_directory": self.evidence,
            "diagnostic_directory": self.diagnostics,
            "dependency_wheelhouse": self.wheelhouse,
            "runtime_pin": PIN,
            "runtime_python": Path(sys.executable),
            "external_python": Path(sys.executable),
            "ollama_provider_repository": repositories[0],
            "openai_provider_repository": repositories[1],
            "public_text_link_filter_repository": repositories[2],
            "agentic_engine_repository": repositories[3],
            "memory_repository": repositories[4],
            "macos_computer_repository": repositories[5],
            "spatial_local_lexical_repository": repositories[6],
        }


class _FakeProcess:
    pid = 999_999

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        return 0


def _patched_runner(
    snapshot: InputSnapshot,
    *,
    run_process: object,
    snapshots: list[InputSnapshot] | None = None,
) -> ExitStack:
    stack = ExitStack()
    stack.enter_context(patch.object(release_gates, "require_isolated_release_interpreter"))
    stack.enter_context(patch("tools.release_gate_runner.gates.inspect_locked_wheelhouse"))
    stack.enter_context(patch("tools.release_gate_runner.gates._require_distinct_input_roots"))
    stack.enter_context(
        patch(
            "tools.release_gate_runner.gates.load_input_snapshot",
            side_effect=snapshots,
            return_value=snapshot,
        )
    )
    stack.enter_context(
        patch(
            "tools.release_gate_runner.gates.authenticate_python",
            side_effect=lambda path, **kwargs: Path(path).absolute(),
        )
    )
    stack.enter_context(patch("tools.release_gate_runner.gates.require_repositories_current"))
    stack.enter_context(patch("tools.release_gate_runner.source_custody.require_repository_pin"))
    stack.enter_context(
        patch(
            "tools.release_gate_runner.gates.materialize_pinned_checkout",
            side_effect=lambda source, **kwargs: source,
        )
    )
    stack.enter_context(patch("tools.release_gate_runner.gates.run_gate_process", run_process))
    return stack


def _snapshot(
    gate_id: str,
    *,
    working_role: str = "core_runtime",
) -> InputSnapshot:
    lock = _lock_fixture()
    procedures = _procedures_fixture(gate_id, working_role=working_role)
    procedure_bytes = canonical_json_bytes(procedures)
    lock["operator_documents"]["acceptance_procedure_registry"]["sha256"] = digest(procedure_bytes)
    lock_bytes = canonical_json_bytes(lock)
    return InputSnapshot(lock, lock_bytes, procedures, procedure_bytes)


def _lock_fixture() -> dict[str, object]:
    return {
        "qualified_host": {
            "python_implementation": "CPython",
            "python_version": ".".join(map(str, sys.version_info[:3])),
            "pip_version": "26.1.1",
        },
        "source_pins": {
            "core": {"commit": PIN},
            "ollama_provider": {"commit": OTHER_PINS[0]},
            "openai_provider": {"commit": OTHER_PINS[1]},
            "public_text_link_filter": {"commit": OTHER_PINS[2]},
            "agentic_engine": {"commit": OTHER_PINS[3]},
            "memory": {"commit": OTHER_PINS[4]},
            "macos_computer_resource": {"commit": OTHER_PINS[5]},
            "spatial_local_lexical": {"commit": OTHER_PINS[6]},
        },
        "operator_documents": {
            "acceptance_procedure_registry": {
                "bundle_path": "docs/release/0.1.0rc1-acceptance-procedures.json",
                "sha256": "sha256:" + "0" * 64,
            }
        },
        "dependency_locks": {
            "dev_macos_arm64_py314": {
                "bundle_path": "locks/pylock.dev-macos-arm64-py314.toml",
                "sha256": f"sha256:{DEV_LOCK_SHA256}",
            }
        },
    }


def _procedures_fixture(
    gate_id: str,
    *,
    working_role: str = "core_runtime",
) -> dict[str, object]:
    command = "{runtime_python} -B -c pass"
    if gate_id == FINAL_GATE_ID:
        command = (
            "{runtime_python} -I -S -B tools/core_release/release.py verify-clean-pins "
            "--runtime-pin {runtime_pin} --compatibility-lock {compatibility_lock} "
            "--ollama-provider-repository {ollama_provider_repository} "
            "--openai-provider-repository {openai_provider_repository} "
            "--public-text-link-filter-repository {public_text_link_filter_repository} "
            "--agentic-engine-repository {agentic_engine_repository} "
            "--memory-repository {memory_repository} "
            "--macos-computer-repository {macos_computer_repository}"
            " --spatial-local-lexical-repository {spatial_local_lexical_repository}"
        )
    elif gate_id == ARTIFACT_GATE_ID:
        command = (
            "{runtime_python} -I -S -B tools/core_release/release.py smoke "
            "--runtime-pin {runtime_pin} "
            "--dependency-wheelhouse {dependency_wheelhouse} {artifact_directory}"
        )
    elif gate_id in {
        "memory_test_suite",
        "ollama_provider_test_suite",
        "openai_provider_test_suite",
    }:
        command = "{installed_python} -I -B scripts/verify.py --installed-core"
    return {
        "procedures": {
            gate_id: {
                "procedure_id": f"branespace.release.gate.{gate_id}.v1",
                "working_directory_role": working_role,
                "command_template": command,
                "required_assertion": f"{gate_id} exact assertion passed.",
                "details_kind": "generic",
                "evidence_source": "direct",
                "timeout_seconds": 5,
            }
        }
    }


def _evidence_contents(snapshot: InputSnapshot, *, gate_id: str) -> bytes:
    now = datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    return direct_evidence_bytes(
        gate_id=gate_id,
        procedure=snapshot.procedures["procedures"][gate_id],
        lock=snapshot.lock,
        started_at_utc=now,
        completed_at_utc=now,
        final_inventory=None,
    )


if __name__ == "__main__":
    unittest.main()
