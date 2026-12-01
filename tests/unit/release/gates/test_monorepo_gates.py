from __future__ import annotations

import io
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.compatibility.test_provider_snapshot_provenance import _commit, _repository
from tests.unit.release.gates.direct_gate_fixtures import PIN, _patched_runner, _RunnerFixture
from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_foundation.source_coordinates import PROJECT_BY_ROLE
from tools.release_gate_runner import coordinates, gates, source_custody
from tools.release_gate_runner.execution import run_gate_process
from tools.release_gate_runner.materialization import materialize_pinned_checkout
from tools.release_support import clean_pins
from tools.web_shell.acceptance import repository_inputs, web_shell_acceptance
from tools.web_shell.accessibility import web_shell_accessibility_preparation


def monorepo_gate_fixture(base: Path):
    fixture = _RunnerFixture(
        base, gate_id="agentic_engine_test_suite", working_role="agentic_engine"
    )
    mono = _repository(fixture.root / "plugins")
    pins = fixture.snapshot.lock["source_pins"]
    for role, project in PROJECT_BY_ROLE.items():
        if role == "core":
            continue
        target = mono / project
        target.mkdir()
        (target / "README.md").write_text(project + "\n")
        argument_role = "macos_computer" if role == "macos_computer_resource" else role
        fixture.arguments[argument_role + "_repository"] = target
    commit = _commit(mono)
    for role, project in PROJECT_BY_ROLE.items():
        if role != "core":
            pins[role] = {
                "repository_id": "branespace_plugins",
                "commit": commit,
                "source_subpath": project,
            }
    fixture.snapshot = replace(
        fixture.snapshot, lock_bytes=canonical_json_bytes(fixture.snapshot.lock)
    )
    return fixture, mono, commit


def role_paths(fixture):
    values = {
        role: fixture.arguments[role + "_repository"]
        for role in coordinates.LOCK_ROLE_BY_WORKING_ROLE
        if role != "core_runtime"
    }
    return coordinates.RolePaths(core_runtime=fixture.root, **values)


class MonorepoGateTests(unittest.TestCase):
    def test_three_project_gate_clones_once_and_runs_in_project_directory(self):
        with tempfile.TemporaryDirectory() as raw:
            fixture, mono, commit = monorepo_gate_fixture(Path(raw))
            seen = []

            def run(arguments, **options):
                cwd = options["cwd"]
                self.assertEqual(cwd.name, "agentic_engine")
                self.assertNotEqual(cwd.parent, mono)
                self.assertTrue((cwd.parent / "provider.openai/README.md").is_file())
                self.assertTrue((cwd.parent / "provider.ollama/README.md").is_file())
                seen.append(cwd.parent)
                return run_gate_process(arguments, **options)

            with (
                _patched_runner(fixture.snapshot, run_process=run),
                patch.object(
                    gates, "materialize_pinned_checkout", wraps=materialize_pinned_checkout
                ) as clone,
                patch.object(
                    source_custody,
                    "require_repository_pin",
                    wraps=coordinates.require_repository_pin,
                ) as verify,
                patch.object(gates, "_apply_agentic_engine_contention_policy"),
                patch("sys.stderr", new_callable=io.StringIO),
            ):
                output = gates.run_direct_acceptance_gate(**fixture.arguments)
            self.assertTrue(output.is_file())
            self.assertEqual(clone.call_count, 1)
            self.assertEqual(clone.call_args.args, (mono,))
            self.assertEqual(clone.call_args.kwargs["expected_commit"], commit)
            self.assertGreaterEqual(verify.call_count, 2)
            self.assertTrue(all(call.args == (seen[0],) for call in verify.call_args_list))

    def test_dirty_sibling_in_execution_checkout_prevents_evidence(self):
        with tempfile.TemporaryDirectory() as raw:
            fixture, _mono, _commit = monorepo_gate_fixture(Path(raw))

            def mutate(_arguments, **options):
                (options["cwd"].parent / "memory/README.md").write_text("changed\n")

            with (
                _patched_runner(fixture.snapshot, run_process=mutate),
                patch.object(
                    gates, "materialize_pinned_checkout", wraps=materialize_pinned_checkout
                ),
                patch.object(
                    source_custody,
                    "require_repository_pin",
                    wraps=coordinates.require_repository_pin,
                ),
                patch.object(gates, "_apply_agentic_engine_contention_policy"),
                self.assertRaises(ReleaseValidationError),
            ):
                gates.run_direct_acceptance_gate(**fixture.arguments)
            self.assertEqual(list(fixture.evidence.iterdir()), [])

    def test_gate_and_web_shell_checks_validate_the_whole_checkout_once(self):
        with tempfile.TemporaryDirectory() as raw:
            fixture, mono, commit = monorepo_gate_fixture(Path(raw))
            roles = role_paths(fixture)
            names = tuple(
                role for role in coordinates.LOCK_ROLE_BY_WORKING_ROLE if role != "core_runtime"
            )
            with patch.object(
                coordinates, "verify_exact_pinned_worktree", wraps=verify_exact_pinned_worktree
            ) as verify:
                coordinates.require_repositories_current(
                    roles,
                    lock=fixture.snapshot.lock,
                    runtime_pin=PIN,
                    role_names=names,
                    environment={},
                )
            verify.assert_called_once_with(mono, commit, "direct gate repository")
            projects = {role: roles.for_working_role(role) for role in names}
            with patch.object(
                repository_inputs,
                "verify_exact_pinned_worktree",
                wraps=verify_exact_pinned_worktree,
            ) as verify:
                web_shell_acceptance._require_repositories(
                    projects,
                    fixture.snapshot.lock["source_pins"],
                )
            self.assertEqual(verify.call_count, 1)
            web_shell_accessibility_preparation._require_repositories(
                projects, fixture.snapshot.lock["source_pins"]
            )
            swapped = dict(projects, memory=projects["openai_provider"])
            with self.assertRaises(web_shell_acceptance.WebShellAcceptanceError):
                web_shell_accessibility_preparation._require_repositories(
                    swapped, fixture.snapshot.lock["source_pins"]
                )
            (mono / "memory/README.md").write_text("dirty sibling\n")
            with self.assertRaises(web_shell_acceptance.WebShellAcceptanceError):
                web_shell_accessibility_preparation._require_repositories(
                    projects, fixture.snapshot.lock["source_pins"]
                )
            with self.assertRaises(ReleaseValidationError):
                coordinates.require_repositories_current(
                    roles,
                    lock=fixture.snapshot.lock,
                    runtime_pin=PIN,
                    role_names=("openai_provider",),
                    environment={},
                )

    def test_clean_pin_gate_accepts_projects_and_checks_common_repository_once(self):
        with tempfile.TemporaryDirectory() as raw:
            fixture, mono, commit = monorepo_gate_fixture(Path(raw))
            fixture.lock.write_bytes(fixture.snapshot.lock_bytes)
            observed = []

            def verify(path, *, expected, label):
                observed.append(path)
                if path == mono:
                    return verify_exact_pinned_worktree(path, expected, label)

            args = {
                name: value
                for name, value in fixture.arguments.items()
                if name.endswith("_repository")
            }
            with (
                patch.object(clean_pins, "_load_exact_lock", return_value=fixture.snapshot.lock),
                patch.object(clean_pins, "validate_release_inputs"),
                patch.object(clean_pins, "_validate_exact_clean_repository", side_effect=verify),
            ):
                clean_pins.verify_clean_source_pins(
                    runtime_pin=PIN,
                    compatibility_lock=fixture.lock,
                    **args,
                )
            self.assertEqual(observed.count(mono), 1)
            self.assertEqual(len(observed), 2)

    def test_gate_output_and_lock_cannot_hide_in_a_sibling_project(self):
        with tempfile.TemporaryDirectory() as raw:
            fixture, mono, _commit = monorepo_gate_fixture(Path(raw))
            core = fixture.root / "core"
            core.mkdir()
            roles = replace(role_paths(fixture), core_runtime=core)
            options = dict(
                roles=roles,
                lock=fixture.snapshot.lock,
                evidence_directory=fixture.evidence,
                diagnostic_directory=fixture.diagnostics,
                dependency_wheelhouse=fixture.wheelhouse,
                python_environment=fixture.root / "python",
                compatibility_lock=fixture.lock,
                artifact_directory=None,
                verified_rebuild_directory=None,
            )
            source_custody.require_distinct_input_roots(**options)
            for change in (
                {"evidence_directory": mono / "another-plugin/evidence"},
                {"compatibility_lock": mono / "another-plugin/lock.json"},
            ):
                with self.subTest(change=change), self.assertRaises(ReleaseValidationError):
                    source_custody.require_distinct_input_roots(**(options | change))


if __name__ == "__main__":
    unittest.main()
