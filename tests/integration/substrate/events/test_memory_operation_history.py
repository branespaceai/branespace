"""Bounded Memory receipts retain conflicting evidence on each native store."""

import json
import os
import unittest
from contextlib import closing, contextmanager
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.memory.execution import (
    callback,
    observation_adapter,
)
from branespace.app.services.memory.operation_authority import invocation_events
from branespace.kernel.domain.memory import memory_operation_invocations as facts
from tests.integration.agents.function_tools.storage import test_journal as fixture
from tests.integration.memory.operations.execution import (
    test_memory_operation_invocation_events as memory_fixture,
)
from tests.support.substrate.database import capture_connection_statements

_TYPES = (
    facts.MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    facts.MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)


class MemoryOperationHistoryContract:
    def arrange(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.owner = self.enterContext(closing(RunStorage(self.provider, history)))
        self.arguments = memory_fixture.observe_fact_arguments() | {"operation_id": str(uuid4())}
        self.operation_id = self.arguments["operation_id"]
        self.intent_payload = facts.memory_operation_intent_payload(**self.arguments)
        self.outcome_payload = facts.memory_operation_outcome_payload(
            **self.arguments,
            outcome_state="success",
            outcome_reason=facts.MEMORY_OBSERVE_SUCCEEDED_REASON,
            recall_item_count=None,
            observe_disposition="retained",
        )

    @contextmanager
    def phase(self, *, write=False):
        acquire = self.owner.write if write else self.owner.read
        with acquire("fixture.memory_history") as phase:
            self.storage, self.events = phase.session, phase.session.events
            self.scope = phase.scope
            self.recall = callback.SequentialMemoryRecallFactLedgerAdapter(storage_phase=phase)
            try:
                yield phase
            finally:
                del self.storage, self.events, self.recall, self.scope

    def append(self, kind, payload, *, source=facts.MEMORY_OPERATION_EVENT_SOURCE, actor=None):
        return self.events.append_in_current_transaction(
            scope=self.scope,
            event_type=kind,
            source=source,
            actor_id=actor or self.arguments["binding"].caller_plugin_id,
            payload=payload,
        )

    def seed(self, count=256):
        with self.phase(write=True):
            for _ in range(count):
                # Intentionally invalid domain payloads for unrelated operations.
                # A scoped receipt read is not a global event-integrity audit.
                self.append(_TYPES[0], {"operation_id": str(uuid4())})
            intent = self.append(_TYPES[0], self.intent_payload)
            outcome = self.append(_TYPES[1], self.outcome_payload)
        return intent, outcome

    def decoded(self):
        module = import_module(type(self.events).__module__)
        return patch.object(module, "read_stored_event", wraps=module.read_stored_event)

    def read(self):
        return invocation_events._facts_for_operation_id(
            self.events, operation_id=self.operation_id
        )

    def read_pair(self):
        # Only the prepared participant's consumed immutable coordinates are
        # needed here; real preparation/effects are exercised by the worker tests.
        payload = self.intent_payload
        participant = SimpleNamespace(
            binding=self.arguments["binding"],
            authority_scope=self.arguments["authority_scope"],
            selection=SimpleNamespace(
                participant_ordinal=payload["provider_ordinal"],
                participant_required=payload["provider_required"],
            ),
            provider=SimpleNamespace(
                provider_id=payload["selected_provider_id"],
                provider_plugin_id=payload["selected_provider_plugin_id"],
            ),
            provider_activation=SimpleNamespace(
                manifest_digest=payload["activated_manifest_digest"]
            ),
            provider_contract=SimpleNamespace(
                runtime_artifact_revision=payload["runtime_artifact_revision"]
            ),
        )
        return observation_adapter._operation_fact_pair(
            self.events,
            operation_id=self.operation_id,
            participant=participant,
            parent_operation_id=self.arguments["parent_operation_id"],
        )

    def test_receipts_ignore_unrelated_history_before_decoding(self):
        self.arrange()
        intent, outcome = self.seed()
        with self.phase(), self.decoded() as decode:
            self.assertEqual(self.read(), ((intent,), (outcome,)))
            self.assertEqual(self.read_pair(), (intent, outcome))
            self.assertEqual(
                self.recall._operation_facts(self.operation_id), ((intent,), (outcome,))
            )
        self.assertEqual(decode.call_count, 6)

    def scoped_query(self):
        return self.events.list_events_by_type(
            event_types=_TYPES, operation_id=self.operation_id, limit=3
        )


class SQLiteMemoryOperationHistoryTests(MemoryOperationHistoryContract, unittest.TestCase):
    setUp = fixture.SQLiteJournalTests.setUp
    reopen = fixture.SQLiteJournalTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLMemoryOperationHistoryTests(MemoryOperationHistoryContract, unittest.TestCase):
    setUp = fixture.PostgreSQLJournalTests.setUp
    reopen = fixture.PostgreSQLJournalTests.reopen

    def test_operation_query_uses_its_native_index(self):
        self.arrange()
        self.seed(2000)
        # Planner statistics are fixture preparation, not part of the readonly observation.
        with self.provider.session() as session, session.transaction():
            session._connection.execute("ANALYZE events")
        with self.phase():
            connection = self.storage._connection
            with capture_connection_statements(connection) as observed:
                self.scoped_query()
            ((query, arguments),) = [
                row
                for row in observed
                if row[0].startswith("SELECT * FROM events WHERE event_type = ANY")
            ]
            # Inspect the native planner without disabling sequential scans.
            rows = connection.execute("EXPLAIN (FORMAT JSON) " + query, arguments).fetchall()
            self.assertIn("events_memory_operation_lineage", json.dumps(rows))
