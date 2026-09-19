"""Real-process support for the sequential T1 hard-crash restart proof.

The owner mode composes the repository's real sequential coordinator, clean-exec
agent worker, computer T1 transaction, shared physical-resource reservation,
and dedicated provider supervisor.  The restart-probe mode deliberately imports
only the metadata-only SQLite inspectors and opens no runtime/effect surface.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

_METADATA_SCHEMA_ID = "test.sequential.hard_crash.owner_metadata.v1"
_FIXTURE_PLATFORM_FAMILY = "macos"
_FIXTURE_PLATFORM_RELEASE = "15.5"
_FIXTURE_PLATFORM_BUILD = "24F74"
_FIXTURE_ARCHITECTURE = "arm64"
_COMPUTER_TERMINAL_EVENT_TYPE = "kernel.computer.execution.run_delegated.terminal_recorded"
_COMPUTER_RELATION_TYPE = "core.move.attempted_computer_execution"


def run_owner(
    *,
    root: Path,
    metadata_path: Path,
    agent_call_log: Path,
    computer_call_log: Path,
) -> None:
    """Run one real sequential execution until the parent test kills this process."""

    from unittest.mock import patch

    import tests.support.agents.sequential.runtime as runtime_fixtures
    from branespace.app.runtime.computer.host import ComputerHostFacts
    from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
        SequentialAgentRunCoordinator,
    )
    from branespace.app.services.extensions.runtime.computer import computer_mount_state
    from tests.support.agents.sequential.runtime import sequential_runtime_fixture

    exact_computer_writer = runtime_fixtures._write_computer_plugin

    def write_marked_blocking_computer(
        source_root: Path,
        *,
        response_payload: Mapping[str, object],
        cancel_response_on_signal: bool = False,
    ) -> None:
        if cancel_response_on_signal is not True:
            raise AssertionError("hard-crash fixture computer must wait for cancellation")
        exact_computer_writer(
            source_root,
            response_payload=response_payload,
            cancel_response_on_signal=True,
        )
        runtime_path = source_root / "sequential_computer" / "runtime.py"
        source = runtime_path.read_text(encoding="utf-8")
        host_import = (
            "from branespace.app.runtime.computer.host import "
            "resolve_local_macos_computer_host_facts\n"
        )
        host_resolution = "    facts = resolve_local_macos_computer_host_facts()\n"
        import_marker = "import time\n"
        handler_marker = "def execute(request, context):\n"
        host_fields = {
            "        platform_family=facts.platform_family,\n": (
                f"        platform_family={_FIXTURE_PLATFORM_FAMILY!r},\n"
            ),
            "        platform_release=facts.platform_release,\n": (
                f"        platform_release={_FIXTURE_PLATFORM_RELEASE!r},\n"
            ),
            "        platform_build=facts.platform_build,\n": (
                f"        platform_build={_FIXTURE_PLATFORM_BUILD!r},\n"
            ),
            "        architecture=facts.architecture,\n": (
                f"        architecture={_FIXTURE_ARCHITECTURE!r},\n"
            ),
        }
        if (
            source.count(host_import) != 1
            or source.count(host_resolution) != 1
            or source.count(import_marker) != 1
            or source.count(handler_marker) != 1
            or any(source.count(marker) != 1 for marker in host_fields)
        ):
            raise AssertionError("sequential computer fixture source changed")
        source = source.replace(host_import, "", 1)
        source = source.replace(host_resolution, "", 1)
        for marker, replacement in host_fields.items():
            source = source.replace(marker, replacement, 1)
        source = source.replace(import_marker, "import os\nimport time\n", 1)
        marked_handler = (
            handler_marker
            + f"    with open({str(computer_call_log)!r}, 'a', encoding='utf-8') as stream:\n"
            + "        stream.write(str(os.getpid()) + '\\n')\n"
            + "        stream.flush()\n"
            + "        os.fsync(stream.fileno())\n"
        )
        runtime_path.write_text(
            source.replace(handler_marker, marked_handler, 1),
            encoding="utf-8",
        )

    fixture_host_facts = ComputerHostFacts(
        platform_family=_FIXTURE_PLATFORM_FAMILY,
        platform_release=_FIXTURE_PLATFORM_RELEASE,
        platform_build=_FIXTURE_PLATFORM_BUILD,
        architecture=_FIXTURE_ARCHITECTURE,
        host_principal_revision="fixture-host-principal-revision-v1",
    )
    with (
        patch.object(
            runtime_fixtures,
            "_write_computer_plugin",
            new=write_marked_blocking_computer,
        ),
        patch.object(
            computer_mount_state,
            "resolve_local_macos_computer_host_facts",
            return_value=fixture_host_facts,
        ),
        sequential_runtime_fixture(
            root,
            handler_source=_agent_handler_source(agent_call_log),
            memory_mode="bound",
            computer_allowance=1,
            computer_cancel_response_on_signal=True,
        ) as arranged,
    ):
        prepared = object.__getattribute__(arranged.custody, "_prepared")
        session = prepared.session
        _publish_json(
            metadata_path,
            {
                "schema_id": _METADATA_SCHEMA_ID,
                "schema_version": 1,
                "owner_pid": os.getpid(),
                "app_home": str(arranged.app_home),
                "job_id": session.job.id,
                "run_id": session.run.id,
                "delegation_id": session.delegation.delegation_id,
                "worker_generation_id": arranged.worker.worker_generation_id,
                "physical_resource_lock_id": (arranged.computer_resource.physical_resource_lock_id),
                "agent_call_log": str(agent_call_log),
                "computer_call_log": str(computer_call_log),
                "model_call_log": str(arranged.model_call_log),
                "memory_call_logs": [str(path) for path in arranged.memory_call_logs],
            },
        )
        result = SequentialAgentRunCoordinator().execute(arranged.custody)
        raise RuntimeError(
            f"hard-crash owner returned before SIGKILL ({result.state}/{result.reason_code})"
        )


def inspect_after_restart(
    *,
    metadata_path: Path,
    operation_id: str,
) -> Mapping[str, Any]:
    """Inspect the killed owner's durable prefix without any effect-bearing port."""

    from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.inspection import (
        SequentialRunComputerOperationInspector,
    )
    from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.sqlite_inspection import (
        SQLiteSequentialRunComputerOperationInspectionSnapshotReader,
    )
    from branespace.app.services.agents.runs.sequential.inspection.inspection import (
        SequentialAgentRunInspector,
    )
    from branespace.app.services.agents.runs.sequential.inspection.sqlite import (
        SQLiteSequentialInspectionSnapshotReader,
    )
    from branespace.data_layer.sqlite.database.manager import database_path

    metadata = _read_metadata(metadata_path)
    app_home = Path(metadata["app_home"])
    job_id = metadata["job_id"]
    database = database_path(app_home)
    marker_paths = _effect_marker_paths(metadata)
    database_before = _sha256(database)
    markers_before = _marker_signatures(marker_paths)

    run_reader = SQLiteSequentialInspectionSnapshotReader(app_home=app_home)
    operation_reader = SQLiteSequentialRunComputerOperationInspectionSnapshotReader(
        app_home=app_home
    )
    run_inspection = SequentialAgentRunInspector(run_reader).inspect(
        job_id=job_id,
        after_sequence=0,
        page_limit=32,
    )
    operation_inspection = SequentialRunComputerOperationInspector(operation_reader).inspect(
        operation_id=operation_id
    )
    durable_facts = _read_durable_facts(
        database=database,
        job_id=job_id,
        run_id=metadata["run_id"],
        operation_id=operation_id,
    )

    markers_after = _marker_signatures(marker_paths)
    database_after = _sha256(database)
    effect_port_names = (
        "invoke_provider",
        "launch_worker",
        "observe_memory",
        "invoke_observer",
        "resume_run",
    )
    return {
        "probe_pid": os.getpid(),
        "owner_pid": metadata["owner_pid"],
        "run_inspection": run_inspection.to_payload(),
        "operation_inspection": operation_inspection.to_payload(),
        "durable_facts": durable_facts,
        "database_unchanged": database_before == database_after,
        "database_sha256_before": database_before,
        "database_sha256_after": database_after,
        "effect_markers_unchanged": markers_before == markers_after,
        "effect_markers_before": markers_before,
        "effect_markers_after": markers_after,
        "readers_have_no_effect_ports": all(
            not hasattr(reader, name)
            for reader in (run_reader, operation_reader)
            for name in effect_port_names
        ),
        "owner_runtime_fixture_loaded": ("tests.support.agents.sequential.runtime" in sys.modules),
    }


def _agent_handler_source(agent_call_log: Path) -> str:
    return (
        "import os\n\n"
        "def handle(request, context):\n"
        f"    with open({str(agent_call_log)!r}, 'a', encoding='utf-8') as stream:\n"
        "        stream.write(str(os.getpid()) + '\\n')\n"
        "        stream.flush()\n"
        "        os.fsync(stream.fileno())\n"
        "    context.execute_bound_computer(request={"
        "'schema_version': 1, 'executable': '/bin/printf', "
        "'arguments': ['%s', 'hard-crash-before-t2'], 'cwd': '/tmp'})\n"
        "    return {'schema_version': 1, 'output': "
        "[{'type': 'text', 'text': 'unexpected-return'}]}\n"
    )


def _publish_json(path: Path, payload: Mapping[str, object]) -> None:
    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(path.name + ".draft")
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n"
    with draft.open("x", encoding="utf-8") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    draft.replace(path)


def _read_metadata(path: Path) -> Mapping[str, Any]:
    value = json.loads(path.expanduser().resolve().read_text(encoding="utf-8"))
    if (
        type(value) is not dict
        or value.get("schema_id") != _METADATA_SCHEMA_ID
        or value.get("schema_version") != 1
    ):
        raise ValueError("hard-crash owner metadata is invalid")
    required_text = (
        "app_home",
        "job_id",
        "run_id",
        "delegation_id",
        "physical_resource_lock_id",
        "agent_call_log",
        "computer_call_log",
        "model_call_log",
    )
    if any(type(value.get(name)) is not str or not value[name] for name in required_text):
        raise ValueError("hard-crash owner metadata is incomplete")
    memory_logs = value.get("memory_call_logs")
    if (
        type(memory_logs) is not list
        or len(memory_logs) != 2
        or any(type(item) is not str or not item for item in memory_logs)
        or type(value.get("owner_pid")) is not int
        or value["owner_pid"] < 1
    ):
        raise ValueError("hard-crash owner metadata is incomplete")
    return value


def _effect_marker_paths(metadata: Mapping[str, Any]) -> Mapping[str, Path]:
    return {
        "agent": Path(metadata["agent_call_log"]),
        "computer": Path(metadata["computer_call_log"]),
        "model": Path(metadata["model_call_log"]),
        "memory_primary": Path(metadata["memory_call_logs"][0]),
        "memory_secondary": Path(metadata["memory_call_logs"][1]),
    }


def _marker_signatures(paths: Mapping[str, Path]) -> Mapping[str, Mapping[str, Any]]:
    return {name: _marker_signature(path) for name, path in sorted(paths.items())}


def _marker_signature(path: Path) -> Mapping[str, Any]:
    resolved = path.expanduser().resolve()
    if not resolved.exists():
        return {"exists": False, "line_count": 0, "sha256": None}
    content = resolved.read_bytes()
    return {
        "exists": True,
        "line_count": len(content.splitlines()),
        "sha256": hashlib.sha256(content).hexdigest(),
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.expanduser().resolve().read_bytes()).hexdigest()


def _json_compatible(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_compatible(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_compatible(item) for item in value]
    return value


def _read_durable_facts(
    *,
    database: Path,
    job_id: str,
    run_id: str,
    operation_id: str,
) -> Mapping[str, Any]:
    from contextlib import closing

    from branespace.data_layer.sqlite.database.manager import connect_readonly_database

    with closing(connect_readonly_database(database)) as connection:
        connection.execute("BEGIN")
        row = connection.execute(
            """
            SELECT job.state AS job_state,
                   run.state AS run_state,
                   delegation.state AS delegation_state,
                   delegation.terminal_reason AS delegation_terminal_reason,
                   delegation.allowance_reserved AS allowance_reserved,
                   delegation.active_operation_id AS active_operation_id,
                   move.state AS move_state,
                   operation.state AS operation_state,
                   operation.provider_outcome AS provider_outcome,
                   operation.terminal_event_id AS terminal_event_id,
                   reservation.operation_schema_id AS reservation_schema_id,
                   reservation.operation_id AS reservation_operation_id
            FROM jobs AS job
            JOIN runs AS run ON run.job_id = job.id
            JOIN agent_run_sequential_delegations AS delegation
              ON delegation.run_id = run.id
            JOIN agent_run_sequential_computer_operations AS operation
              ON operation.run_id = run.id
            JOIN moves AS move ON move.id = operation.move_id
            LEFT JOIN computer_execution_physical_resource_reservations AS reservation
              ON reservation.physical_resource_lock_id = operation.physical_resource_lock_id
            WHERE job.id = ? AND run.id = ? AND operation.operation_id = ?
            """,
            (job_id, run_id, operation_id),
        ).fetchone()
        if row is None:
            raise AssertionError("hard-crash durable operation prefix is missing")
        terminal_event_count = connection.execute(
            """
            SELECT COUNT(*)
            FROM events
            WHERE event_type = ?
              AND json_extract(payload_json, '$.operation_id') = ?
            """,
            (_COMPUTER_TERMINAL_EVENT_TYPE, operation_id),
        ).fetchone()[0]
        relation_count = connection.execute(
            "SELECT COUNT(*) FROM relations WHERE relation_type = ?",
            (_COMPUTER_RELATION_TYPE,),
        ).fetchone()[0]
        connection.execute("ROLLBACK")
    return {
        **dict(row),
        "terminal_event_count": terminal_event_count,
        "computer_relation_count": relation_count,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    owner = commands.add_parser("owner")
    owner.add_argument("--root", type=Path, required=True)
    owner.add_argument("--metadata", type=Path, required=True)
    owner.add_argument("--agent-call-log", type=Path, required=True)
    owner.add_argument("--computer-call-log", type=Path, required=True)
    probe = commands.add_parser("restart-probe")
    probe.add_argument("--metadata", type=Path, required=True)
    probe.add_argument("--operation-id", required=True)
    arguments = parser.parse_args(argv)
    if arguments.command == "owner":
        run_owner(
            root=arguments.root,
            metadata_path=arguments.metadata,
            agent_call_log=arguments.agent_call_log,
            computer_call_log=arguments.computer_call_log,
        )
        return 0
    result = inspect_after_restart(
        metadata_path=arguments.metadata,
        operation_id=arguments.operation_id,
    )
    print(json.dumps(_json_compatible(result), sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
