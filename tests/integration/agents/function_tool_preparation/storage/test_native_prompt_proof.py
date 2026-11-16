"""Each native adapter refuses drift after a prompt's earlier checked history."""

import multiprocessing
import os
import unittest
from dataclasses import replace
from importlib import import_module
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
)
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from tests.integration.agents.function_tool_preparation.storage import fixture, test_profile
from tests.integration.agents.function_tool_preparation.storage import (
    test_prompt_proof as history_fixture,
)
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.database import process_destination


def _write_projection(session, dialect, message, replacement):
    table = "[__core__].relation_participants" if dialect == "sqlserver" else "relation_participants"
    marker = (lambda name: ":" + name) if dialect == "oracle" else lambda name: "%(" + name + ")s"
    sql = (f"UPDATE {table} SET target_id={marker('new')} "
           f"WHERE target_id={marker('old')} AND role='message'")
    values = {"new": replacement, "old": message}
    if dialect == "postgresql":
        session._connection.execute(sql, values).close()
    else:
        import_module(f"branespace.data_layer.{dialect}.database.statements").execute(
            session._connection, sql, values,
        )


def _foreign_write(dialect, kind, destination, store_id, revision, history, message, replacement, result):
    """Fresh process and owner; fixture credentials stay in inherited references."""
    provider = resources = None
    try:
        options = {}
        if dialect == "sqlserver":
            from branespace.data_layer.sqlserver.transactions.ownership import (
                SQLServerRuntimeConnections,
            )
            resources = SQLServerRuntimeConnections(destination)
            options["connections"] = resources
        provider = kind(destination, store_id, expected_revision=revision, expected_history=history, **options)
        with provider.session() as session, session.transaction():
            _write_projection(session, dialect, message, replacement)
        result.put(None)
    except BaseException as error:
        result.put(type(error).__name__)
    finally:
        if resources is not None:
            resources.close()
        if provider is not None and hasattr(provider, "close"):
            provider.close()


class PromptProofContract(fixture.ProfileFixture):
    authority = history_fixture.SQLitePromptProofTests.authority
    command = history_fixture.SQLitePromptProofTests.command
    arrange_input = history_fixture.SQLitePromptProofTests.arrange_input
    prepare_context = history_fixture.SQLitePromptProofTests.prepare_context
    history_read = history_fixture.SQLitePromptProofTests.history_read

    def warm(self):
        self.arrange_input(prior_blocks=("Previously verified native content.",))
        self.consent = self.prepare_context()
        self.observed = self.enterContext(PreparationObservations.for_profile(self.profile))
        source = self.consent.conversation_source
        self.consent = replace(self.consent, conversation_source=replace(source,
            context_owner=replace(source.context_owner, prompt_observations=self.observed)))
        self.reads = self.enterContext(patch.object(context, "materialize_turn_history",
                                                   wraps=context.materialize_turn_history))
        self.history_read()
        self.history_read()
        # An adapter without protected proof must take the ordinary full path.
        self.assertEqual(self.reads.call_count, 1 if self.observed._prompt_answers else 2)
        capture_function_tool_initial_authority(self.consent)

    def corrupt(self, *, external, close_observation=False):
        self.warm()
        if close_observation:
            self.observed.close()
        message = self.consent.conversation_source.messages[0].message_id
        provider = self.observed.provider
        if external:
            process = multiprocessing.get_context("spawn")
            results = process.Queue()
            with process_destination(provider.destination) as destination:
                child = process.Process(target=_foreign_write, args=(self.engine, type(provider),
                    destination, provider.expected_store_id, provider.expected_revision,
                    self.observed.history, message, self.turn.submitted_message_id, results))
                child.start()
            child.join(45)
            if child.is_alive():
                child.terminate()
                child.join(10)
                self.fail("Independent fixture mutation timed out")
            self.assertEqual(child.exitcode, 0)
            self.assertIsNone(results.get(timeout=5))
            results.close()
        else:
            with provider.session() as session, session.transaction():
                _write_projection(session, self.engine, message, self.turn.submitted_message_id)
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertFalse(self.source.requests())

    def test_closed_optional_history_owner_uses_fresh_reads_at_next_exit(self):
        self.warm()
        self.observed.close()
        before = self.reads.call_count
        capture_function_tool_initial_authority(self.consent)
        self.assertGreater(self.reads.call_count, before)
        self.assertFalse(self.observed._prompt_answers)
        self.assertFalse(self.source.requests())

    def test_closed_optional_owner_still_refuses_local_graph_drift(self):
        self.corrupt(external=False, close_observation=True)

    def test_closed_optional_owner_still_refuses_other_process_graph_drift(self):
        self.corrupt(external=True, close_observation=True)

    def test_local_graph_mutation_refuses_next_exit(self):
        self.corrupt(external=False)

    def test_live_history_owner_can_bind_a_run(self):
        history_fixture.consume_with_prompt_history(self, self.warm)

    def test_other_process_graph_mutation_refuses_next_exit(self):
        self.corrupt(external=True)

    def test_rollback_and_human_wait_cannot_lend_an_earlier_observation(self):
        self.warm()
        with (self.assertRaisesRegex(RuntimeError, "fixture rollback"),
              self.observed.provider.session() as session, session.transaction()):
            raise RuntimeError("fixture rollback")
        # No owner/proof means no retained answer in the first place.
        self.assertFalse(self.observed._prompt_answers)
        self.history_read()
        self.observed.discard_prompt_facts()
        before = self.reads.call_count
        self.history_read()
        self.assertEqual(self.reads.call_count, before + 1)


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required")
class PostgreSQLPromptProofTests(PromptProofContract, unittest.TestCase):
    engine = "postgresql"
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen


class _NativePromptFixture(PromptProofContract, _NativeFactsFixture):
    setUp = _NativeFactsFixture.setup_selected_fixture


class MySQLPromptProofTests(_NativePromptFixture, MySQLRestoreFixture):
    engine = "mysql"
    fixture_type = MySQLRestoreFixture


class OraclePromptProofTests(_NativePromptFixture, OracleRestoreFixture):
    engine = "oracle"
    fixture_type = OracleRestoreFixture


class SQLServerPromptProofTests(_NativePromptFixture, SQLServerRestoreFixture):
    engine = "sqlserver"
    fixture_type = SQLServerRestoreFixture
