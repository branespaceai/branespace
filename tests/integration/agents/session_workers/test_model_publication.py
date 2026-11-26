from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.server.features.agents.agent_sessions import AgentSessionWorker
from branespace.app.services.agents.sessions import (
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.content.store import SQLiteStructuredContentStore
from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    _SuccessfulAgentRunCommand,
    configured_service,
    create_and_submit,
)


class ModelTurnPublicationTests(unittest.TestCase):
    def test_known_output_store_failure_closes_turn_and_preserves_successful_run(self):
        self._exercise("store_failure", "failed")

    def test_unknown_publication_closes_turn_without_replaying_successful_run(self):
        self._exercise("unknown", "outcome_unknown")

    def test_lost_completion_acknowledgement_preserves_committed_output(self):
        self._exercise("committed_unknown", "completed")

    def test_known_publication_failure_settles_requested_cancellation(self):
        self._exercise("cancelled_failure", "cancelled")

    def test_disclosed_basic_text_and_cancellation_share_the_current_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            service, preset_id, revision = configured_service(Path(directory))
            create_and_submit(
                service, preset_id=preset_id, preset_revision=revision, suffix="captured-claim"
            )
            generation = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation)
            options = dict(claimed=claimed, generation_id=generation)
            self.assertEqual(
                service.read_submitted_request_blocks(**options, _include_cancellation=True),
                (service.read_submitted_request_blocks(**options), False),
            )
            service.cancel_turn(
                session_id=claimed.conversation_id,
                turn_id=claimed.turn_id,
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="cancel-captured-claim",
            )
            self.assertEqual(
                service.read_submitted_request_blocks(**options, _include_cancellation=True),
                ((), True),
            )
            self.assertEqual(service.settle_requested_cancellation(**options).state, "cancelled")

    def _exercise(self, failure, expected_state):
        with tempfile.TemporaryDirectory() as directory:
            service, preset_id, revision = configured_service(Path(directory))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=revision,
                suffix=failure,
            )
            generation = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation)
            self.assertIsNotNone(claimed)
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=generation,
            )
            complete = service.complete_turn
            publish = SQLiteStructuredContentStore.publish

            def fail_after_body_insert(store, **kwargs):
                publish(store, **kwargs)
                raise ObjectStoreIntegrityError("injected database body publication failure")

            def completion(**kwargs):
                if failure == "store_failure":
                    with patch.object(
                        SQLiteStructuredContentStore, "publish", fail_after_body_insert
                    ):
                        return complete(**kwargs)
                if failure == "committed_unknown":
                    complete(**kwargs)
                if failure == "cancelled_failure":
                    service.cancel_turn(
                        session_id=submitted.session_id,
                        turn_id=submitted.turn_id,
                        command_origin="local.http",
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key="cancel-publication",
                    )
                    raise AgentSessionUnavailable("injected known publication failure")
                raise AgentSessionOutcomeUnknown("injected lost publication acknowledgement")

            with patch.object(service, "complete_turn", side_effect=completion):
                asyncio.run(worker._execute_claim(claimed))
            turn = service.get_turn(session_id=submitted.session_id, turn_id=submitted.turn_id)
            self.assertEqual(turn.state, expected_state)
            self.assertEqual(command.invocation_count, 1)
            self.assertEqual(turn.run_id, command.run_id)
            self.assertEqual(turn.agent_run_invocation_id, command.invocation_id)
            self.assertEqual(bool(turn.output_text_blocks), expected_state == "completed")
            with closing(connect_database(database_path(service.app_home))) as connection:
                run_state = connection.execute(
                    "SELECT state FROM runs WHERE id = ?",
                    (command.run_id,),
                ).fetchone()[0]
                lineage = connection.execute(
                    "SELECT COUNT(*) FROM relations WHERE relation_type = ?",
                    ("core.message.used_as_model_invocation_input",),
                ).fetchone()[0]
                body_count = connection.execute(
                    "SELECT COUNT(*) FROM structured_content_references"
                ).fetchone()[0]
            self.assertEqual(run_state, "completed")
            self.assertEqual(lineage, 1)
            self.assertEqual(body_count, 2 if expected_state == "completed" else 1)
            next_turn = service.submit_turn(
                session_id=submitted.session_id,
                preset_id=preset_id,
                preset_revision=revision,
                model_id=None,
                text_blocks=("Continue after settlement",),
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="next-message",
            ).turn
            self.assertEqual(next_turn.state, "queued")


if __name__ == "__main__":
    unittest.main()
