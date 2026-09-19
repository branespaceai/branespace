from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.extensions.runtime import MoveState
from tests.support.agents.sequential.runtime import sequential_runtime_fixture


class SequentialAgentCrossRoleCallbackSystemTests(unittest.TestCase):
    def test_computer_model_computer_uses_current_durable_delegation_revisions(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    payload = {'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'cross-role'], 'cwd': '/tmp'}\n"
            "    first = context.execute_bound_computer(request=payload)\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    inferred = context.invoke_bound_model_inference("
            "layout=base, generation={})\n"
            "    second = context.execute_bound_computer(request=payload)\n"
            "    text = '|'.join((first['response']['outcome'], "
            "inferred['output'][0]['text'], second['response']['outcome']))\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': text}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                model_output_text="revision-refreshed",
                computer_allowance=2,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(result.state, "succeeded", repr(result))
            self.assertEqual(result.response["move_count"], 3)
            self.assertEqual(
                result.response["output"],
                [
                    {
                        "type": "text",
                        "text": "launch_failed|revision-refreshed|launch_failed",
                    }
                ],
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                moves = SQLiteRuntimeStore(connection).list_moves_for_run(result.run_id)
                delegation = connection.execute(
                    """
                    SELECT revision, state, allowance_reserved, next_allowance_ordinal
                    FROM agent_run_sequential_delegations
                    WHERE run_id = ?
                    """,
                    (result.run_id,),
                ).fetchone()

            self.assertEqual(
                [move.move_type for move in moves],
                [
                    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
                    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
                    SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
                ],
            )
            self.assertEqual(
                [move.payload["delegation_revision_at_admission"] for move in moves],
                [2, 3, 4],
            )
            self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
            self.assertEqual(tuple(delegation), (6, "closed", 2, 3))


if __name__ == "__main__":
    unittest.main()
