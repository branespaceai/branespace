from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspector,
)
from branespace.app.services.agents.runs.sequential.inspection.sqlite import (
    SQLiteSequentialInspectionSnapshotReader,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from tests.support.agents.sequential.runtime import sequential_runtime_fixture


class SequentialAgentDynamicMovesTests(unittest.TestCase):
    def test_seventeen_real_worker_moves_are_durable_and_inspectable(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    output = ()\n"
            "    for _ in range(17):\n"
            "        result = context.invoke_bound_model_inference("
            "layout=base, generation={})\n"
            "        output = tuple(result['output'])\n"
            "    return {'schema_version': 1, 'output': list(output)}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(result.state, "succeeded")
            self.assertEqual(result.response["move_count"], 17)
            self.assertEqual(
                arranged.model_call_log.read_text(encoding="utf-8").splitlines(),
                ["model.infer called"] * 17,
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                moves = SQLiteRuntimeStore(connection).list_moves_for_run(result.run_id)
            self.assertEqual(tuple(move.sequence for move in moves), tuple(range(1, 18)))
            self.assertTrue(
                all(
                    move.move_type == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
                    and move.state is MoveState.COMPLETED
                    for move in moves
                )
            )

            inspection = SequentialAgentRunInspector(
                SQLiteSequentialInspectionSnapshotReader(app_home=arranged.app_home)
            ).inspect(
                job_id=result.job_id,
                page_limit=17,
            )
            self.assertEqual(inspection.classification, "completed")
            self.assertIsNone(inspection.reason_code)
            self.assertIsNotNone(inspection.record)
            assert inspection.record is not None
            self.assertEqual(inspection.record["move_count"], 17)
            items = inspection.record["move_page"]["items"]
            self.assertEqual(tuple(item["sequence"] for item in items), tuple(range(1, 18)))
            self.assertTrue(
                all(
                    item["move_type"] == SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
                    and item["state"] == "completed"
                    and item["validation_state"] == "valid"
                    for item in items
                )
            )

    def test_full_prefix_validation_rejects_off_page_event_and_relation_corruption(
        self,
    ) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    output = ()\n"
            "    for _ in range(2):\n"
            "        result = context.invoke_bound_model_inference("
            "layout=base, generation={})\n"
            "        output = tuple(result['output'])\n"
            "    return {'schema_version': 1, 'output': list(output)}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)
            self.assertEqual(result.state, "succeeded", repr(result))
            self.assertEqual(result.response["move_count"], 2)

            inspector = SequentialAgentRunInspector(
                SQLiteSequentialInspectionSnapshotReader(app_home=arranged.app_home)
            )
            valid = inspector.inspect(
                job_id=result.job_id,
                after_sequence=1,
                page_limit=1,
            )
            self.assertEqual(valid.classification, "completed")

            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                first_move_id = connection.execute(
                    "SELECT id FROM moves WHERE run_id = ? AND sequence = 1",
                    (result.run_id,),
                ).fetchone()[0]
                intent = connection.execute(
                    """
                    SELECT id, actor_id
                    FROM events
                    WHERE event_type = ?
                      AND json_extract(payload_json, '$.move_id') = ?
                    """,
                    (AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE, first_move_id),
                ).fetchone()
                self.assertIsNotNone(intent)
                relation_id = connection.execute(
                    """
                    SELECT relation_id
                    FROM relation_participants
                    WHERE target_type = 'move' AND target_id = ?
                    """,
                    (first_move_id,),
                ).fetchone()[0]
                connection.execute("DROP TRIGGER events_no_update")
                connection.execute(
                    "UPDATE events SET actor_id = 'plugin.agent.forged' WHERE id = ?",
                    (intent["id"],),
                )

            invalid_event = inspector.inspect(
                job_id=result.job_id,
                after_sequence=1,
                page_limit=1,
            )
            self.assertEqual(
                (
                    invalid_event.classification,
                    invalid_event.reason_code,
                    invalid_event.record,
                ),
                ("invalid", "structural_invalid", None),
            )

            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                connection.execute(
                    "UPDATE events SET actor_id = ? WHERE id = ?",
                    (intent["actor_id"], intent["id"]),
                )
                connection.execute(
                    """
                    UPDATE relation_participants
                    SET role = 'forged_intent'
                    WHERE relation_id = ? AND target_type = 'event' AND target_id = ?
                    """,
                    (relation_id, intent["id"]),
                )

            invalid_relation = inspector.inspect(
                job_id=result.job_id,
                after_sequence=1,
                page_limit=1,
            )
            self.assertEqual(
                (
                    invalid_relation.classification,
                    invalid_relation.reason_code,
                    invalid_relation.record,
                ),
                ("invalid", "structural_invalid", None),
            )


if __name__ == "__main__":
    unittest.main()
