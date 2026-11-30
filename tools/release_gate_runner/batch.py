"""Schedule independent canonical gates. Each child retains the normal evidence authority."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.python_environment import require_isolated_release_interpreter
from tools.release_gate_runner.coordinates import (
    FINAL_GATE_ID,
    canonical_regular_file,
    load_input_snapshot,
    require_runtime_pin,
    required_mapping,
    required_string,
    uses_installed_python,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


def independent_procedures(registry: Mapping[str, object]) -> list[tuple[str, bool]]:
    procedures = required_mapping(registry, "procedures")
    candidates = []
    for gate_id in procedures:
        item = required_mapping(procedures, gate_id)
        if item.get("evidence_source") != "direct" or item.get("details_kind") != "generic":
            continue
        # The rebuild creates a named output. Final closeout consumes every earlier receipt.
        if gate_id in {"core_artifact_build", FINAL_GATE_ID}:
            continue
        template = required_string(item, "command_template")
        needs_artifacts = "{artifact_directory}" in template or uses_installed_python(template)
        candidates.append((int(item["timeout_seconds"]), gate_id, needs_artifacts))
    return [
        (gate, artifacts)
        for _, gate, artifacts in sorted(candidates, key=lambda row: (-row[0], row[1]))
    ]


def dispatch(
    gates: Sequence[tuple[str, bool]], jobs: int, run: Callable[[str, bool], bool]
) -> None:
    """Stop admitting new work on a failure. Let already started children settle normally."""
    if not 1 <= jobs <= 4:
        raise ReleaseValidationError("choose between one and four parallel gate processes")
    remaining = iter(gates)
    failures: list[str] = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        pending = {}
        while True:
            while not failures and len(pending) < jobs:
                item = next(remaining, None)
                if item is None:
                    break
                gate_id, artifacts = item
                pending[pool.submit(run, gate_id, artifacts)] = gate_id
            if not pending:
                break
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in finished:
                gate = pending.pop(future)
                if not future.result():
                    failures.append(gate)
    if failures:
        raise ReleaseValidationError("canonical gate failures: " + ", ".join(sorted(failures)))


def run_batch(
    *, runtime_pin: str, lock: Path, artifact_dir: Path, jobs: int, common: Sequence[str]
) -> None:
    require_isolated_release_interpreter(context="parallel acceptance gate scheduling")
    snapshot = load_input_snapshot(canonical_regular_file(lock, label="compatibility lock"))
    require_runtime_pin(snapshot.lock, runtime_pin)
    gates = independent_procedures(snapshot.procedures)
    release_tool = REPOSITORY_ROOT / "tools/core_release/release.py"

    def run(gate: str, artifacts: bool) -> bool:
        start = time.monotonic()
        command = [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(release_tool),
            "run-gate",
            "--gate",
            gate,
            *common,
        ]
        if artifacts:
            command.extend(("--artifact-dir", str(artifact_dir)))
        result = subprocess.run(command, check=False)
        print(
            f"release gate {gate} exit={result.returncode} elapsed={time.monotonic() - start:.1f}s",
            flush=True,
        )
        return result.returncode == 0

    dispatch(gates, jobs, run)
