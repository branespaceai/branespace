from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.agent_runs.sequential.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agent_runs.sequential.inspection import (
    SequentialAgentRunInspector,
)
from branespace.app.services.agent_runs.sequential.lifecycle_types import (
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
)
from branespace.app.services.agent_runs.sequential.sqlite_inspection import (
    SQLiteSequentialInspectionSnapshotReader,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.extensions.runtime import MoveState
from tests.support.agents.sequential_runtime import sequential_runtime_fixture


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


if __name__ == "__main__":
    unittest.main()
