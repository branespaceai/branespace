from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.cli.commands.agentic import computer_executions as computer_cli
from branespace.app.cli.main import main
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_presenter import (
    LocalSequentialRunResponseConstructionInitialChallengePresenter,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    connect_plugin_database,
    plugin_database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OBSERVE_SUCCEEDED_REASON,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from tests.support.memory.operations.operation_plans import PROVIDER_ONE_PLUGIN_ID
from tests.system.agents.runs.response_construction.test_cli_runtime import (
    _BinaryStdout,
    _build_bound_response_cli_fixture,
    _cli_arguments,
    _sole_canonical_result,
)

_PRIVATE_LINK = "https://private.example/secret"
_PUBLIC_RESPONSE = f"before {_PRIVATE_LINK} after"


class SequentialResponseConstructionCliBoundMemoryRuntimeTests(unittest.TestCase):
    def test_real_main_bound_memory_zero_stage_preserves_observation_lane(self) -> None:
        handler_source = (
            "def handle(request, context):\n"
            "    context.recall_bound_memory()\n"
            f"    return {{'schema_version': 1, 'output': [{{'type': 'text', "
            f"'text': {_PUBLIC_RESPONSE!r}}}]}}\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            app_home, source_root, memory_call_logs = _build_bound_response_cli_fixture(
                Path(temporary),
                handler_source=handler_source,
            )
            stdout = _BinaryStdout()
            stderr = io.StringIO()
            stdin = SimpleNamespace(buffer=io.BytesIO(b"bound-memory goal"))

            with (
                patch("sys.stdin", stdin),
                patch("sys.stdout", stdout),
                patch("sys.stderr", stderr),
                patch.object(
                    computer_cli,
                    "_select_current_generation_resource",
                    return_value=0,
                ),
                patch.object(
                    LocalSequentialRunResponseConstructionInitialChallengePresenter,
                    "present",
                    return_value=True,
                ),
            ):
                exit_code = main(
                    [
                        *_cli_arguments(app_home, source_root, memory_mode="bound"),
                        "--response-construction",
                    ]
                )

            result = _sole_canonical_result(stdout.buffer.getvalue())
            memory_calls = tuple(
                path.read_text(encoding="utf-8").splitlines() if path.exists() else []
                for path in memory_call_logs
            )
            with closing(connect_existing_database(database_path(app_home))) as connection:
                memory_facts = tuple(
                    (
                        event.event_type,
                        event.payload.get("outcome_state"),
                        event.payload.get("outcome_reason"),
                        event.payload.get("observe_disposition"),
                        event.payload.get("observation_lane_state"),
                    )
                    for event in SQLiteEventStore(connection).list_events()
                    if "memory" in event.event_type or "observation" in event.event_type
                )
            with closing(
                connect_plugin_database(
                    plugin_database_path(app_home, plugin_id=PROVIDER_ONE_PLUGIN_ID)
                )
            ) as connection:
                provider_tables = tuple(
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
                    ).fetchall()
                )
                provider_observations = (
                    tuple(
                        row[0]
                        for row in connection.execute(
                            "SELECT observation_id FROM memory_observations ORDER BY observation_id"
                        ).fetchall()
                    )
                    if "memory_observations" in provider_tables
                    else ()
                )
            evidence = (
                result,
                stderr.getvalue(),
                memory_calls,
                memory_facts,
                provider_tables,
                provider_observations,
            )
            self.assertEqual(exit_code, 0, evidence)
            self.assertEqual(result["state"], "succeeded")
            self.assertEqual(result["observation_lane_state"], "succeeded", evidence)
            self.assertEqual(
                memory_calls,
                (
                    ["recall provider call sentinel", "observe provider call sentinel"],
                    [],
                ),
            )
            self.assertIn(
                (
                    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                    "success",
                    MEMORY_OBSERVE_SUCCEEDED_REASON,
                    "declined",
                    None,
                ),
                memory_facts,
            )
            self.assertIn(
                (SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE, None, None, None, "succeeded"),
                memory_facts,
            )
            self.assertIn("memory_observations", provider_tables)
            self.assertEqual(len(provider_observations), 1)
            self.assertEqual((stdout.buffer.write_calls, stdout.buffer.flush_calls), (1, 1))
            self.assertEqual(stderr.getvalue(), "")
            with closing(connect_existing_database(database_path(app_home))) as connection:
                runtime = SQLiteRuntimeStore(connection)
                job = runtime.get_job(result["job_id"])
                self.assertIsNotNone(job)
                assert job is not None
                self.assertIs(job.state, JobState.COMPLETED)
                self.assertEqual(
                    tuple(
                        tuple(row) for row in connection.execute("PRAGMA quick_check").fetchall()
                    ),
                    (("ok",),),
                )


if __name__ == "__main__":
    unittest.main()
