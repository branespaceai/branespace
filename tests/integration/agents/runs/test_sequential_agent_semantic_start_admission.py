from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime import agent_run_worker_semantic_protocol as semantic_protocol
from branespace.app.services.agent_runs.sequential.initial_challenge import (
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agent_runs.sequential.production_execution_preparation import (
    _claim_consumed_sequential_run_for_worker_launch,
    _launch_and_prepare_sequential_agent_run_execution,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from tests.integration.agents.runs.test_sequential_agent_initial_live_custody import (
    _arranged_live_bound,
    _present,
)


class SequentialAgentSemanticStartAdmissionTests(unittest.TestCase):
    def test_aggregate_refusal_occurs_before_worker_launch_and_is_not_retryable(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            initialized = _present(arranged)
            self.assertIs(
                initialized.state,
                SequentialRunInitialChallengeState.INITIALIZED,
            )
            assert initialized.live_custody is not None
            launch_claim = _claim_consumed_sequential_run_for_worker_launch(
                initialized.live_custody
            )
            gates = ComputerExecutionProcessGates()
            try:
                with (
                    closing(
                        connect_existing_database(database_path(arranged.base.app_home))
                    ) as connection,
                    patch.object(semantic_protocol, "_MAX_SEMANTIC_FRAME_BYTES", 1),
                    patch(
                        "branespace.app.services.agent_runs.sequential."
                        "production_execution_preparation."
                        "launch_agent_run_sequential_worker"
                    ) as launch,
                ):
                    refused = _launch_and_prepare_sequential_agent_run_execution(
                        launch_claim=launch_claim,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                    )
                    self.assertEqual(refused.state, "outcome_unknown")
                    launch.assert_not_called()

                    duplicate = _launch_and_prepare_sequential_agent_run_execution(
                        launch_claim=launch_claim,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                    )
                    self.assertEqual(duplicate.state, "unavailable")
                    launch.assert_not_called()
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)


if __name__ == "__main__":
    unittest.main()
