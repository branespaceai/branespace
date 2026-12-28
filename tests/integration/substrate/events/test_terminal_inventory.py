"""Run-scoped terminal evidence on actual SQLite and PostgreSQL sessions."""

import json
import os
import unittest
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.execution.terminal import (
    fact_inventory as facts,
)
from tests.integration.agents.function_tools.storage import test_journal as fixture


class TerminalInventoryContract:
    def arrange(self):
        self.storage = self.enterContext(self.provider.session())
        self.events = self.storage.events

    def append(self, kind, **payload):
        return self.events.append(event_type=kind, source="fixture", actor_id=None, payload=payload)

    def read(self, records=()):
        return facts.terminal_fact_inventory(self.events, records=records, invocation_id="root")

    def memory_filter(self):
        return self.events.list_events_by_type(
            event_types=facts._MEMORY_TYPES,
            parent_operation_id="root",
            capability_name=facts.MEMORY_RECALL_CAPABILITY_NAME,
            after_sequence=0,
            limit=3,
        )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTerminalInventoryTests(TerminalInventoryContract, unittest.TestCase):
    setUp = fixture.PostgreSQLJournalTests.setUp
    reopen = fixture.PostgreSQLJournalTests.reopen

    def test_parent_query_has_an_indexed_native_plan(self):
        self.arrange()
        connection, observed = self.storage._connection, []
        execute = connection.execute

        def record(statement, arguments=None):
            if statement.startswith("SELECT * FROM events WHERE event_type = ANY"):
                observed.append((statement, arguments))
            return execute(statement, arguments)

        with self.storage.read_snapshot():
            with patch.object(connection, "execute", side_effect=record):
                self.memory_filter()
            # Eligibility on a tiny fixture, not a production planner benchmark.
            connection.execute("SET LOCAL enable_seqscan=off")
            ((query, arguments),) = observed
            rows = connection.execute("EXPLAIN (FORMAT JSON) " + query, arguments).fetchall()
            self.assertIn("events_memory_parent_lineage", json.dumps(rows))
