from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import os
import pty
import select
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from branespace.app.services.computer_executions.trusted_presenter_rendering import (
    render_trusted_presenter_field,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    sequential_run_cli_approval_phrase,
)
from tests.unit.release.four_role_fixtures import (
    digest as _digest,
)
from tests.unit.release.four_role_fixtures import (
    lock_fixture as _lock_fixture,
)
from tools.compatibility_lock import canonical_json_bytes
from tools.four_role_acceptance import _config_from_args
from tools.four_role_acceptance_support import acceptance_lock
from tools.four_role_acceptance_support import catalog as live_catalog
from tools.four_role_acceptance_support import cli as live_cli
from tools.four_role_acceptance_support import environment as live_environment
from tools.four_role_acceptance_support.acceptance_lock import (
    load_four_role_lock,
    validate_catalog_evidence,
)
from tools.four_role_acceptance_support.base import (
    AGENT_PROVIDER_ID,
    INFERENCE_MODEL_ID,
    MEMORY_OBSERVE_PROVIDER_ID,
    MEMORY_PLUGIN_ID,
    MEMORY_RECALL_PROVIDER_ID,
    OLLAMA_INFERENCE_PROVIDER_ID,
    WORKFLOW_MOVE_TYPES,
    AcceptanceConfig,
    CatalogEvidence,
    FourRoleAcceptanceError,
    PluginSourceEvidence,
    RepositoryPin,
    run_process,
)
from tools.four_role_acceptance_support.catalog import (
    materialize_clean_checkouts,
    stage_manifest_plugin,
    verify_all_repository_pins,
    verify_repository_pin,
)
from tools.four_role_acceptance_support.cli import (
    _approval_phrase_from_pty_transcript,
    assert_activation_matches_lock,
    assert_successful_sequential_result,
)
from tools.four_role_acceptance_support.http_surface import (
    assert_http_composition_options,
    assert_runtime_matches_lock,
    composition_options_url,
)
from tools.four_role_acceptance_support.resource_selection import (
    has_complete_cli_resource_frame,
    safe_resource_reference_from_cli_transcript,
)
from tools.release_foundation.python_environment import LockedWheel, LockedWheelhouseSnapshot

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class FourRoleAcceptanceTests(unittest.TestCase):
    def test_repository_pin_ignores_a_caller_path_git_spoof(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository, commit = _git_repository(root / "repository")
            fake = root / "git"
            fake.write_text("#!/bin/sh\nprintf 'spoofed\\n'\n", encoding="utf-8")
            fake.chmod(0o700)
            with patch.dict(os.environ, {"PATH": str(root)}):
                verify_repository_pin(RepositoryPin("fixture", repository, commit))

    def test_ollama_client_requires_exact_owned_executable_bytes_and_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            executable = Path(temporary) / "ollama"
            executable.write_bytes(b"qualified executable")
            executable.chmod(0o700)
            digest = _digest(executable.read_bytes())
            with patch.object(live_catalog, "OLLAMA_CLIENT_EXECUTABLE", executable):
                snapshot = live_catalog.validate_ollama_client_executable(
                    expected_path=executable.as_posix(),
                    expected_sha256=digest,
                )
                executable.write_bytes(b"tampered executable!")
                executable.chmod(0o700)
                with self.assertRaisesRegex(FourRoleAcceptanceError, "does not match"):
                    live_catalog.validate_ollama_client_executable(
                        expected_path=executable.as_posix(),
                        expected_sha256=digest,
                        expected_snapshot=snapshot,
                    )

    def test_config_rejects_any_python_other_than_the_running_artifact_interpreter(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            lock_path = Path(temporary) / "compatibility-lock.json"
            lock_path.write_bytes(canonical_json_bytes(_lock_fixture()))
            lock = load_four_role_lock(lock_path)
            args = argparse.Namespace(
                core_repo=str(PROJECT_ROOT),
                agentic_engine_repo=str(PROJECT_ROOT),
                memory_repo=str(PROJECT_ROOT),
                computer_repo=str(PROJECT_ROOT),
                python="/usr/bin/true",
            )
            with self.assertRaisesRegex(FourRoleAcceptanceError, "Python is unavailable"):
                _config_from_args(args, workspace=Path(temporary), lock=lock)

    def test_direct_script_help_bootstraps_the_repository_root(self) -> None:
        completed = subprocess.run(
            [sys.executable, "tools/four_role_acceptance.py", "--help"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("--compatibility-lock", completed.stdout)
        self.assertIn("--agentic-engine-repo", completed.stdout)
        self.assertIn("--dependency-wheelhouse", completed.stdout)
        self.assertEqual(completed.stderr, "")

    def test_direct_live_authority_requires_isolated_no_site_bytecode_flags(self) -> None:
        phrase = sequential_run_cli_approval_phrase("hmac-sha256:0123456789abcdef" + "0" * 48)
        production_line = render_trusted_presenter_field("approval_phrase", phrase)
        self.assertEqual(production_line, f'approval_phrase = "{phrase}"'.encode("ascii"))
        for accepted in (production_line + b"\n", production_line + b"\r\n"):
            with self.subTest(accepted=accepted):
                self.assertEqual(
                    _approval_phrase_from_pty_transcript(accepted.decode("ascii")),
                    phrase,
                )
        for rejected in (
            f"approval_phrase: {phrase}\r\n",
            f"approval_phrase = {phrase}\r\n",
            f'approval_phrase = "{phrase}"',
            f'xapproval_phrase = "{phrase}"\r\n',
            f'approval_phrase = "{phrase}" spoof\r\n',
            'approval_phrase = "run 0123456789abc"\r\n',
        ):
            with self.subTest(rejected=rejected):
                self.assertIsNone(_approval_phrase_from_pty_transcript(rejected))
        replay = (production_line + b"\n") * 2
        with self.assertRaisesRegex(FourRoleAcceptanceError, "ambiguous"):
            _approval_phrase_from_pty_transcript(replay.decode("ascii"))
        _assert_mocked_pty_cleanup_contract(self)
        if sys.platform == "darwin":
            _assert_native_pty_cleanup_contract(self)

        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary) / "evidence"
            evidence.mkdir(mode=0o700)
            wheelhouse = Path(temporary) / "wheelhouse"
            wheelhouse.mkdir(mode=0o700)
            common = (
                "tools/four_role_acceptance.py",
                "--compatibility-lock",
                str(Path(temporary) / "missing-lock.json"),
                "--python",
                sys.executable,
                "--dependency-wheelhouse",
                str(wheelhouse),
                "--evidence-dir",
                str(evidence),
            )
            ambient = subprocess.run(
                (sys.executable, "-B", *common),
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            isolated = subprocess.run(
                (sys.executable, "-I", "-S", "-B", *common),
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )

        self.assertEqual(ambient.returncode, 1)
        self.assertIn("requires Python -I -S -B", ambient.stderr)
        self.assertEqual(isolated.returncode, 1)
        self.assertNotIn("requires Python -I -S -B", isolated.stderr)

    def test_four_role_lock_extracts_exact_scope_models_and_source_pins(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "compatibility-lock.json"
            value = _lock_fixture()
            path.write_bytes(canonical_json_bytes(value))

            lock = load_four_role_lock(path)

        self.assertEqual(lock.memory_scope_id, "memory.scope.default")
        self.assertEqual(lock.core_commit, value["source_pins"]["core"]["commit"])
        self.assertEqual(lock.source_embedding_model.model_id, "qwen3-embedding:4b")
        self.assertEqual(lock.source_embedding_model.dimensions, 2048)
        self.assertEqual(lock.target_embedding_model.dimensions, 1024)
        self.assertEqual(lock.ollama_client_version, "0.32.6")
        self.assertEqual(
            lock.dev_dependency_lock_path,
            "locks/pylock.dev-macos-arm64-py314.toml",
        )

    def test_four_role_digest_is_sealed_from_the_validated_object_without_a_second_read(
        self,
    ) -> None:
        value = _lock_fixture()
        expected = _digest(canonical_json_bytes(value))
        path = Path("/does/not/need/to/exist.json")

        with (
            patch.object(acceptance_lock, "load_compatibility_lock", return_value=value),
            patch.object(Path, "read_bytes", side_effect=AssertionError("second read")),
        ):
            lock = load_four_role_lock(path)

        self.assertEqual(lock.sha256, expected)

    def test_catalog_and_plugin_source_evidence_must_match_the_lock(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "compatibility-lock.json"
            path.write_bytes(canonical_json_bytes(_lock_fixture()))
            lock = load_four_role_lock(path)
        evidence = CatalogEvidence(
            combined_tree_sha256=_digest(b"combined"),
            role_tree_sha256=lock.catalog_tree_sha256,
            plugin_sources=tuple(
                PluginSourceEvidence(
                    plugin_id=item.plugin_id,
                    plugin_version=item.plugin_version,
                    source_manifest_sha256=item.source_manifest_sha256,
                )
                for item in lock.plugins
            ),
        )

        validate_catalog_evidence(lock, evidence)

        drifted = CatalogEvidence(
            combined_tree_sha256=evidence.combined_tree_sha256,
            role_tree_sha256=(("core", _digest(b"drift")), *evidence.role_tree_sha256[1:]),
            plugin_sources=evidence.plugin_sources,
        )
        with self.assertRaisesRegex(FourRoleAcceptanceError, "catalog tree"):
            validate_catalog_evidence(lock, drifted)

    def test_materialization_requires_clean_sources_and_uses_detached_private_clones(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            pins: list[RepositoryPin] = []
            for name in ("core", "agentic", "memory", "computer"):
                repository, commit = _git_repository(root / name)
                pins.append(RepositoryPin(name, repository, commit))
            fsmonitor_marker = root / "ambient-fsmonitor-ran"
            fsmonitor = root / "ambient-fsmonitor"
            fsmonitor.write_text(
                "#!/bin/sh\n/usr/bin/touch " + shlex.quote(str(fsmonitor_marker)) + "\n",
                encoding="utf-8",
            )
            fsmonitor.chmod(0o700)
            _git(pins[0].repository, "config", "core.fsmonitor", str(fsmonitor))
            idea = pins[2].repository / ".idea/workspace.xml"
            idea.parent.mkdir()
            idea.write_text("local IDE state", encoding="utf-8")
            workspace = root / "acceptance"
            workspace.mkdir()
            config = AcceptanceConfig(
                core=pins[0],
                agentic_engine=pins[1],
                memory=pins[2],
                computer=pins[3],
                python=Path(sys.executable),
                dependency_wheelhouse=root,
                ollama_base_url="http://127.0.0.1:11434",
                source_embedding_model_id="qwen3-embedding:4b",
                source_embedding_model_digest="d" * 64,
                workspace=workspace,
                memory_scope_id="memory.scope.default",
            )

            with self.assertRaisesRegex(FourRoleAcceptanceError, "not exactly clean"):
                verify_repository_pin(config.memory)
            with self.assertRaisesRegex(FourRoleAcceptanceError, "not exactly clean"):
                materialize_clean_checkouts(config)
            idea.unlink()
            idea.parent.rmdir()
            previous_umask = os.umask(0o077)
            try:
                qualified = materialize_clean_checkouts(config)
                self.assertEqual(os.umask(0o077), 0o077)
            finally:
                os.umask(previous_umask)

            verify_all_repository_pins(qualified)
            self.assertFalse(fsmonitor_marker.exists())
            self.assertFalse(idea.exists())
            self.assertNotEqual(qualified.memory.repository, config.memory.repository)
            for pin in (
                qualified.core,
                qualified.agentic_engine,
                qualified.memory,
                qualified.computer,
            ):
                self.assertTrue(pin.repository.is_relative_to(workspace / "checkouts"))
                self.assertEqual(
                    stat.S_IMODE((pin.repository / "tracked.txt").stat().st_mode),
                    0o644,
                )
                self.assertEqual(_git(pin.repository, "status", "--porcelain=v1"), "")
                self.assertEqual(_git(pin.repository, "branch", "--show-current"), "")

    def test_manifest_staging_reads_only_regular_files_from_the_exact_git_object(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository = root / "plugin"
            repository.mkdir()
            _git(repository, "init", "--quiet")
            _git(repository, "config", "user.email", "acceptance@example.invalid")
            _git(repository, "config", "user.name", "Acceptance Test")
            manifest = canonical_json_bytes(
                {
                    "id": "example.plugin",
                    "version": "1.0.0",
                    "runtime_artifacts": ["runtime.py"],
                    "migrations": [],
                }
            )
            (repository / "plugin.json").write_bytes(manifest)
            (repository / "runtime.py").write_text("PINNED = True\n", encoding="utf-8")
            _git(repository, "add", "plugin.json", "runtime.py")
            _git(repository, "commit", "--quiet", "-m", "fixture")
            commit = _git(repository, "rev-parse", "HEAD")
            (repository / "runtime.py").write_text("PINNED = False\n", encoding="utf-8")
            (repository / ".idea").mkdir()
            (repository / ".idea/workspace.xml").write_text("ignored", encoding="utf-8")
            destination = root / "staged"

            evidence = stage_manifest_plugin(
                pin=RepositoryPin("fixture", repository, commit),
                source_relative=PurePosixPath("."),
                destination=destination,
                expected_id="example.plugin",
            )

            self.assertEqual((destination / "runtime.py").read_text(), "PINNED = True\n")
            self.assertEqual(evidence.source_manifest_sha256, _digest(manifest))
            self.assertEqual(
                {
                    path.relative_to(destination).as_posix()
                    for path in destination.rglob("*")
                    if path.is_file()
                },
                {"plugin.json", "runtime.py"},
            )

    def test_http_memory_probe_is_ordered_and_requires_the_exact_locked_echo(self) -> None:
        scope = "memory.scope.default"
        url = composition_options_url(
            "http://127.0.0.1:8765",
            agent_provider_id=AGENT_PROVIDER_ID,
            recall_provider_id=MEMORY_RECALL_PROVIDER_ID,
            observe_provider_id=MEMORY_OBSERVE_PROVIDER_ID,
            memory_scope_id=scope,
        )
        self.assertEqual(
            url,
            "http://127.0.0.1:8765/api/v1/agent-runs/sequential/composition-options?"
            f"agent_provider_id={AGENT_PROVIDER_ID}&"
            f"memory_recall_provider_id={MEMORY_RECALL_PROVIDER_ID}&"
            f"memory_observe_provider_id={MEMORY_OBSERVE_PROVIDER_ID}&"
            f"memory_scope_id={scope}",
        )
        body = _composition_options(scope=scope)

        resource = assert_http_composition_options(
            body,
            status=200,
            expected_memory_plugin_id=MEMORY_PLUGIN_ID,
            expected_recall_provider_id=MEMORY_RECALL_PROVIDER_ID,
            expected_observe_provider_id=MEMORY_OBSERVE_PROVIDER_ID,
            expected_memory_scope_id=scope,
        )

        self.assertEqual(resource, body["computer_options"][0]["resource_reference"])
        descriptor = body["computer_options"][0]["descriptor"]
        self.assertNotIn("provider_id", descriptor)
        self.assertNotIn("provider_plugin_id", descriptor)
        self.assertEqual(
            safe_resource_reference_from_cli_transcript(
                _cli_resource_transcript(body, execution_ready=True, unavailable_code=None)
            ),
            resource,
        )

        drifted = _composition_options(scope=scope)
        drifted["computer_options"][0]["descriptor"]["contract_digest"] = _digest(b"drift")
        with self.assertRaisesRegex(FourRoleAcceptanceError, "descriptor"):
            assert_http_composition_options(
                drifted,
                status=200,
                expected_memory_plugin_id=MEMORY_PLUGIN_ID,
                expected_recall_provider_id=MEMORY_RECALL_PROVIDER_ID,
                expected_observe_provider_id=MEMORY_OBSERVE_PROVIDER_ID,
                expected_memory_scope_id=scope,
            )

        for private_field in ("provider_id", "provider_plugin_id"):
            with self.subTest(private_field=private_field):
                leaked = _composition_options(scope=scope)
                leaked["computer_options"][0]["descriptor"][private_field] = "private.provider"
                with self.assertRaisesRegex(FourRoleAcceptanceError, "descriptor"):
                    assert_http_composition_options(
                        leaked,
                        status=200,
                        expected_memory_plugin_id=MEMORY_PLUGIN_ID,
                        expected_recall_provider_id=MEMORY_RECALL_PROVIDER_ID,
                        expected_observe_provider_id=MEMORY_OBSERVE_PROVIDER_ID,
                        expected_memory_scope_id=scope,
                    )

        multiple = _composition_options(scope=scope)
        multiple["computer_options"].append(multiple["computer_options"][0].copy())
        with self.assertRaisesRegex(FourRoleAcceptanceError, "one exact macOS resource"):
            assert_http_composition_options(
                multiple,
                status=200,
                expected_memory_plugin_id=MEMORY_PLUGIN_ID,
                expected_recall_provider_id=MEMORY_RECALL_PROVIDER_ID,
                expected_observe_provider_id=MEMORY_OBSERVE_PROVIDER_ID,
                expected_memory_scope_id=scope,
            )

        with self.assertRaisesRegex(FourRoleAcceptanceError, "not selectable"):
            safe_resource_reference_from_cli_transcript(
                _cli_resource_transcript(
                    body,
                    execution_ready=False,
                    unavailable_code="supervisor_unavailable",
                )
            )
        with self.assertRaisesRegex(FourRoleAcceptanceError, "not selectable"):
            safe_resource_reference_from_cli_transcript(
                _cli_resource_transcript(
                    body,
                    execution_ready=True,
                    unavailable_code=None,
                    multiplicity=2,
                )
            )
        framed = _cli_resource_transcript(
            body,
            execution_ready=True,
            unavailable_code=None,
        )
        with self.assertRaisesRegex(FourRoleAcceptanceError, "not selectable"):
            safe_resource_reference_from_cli_transcript(framed.splitlines()[1] + b"\n")
        with self.assertRaisesRegex(FourRoleAcceptanceError, "not selectable"):
            safe_resource_reference_from_cli_transcript(framed + b"\r\n" + framed)
        prompt_substring_prelude = (
            b"echoed Type exactly: select <resource_reference> before production\r\n"
        )
        self.assertFalse(has_complete_cli_resource_frame(prompt_substring_prelude))
        self.assertTrue(has_complete_cli_resource_frame(prompt_substring_prelude + framed))
        self.assertEqual(
            safe_resource_reference_from_cli_transcript(prompt_substring_prelude + framed),
            resource,
        )
        unterminated_prompt = framed.removesuffix(b"\r\n")
        self.assertFalse(has_complete_cli_resource_frame(unterminated_prompt))
        with self.assertRaisesRegex(FourRoleAcceptanceError, "not selectable"):
            safe_resource_reference_from_cli_transcript(unterminated_prompt)
        self.assertFalse(has_complete_cli_resource_frame(unterminated_prompt[:-1]))
        self.assertTrue(has_complete_cli_resource_frame(unterminated_prompt + b"\n"))
        self.assertEqual(
            safe_resource_reference_from_cli_transcript(unterminated_prompt + b"\n"),
            resource,
        )

        body["memory_bound_options"][0]["memory_scope_id"] = "memory.scope.fallback"
        with self.assertRaisesRegex(FourRoleAcceptanceError, "explicit Memory selection"):
            assert_http_composition_options(
                body,
                status=200,
                expected_memory_plugin_id=MEMORY_PLUGIN_ID,
                expected_recall_provider_id=MEMORY_RECALL_PROVIDER_ID,
                expected_observe_provider_id=MEMORY_OBSERVE_PROVIDER_ID,
                expected_memory_scope_id=scope,
            )

    def test_public_runtime_projection_must_equal_every_locked_sidecar_and_revision(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "compatibility-lock.json"
            path.write_bytes(canonical_json_bytes(_lock_fixture()))
            lock = load_four_role_lock(path)
        body = _runtime_projection(lock)

        assert_runtime_matches_lock(
            body,
            status=200,
            locked_plugins=lock.plugins,
            locked_sidecars=lock.provider_sidecars,
        )

        body["provider_contract_sidecars"][0]["contract_digest"] = _digest(b"drift")
        with self.assertRaisesRegex(FourRoleAcceptanceError, "sidecars"):
            assert_runtime_matches_lock(
                body,
                status=200,
                locked_plugins=lock.plugins,
                locked_sidecars=lock.provider_sidecars,
            )

    def test_activation_and_subprocess_failures_never_echo_private_content(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "compatibility-lock.json"
            path.write_bytes(canonical_json_bytes(_lock_fixture()))
            lock = load_four_role_lock(path)
        plugin = lock.plugins[0]
        output = "\n".join(
            (
                f"Activated plugin: {plugin.plugin_id}",
                "name: Ollama",
                f"version: {plugin.plugin_version}",
                "activated: yes",
                "runtime_loaded: no",
                "manifest: /redacted/plugin.json",
                f"manifest_digest: {plugin.activated_manifest_digest}",
                f"runtime_artifact_revision: {plugin.runtime_artifact_revision}",
            )
        )
        assert_activation_matches_lock(output, expected=plugin)
        private = "BRANESPACE_RC_PRIVATE_DO_NOT_ECHO"
        with self.assertRaises(FourRoleAcceptanceError) as raised:
            run_process(
                [
                    sys.executable,
                    "-c",
                    f"import sys; print({private!r}); print({private!r}, file=sys.stderr); sys.exit(7)",
                ],
                cwd=PROJECT_ROOT,
                label="content-safe fixture",
            )
        self.assertNotIn(private, str(raised.exception))

        payload = {
            "state": "failed",
            "response": {"output": [{"type": "text", "text": private}], "move_count": 4},
        }
        with self.assertRaises(FourRoleAcceptanceError) as raised:
            assert_successful_sequential_result(
                payload,
                expected_move_types=WORKFLOW_MOVE_TYPES,
                expected_marker=private,
            )
        self.assertNotIn(private, str(raised.exception))

    def test_server_lock_requires_an_exact_interpreter_package_closure(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_value = _lock_fixture()
            server_lock = PROJECT_ROOT / "locks/pylock.server-macos-arm64-py314.toml"
            server_bytes = server_lock.read_bytes()
            dev_lock = PROJECT_ROOT / "locks/pylock.dev-macos-arm64-py314.toml"
            dev_bytes = dev_lock.read_bytes()
            lock_value["dependency_locks"]["server_macos_arm64_py314"]["sha256"] = _digest(
                server_bytes
            )
            lock_value["dependency_locks"]["dev_macos_arm64_py314"]["sha256"] = _digest(dev_bytes)
            lock_path = root / "compatibility-lock.json"
            lock_path.write_bytes(canonical_json_bytes(lock_value))
            lock = load_four_role_lock(lock_path)
            core = root / "core"
            (core / "locks").mkdir(parents=True)
            (core / lock.server_dependency_lock_path).write_bytes(server_bytes)
            (core / lock.dev_dependency_lock_path).write_bytes(dev_bytes)
            workspace = root / "workspace"
            workspace.mkdir()
            config = _minimal_config(core=core, workspace=workspace)
            packages = [
                [name, version]
                for name, version in live_environment._server_lock_packages(server_bytes).items()
            ]
            packages.extend((["branespace", "0.1.0rc1"], ["pip", "26.1.1"]))
            inspection = {"packages": packages}
            site_packages = root / "site-packages"
            site_packages.mkdir()
            coordinates = live_environment._server_lock_coordinates(server_bytes)
            wheelhouse = {
                name: LockedWheel(
                    filename=coordinate.filename,
                    version=coordinate.version,
                    sha256=coordinate.sha256,
                    contents=name.encode(),
                    source_url=coordinate.source_url,
                )
                for name, coordinate in coordinates.items()
            }
            wheelhouse["pip"] = LockedWheel(
                filename="pip-26.1.1-py3-none-any.whl",
                version="26.1.1",
                sha256=hashlib.sha256(b"pip").hexdigest(),
                contents=b"pip",
            )
            wheelhouse_snapshot = LockedWheelhouseSnapshot(
                root=config.dependency_wheelhouse,
                root_identity=(1, 1, stat.S_IFDIR | 0o700, os.geteuid(), 1, 0, 1, 1),
                file_identities=tuple(
                    (
                        wheel.filename,
                        (1, index + 3, stat.S_IFREG | 0o600, os.geteuid(), 1, 1, 1, 1),
                    )
                    for index, wheel in enumerate(wheelhouse.values())
                ),
                _wheels=tuple(sorted(wheelhouse.items())),
            )
            core_wheel = LockedWheel(
                filename="branespace-0.1.0rc1-py3-none-any.whl",
                version="0.1.0rc1",
                sha256="a" * 64,
                contents=b"core-wheel",
                source_url=(root / "core.whl").as_uri(),
            )
            identity = (1, 2, stat.S_IFREG | 0o600, os.geteuid(), 1, 10, 3, 4)

            with (
                patch.object(live_environment, "require_isolated_release_interpreter"),
                patch.object(
                    live_environment,
                    "inspect_locked_wheelhouse",
                    return_value=wheelhouse_snapshot,
                ) as wheelhouse_capture,
                patch.object(
                    live_environment,
                    "_authoritative_site_packages",
                    return_value=site_packages,
                ),
                patch.object(
                    live_environment,
                    "_locked_core_wheel",
                    return_value=(core_wheel, identity),
                ),
                patch.object(live_environment, "_validate_site_packages") as site_check,
                patch.object(live_environment, "_inspect_interpreter", return_value=inspection),
                patch.object(live_environment, "_validate_installed_wheel") as wheel_check,
                patch.object(live_environment, "require_runtime_environment_current"),
            ):
                live_environment.validate_installed_runtime(config, lock=lock)
            wheel_check.assert_called_once()
            site_check.assert_called_once()
            wheelhouse_capture.assert_called_once_with(
                config.dependency_wheelhouse,
                dev_bytes,
            )

            mismatched = dict(wheelhouse)
            first_name = next(iter(coordinates))
            first_wheel = mismatched[first_name]
            mismatched[first_name] = LockedWheel(
                filename=first_wheel.filename,
                version=first_wheel.version,
                sha256="0" * 64,
                contents=first_wheel.contents,
                source_url=first_wheel.source_url,
            )
            mismatched_snapshot = LockedWheelhouseSnapshot(
                root=config.dependency_wheelhouse,
                root_identity=wheelhouse_snapshot.root_identity,
                file_identities=wheelhouse_snapshot.file_identities,
                _wheels=tuple(sorted(mismatched.items())),
            )
            with (
                patch.object(live_environment, "require_isolated_release_interpreter"),
                patch.object(
                    live_environment,
                    "inspect_locked_wheelhouse",
                    return_value=mismatched_snapshot,
                ),
                patch.object(
                    live_environment,
                    "_authoritative_site_packages",
                    return_value=site_packages,
                ),
                patch.object(
                    live_environment,
                    "_locked_core_wheel",
                    return_value=(core_wheel, identity),
                ),
                self.assertRaisesRegex(FourRoleAcceptanceError, "dependency wheel differs"),
            ):
                live_environment.validate_installed_runtime(config, lock=lock)

            inspection["packages"].append(["unlocked-package", "1.0"])
            with (
                patch.object(live_environment, "require_isolated_release_interpreter"),
                patch.object(
                    live_environment,
                    "inspect_locked_wheelhouse",
                    return_value=wheelhouse_snapshot,
                ),
                patch.object(
                    live_environment,
                    "_authoritative_site_packages",
                    return_value=site_packages,
                ),
                patch.object(
                    live_environment,
                    "_locked_core_wheel",
                    return_value=(core_wheel, identity),
                ),
                patch.object(live_environment, "_validate_site_packages"),
                patch.object(live_environment, "_inspect_interpreter", return_value=inspection),
                self.assertRaisesRegex(FourRoleAcceptanceError, "package closure"),
            ):
                live_environment.validate_installed_runtime(config, lock=lock)

    def test_installed_core_must_resolve_to_the_exact_hash_locked_local_wheel(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            wheel = root / "branespace-0.1.0rc1-py3-none-any.whl"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("branespace/__init__.py", b"")
                archive.writestr(
                    "branespace-0.1.0rc1.dist-info/METADATA",
                    b"Name: branespace\nVersion: 0.1.0rc1\n",
                )
                archive.writestr("branespace-0.1.0rc1.dist-info/RECORD", b"")
            lock_value = _lock_fixture()
            lock_value["artifacts"]["core_wheel"]["sha256"] = _digest(wheel.read_bytes())
            lock_path = root / "compatibility-lock.json"
            lock_path.write_bytes(canonical_json_bytes(lock_value))
            lock = load_four_role_lock(lock_path)
            distribution = root / "venv/lib/python3.14/site-packages"
            module = distribution / "branespace/__init__.py"
            module.parent.mkdir(parents=True)
            module.write_text("", encoding="utf-8")
            metadata = distribution / "branespace-0.1.0rc1.dist-info/METADATA"
            metadata.parent.mkdir(parents=True)
            metadata.write_bytes(b"Name: branespace\nVersion: 0.1.0rc1\n")
            source = root / "core-source"
            source.mkdir()
            workspace = root / "workspace"
            workspace.mkdir()
            config = _minimal_config(core=source, workspace=workspace)
            digest = lock.core_wheel_sha256.removeprefix("sha256:")
            inspection = {
                "core_direct_url": {
                    "url": wheel.as_uri(),
                    "archive_info": {"hashes": {"sha256": digest}},
                },
                "core_module_file": str(module),
                "core_distribution_root": str(distribution),
            }
            expected_wheel, expected_identity = live_environment._locked_core_wheel_from_url(
                wheel.as_uri(),
                expected_sha256=digest,
            )

            live_environment._validate_installed_wheel(
                config=config,
                lock=lock,
                inspection=inspection,
                site_packages=distribution.resolve(),
                expected_wheel=expected_wheel,
                expected_identity=expected_identity,
            )
            wheel.write_bytes(b"drifted wheel bytes")
            with self.assertRaisesRegex(FourRoleAcceptanceError, "wheel authority"):
                live_environment._validate_installed_wheel(
                    config=config,
                    lock=lock,
                    inspection=inspection,
                    site_packages=distribution.resolve(),
                    expected_wheel=expected_wheel,
                    expected_identity=expected_identity,
                )

    def test_virtual_environment_config_disables_foreign_site_packages(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            prefix = Path(temporary).resolve() / "venv"
            prefix.mkdir()
            config = prefix / "pyvenv.cfg"
            config.write_text(
                "home = /qualified/python\n"
                "include-system-site-packages = false\n"
                "version = 3.14.5\n",
                encoding="utf-8",
            )

            live_environment._validate_pyvenv_configuration(prefix)
            config.write_text("include-system-site-packages = true\n", encoding="utf-8")
            with self.assertRaisesRegex(FourRoleAcceptanceError, "foreign site-packages"):
                live_environment._validate_pyvenv_configuration(prefix)
            config.write_text("include-system-site-packages = false\n", encoding="utf-8")
            config.chmod(0o666)
            with self.assertRaisesRegex(FourRoleAcceptanceError, "unsafe"):
                live_environment._validate_pyvenv_configuration(prefix)

    def test_site_packages_is_derived_from_the_current_authority_without_a_child(
        self,
    ) -> None:
        workspace = PROJECT_ROOT / ".venv"
        config = _minimal_config(core=PROJECT_ROOT, workspace=workspace)

        with patch.object(
            live_environment,
            "run_process",
            side_effect=AssertionError("must not spawn"),
        ):
            site_packages = live_environment._authoritative_site_packages(config)

        self.assertEqual(site_packages.name, "site-packages")
        self.assertTrue(site_packages.is_relative_to(Path(sys.prefix).resolve()))


def _git_repository(path: Path) -> tuple[Path, str]:
    path.mkdir()
    _git(path, "init", "--quiet")
    _git(path, "config", "user.email", "acceptance@example.invalid")
    _git(path, "config", "user.name", "Acceptance Test")
    (path / "tracked.txt").write_text("tracked\n", encoding="utf-8")
    _git(path, "add", "tracked.txt")
    _git(path, "commit", "--quiet", "-m", "fixture")
    return path.resolve(), _git(path, "rev-parse", "HEAD")


def _minimal_config(*, core: Path, workspace: Path) -> AcceptanceConfig:
    pin = RepositoryPin("fixture", core, "0" * 40)
    return AcceptanceConfig(
        core=pin,
        agentic_engine=pin,
        memory=pin,
        computer=pin,
        python=Path(sys.executable),
        dependency_wheelhouse=workspace / "dependency-wheelhouse",
        ollama_base_url="http://127.0.0.1:11434",
        source_embedding_model_id="qwen3-embedding:4b",
        source_embedding_model_digest="d" * 64,
        workspace=workspace,
        memory_scope_id="memory.scope.default",
    )


def _git(repository: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repository,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return completed.stdout.strip()


def _assert_mocked_pty_cleanup_contract(test: unittest.TestCase) -> None:
    pid = 31_415
    terminal = argparse.Namespace(
        si_pid=pid,
        si_code=getattr(os, "CLD_EXITED", 1),
        si_status=0,
    )
    wrong_terminal = argparse.Namespace(
        si_pid=pid + 1,
        si_code=getattr(os, "CLD_EXITED", 1),
        si_status=0,
    )

    def group_signal(process_group_id: int, signal_number: int) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)
        if signal_number == 0:
            raise ProcessLookupError

    group_signals: list[int] = []
    with (
        patch.object(live_cli.os, "killpg", side_effect=group_signal),
        patch.object(live_cli.os, "waitid", return_value=terminal) as waitid,
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)) as waitpid,
        patch.object(live_cli.select, "select", return_value=((), (), ())),
    ):
        live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
    test.assertEqual(group_signals, [signal.SIGKILL, 0])
    test.assertEqual(waitid.call_count, 1)
    waitpid.assert_called_once_with(pid, 0)

    group_signals.clear()
    with (
        patch.object(live_cli.os, "killpg", side_effect=group_signal),
        patch.object(
            live_cli.os,
            "waitid",
            side_effect=(None, None, terminal),
        ) as waitid,
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)) as waitpid,
        patch.object(live_cli.select, "select", return_value=((), (), ())),
        patch.object(live_cli, "_PTY_INTERRUPT_GRACE_SECONDS", 0.0),
    ):
        live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
    test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL, 0])
    test.assertEqual(waitid.call_count, 3)
    waitpid.assert_called_once_with(pid, 0)

    for hard_error in (ProcessLookupError(), PermissionError()):
        group_signals.clear()

        def racing_group_signal(
            process_group_id: int,
            signal_number: int,
            error: BaseException = hard_error,
        ) -> None:
            test.assertEqual(process_group_id, pid)
            group_signals.append(signal_number)
            if signal_number == signal.SIGKILL:
                raise error
            if signal_number == 0:
                raise ProcessLookupError

        with (
            test.subTest(hard_error=type(hard_error).__name__),
            patch.object(live_cli.os, "killpg", side_effect=racing_group_signal),
            patch.object(
                live_cli.os,
                "waitid",
                side_effect=(None, None, terminal),
            ) as waitid,
            patch.object(live_cli.os, "waitpid", return_value=(pid, 0)) as waitpid,
            patch.object(live_cli.select, "select", return_value=((), (), ())),
            patch.object(live_cli, "_PTY_INTERRUPT_GRACE_SECONDS", 0.0),
            patch.object(live_cli.sys, "platform", "darwin"),
        ):
            live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
        test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL, 0])
        test.assertEqual(waitid.call_count, 3)
        waitpid.assert_called_once_with(pid, 0)

    group_signals.clear()
    exact_signals: list[int] = []

    def failed_group_interrupt(process_group_id: int, signal_number: int) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)
        if signal_number == signal.SIGINT:
            raise PermissionError
        if signal_number == 0:
            raise ProcessLookupError

    def exact_signal(process_id: int, signal_number: int) -> None:
        test.assertEqual(process_id, pid)
        exact_signals.append(signal_number)

    with (
        patch.object(live_cli.os, "killpg", side_effect=failed_group_interrupt),
        patch.object(live_cli.os, "kill", side_effect=exact_signal),
        patch.object(
            live_cli.os,
            "waitid",
            side_effect=(None, None, terminal),
        ),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.select, "select", return_value=((), (), ())),
    ):
        live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
    test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL, 0])
    test.assertEqual(exact_signals, [signal.SIGINT])

    group_signals.clear()
    exact_signals.clear()

    def failed_exact_signal(process_id: int, signal_number: int) -> None:
        exact_signal(process_id, signal_number)
        raise PermissionError

    with (
        patch.object(live_cli.os, "killpg", side_effect=failed_group_interrupt),
        patch.object(live_cli.os, "kill", side_effect=failed_exact_signal),
        patch.object(
            live_cli.os,
            "waitid",
            side_effect=(None, None, None, terminal),
        ),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.select, "select", return_value=((), (), ())),
        patch.object(live_cli, "_PTY_INTERRUPT_GRACE_SECONDS", 0.0),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL, 0])
    test.assertEqual(exact_signals, [signal.SIGINT])

    group_signals.clear()

    def non_darwin_permission(
        process_group_id: int,
        signal_number: int,
    ) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)
        if signal_number == signal.SIGKILL:
            raise PermissionError

    with (
        patch.object(live_cli.os, "killpg", side_effect=non_darwin_permission),
        patch.object(live_cli.os, "waitid", side_effect=(terminal, terminal)),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.sys, "platform", "linux"),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertEqual(group_signals, [signal.SIGKILL])

    group_signals.clear()

    def darwin_post_fence_permission(
        process_group_id: int,
        signal_number: int,
    ) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)
        if signal_number == 0:
            raise PermissionError

    with (
        patch.object(
            live_cli.os,
            "killpg",
            side_effect=darwin_post_fence_permission,
        ),
        patch.object(live_cli.os, "waitid", return_value=terminal),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.sys, "platform", "darwin"),
    ):
        live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
    test.assertEqual(group_signals, [signal.SIGKILL, 0])

    group_signals.clear()

    def darwin_strict_absence_permission(
        process_group_id: int,
        signal_number: int,
    ) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)
        raise PermissionError

    with (
        patch.object(
            live_cli.os,
            "killpg",
            side_effect=darwin_strict_absence_permission,
        ),
        patch.object(live_cli.os, "waitid", side_effect=(terminal, terminal)),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.sys, "platform", "darwin"),
        patch.object(live_cli, "_PTY_HARD_REAP_SECONDS", -1.0),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertEqual(group_signals, [signal.SIGKILL, 0])

    for hard_error in (ProcessLookupError(), PermissionError()):
        group_signals.clear()
        exact_signals.clear()

        def nonterminal_hard_failure(
            process_group_id: int,
            signal_number: int,
            error: BaseException = hard_error,
        ) -> None:
            test.assertEqual(process_group_id, pid)
            group_signals.append(signal_number)
            if signal_number == signal.SIGKILL:
                raise error

        with (
            test.subTest(nonterminal_hard_error=type(hard_error).__name__),
            patch.object(
                live_cli.os,
                "killpg",
                side_effect=nonterminal_hard_failure,
            ),
            patch.object(live_cli.os, "kill", side_effect=exact_signal),
            patch.object(
                live_cli.os,
                "waitid",
                side_effect=(None, None, None, terminal),
            ),
            patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
            patch.object(live_cli.select, "select", return_value=((), (), ())),
            patch.object(live_cli, "_PTY_INTERRUPT_GRACE_SECONDS", 0.0),
            patch.object(live_cli.sys, "platform", "linux"),
            test.assertRaises(FourRoleAcceptanceError) as caught,
        ):
            live_cli._settle_failed_pty_process(pid=pid, master=99)
        test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
        test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL])
        test.assertEqual(exact_signals, [signal.SIGKILL])

    group_signals.clear()
    with (
        patch.object(live_cli.os, "killpg", side_effect=group_signal),
        patch.object(live_cli.os, "waitid", side_effect=AttributeError),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)) as waitpid,
        patch.object(live_cli.select, "select", return_value=((), (), ())),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertEqual(group_signals, [signal.SIGKILL, 0])
    waitpid.assert_called_once_with(pid, os.WNOHANG)

    for ownership_loss in (ChildProcessError(), wrong_terminal):
        with (
            test.subTest(ownership_loss=type(ownership_loss).__name__),
            patch.object(
                live_cli.os,
                "waitid",
                side_effect=ownership_loss if isinstance(ownership_loss, BaseException) else None,
                return_value=None if isinstance(ownership_loss, BaseException) else ownership_loss,
            ),
            patch.object(live_cli.os, "killpg") as killpg,
            patch.object(live_cli.os, "kill") as kill,
            patch.object(live_cli.os, "waitpid") as waitpid,
            test.assertRaises(FourRoleAcceptanceError) as caught,
        ):
            live_cli._settle_failed_pty_process(pid=pid, master=99)
        test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
        killpg.assert_not_called()
        kill.assert_not_called()
        waitpid.assert_not_called()

    group_signals.clear()
    with (
        patch.object(live_cli.os, "killpg", side_effect=group_signal),
        patch.object(
            live_cli.os,
            "waitid",
            side_effect=(None, None, terminal),
        ),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.select, "select", return_value=((99,), (), ())),
        patch.object(
            live_cli.os,
            "read",
            return_value=b"x" * (live_cli.MAX_CAPTURE_BYTES + 1),
        ),
        patch.object(live_cli, "_PTY_INTERRUPT_GRACE_SECONDS", 0.0),
    ):
        live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
    test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL, 0])

    group_signals.clear()

    def group_never_drains(process_group_id: int, signal_number: int) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)

    with (
        patch.object(live_cli.os, "killpg", side_effect=group_never_drains),
        patch.object(live_cli.os, "waitid", return_value=terminal),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli, "_PTY_HARD_REAP_SECONDS", -1.0),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertEqual(group_signals, [signal.SIGKILL, 0])

    private_error = PermissionError("private process detail")
    with (
        patch.object(
            live_cli,
            "_settle_failed_pty_process_exact",
            side_effect=private_error,
        ),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertNotIn("private process detail", str(caught.exception))
    test.assertIsNone(caught.exception.__cause__)
    test.assertTrue(caught.exception.__suppress_context__)

    sentinel = FourRoleAcceptanceError("sentinel PTY failure")
    ordering: list[str] = []

    def settle_before_close(*, pid: int, master: int) -> None:
        test.assertEqual((pid, master), (31_415, 99))
        ordering.append("settle")

    def close_after_settlement(master: int) -> None:
        test.assertEqual(master, 99)
        ordering.append("close")

    with (
        patch.object(live_cli.pty, "fork", return_value=(pid, 99)),
        patch.object(live_cli.os, "set_blocking"),
        patch.object(live_cli, "pty_write", side_effect=sentinel),
        patch.object(
            live_cli,
            "_settle_failed_pty_process",
            side_effect=settle_before_close,
        ),
        patch.object(live_cli.os, "close", side_effect=close_after_settlement),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli.run_pty_dialog(
            command=(sys.executable, "-c", "raise SystemExit"),
            cwd=PROJECT_ROOT,
            goal="fixture goal",
            hidden_packet=None,
            expected_schema_id="fixture.v1",
        )
    test.assertIs(caught.exception, sentinel)
    test.assertEqual(ordering, ["settle", "close"])

    approval_line = (
        render_trusted_presenter_field(
            "approval_phrase",
            "run 0123456789abcdef",
        )
        + b"\n"
    )

    def append_approval(_master: int, transcript: bytearray) -> None:
        transcript.extend(approval_line)

    validation_error = FourRoleAcceptanceError("sentinel validation failure")
    with (
        patch.object(live_cli.pty, "fork", return_value=(pid, 99)),
        patch.object(live_cli.os, "set_blocking"),
        patch.object(live_cli.time, "sleep"),
        patch.object(live_cli, "pty_write"),
        patch.object(live_cli.select, "select", return_value=((99,), (), ())),
        patch.object(live_cli, "_drain_pty_once", side_effect=append_approval),
        patch.object(live_cli, "_drain_pty_to_eof"),
        patch.object(
            live_cli,
            "_observe_pty_leader",
            return_value=live_cli._PtyLeaderState(True, False, False, False, 0),
        ),
        patch.object(
            live_cli,
            "extract_schema_payload",
            side_effect=validation_error,
        ),
        patch.object(live_cli, "_reap_pty_leader_exact") as reap,
        patch.object(live_cli, "_settle_failed_pty_process") as settle,
        patch.object(live_cli.os, "close"),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli.run_pty_dialog(
            command=(sys.executable, "-c", "raise SystemExit"),
            cwd=PROJECT_ROOT,
            goal=None,
            hidden_packet={"fixture": True},
            expected_schema_id="fixture.v1",
        )
    test.assertIs(caught.exception, validation_error)
    settle.assert_called_once_with(pid=pid, master=99)
    reap.assert_not_called()

    with (
        patch.object(live_cli.pty, "fork", return_value=(pid, 99)),
        patch.object(live_cli.os, "set_blocking"),
        patch.object(live_cli.time, "sleep"),
        patch.object(live_cli, "pty_write"),
        patch.object(live_cli.select, "select", return_value=((99,), (), ())),
        patch.object(live_cli, "_drain_pty_once", side_effect=append_approval),
        patch.object(live_cli, "_drain_pty_to_eof"),
        patch.object(
            live_cli,
            "_observe_pty_leader",
            return_value=live_cli._PtyLeaderState(True, False, False, False, 0),
        ),
        patch.object(live_cli, "extract_schema_payload", return_value={}),
        patch.object(live_cli, "_reap_pty_leader_exact", return_value=1 << 8),
        patch.object(live_cli, "_settle_failed_pty_process") as settle,
        patch.object(live_cli.os, "close"),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli.run_pty_dialog(
            command=(sys.executable, "-c", "raise SystemExit"),
            cwd=PROJECT_ROOT,
            goal=None,
            hidden_packet={"fixture": True},
            expected_schema_id="fixture.v1",
        )
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    settle.assert_not_called()


def _assert_native_pty_cleanup_contract(test: unittest.TestCase) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for cooperative in (True, False):
            with test.subTest(cooperative=cooperative):
                marker = root / ("graceful" if cooperative else "forced")
                source = _pty_cleanup_fixture_source(
                    marker=marker,
                    cooperative=cooperative,
                )
                pid, master = pty.fork()
                if pid == 0:  # pragma: no cover - native child fixture
                    try:
                        os.execv(
                            sys.executable,
                            (sys.executable, "-I", "-S", "-B", "-c", source),
                        )
                    except BaseException:
                        os._exit(127)
                settled = False
                child_pid: int | None = None
                try:
                    os.set_blocking(master, False)
                    child_pid = _wait_for_pty_fixture_ready(master)
                    with (
                        patch.object(
                            live_cli,
                            "_PTY_INTERRUPT_GRACE_SECONDS",
                            2.0 if cooperative else 0.05,
                        ),
                        patch.object(live_cli, "_PTY_HARD_REAP_SECONDS", 2.0),
                    ):
                        live_cli._settle_failed_pty_process_exact(
                            pid=pid,
                            master=master,
                        )
                    with test.assertRaises(ChildProcessError):
                        os.waitpid(pid, os.WNOHANG)
                    with test.assertRaises(ProcessLookupError):
                        os.killpg(pid, 0)
                    _wait_for_process_absence(child_pid)
                    settled = True
                finally:
                    with contextlib.suppress(OSError):
                        os.close(master)
                    if not settled:
                        state = live_cli._observe_pty_leader(pid, allow_reap=False)
                        if not (state.ownership_lost or state.reaped or state.degraded):
                            group_signaled = False
                            try:
                                os.killpg(pid, signal.SIGKILL)
                            except OSError:
                                pass
                            else:
                                group_signaled = True
                            if group_signaled or state.terminal:
                                with contextlib.suppress(ChildProcessError):
                                    os.waitpid(pid, 0)
                    if child_pid is not None:
                        _wait_for_process_absence(child_pid)
                test.assertEqual(marker.exists(), cooperative)
                if cooperative:
                    test.assertEqual(marker.read_text(encoding="ascii"), str(child_pid))


def _pty_cleanup_fixture_source(*, marker: Path, cooperative: bool) -> str:
    detached_child_setup = "    os.setsid()\n" if cooperative else ""
    behavior = (
        """
def stop(_signal_number, _frame):
    os.kill(child, signal.SIGTERM)
    os.waitpid(child, 0)
    with open(marker, "w", encoding="ascii") as stream:
        stream.write(str(child))
    raise SystemExit(0)
signal.signal(signal.SIGINT, stop)
"""
        if cooperative
        else "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
    )
    return f"""
import os
import signal
import time
marker = {str(marker)!r}
ready_read, ready_write = os.pipe()
child = os.fork()
if child == 0:
    os.close(ready_read)
{detached_child_setup}    signal.signal(signal.SIGINT, signal.SIG_IGN)
    original_parent = os.getppid()
    parent_loss_deadline = time.monotonic() + 10.0
    os.write(ready_write, b"1")
    os.close(ready_write)
    while os.getppid() == original_parent and time.monotonic() < parent_loss_deadline:
        time.sleep(0.05)
    raise SystemExit(0)
os.close(ready_write)
if os.read(ready_read, 1) != b"1":
    raise SystemExit(2)
os.close(ready_read)
{behavior}
print(f"READY {{child}}", flush=True)
while True:
    signal.pause()
"""


def _wait_for_pty_fixture_ready(master: int) -> int:
    deadline = time.monotonic() + 5.0
    output = bytearray()
    while time.monotonic() < deadline:
        readable, _, _ = select.select((master,), (), (), 0.05)
        if not readable:
            continue
        try:
            output.extend(os.read(master, 65_536))
        except OSError as exc:
            if exc.errno == errno.EIO:
                break
            raise
        for line in output.replace(b"\r", b"").split(b"\n"):
            if line.startswith(b"READY "):
                return int(line.removeprefix(b"READY "))
    raise AssertionError("PTY cleanup fixture did not become ready")


def _wait_for_process_absence(process_id: int) -> None:
    deadline = time.monotonic() + 2.0
    while True:
        try:
            os.kill(process_id, 0)
        except ProcessLookupError:
            return
        if time.monotonic() >= deadline:
            raise AssertionError("PTY cleanup fixture child did not settle")
        time.sleep(0.01)


def _composition_options(*, scope: str) -> dict[str, object]:
    resource = str(uuid.UUID("12345678-1234-4234-9234-123456789abc"))
    descriptor_semantic = {
        "schema_id": "computer.resource.descriptor.trusted_host.v1",
        "display_label": "Local macOS computer",
        "target_kind": "local_current_host",
        "platform_family": "macos",
        "platform_release": "26.5.2",
        "platform_build": "25F84",
        "architecture": "arm64",
        "contract_steward_plugin_id": "ai.branespace.core.computer_resources",
        "contract_id": "computer.execute.trusted_host.posix_argv.v1",
        "contract_digest": (
            "sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c"
        ),
        "argument_transport_id": "posix_argv",
        "shell_profiles": [
            {
                "shell_profile_id": "shell.posix.sh.v1",
                "executable": "/bin/sh",
                "executable_revision": "sha256:" + "2" * 64,
                "dialect_id": "shell.posix.v1",
            }
        ],
        "principal_class": "current_user",
        "trust_class": "trusted_host",
        "containment": "none",
        "affordances": {
            "filesystem": "ambient",
            "network": "ambient",
            "persistence": "ambient",
            "stdin": "eof",
            "pty": "unsupported",
            "streaming": "buffered",
            "background": "unsupported",
            "descendant_lifetime": "unmanaged",
        },
        "limits": {
            "schema_id": "computer.execute.limits.direct_supervised.v1",
            "deadline_milliseconds": 120_000,
            "stdout_bytes": 786_432,
            "stderr_bytes": 786_432,
            "argument_count": 128,
            "argument_bytes": 8_192,
            "aggregate_argument_bytes": 65_536,
            "command_line_limit": None,
            "command_line_unit": "none",
            "concurrency": 1,
        },
    }
    descriptor_digest = (
        "sha256:"
        + hashlib.sha256(
            canonical_json_bytes(
                {
                    "canonical_json_protocol": "branespace.canonical_json.v1",
                    "digest_protocol": "computer.resource.descriptor_digest.v1",
                    "descriptor": descriptor_semantic,
                }
            )
        ).hexdigest()
    )
    return {
        "schema_id": "agent.run.sequential.composition_options.v1",
        "agent_provider_id": AGENT_PROVIDER_ID,
        "model_options": [
            {
                "model_provider_id": OLLAMA_INFERENCE_PROVIDER_ID,
                "model_id": INFERENCE_MODEL_ID,
            }
        ],
        "memory_bound_options": [
            {
                "memory_plugin_id": MEMORY_PLUGIN_ID,
                "memory_recall_provider_id": MEMORY_RECALL_PROVIDER_ID,
                "memory_observe_provider_id": MEMORY_OBSERVE_PROVIDER_ID,
                "memory_scope_id": scope,
            }
        ],
        "computer_options": [
            {
                "resource_reference": resource,
                "descriptor": {
                    **descriptor_semantic,
                    "resource_reference": resource,
                    "descriptor_revision": descriptor_digest,
                    "descriptor_digest": descriptor_digest,
                },
            }
        ],
    }


def _cli_resource_transcript(
    options: dict[str, object],
    *,
    execution_ready: bool,
    unavailable_code: str | None,
    multiplicity: int = 1,
) -> bytes:
    descriptor = options["computer_options"][0]["descriptor"]
    record = {
        "schema_id": "computer.resource.inspect_record.v1",
        "descriptor": descriptor,
        "execution_ready": execution_ready,
        "unavailable_code": unavailable_code,
    }
    projection = [record for _ in range(multiplicity)]
    return (
        b"\r\n".join(
            (
                b"Available computer resources:",
                canonical_json_bytes(projection),
                b"Type exactly: select <resource_reference>",
            )
        )
        + b"\r\n"
    )


def _runtime_projection(lock) -> dict[str, object]:
    return {
        "started": True,
        "source_error_count": 0,
        "source_conflict_count": 0,
        "lifecycle_error": None,
        "activation_error": None,
        "failed_import_count": 0,
        "failed_entrypoint_count": 0,
        "failed_provider_validation_count": 0,
        "provider_contract_sidecar_omitted_count": 0,
        "activated_plugin_omitted_count": 0,
        "activated_plugin_count": len(lock.plugins),
        "provider_contract_sidecar_count": len(lock.provider_sidecars),
        "activated_plugins": [
            {
                "plugin_id": item.plugin_id,
                "manifest_digest": item.activated_manifest_digest,
                "runtime_artifact_revision": item.runtime_artifact_revision,
            }
            for item in lock.plugins
        ],
        "provider_contract_sidecars": [item.public_mapping() for item in lock.provider_sidecars],
    }


if __name__ == "__main__":
    unittest.main()
