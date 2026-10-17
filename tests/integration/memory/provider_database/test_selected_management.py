"""Native selected-store Memory listing, logical forget and rebuild interlocks."""

import unittest
from dataclasses import replace
from unittest.mock import patch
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

    def test_failed_tombstone_rolls_back_receipt_inside_caught_transaction(self):
        facts = self.facts(count=1)
        owner, _obs, _gen, items = facts
        self.publish(facts)
        action = self.action(items[0])
        with self.provider.session() as session, session.transaction() as scope:
            store = session.memory_corpus
            with (
                patch.object(
                    type(store), "_insert_tombstone", side_effect=RuntimeError("injected")
                ),
                self.assertRaises(RuntimeError),
            ):
                store.record_forget(owner=owner, action=action, outcome="forgotten", scope=scope)
            state = store.forget_state(owner=owner, action=action, scope=scope)
            self.assertIsNone(state.replayed_outcome)
            self.assertIsNone(state.forgotten_revision)
        self.assertEqual(self.forget(owner, action, "forgotten"), "forgotten")

    def test_tombstone_cannot_reference_another_receipt_or_revision(self):
        facts = self.facts()
        owner, _obs, _gen, items = facts
        self.publish(facts)
        action = self.action(items[0])
        self.forget(owner, action, "forgotten")
        with (
            self.provider.session() as session,
            self.assertRaises(self.native_error),
            session.transaction(),
        ):
            store = session.memory_corpus
            store._insert_tombstone(
                store._key(owner),
                store._action_key(owner, action),
                replace(action, memory_id=items[1].memory_id),
            )
        with (
            self.provider.session() as session,
            self.assertRaises(self.native_error),
            session.transaction(),
        ):
            store = session.memory_corpus
            bad = self.action(items[1], revision=2)
            key = store._key(owner)
            store._insert_forget_action(key, store._action_key(owner, bad), bad, "forgotten")
            store._insert_tombstone(key, store._action_key(owner, bad), bad)

    def test_rebuild_fence_links_job_and_blocks_forget_and_ready_retention(self):
        facts = self.facts(count=1)
        owner, _obs, generation, items = facts
        self.publish(facts)
        action = self.action(items[0])
        with self.provider.session() as session, session.transaction() as scope:
            job = session.runtime.create_job(job_type="memory.revectorize.v1", payload={})
            session.memory_corpus.set_write_fence(
                owner=owner, job_id=job.id, phase="building", scope=scope
            )
        next_facts = self.facts(owner=owner, generation=generation, count=1)
        self.publish(next_facts, expected_pin=generation.generation_pin)
        with self.provider.session() as session, session.transaction() as scope:
            store = session.memory_corpus
            state = store.forget_state(owner=owner, action=action, scope=scope)
            self.assertEqual(state.rebuild_phase, "building")
            self.assertIsNone(state.replayed_outcome)
            with self.assertRaises(MemoryCorpusStorageError):
                store.record_forget(owner=owner, action=action, outcome="forgotten", scope=scope)
            store.set_write_fence(owner=owner, job_id=job.id, phase="ready", scope=scope)
        with self.assertRaises(MemoryCorpusStorageError):
            self.publish(
                self.facts(owner=owner, generation=generation),
                expected_pin=generation.generation_pin,
            )
        # Promotion readiness blocks new retention, not exact completed replay.
        replay = self.publish(facts, expected_pin=generation.generation_pin)
        self.assertEqual(replay.items, items)
        declined = self.facts(owner=owner, generation=generation)[1]
        with self.provider.session() as session, session.transaction() as scope:
            store = session.memory_corpus
            store.reserve(
                owner=owner,
                observation=declined,
                expected_generation_pin=generation.generation_pin,
                scope=scope,
            )
            self.assertEqual(
                store.decline(
                    owner=owner,
                    observation=declined,
                    expected_generation_pin=generation.generation_pin,
                    scope=scope,
                ).disposition,
                "declined",
            )
        with self.provider.session() as session, session.transaction() as scope:
            store = session.memory_corpus
            with self.assertRaises(MemoryCorpusStorageError):
                store.set_write_fence(owner=owner, job_id=job.id, phase="building", scope=scope)
            with self.assertRaises(MemoryCorpusStorageError):
                store.clear_write_fence(owner=owner, job_id=str(uuid4()), scope=scope)
            store.clear_write_fence(owner=owner, job_id=job.id, scope=scope)
        self.assertEqual(self.forget(owner, action, "forgotten"), "forgotten")
        with (
            self.provider.session() as session,
            self.assertRaises(self.native_error),
            session.transaction() as scope,
        ):
            session.memory_corpus.set_write_fence(
                owner=owner, job_id=str(uuid4()), phase="building", scope=scope
            )

    def test_forget_receipts_and_tombstones_are_immutable(self):
        facts = self.facts(count=1)
        owner, observation, _generation, items = facts
        receipt = self.publish(facts)
        self.forget(owner, self.action(items[0]), "forgotten")
        for table in ("memory_corpus_forget_actions", "memory_corpus_tombstones"):
            for verb in ("UPDATE", "DELETE"):
                with (
                    self.subTest(table=table, verb=verb),
                    self.provider.session() as session,
                    self.assertRaises(self.native_error),
                    session.transaction(),
                ):
                    store = session.memory_corpus
                    # Fixed test-owned table names; only this disposable owner.
                    placeholder = (
                        "?"
                        if self.engine == "sqlite"
                        else (
                            "%s"
                            if self.engine == "postgresql"
                            else ":1"
                            if self.engine == "oracle"
                            else "%(1)s"
                        )
                    )
                    statement = (
                        "UPDATE " + table + " SET outcome=outcome"
                        if verb == "UPDATE"
                        else "DELETE FROM " + table
                    )
                    store._execute(
                        statement + " WHERE scope_key=" + placeholder, (store._key(owner),)
                    )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.memory_corpus.read_receipt(
                    owner=owner, observation_id=observation.observation_id
                ),
                receipt,
            )


class SQLiteMemoryManagementTests(MemoryManagementContract, SQLiteVectorFixture, unittest.TestCase):
    engine = "sqlite"


class PostgreSQLMemoryManagementTests(
    MemoryManagementContract, PostgreSQLVectorFixture, unittest.TestCase
):
    engine = "postgresql"


@unittest.skipUnless(ORACLE_AVAILABLE or ORACLE_REQUIRED, "Oracle fixture not configured")
class OracleMemoryManagementTests(MemoryManagementContract, OracleVectorFixture, unittest.TestCase):
    engine = "oracle"


@unittest.skipUnless(MYSQL_AVAILABLE or MYSQL_REQUIRED, "MySQL fixture not configured")
class MySQLMemoryManagementTests(MemoryManagementContract, MySQLVectorFixture, unittest.TestCase):
    engine = "mysql"


@unittest.skipUnless(SQLSERVER_AVAILABLE or SQLSERVER_REQUIRED, "SQL Server fixture not configured")
class SQLServerMemoryManagementTests(
    MemoryManagementContract, SQLServerVectorFixture, unittest.TestCase
):
    engine = "sqlserver"
