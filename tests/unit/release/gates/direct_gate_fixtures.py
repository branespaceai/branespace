"""Disposable direct-gate inputs and process doubles shared by runner and installed-core tests."""

from __future__ import annotations

import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, call, patch

from tools.compatibility.compatibility_lock import canonical_json_bytes
from tools.release_gate_runner import gates as release_gates
from tools.release_gate_runner import source_custody
from tools.release_gate_runner.coordinates import InputSnapshot, digest
from tools.release_gate_runner.publication import direct_evidence_bytes
from tools.release_support.identity import DEV_LOCK_SHA256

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


class _RunnerFixture:
    def __init__(
        self,
        root: Path,
        *,
        gate_id: str,
        working_role: str = "core_runtime",
        command_template: str | None = None,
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
        self.snapshot = _snapshot(
            gate_id, working_role=working_role, command_template=command_template
        )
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
        self.base_home = self.root / "base-home"
        self.environment = {
            "HOME": str(self.base_home),
            "PATH": "/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
            "BRANESPACE_CORE_ROOT": "/ambient/core",
            "BRANESPACE_REPO": "/ambient/repository",
        }

    def add_artifacts(self, directory: Path, *, mode: int = 0o777) -> Path:
        directory.mkdir(mode=mode)
        self.arguments["artifact_directory"] = directory
        return directory

    @contextmanager
    def patched_checkouts(self, materialize: Mock):
        repositories, checkouts = Mock(), Mock()
        with (
            patch.object(release_gates, "sanitized_environment", return_value=self.environment),
            patch.object(release_gates, "require_repositories_current", repositories),
            patch.object(source_custody, "require_repository_pin", checkouts),
            patch.object(release_gates, "materialize_pinned_checkout", materialize),
        ):
            yield repositories, checkouts

    def checkout_call(self, source: object, role: str, pin: str):
        return call(
            source,
            expected_commit=pin,
            role=role,
            workspace=self.base_home,
            environment=self.environment,
        )


class _FakeProcess:
    pid = 999_999

    def wait(self, timeout: float | None = None) -> int:
        del timeout
        return 0


@contextmanager
def _patched_runner(
    snapshot: InputSnapshot,
    *,
    run_process: object,
    snapshots: list[InputSnapshot] | None = None,
):
    with (
        patch.object(release_gates, "require_isolated_release_interpreter"),
        patch.object(release_gates, "inspect_locked_wheelhouse"),
        patch.object(release_gates, "_require_distinct_input_roots"),
        patch.object(
            release_gates, "load_input_snapshot", side_effect=snapshots, return_value=snapshot
        ),
        patch.object(
            release_gates,
            "authenticate_python",
            side_effect=lambda path, **kwargs: Path(path).absolute(),
        ),
        patch.object(release_gates, "require_repositories_current"),
        patch.object(source_custody, "require_repository_pin"),
        patch.object(
            release_gates,
            "materialize_pinned_checkout",
            side_effect=lambda source, **kwargs: source,
        ),
        patch.object(release_gates, "run_gate_process", run_process),
    ):
        yield


def _snapshot(
    gate_id: str,
    *,
    working_role: str = "core_runtime",
    command_template: str | None = None,
) -> InputSnapshot:
    lock = _lock_fixture()
    procedures = _procedures_fixture(gate_id, working_role=working_role)
    if command_template is not None:
        procedures["procedures"][gate_id]["command_template"] = command_template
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
            "core": {"repository_id": "branespace", "commit": PIN},
            "ollama_provider": {"repository_id": "provider.ollama", "commit": OTHER_PINS[0]},
            "openai_provider": {"repository_id": "provider.openai", "commit": OTHER_PINS[1]},
            "public_text_link_filter": {
                "repository_id": "provider.public_text_link_filter",
                "commit": OTHER_PINS[2],
            },
            "agentic_engine": {"repository_id": "agentic_engine", "commit": OTHER_PINS[3]},
            "memory": {"repository_id": "memory", "commit": OTHER_PINS[4]},
            "macos_computer_resource": {
                "repository_id": "agentic_computer_resource_local",
                "commit": OTHER_PINS[5],
            },
            "spatial_local_lexical": {
                "repository_id": "spatial.local_lexical",
                "commit": OTHER_PINS[6],
            },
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
        "release_version": "0.1.0rc1",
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
        },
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
