"""Native selected-store Memory listing, logical forget and rebuild interlocks."""

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusOwner,
    MemoryCorpusStorageError,
    MemoryForgetAction,
)
from tests.integration.memory.provider_database.test_selected_corpus import MemoryCorpusContract
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class MemoryManagementContract:
    facts = MemoryCorpusContract.facts
    publish = MemoryCorpusContract.publish

    def action(self, item, **kwargs):
        return MemoryForgetAction(
            str(uuid4()), item.memory_id, kwargs.get("revision", item.revision)
        )

    def forget(self, owner, action, outcome):
        with self.provider.session() as session, session.transaction() as scope:
            return session.memory_corpus.record_forget(
                owner=owner, action=action, outcome=outcome, scope=scope
            )

    def test_manager_pages_span_only_one_plugin_and_hide_tombstones(self):
        facts = self.facts(count=2)
        owner, _obs, _generation, items = facts
        self.publish(facts)
        sibling = self.facts(owner=MemoryCorpusOwner(owner.plugin_id, "second-scope"), count=1)
        self.publish(sibling)
        self.publish(self.facts())
        self.forget(owner, self.action(items[0]), "forgotten")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            first = session.memory_corpus.query_items(plugin_id=owner.plugin_id, limit=1)
            second = session.memory_corpus.query_items(
                plugin_id=owner.plugin_id,
                before=(first[0].retained_sequence, first[0].memory_id),
                limit=1,
            )
            self.assertEqual(
                [item.memory_id for item in first + second],
                [sibling[3][0].memory_id, items[1].memory_id],
            )
            self.assertEqual(first[0].memory_scope_id, "second-scope")
            with self.assertRaises(MemoryCorpusStorageError):
                session.memory_corpus.query_items(plugin_id=owner.plugin_id, limit=257)

    def test_forget_is_exact_and_replay_never_restores_recall(self):
        facts = self.facts()
        owner, obs, generation, items = facts
        receipt = self.publish(facts)
        action = self.action(items[0])
        self.assertEqual(self.forget(owner, action, "forgotten"), "forgotten")
        self.assertEqual(self.forget(owner, action, "forgotten"), "forgotten")
        with self.provider.session() as session, session.transaction() as scope:
            state = session.memory_corpus.forget_state(owner=owner, action=action, scope=scope)
            self.assertEqual(state.replayed_outcome, "forgotten")
            self.assertEqual(
                session.memory_corpus.read_receipt(owner=owner, observation_id=obs.observation_id),
                receipt,
            )
            snap = session.memory_corpus.snapshot(owner=owner)
            page = session.memory_corpus.read_page(
                owner=owner,
                generation_pin=generation.generation_pin,
                high_water_sequence=snap.high_water_sequence,
                exclude_causal_id="different",
            )
            self.assertEqual([value.item for value in page], [items[1]])
        with self.assertRaises(MemoryCorpusStorageError):
            self.forget(owner, replace(action, memory_id=items[1].memory_id), "forgotten")
        with self.assertRaises(MemoryCorpusStorageError):
            self.forget(MemoryCorpusOwner(owner.plugin_id, "other-scope"), action, "forgotten")

    def test_stable_negative_outcomes_and_already_forgotten(self):
        facts = self.facts(count=1)
        owner, _obs, _gen, items = facts
        missing = self.action(items[0])
        self.assertEqual(self.forget(owner, missing, "not_found"), "not_found")
        self.publish(facts)
        self.assertEqual(self.forget(owner, missing, "not_found"), "not_found")
        conflict = self.action(items[0], revision=2)
        self.assertEqual(self.forget(owner, conflict, "revision_conflict"), "revision_conflict")
        with self.assertRaises(MemoryCorpusStorageError):
            self.forget(owner, self.action(items[0]), "not_found")
        self.forget(owner, self.action(items[0]), "forgotten")
        self.assertEqual(
            self.forget(owner, self.action(items[0]), "already_forgotten"), "already_forgotten"
        )


class SQLiteMemoryManagementTests(MemoryManagementContract, SQLiteVectorFixture, unittest.TestCase):
    engine = "sqlite"


class PostgreSQLMemoryManagementTests(
    MemoryManagementContract, PostgreSQLVectorFixture, unittest.TestCase
):
    engine = "postgresql"


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleMemoryManagementTests(MemoryManagementContract, OracleVectorFixture, unittest.TestCase):
    engine = "oracle"


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLMemoryManagementTests(MemoryManagementContract, MySQLVectorFixture, unittest.TestCase):
    engine = "mysql"


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerMemoryManagementTests(
    MemoryManagementContract, SQLServerVectorFixture, unittest.TestCase
):
    engine = "sqlserver"
