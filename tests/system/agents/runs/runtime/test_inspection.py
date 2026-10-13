from __future__ import annotations

import hashlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing, suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from branespace.app.services.agents.runs.core.inspection import inspect_agent_run
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload_with_agent_run_initiator,
)
from branespace.kernel.services.agent_runs import AGENT_RUN_FACTS_UNAVAILABLE_REASON
from tests.support.agents.runs.facts import _rewind_completed_to_running
from tests.support.plugins.lifecycle import (
    activate_fixture_plugins,
    grant_fixture_authority,
    initialized_home,
    invoke_fixture,
    write_fixture_plugins,
)
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT

_HARNESS_MODULE = "tests.support.agents.release_resilience.hard_crash"
_OWNER_START_TIMEOUT_SECONDS = 45.0
_T1_TIMEOUT_SECONDS = 30.0
_CHILD_EXIT_TIMEOUT_SECONDS = 15.0


class SequentialAgentHardCrashRestartSystemTests(unittest.TestCase):
    def test_sigkill_after_real_computer_t1_is_readonly_unknown_and_quarantined(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            metadata_path = root / "owner-metadata.json"
            agent_call_log = root / "agent-worker-calls.log"
            computer_call_log = root / "computer-provider-calls.log"
            owner_stdout = root / "owner.stdout.log"
            owner_stderr = root / "owner.stderr.log"
            child_pids: tuple[int, ...] = ()
            process = _start_owner_process(
                root=root,
                metadata_path=metadata_path,
                agent_call_log=agent_call_log,
                computer_call_log=computer_call_log,
                stdout_path=owner_stdout,
                stderr_path=owner_stderr,
            )
            try:
                metadata = _wait_for_owner_metadata(
                    metadata_path,
                    process=process,
                    stderr_path=owner_stderr,
                )
                self.assertEqual(metadata["owner_pid"], process.pid)
                t1 = _wait_for_real_computer_t1(
                    metadata,
                    process=process,
                    stderr_path=owner_stderr,
                )
                self.assertEqual(t1["operation_state"], "intent_recorded")
                self.assertEqual(t1["move_state"], "running")
                self.assertEqual(
                    t1["reservation_schema_id"],
                    ("computer.execute.operation_record.run_delegated.v1"),
                )
                self.assertEqual(t1["reservation_operation_id"], t1["operation_id"])
                self.assertEqual(t1["terminal_event_id"], None)
                self.assertEqual(t1["provider_outcome"], None)

                agent_pid = _read_single_pid(agent_call_log)
                computer_pid = _read_single_pid(computer_call_log)
                child_pids = (agent_pid, computer_pid)
                self.assertEqual(len({process.pid, *child_pids}), 3)
                self.assertTrue(all(_process_exists(pid) for pid in child_pids))

                # This is the proof's only crash action: kill the Core/owner
                # process itself, not its clean-exec worker or provider supervisor.
                os.kill(process.pid, signal.SIGKILL)
                self.assertEqual(
                    process.wait(timeout=_CHILD_EXIT_TIMEOUT_SECONDS),
                    -signal.SIGKILL,
                )
                for pid in child_pids:
                    self.assertTrue(
                        _wait_for_process_exit(pid),
                        f"parent-loss child process {pid} did not exit",
                    )

                app_home = Path(metadata["app_home"])
                database = database_path(app_home)
                database_after_kill = _sha256(database)
                markers_after_kill = _marker_signatures(metadata)
                self.assertEqual(markers_after_kill["agent"]["line_count"], 1)
                self.assertEqual(markers_after_kill["computer"]["line_count"], 1)
                self.assertFalse(markers_after_kill["model"]["exists"])
                self.assertFalse(markers_after_kill["memory_primary"]["exists"])
                self.assertFalse(markers_after_kill["memory_secondary"]["exists"])

                probe = _run_restart_probe(
                    metadata_path=metadata_path,
                    operation_id=t1["operation_id"],
                )
                self.assertNotEqual(probe["probe_pid"], probe["owner_pid"])
                self.assertFalse(probe["owner_runtime_fixture_loaded"])
                self.assertTrue(probe["readers_have_no_effect_ports"])
                self.assertTrue(probe["database_unchanged"])
                self.assertEqual(probe["database_sha256_before"], database_after_kill)
                self.assertEqual(probe["database_sha256_after"], database_after_kill)
                self.assertTrue(probe["effect_markers_unchanged"])
                self.assertEqual(probe["effect_markers_before"], markers_after_kill)
                self.assertEqual(probe["effect_markers_after"], markers_after_kill)

                run_inspection = probe["run_inspection"]
                self.assertEqual(
                    (
                        run_inspection["classification"],
                        run_inspection["reason_code"],
                    ),
                    ("outcome_unknown", "computer_effect_outcome_unknown"),
                )
                run_record = run_inspection["record"]
                self.assertIsNotNone(run_record)
                self.assertEqual(
                    (
                        run_record["job_state"],
                        run_record["run_state"],
                        run_record["worker_custody_state"],
                        run_record["move_count"],
                        run_record["active_move_sequence"],
                        run_record["observation_lane_state"],
                        run_record["resource_quarantined"],
                    ),
                    (
                        "running",
                        "running",
                        "unproven",
                        1,
                        1,
                        "not_recorded",
                        True,
                    ),
                )
                move_items = run_record["move_page"]["items"]
                self.assertEqual(len(move_items), 1)
                self.assertEqual(
                    (
                        move_items[0]["move_type"],
                        move_items[0]["state"],
                        move_items[0]["validation_state"],
                        move_items[0]["reason_code"],
                    ),
                    (
                        "agent.run.computer_execution.v1",
                        "running",
                        "incomplete",
                        "move_in_progress",
                    ),
                )

                operation_inspection = probe["operation_inspection"]
                self.assertEqual(
                    (
                        operation_inspection["validation_state"],
                        operation_inspection["reason_code"],
                    ),
                    ("incomplete", "operation_outcome_unknown"),
                )
                operation_record = operation_inspection["record"]
                self.assertIsNotNone(operation_record)
                self.assertEqual(operation_record["state"], "intent_recorded")
                self.assertIsNone(operation_record["terminal_event_id"])
                self.assertIsNone(operation_record["provider_outcome"])
                self.assertTrue(operation_record["resource_quarantined"])

                facts = probe["durable_facts"]
                self.assertEqual(
                    (
                        facts["job_state"],
                        facts["run_state"],
                        facts["delegation_state"],
                        facts["delegation_terminal_reason"],
                        facts["allowance_reserved"],
                        facts["active_operation_id"],
                        facts["move_state"],
                        facts["operation_state"],
                        facts["provider_outcome"],
                        facts["terminal_event_id"],
                        facts["reservation_schema_id"],
                        facts["reservation_operation_id"],
                        facts["terminal_event_count"],
                        facts["computer_relation_count"],
                    ),
                    (
                        "running",
                        "running",
                        "exhausted",
                        None,
                        1,
                        t1["operation_id"],
                        "running",
                        "intent_recorded",
                        None,
                        None,
                        "computer.execute.operation_record.run_delegated.v1",
                        t1["operation_id"],
                        0,
                        0,
                    ),
                )
            finally:
                _cleanup_owner_process_group(process, child_pids=child_pids)


def _start_owner_process(
    *,
    root: Path,
    metadata_path: Path,
    agent_call_log: Path,
    computer_call_log: Path,
    stdout_path: Path,
    stderr_path: Path,
) -> subprocess.Popen[bytes]:
    command = (
        sys.executable,
        "-m",
        _HARNESS_MODULE,
        "owner",
        "--root",
        str(root),
        "--metadata",
        str(metadata_path),
        "--agent-call-log",
        str(agent_call_log),
        "--computer-call-log",
        str(computer_call_log),
    )
    with (
        stdout_path.open("wb") as stdout_stream,
        stderr_path.open("wb") as stderr_stream,
    ):
        return subprocess.Popen(
            command,
            cwd=REPOSITORY_ROOT,
            stdout=stdout_stream,
            stderr=stderr_stream,
            start_new_session=True,
        )


def _wait_for_owner_metadata(
    path: Path,
    *,
    process: subprocess.Popen[bytes],
    stderr_path: Path,
) -> dict[str, Any]:
    deadline = time.monotonic() + _OWNER_START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if path.is_file():
            value = json.loads(path.read_text(encoding="utf-8"))
            if type(value) is dict:
                return value
        if process.poll() is not None:
            raise AssertionError(_owner_failure(process, stderr_path=stderr_path))
        time.sleep(0.02)
    raise AssertionError("hard-crash owner did not publish its lifecycle identity")


def _wait_for_real_computer_t1(
    metadata: dict[str, Any],
    *,
    process: subprocess.Popen[bytes],
    stderr_path: Path,
) -> dict[str, Any]:
    path = database_path(Path(metadata["app_home"]))
    deadline = time.monotonic() + _T1_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(_owner_failure(process, stderr_path=stderr_path))
        try:
            with closing(connect_readonly_database(path)) as connection:
                row = connection.execute(
                    """
                    SELECT operation.operation_id,
                           operation.state AS operation_state,
                           operation.provider_outcome,
                           operation.terminal_event_id,
                           move.state AS move_state,
                           reservation.operation_schema_id AS reservation_schema_id,
                           reservation.operation_id AS reservation_operation_id
                    FROM agent_run_sequential_computer_operations AS operation
                    JOIN moves AS move ON move.id = operation.move_id
                    LEFT JOIN computer_execution_physical_resource_reservations AS reservation
                      ON reservation.physical_resource_lock_id = (
                          operation.physical_resource_lock_id
                      )
                    WHERE operation.run_id = ?
                    """,
                    (metadata["run_id"],),
                ).fetchone()
        except OSError, sqlite3.Error:
            row = None
        if row is not None and Path(metadata["computer_call_log"]).is_file():
            values = dict(row)
            if values["operation_state"] != "intent_recorded":
                raise AssertionError("computer operation passed T2 before owner crash")
            if _marker_line_count(Path(metadata["computer_call_log"])) == 1:
                return values
        time.sleep(0.01)
    raise AssertionError("hard-crash fixture did not reach provider entry after computer T1")


def _run_restart_probe(
    *,
    metadata_path: Path,
    operation_id: str,
) -> dict[str, Any]:
    completed = subprocess.run(
        (
            sys.executable,
            "-m",
            _HARNESS_MODULE,
            "restart-probe",
            "--metadata",
            str(metadata_path),
            "--operation-id",
            operation_id,
        ),
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if completed.returncode != 0:
        raise AssertionError(
            "fresh restart probe failed: "
            + (completed.stderr.strip() or completed.stdout.strip() or "no diagnostic")
        )
    value = json.loads(completed.stdout)
    if type(value) is not dict:
        raise AssertionError("fresh restart probe returned a malformed payload")
    return value


def _read_single_pid(path: Path) -> int:
    lines = path.read_text(encoding="utf-8").splitlines()
    if len(lines) != 1 or not lines[0].isascii() or not lines[0].isdecimal():
        raise AssertionError(f"process marker {path.name} is malformed")
    value = int(lines[0])
    if value < 1:
        raise AssertionError(f"process marker {path.name} is malformed")
    return value


def _marker_line_count(path: Path) -> int:
    try:
        return len(path.read_bytes().splitlines())
    except OSError:
        return 0


def _marker_signatures(metadata: dict[str, Any]) -> dict[str, dict[str, Any]]:
    paths = {
        "agent": Path(metadata["agent_call_log"]),
        "computer": Path(metadata["computer_call_log"]),
        "model": Path(metadata["model_call_log"]),
        "memory_primary": Path(metadata["memory_call_logs"][0]),
        "memory_secondary": Path(metadata["memory_call_logs"][1]),
    }
    return {name: _marker_signature(path) for name, path in sorted(paths.items())}


def _marker_signature(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False, "line_count": 0, "sha256": None}
    content = path.read_bytes()
    return {
        "exists": True,
        "line_count": len(content.splitlines()),
        "sha256": hashlib.sha256(content).hexdigest(),
    }


def _process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_for_process_exit(pid: int) -> bool:
    deadline = time.monotonic() + _CHILD_EXIT_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if not _process_exists(pid):
            return True
        time.sleep(0.02)
    return not _process_exists(pid)


def _cleanup_owner_process_group(
    process: subprocess.Popen[bytes],
    *,
    child_pids: tuple[int, ...],
) -> None:
    live = process.poll() is None or any(_process_exists(pid) for pid in child_pids)
    if live:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    if process.poll() is None:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _owner_failure(process: subprocess.Popen[bytes], *, stderr_path: Path) -> str:
    try:
        diagnostic = stderr_path.read_text(encoding="utf-8").strip()
    except OSError:
        diagnostic = ""
    return f"hard-crash owner exited early with {process.returncode}: " + (
        diagnostic or "no diagnostic"
    )


class AgentRunInspectionTests(unittest.TestCase):
    def test_fresh_process_completed_inspection_is_read_only_and_content_free(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            db_path = database_path(home)
            database_before = _sha256(db_path)

            completed = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    _FRESH_PROCESS_SCRIPT,
                    str(home),
                    result.job_id,
                ],
                cwd=REPOSITORY_ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
            database_after = _sha256(db_path)

        payload = json.loads(completed.stdout)
        self.assertEqual(payload["inspection_state"], "completed")
        self.assertEqual(
            payload["inspection_reason"],
            "agent run completed with canonical durable facts.",
        )
        self.assertEqual(payload["job_id"], result.job_id)
        self.assertEqual(payload["run_id"], result.run_id)
        self.assertEqual(payload["move_id"], result.move_id)
        self.assertEqual(payload["child_model_invocation_id"], result.child_model_invocation_id)
        self.assertEqual(payload["job_state"], "completed")
        self.assertEqual(payload["run_state"], "completed")
        self.assertEqual(payload["move_state"], "completed")
        self.assertIsNotNone(payload["relation_id"])
        self.assertIsNotNone(payload["outer_trace_event_id"])
        self.assertIsNone(payload["failure_closure_event_id"])
        self.assertEqual(payload["errors"], [])
        self.assertEqual(database_after, database_before)
        self.assertNotIn("transient goal", completed.stdout)
        self.assertNotIn("leaf model output", completed.stdout)

    def test_fresh_connection_failed_inspection_preserves_reason_and_shape(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="double")
            inspected = inspect_agent_run(
                home, result.job_id, storage_provider=sqlite_storage_provider(home)
            )

        self.assertEqual(inspected.inspection_state, "failed")
        self.assertEqual(inspected.inspection_reason, "bound_model_cardinality_violated")
        self.assertEqual(inspected.job_state, "failed")
        self.assertEqual(inspected.run_state, "failed")
        self.assertEqual(inspected.move_state, "failed")
        self.assertIsNotNone(inspected.relation_id)
        self.assertIsNotNone(inspected.outer_trace_event_id)
        self.assertIsNotNone(inspected.failure_closure_event_id)
        self.assertEqual(inspected.errors, ())

    def test_interrupted_inspection_preserves_fixed_descriptive_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                _rewind_completed_to_running(connection, result, remove_relation=True)

            inspected = inspect_agent_run(
                home, result.job_id, storage_provider=sqlite_storage_provider(home)
            )

        self.assertEqual(inspected.inspection_state, "interrupted")
        self.assertEqual(
            inspected.inspection_reason,
            "agent run has a canonical interrupted running state.",
        )
        self.assertEqual(inspected.job_state, "running")
        self.assertEqual(inspected.run_state, "running")
        self.assertEqual(inspected.move_state, "running")

    def test_missing_database_is_unavailable_without_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / "not-created" / ".branespace"
            inspected = inspect_agent_run(
                home, "job-1", storage_provider=sqlite_storage_provider(home)
            )

            self.assertFalse(home.exists())

        self.assertEqual(inspected.inspection_state, "unavailable")
        self.assertEqual(inspected.inspection_reason, AGENT_RUN_FACTS_UNAVAILABLE_REASON)
        self.assertEqual(inspected.errors, ("agent run durable facts could not be read.",))
        self.assertIsNone(inspected.job_state)

    def test_read_exception_is_unavailable_and_does_not_leak_exception(self) -> None:
        private_detail = "PRIVATE-DATABASE-FAILURE-DETAIL"
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            provider = SimpleNamespace(session=Mock(side_effect=RuntimeError(private_detail)))
            inspected = inspect_agent_run(home, result.job_id, storage_provider=provider)

        self.assertEqual(inspected.inspection_state, "unavailable")
        self.assertEqual(inspected.inspection_reason, AGENT_RUN_FACTS_UNAVAILABLE_REASON)
        self.assertEqual(inspected.errors, ("agent run durable facts could not be read.",))
        self.assertNotIn(private_detail, repr(inspected))

    def test_operation_scoped_malformed_fact_is_invalid_without_content_leakage(self) -> None:
        private_content = "PRIVATE-TRANSIENT-CONTENT"
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                intent = next(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
                )
                payload = dict(intent.payload)
                payload["unexpected_field"] = private_content
                connection.execute("DROP TRIGGER events_no_update")
                connection.execute(
                    "UPDATE events SET payload_json = ? WHERE id = ?",
                    (encode_canonical_json(payload), intent.id),
                )

            inspected = inspect_agent_run(
                home, result.job_id, storage_provider=sqlite_storage_provider(home)
            )

        self.assertEqual(inspected.inspection_state, "invalid")
        self.assertEqual(inspected.inspection_reason, "bound_model_provenance_invalid")
        self.assertTrue(inspected.errors)
        self.assertNotIn(private_content, repr(inspected))
        self.assertNotIn("unexpected_field", repr(inspected))

    def test_valid_v2_outer_trace_substituted_for_v1_child_is_structurally_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                child_trace = next(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
                    and event.payload.get("invocation_id") == result.child_model_invocation_id
                )
                replacement = capability_invocation_trace_payload_with_agent_run_initiator(
                    invocation_id="replacement-agent-run",
                    command_name="kernel.agent_runs.invoke",
                    command_origin="local.cli",
                    initiator=AgentRunInitiator.for_local_operator(
                        command_origin="local.cli"
                    ).payload,
                    capability_name="agent.run",
                    requested_provider_id="agent-provider",
                    selected_provider_id="agent-provider",
                    selected_provider_plugin_id="agent-plugin",
                    selected_capability_name="agent.run",
                    selected_risk_class="high",
                    invocation_state="succeeded",
                    invocation_reason="agent_run_completed",
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=None,
                )
                connection.execute("DROP TRIGGER events_no_update")
                connection.execute(
                    "UPDATE events SET payload_json = ? WHERE id = ?",
                    (encode_canonical_json(replacement), child_trace.id),
                )

            inspected = inspect_agent_run(
                home, result.job_id, storage_provider=sqlite_storage_provider(home)
            )

        self.assertEqual(inspected.inspection_state, "invalid")
        self.assertEqual(inspected.inspection_reason, "bound_model_provenance_invalid")
        self.assertTrue(inspected.errors)


def _invoke(root: Path, *, behavior: str):
    source_root = root / "plugins"
    write_fixture_plugins(source_root, behavior=behavior)
    home = initialized_home(root)
    activate_fixture_plugins(home, source_root)
    grant_fixture_authority(home, source_root)
    result = invoke_fixture(home, source_root)
    if result.job_id is None:
        raise AssertionError(f"fixture did not create a lifecycle: {result}")
    return home, result


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


_FRESH_PROCESS_SCRIPT = """
import json
import sys
from dataclasses import asdict
from pathlib import Path

from branespace.app.services.agents.runs.core.inspection import inspect_agent_run
from tests.support.substrate.home import sqlite_storage_provider

result = inspect_agent_run(
    Path(sys.argv[1]), sys.argv[2], storage_provider=sqlite_storage_provider(Path(sys.argv[1]))
)
payload = asdict(result)
payload["app_home"] = str(payload["app_home"])
print(json.dumps(payload, sort_keys=True))
"""


if __name__ == "__main__":
    unittest.main()
