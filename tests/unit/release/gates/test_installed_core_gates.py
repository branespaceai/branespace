from __future__ import annotations

import copy
import io
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr
from pathlib import Path
from unittest.mock import Mock, call, patch

from tests.unit.release.gates.direct_gate_fixtures import (
    OTHER_PINS,
    PIN,
    _evidence_contents,
    _patched_runner,
    _RunnerFixture,
)
from tools.compatibility.compatibility_lock import canonical_json_bytes
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_gate_runner.coordinates import InputSnapshot, digest
from tools.release_gate_runner.gates import run_direct_acceptance_gate
from tools.release_gate_runner.publication import pending_name_for, target_name_for
from tools.release_support import external_tests
from tools.repository.repository_paths import REPOSITORY_ROOT

GATE_ID = "cli_sigint"


class InstalledCoreDirectGateTests(unittest.TestCase):
    def test_fresh_gate_uses_installed_core_custody_through_publication(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _installed_fixture(Path(temporary))
            installed = Mock(python=Path("/qualified/artifact-dev/bin/python"))
            active = False
            observed: list[tuple[str, ...]] = []
            currentness_states: list[bool] = []

            @contextmanager
            def installed_context(**_kwargs: object):
                nonlocal active
                active = True
                try:
                    yield installed
                finally:
                    active = False

            def require_current() -> None:
                currentness_states.append(active)

            def run(arguments: tuple[str, ...], **_kwargs: object) -> None:
                self.assertTrue(active)
                observed.append(arguments)

            installed.require_current.side_effect = require_current
            with _installed_runner_patches(
                fixture,
                installed_context=installed_context,
                run_process=run,
            ):
                output = run_direct_acceptance_gate(**fixture.arguments)

            self.assertEqual(observed[0][0], str(installed.python))
            self.assertGreaterEqual(installed.require_current.call_count, 5)
            self.assertTrue(currentness_states[0])
            self.assertIn(False, currentness_states[1:])
            self.assertEqual(output.name, target_name_for(GATE_ID))
            self.assertFalse(active)

    def test_publication_phase_installed_environment_drift_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _installed_fixture(Path(temporary))
            installed = Mock(python=Path("/qualified/artifact-dev/bin/python"))
            installed.require_current.side_effect = [
                None,
                None,
                ReleaseValidationError("installed environment changed"),
            ]

            @contextmanager
            def installed_context(**_kwargs: object):
                yield installed

            with (
                _installed_runner_patches(
                    fixture,
                    installed_context=installed_context,
                    run_process=Mock(),
                ),
                self.assertRaisesRegex(ReleaseValidationError, "environment changed"),
            ):
                run_direct_acceptance_gate(**fixture.arguments)

            self.assertEqual(list(fixture.evidence.iterdir()), [])

    def test_installed_context_exit_failure_precedes_publication(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _installed_fixture(Path(temporary))
            installed = Mock(python=Path("/qualified/artifact-dev/bin/python"))

            @contextmanager
            def installed_context(**_kwargs: object):
                yield installed
                raise ReleaseValidationError("final installed context drift")

            with (
                _installed_runner_patches(
                    fixture,
                    installed_context=installed_context,
                    run_process=Mock(),
                ),
                self.assertRaisesRegex(ReleaseValidationError, "context drift"),
            ):
                run_direct_acceptance_gate(**fixture.arguments)

            self.assertEqual(list(fixture.evidence.iterdir()), [])

    def test_recovery_never_provisions_or_executes_installed_environment(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _installed_fixture(Path(temporary))
            pending = fixture.evidence / pending_name_for(GATE_ID)
            pending.write_bytes(_evidence_contents(fixture.snapshot, gate_id=GATE_ID))
            pending.chmod(0o600)
            installed_context = Mock(side_effect=AssertionError("provisioned during recovery"))
            authority_context = Mock(
                side_effect=AssertionError("authenticated new environment during recovery")
            )
            run = Mock()

            with (
                _installed_runner_patches(
                    fixture,
                    installed_context=installed_context,
                    run_process=run,
                ),
                patch(
                    "tools.release_gate_runner.gates.qualified_dev_environment",
                    authority_context,
                ),
            ):
                output = run_direct_acceptance_gate(**fixture.arguments)

            self.assertEqual(output.name, target_name_for(GATE_ID))
            authority_context.assert_not_called()
            installed_context.assert_not_called()
            run.assert_not_called()

    def test_installed_python_classification_requires_artifact_input(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _installed_fixture(Path(temporary))
            fixture.arguments.pop("artifact_directory")
            with (
                _patched_runner(fixture.snapshot, run_process=Mock()),
                self.assertRaisesRegex(ReleaseValidationError, "optional placeholder"),
            ):
                run_direct_acceptance_gate(**fixture.arguments)

    def test_plugin_boundaries_pin_three_roles_and_use_installed_core_wrapper(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _plugin_boundary_fixture(Path(temporary))
            base_home = fixture.root / "base-home"
            base_environment = {
                "HOME": str(base_home),
                "PATH": "/usr/bin:/bin",
                "PYTHONDONTWRITEBYTECODE": "1",
                "BRANESPACE_CORE_ROOT": "/ambient/core",
                "BRANESPACE_REPO": "/ambient/repository",
                "PYTHONHOME": "/ambient/python-home",
                "PYTHONPATH": "/ambient/python-path",
            }
            installed = Mock(python=fixture.root / "artifact-python")
            materialized = {
                "core_runtime": fixture.root / "materialized-core",
                "public_text_link_filter": fixture.root / "materialized-public-text",
                "spatial_local_lexical": fixture.root / "materialized-spatial",
            }
            repository_current = Mock()
            checkout_current = Mock()
            run = Mock()

            @contextmanager
            def installed_context(**_kwargs: object):
                yield installed

            patches = _installed_runner_patches(
                fixture,
                installed_context=installed_context,
                run_process=run,
            )
            patches.enter_context(
                patch(
                    "tools.release_gate_runner.gates.sanitized_environment",
                    return_value=base_environment,
                )
            )
            patches.enter_context(
                patch(
                    "tools.release_gate_runner.gates.require_repositories_current",
                    repository_current,
                )
            )
            patches.enter_context(
                patch(
                    "tools.release_gate_runner.source_custody.require_repository_pin",
                    checkout_current,
                )
            )
            materialize = patches.enter_context(
                patch(
                    "tools.release_gate_runner.gates.materialize_pinned_checkout",
                    side_effect=lambda _source, *, role, **_kwargs: materialized[role],
                )
            )
            with patches:
                run_direct_acceptance_gate(**fixture.arguments)

            run.assert_called_once()
            self.assertEqual(
                run.call_args.args[0],
                (
                    str(installed.python),
                    "-I",
                    "-S",
                    "-B",
                    "tools/core_release/release.py",
                    "plugin-boundary-tests",
                    "--runtime-pin",
                    PIN,
                    "--public-text-link-filter-repository",
                    str(materialized["public_text_link_filter"]),
                    "--spatial-local-lexical-repository",
                    str(materialized["spatial_local_lexical"]),
                ),
            )
            self.assertEqual(run.call_args.kwargs["cwd"], materialized["core_runtime"])
            rendered_paths = {
                Path(value) for value in run.call_args.args[0] if value.startswith("/")
            }
            self.assertNotIn(
                fixture.arguments["public_text_link_filter_repository"],
                rendered_paths,
            )
            self.assertNotIn(
                fixture.arguments["spatial_local_lexical_repository"],
                rendered_paths,
            )
            for name in (
                "BRANESPACE_CORE_ROOT",
                "BRANESPACE_REPO",
                "PYTHONHOME",
                "PYTHONPATH",
            ):
                self.assertNotIn(name, run.call_args.kwargs["environment"])
            self.assertEqual(materialize.call_count, 3)
            self.assertEqual(
                materialize.call_args_list,
                [
                    call(
                        REPOSITORY_ROOT.resolve(strict=True),
                        expected_commit=PIN,
                        role="core_runtime",
                        workspace=base_home,
                        environment=base_environment,
                    ),
                    call(
                        fixture.arguments["public_text_link_filter_repository"],
                        expected_commit=OTHER_PINS[2],
                        role="public_text_link_filter",
                        workspace=base_home,
                        environment=base_environment,
                    ),
                    call(
                        fixture.arguments["spatial_local_lexical_repository"],
                        expected_commit=OTHER_PINS[6],
                        role="spatial_local_lexical",
                        workspace=base_home,
                        environment=base_environment,
                    ),
                ],
            )
            self.assertGreaterEqual(repository_current.call_count, 2)
            for current_call in repository_current.call_args_list:
                self.assertEqual(
                    current_call.kwargs["role_names"],
                    (
                        "core_runtime",
                        "public_text_link_filter",
                        "spatial_local_lexical",
                    ),
                )
            expected_execution_pins = {
                materialized["core_runtime"]: PIN,
                materialized["public_text_link_filter"]: OTHER_PINS[2],
                materialized["spatial_local_lexical"]: OTHER_PINS[6],
            }
            self.assertGreaterEqual(checkout_current.call_count, 9)
            for current_call in checkout_current.call_args_list:
                repository = current_call.args[0]
                self.assertEqual(
                    current_call.kwargs["expected"],
                    expected_execution_pins[repository],
                )
                self.assertEqual(current_call.kwargs["environment"], base_environment)
            installed.require_current.assert_called()

    def test_plugin_boundaries_reject_invalid_external_pin_and_remove_private_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _plugin_boundary_fixture(Path(temporary))
            lock = copy.deepcopy(fixture.snapshot.lock)
            lock["source_pins"]["public_text_link_filter"]["commit"] = "not-a-pin"
            fixture.snapshot = InputSnapshot(
                lock,
                canonical_json_bytes(lock),
                fixture.snapshot.procedures,
                fixture.snapshot.procedure_bytes,
            )
            workspaces: list[Path] = []

            def materialize(
                _source: Path, *, role: str, workspace: Path, **_kwargs: object
            ) -> Path:
                workspaces.append(workspace)
                checkout = workspace / f"checkout-{role}"
                checkout.mkdir()
                return checkout

            run = Mock()
            installed_context = Mock()
            patches = _installed_runner_patches(
                fixture,
                installed_context=installed_context,
                run_process=run,
            )
            materialize_mock = patches.enter_context(
                patch(
                    "tools.release_gate_runner.gates.materialize_pinned_checkout",
                    side_effect=materialize,
                )
            )
            with (
                patches,
                self.assertRaisesRegex(
                    ReleaseValidationError, "source commit must be lowercase 40-hex"
                ),
            ):
                run_direct_acceptance_gate(**fixture.arguments)

            materialize_mock.assert_called_once()
            run.assert_not_called()
            installed_context.assert_not_called()
            self.assertTrue(workspaces)
            self.assertTrue(all(not workspace.exists() for workspace in workspaces))
            self.assertEqual(list(fixture.evidence.iterdir()), [])

    def test_plugin_boundaries_reject_materialized_checkout_drift_and_unwind(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _plugin_boundary_fixture(Path(temporary))
            installed = Mock(python=fixture.root / "artifact-python")
            active = False
            run = Mock()
            materialized = {
                "core_runtime": fixture.root / "materialized-core",
                "public_text_link_filter": fixture.root / "materialized-public-text",
                "spatial_local_lexical": fixture.root / "materialized-spatial",
            }

            @contextmanager
            def installed_context(**_kwargs: object):
                nonlocal active
                active = True
                try:
                    yield installed
                finally:
                    active = False

            def require_checkout_current(
                repository: Path,
                *,
                expected: str,
                environment: object,
            ) -> None:
                del expected, environment
                if run.called and repository == materialized["spatial_local_lexical"]:
                    raise ReleaseValidationError("materialized plugin checkout changed")

            patches = _installed_runner_patches(
                fixture,
                installed_context=installed_context,
                run_process=run,
            )
            patches.enter_context(
                patch(
                    "tools.release_gate_runner.gates.materialize_pinned_checkout",
                    side_effect=lambda _source, *, role, **_kwargs: materialized[role],
                )
            )
            patches.enter_context(
                patch(
                    "tools.release_gate_runner.source_custody.require_repository_pin",
                    side_effect=require_checkout_current,
                )
            )
            with (
                patches,
                self.assertRaisesRegex(ReleaseValidationError, "plugin checkout changed"),
            ):
                run_direct_acceptance_gate(**fixture.arguments)

            run.assert_called_once()
            self.assertFalse(active)
            self.assertEqual(list(fixture.evidence.iterdir()), [])

    def test_agentic_engine_uses_private_materialized_provider_roots(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture = _agentic_engine_fixture(Path(temporary))
            base_home = fixture.root / "base-home"
            base_environment = {
                "HOME": str(base_home),
                "PATH": "/usr/bin:/bin",
                "PYTHONDONTWRITEBYTECODE": "1",
                "BRANESPACE_CORE_ROOT": "/ambient/core",
                "BRANESPACE_REPO": "/ambient/repository",
            }
            materialized = {
                "agentic_engine": fixture.root / "materialized-agentic",
                "openai_provider": fixture.root / "materialized-openai",
                "ollama_provider": fixture.root / "materialized-ollama",
            }
            repository_current = Mock()
            checkout_current = Mock()
            run = Mock()
            patches = _patched_runner(fixture.snapshot, run_process=run)
            patches.enter_context(
                patch(
                    "tools.release_gate_runner.gates.sanitized_environment",
                    return_value=base_environment,
                )
            )
            patches.enter_context(
                patch(
                    "tools.release_gate_runner.gates.require_repositories_current",
                    repository_current,
                )
            )
            patches.enter_context(
                patch(
                    "tools.release_gate_runner.source_custody.require_repository_pin",
                    checkout_current,
                )
            )
            materialize = patches.enter_context(
                patch(
                    "tools.release_gate_runner.gates.materialize_pinned_checkout",
                    side_effect=lambda _source, *, role, **_kwargs: materialized[role],
                )
            )
            patches.enter_context(
                patch(
                    "tools.release_gate_runner.gates.inspect_core_artifacts",
                    return_value=Mock(),
                )
            )
            patches.enter_context(
                patch("tools.release_gate_runner.gates.validate_core_artifacts_current")
            )
            patches.enter_context(
                patch(
                    "tools.release_gate_runner.gates.request_loopback_json",
                    return_value=Mock(value={"models": []}),
                )
            )
            with patches:
                run_direct_acceptance_gate(**fixture.arguments)

            run.assert_called_once()
            self.assertEqual(
                run.call_args.args[0],
                (
                    str(Path(sys.executable).absolute()),
                    "-I",
                    "-S",
                    "-B",
                    str(REPOSITORY_ROOT.resolve(strict=True) / "tools/core_release/release.py"),
                    "agentic-engine-tests",
                    "--runtime-pin",
                    PIN,
                    "--openai-provider-repository",
                    str(materialized["openai_provider"]),
                    "--ollama-provider-repository",
                    str(materialized["ollama_provider"]),
                    "--dependency-wheelhouse",
                    str(fixture.wheelhouse),
                    "--artifact-dir",
                    str(fixture.arguments["artifact_directory"]),
                ),
            )
            self.assertEqual(run.call_args.kwargs["cwd"], materialized["agentic_engine"])
            self.assertNotIn(
                str(fixture.arguments["openai_provider_repository"]),
                run.call_args.args[0],
            )
            self.assertNotIn(
                str(fixture.arguments["ollama_provider_repository"]),
                run.call_args.args[0],
            )
            self.assertEqual(
                materialize.call_args_list,
                [
                    call(
                        fixture.arguments["agentic_engine_repository"],
                        expected_commit=OTHER_PINS[3],
                        role="agentic_engine",
                        workspace=base_home,
                        environment=base_environment,
                    ),
                    call(
                        fixture.arguments["openai_provider_repository"],
                        expected_commit=OTHER_PINS[1],
                        role="openai_provider",
                        workspace=base_home,
                        environment=base_environment,
                    ),
                    call(
                        fixture.arguments["ollama_provider_repository"],
                        expected_commit=OTHER_PINS[0],
                        role="ollama_provider",
                        workspace=base_home,
                        environment=base_environment,
                    ),
                ],
            )
            for current_call in repository_current.call_args_list:
                self.assertEqual(
                    current_call.kwargs["role_names"],
                    (
                        "core_runtime",
                        "agentic_engine",
                        "openai_provider",
                        "ollama_provider",
                    ),
                )
            expected_execution_pins = {
                materialized["agentic_engine"]: OTHER_PINS[3],
                materialized["openai_provider"]: OTHER_PINS[1],
                materialized["ollama_provider"]: OTHER_PINS[0],
            }
            self.assertGreaterEqual(checkout_current.call_count, 9)
            for current_call in checkout_current.call_args_list:
                repository = current_call.args[0]
                self.assertEqual(
                    current_call.kwargs["expected"],
                    expected_execution_pins[repository],
                )
                self.assertEqual(current_call.kwargs["environment"], base_environment)


class PluginBoundaryReleaseWrapperTests(unittest.TestCase):
    def test_composite_wrapper_uses_exact_order_environment_and_budget(self) -> None:
        runtime_pin = "a" * 40
        public_text = Path("/private/tmp/public-text-link-filter")
        spatial = Path("/private/tmp/spatial-local-lexical")

        def canonical(path: Path, *, label: str) -> Path:
            expected = {
                "public-text link-filter": public_text,
                "spatial local-lexical": spatial,
            }
            self.assertEqual(Path(path), expected[label])
            return expected[label]

        with (
            patch.dict(
                os.environ,
                {
                    "HOME": "/private/tmp/private-home",
                    "PATH": "/usr/bin:/bin",
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "BRANESPACE_CORE_ROOT": "/ambient/core",
                    "BRANESPACE_REPO": "/ambient/repository",
                    "PYTHONHOME": "/ambient/python-home",
                    "PYTHONPATH": "/ambient/python-path",
                    "HTTPS_PROXY": "https://secret-proxy.invalid",
                    "OPENAI_API_KEY": "secret",
                },
                clear=True,
            ),
            patch.object(external_tests, "validate_release_inputs") as validate,
            patch.object(
                external_tests,
                "_canonical_external_repository",
                side_effect=canonical,
            ),
            patch.object(external_tests, "_require_repository_verifier") as require,
            patch.object(external_tests, "_materialize_core_contract_catalog") as catalog,
            patch.object(external_tests, "run_command") as run,
            redirect_stderr(io.StringIO()) as progress,
        ):
            external_tests.run_plugin_boundary_tests(
                runtime_pin=runtime_pin,
                public_text_link_filter_repository=public_text,
                spatial_local_lexical_repository=spatial,
            )

        self.assertEqual(validate.call_count, 8)
        self.assertEqual(
            [item.args[0] for item in run.call_args_list],
            [
                (
                    sys.executable,
                    "-B",
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tests/architecture/plugins",
                    "-t",
                    ".",
                    "-v",
                ),
                (
                    sys.executable,
                    "-I",
                    "-B",
                    "scripts/verify.py",
                    "--installed-core",
                ),
                (
                    sys.executable,
                    "-I",
                    "-B",
                    "scripts/verify.py",
                    "--installed-core",
                ),
            ],
        )
        self.assertEqual(
            [item.kwargs["cwd"] for item in run.call_args_list],
            [REPOSITORY_ROOT, public_text, spatial],
        )
        timeouts = [item.kwargs["timeout_seconds"] for item in run.call_args_list]
        self.assertEqual(timeouts, [90, 225, 225])
        self.assertEqual(
            sum(timeouts) + external_tests._PLUGIN_BOUNDARY_ENVELOPE_SECONDS,
            external_tests._PLUGIN_BOUNDARY_GATE_TIMEOUT_SECONDS,
        )
        for item in run.call_args_list:
            self.assertEqual(item.kwargs["child_umask"], 0o077)
            self.assertTrue(item.kwargs["stream_output"])
            child = item.kwargs["environment"]
            self.assertEqual(child["PATH"], "/usr/bin:/bin")
            for forbidden in (
                "BRANESPACE_CORE_ROOT",
                "BRANESPACE_REPO",
                "PYTHONHOME",
                "PYTHONPATH",
                "HTTPS_PROXY",
                "OPENAI_API_KEY",
            ):
                self.assertNotIn(forbidden, child)
        self.assertEqual(
            progress.getvalue().splitlines(),
            [
                "branespace-release-external-phase-v1 phase=core_plugin_architecture state=start",
                "branespace-release-external-phase-v1 phase=core_plugin_architecture state=passed",
                "branespace-release-external-phase-v1 "
                "phase=public_text_link_filter_verifier state=start",
                "branespace-release-external-phase-v1 "
                "phase=public_text_link_filter_verifier state=passed",
                "branespace-release-external-phase-v1 "
                "phase=spatial_local_lexical_verifier state=start",
                "branespace-release-external-phase-v1 "
                "phase=spatial_local_lexical_verifier state=passed",
            ],
        )
        self.assertGreaterEqual(require.call_count, 14)
        catalog.assert_not_called()

    def test_composite_wrapper_stops_on_child_failure(self) -> None:
        runtime_pin = "a" * 40
        public_text = Path("/private/tmp/public-text-link-filter")
        spatial = Path("/private/tmp/spatial-local-lexical")
        failure = ReleaseValidationError("public-text verifier failed")
        with (
            patch.object(external_tests, "validate_release_inputs"),
            patch.object(
                external_tests,
                "_canonical_external_repository",
                side_effect=lambda path, **_kwargs: Path(path),
            ),
            patch.object(external_tests, "_require_repository_verifier"),
            patch.object(external_tests, "run_command", side_effect=(None, failure)) as run,
            redirect_stderr(io.StringIO()) as progress,
            self.assertRaisesRegex(ReleaseValidationError, "public-text verifier failed"),
        ):
            external_tests.run_plugin_boundary_tests(
                runtime_pin=runtime_pin,
                public_text_link_filter_repository=public_text,
                spatial_local_lexical_repository=spatial,
            )

        self.assertEqual(run.call_count, 2)
        self.assertEqual(
            progress.getvalue().splitlines()[-1],
            "branespace-release-external-phase-v1 "
            "phase=public_text_link_filter_verifier state=failed",
        )


def _installed_fixture(root: Path) -> _RunnerFixture:
    fixture = _RunnerFixture(root, gate_id=GATE_ID)
    procedures = copy.deepcopy(fixture.snapshot.procedures)
    procedure = procedures["procedures"][GATE_ID]
    procedure["command_template"] = "{installed_python} -B -c pass"
    procedure_bytes = canonical_json_bytes(procedures)
    lock = copy.deepcopy(fixture.snapshot.lock)
    lock["operator_documents"]["acceptance_procedure_registry"]["sha256"] = digest(procedure_bytes)
    fixture.snapshot = InputSnapshot(
        lock,
        canonical_json_bytes(lock),
        procedures,
        procedure_bytes,
    )
    artifacts = fixture.root / "artifacts"
    artifacts.mkdir(mode=0o700)
    fixture.arguments["artifact_directory"] = artifacts
    return fixture


def _plugin_boundary_fixture(root: Path) -> _RunnerFixture:
    fixture = _RunnerFixture(root, gate_id="plugin_boundaries")
    procedures = copy.deepcopy(fixture.snapshot.procedures)
    procedures["procedures"]["plugin_boundaries"]["command_template"] = (
        "{installed_python} -I -S -B tools/core_release/release.py plugin-boundary-tests "
        "--runtime-pin {runtime_pin} "
        "--public-text-link-filter-repository {public_text_link_filter_repository} "
        "--spatial-local-lexical-repository {spatial_local_lexical_repository}"
    )
    procedure_bytes = canonical_json_bytes(procedures)
    lock = copy.deepcopy(fixture.snapshot.lock)
    lock["operator_documents"]["acceptance_procedure_registry"]["sha256"] = digest(procedure_bytes)
    fixture.snapshot = InputSnapshot(
        lock,
        canonical_json_bytes(lock),
        procedures,
        procedure_bytes,
    )
    artifacts = root / "artifacts"
    artifacts.mkdir(mode=0o700)
    fixture.arguments["artifact_directory"] = artifacts
    return fixture


def _agentic_engine_fixture(root: Path) -> _RunnerFixture:
    fixture = _RunnerFixture(
        root,
        gate_id="agentic_engine_test_suite",
        working_role="agentic_engine",
    )
    procedures = copy.deepcopy(fixture.snapshot.procedures)
    procedures["procedures"]["agentic_engine_test_suite"]["command_template"] = (
        "{runtime_python} -I -S -B {release_tool} agentic-engine-tests "
        "--runtime-pin {runtime_pin} "
        "--openai-provider-repository {openai_provider_repository} "
        "--ollama-provider-repository {ollama_provider_repository} "
        "--dependency-wheelhouse {dependency_wheelhouse} "
        "--artifact-dir {artifact_directory}"
    )
    procedure_bytes = canonical_json_bytes(procedures)
    lock = copy.deepcopy(fixture.snapshot.lock)
    lock["operator_documents"]["acceptance_procedure_registry"]["sha256"] = digest(procedure_bytes)
    fixture.snapshot = InputSnapshot(
        lock,
        canonical_json_bytes(lock),
        procedures,
        procedure_bytes,
    )
    artifacts = fixture.root / "artifacts"
    artifacts.mkdir(mode=0o700)
    fixture.arguments["artifact_directory"] = artifacts
    return fixture


def _installed_runner_patches(
    fixture: _RunnerFixture,
    *,
    installed_context: object,
    run_process: object,
):
    authority = Mock(python=Path(sys.executable).absolute())
    stack = _patched_runner(fixture.snapshot, run_process=run_process)
    stack.enter_context(
        patch(
            "tools.release_gate_runner.gates.inspect_core_artifacts",
            return_value=Mock(),
        )
    )
    stack.enter_context(patch("tools.release_gate_runner.gates.validate_core_artifacts_current"))
    stack.enter_context(
        patch(
            "tools.release_gate_runner.gates.qualified_dev_environment",
            return_value=_yield_once(authority),
        )
    )
    stack.enter_context(
        patch(
            "tools.release_gate_runner.gates.qualified_artifact_dev_environment",
            side_effect=installed_context,
        )
    )
    return stack


@contextmanager
def _yield_once(value: object):
    yield value


if __name__ == "__main__":
    unittest.main()
