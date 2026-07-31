from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.core.inspection import inspect_agent_run
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.kernel.domain.agents.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload_with_agent_run_initiator,
)
from branespace.kernel.services.agent_runs import AGENT_RUN_FACTS_UNAVAILABLE_REASON
from tests.support.agents.run_facts import _rewind_completed_to_running
from tests.support.plugins.lifecycle import (
    activate_fixture_plugins,
    grant_fixture_authority,
    initialized_home,
    invoke_fixture,
    write_fixture_plugins,
)
from tools.repository_paths import REPOSITORY_ROOT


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
            inspected = inspect_agent_run(home, result.job_id)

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

            inspected = inspect_agent_run(home, result.job_id)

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
            inspected = inspect_agent_run(home, "job-1")

            self.assertFalse(home.exists())

        self.assertEqual(inspected.inspection_state, "unavailable")
        self.assertEqual(inspected.inspection_reason, "database_missing")
        self.assertEqual(inspected.errors, ("database is missing.",))
        self.assertIsNone(inspected.job_state)

    def test_read_exception_is_unavailable_and_does_not_leak_exception(self) -> None:
        private_detail = "PRIVATE-DATABASE-FAILURE-DETAIL"
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with patch(
                "branespace.app.services.agent_runs.core.inspection.connect_readonly_database",
                side_effect=RuntimeError(private_detail),
            ):
                inspected = inspect_agent_run(home, result.job_id)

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

            inspected = inspect_agent_run(home, result.job_id)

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

            inspected = inspect_agent_run(home, result.job_id)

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

from branespace.app.services.agent_runs.core.inspection import inspect_agent_run

result = inspect_agent_run(Path(sys.argv[1]), sys.argv[2])
payload = asdict(result)
payload["app_home"] = str(payload["app_home"])
print(json.dumps(payload, sort_keys=True))
"""


if __name__ == "__main__":
    unittest.main()
