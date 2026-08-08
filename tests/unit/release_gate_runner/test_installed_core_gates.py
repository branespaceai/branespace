from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from tests.unit.release.test_direct_gate_runner import (
    _evidence_contents,
    _patched_runner,
    _RunnerFixture,
)
from tools.compatibility_lock import canonical_json_bytes
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_gate_runner.coordinates import InputSnapshot, digest
from tools.release_gate_runner.publication import pending_name_for, target_name_for
from tools.release_support.gates import run_direct_acceptance_gate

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
                    "tools.release_support.gates.qualified_dev_environment",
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
    artifacts = root / "artifacts"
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
            "tools.release_support.gates.inspect_core_artifacts",
            return_value=Mock(),
        )
    )
    stack.enter_context(patch("tools.release_support.gates.validate_core_artifacts_current"))
    stack.enter_context(
        patch(
            "tools.release_support.gates.qualified_dev_environment",
            return_value=_yield_once(authority),
        )
    )
    stack.enter_context(
        patch(
            "tools.release_support.gates.qualified_artifact_dev_environment",
            side_effect=installed_context,
        )
    )
    return stack


@contextmanager
def _yield_once(value: object):
    yield value


if __name__ == "__main__":
    unittest.main()
