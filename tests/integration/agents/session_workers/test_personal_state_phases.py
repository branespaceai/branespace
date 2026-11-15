"""Native state phases keep uncertain acknowledgement distinct from known failure."""

import tempfile
import unittest
from contextlib import closing, contextmanager
from functools import partial
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.sessions.contracts.errors import AgentSessionOutcomeUnknown
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    configured_service,
    create_and_submit,
)


class PersonalStatePhaseUncertaintyTests(unittest.TestCase):
    def test_lost_commit_or_rollback_ack_is_not_a_known_terminal_failure_or_retry(self):
        for action in ("cancel", "settle", "fail", "recover"):
            for failure in (
                TransactionCommitOutcomeUnknownError,
                TransactionRollbackOutcomeUnknownError,
            ):
                with (
                    self.subTest(action=action, failure=failure.__name__),
                    tempfile.TemporaryDirectory() as root,
                ):
                    self.assert_uncertain_state(Path(root), action, failure)

    def assert_uncertain_state(self, root, action, failure):
        service, preset, revision = configured_service(root)
        submitted = create_and_submit(
            service, preset_id=preset, preset_revision=revision, suffix="uncertain-state"
        )
        home, generation = service.app_home, new_worker_generation_id()
        claimed = None if action == "cancel" else service.claim_next_turn(generation_id=generation)
        cancel = partial(
            service.cancel_turn,
            session_id=submitted.session_id,
            turn_id=submitted.turn_id,
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="uncertain-cancel",
            actor_id="local.node.operator",
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )
        if action == "settle":
            cancel()
        if action == "cancel":
            operation = cancel
        elif action == "recover":
            operation = service.reconcile_interrupted_turns
        else:
            arguments = dict(
                claimed=claimed,
                generation_id=generation,
                agent_run_invocation_id=None,
                job_id=None,
                run_id=None,
                move_id=None,
                actor_id="local.node.operator",
            )
            if action == "settle":
                operation = partial(service.settle_requested_cancellation, **arguments)
            else:
                operation = partial(
                    service.fail_turn,
                    **arguments,
                    reason_code="fixture_failure",
                    reason="Fixture failure.",
                    outcome_unknown=False,
                    model_invocation_terminal_event_id=None,
                    model_input_message_ids=(),
                    agent_run_authority_scope=None,
                )
        with closing(connect_database(database_path(home))) as connection:
            prior = SQLiteAgentSessionTurnStore(connection).get(submitted.turn_id)
            count = len(SQLiteEventStore(connection).list_events())
        original = SQLiteUnitOfWork.transaction
        attempts = []

        class AbortForLostRollbackAcknowledgement(Exception):
            pass

        @contextmanager
        def lose_acknowledgement(manager, **options):
            attempts.append(1)
            try:
                with original(manager, **options) as scope:
                    yield scope
                    if failure is TransactionRollbackOutcomeUnknownError:
                        raise AbortForLostRollbackAcknowledgement
            except AbortForLostRollbackAcknowledgement:
                raise failure("Fixture lost rollback acknowledgement.") from None
            raise failure("Fixture lost commit acknowledgement.")

        with (
            patch.object(SQLiteUnitOfWork, "transaction", lose_acknowledgement),
            self.assertRaises(AgentSessionOutcomeUnknown),
        ):
            operation()
        self.assertEqual(len(attempts), 1)
        with closing(connect_database(database_path(home))) as connection:
            current = SQLiteAgentSessionTurnStore(connection).get(submitted.turn_id)
            new_count = len(SQLiteEventStore(connection).list_events())
        if failure is TransactionRollbackOutcomeUnknownError:
            self.assertEqual((current, new_count), (prior, count))
        else:
            self.assertNotEqual(current, prior)
            self.assertGreater(new_count, count)
