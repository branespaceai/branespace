"""Disposable native custody checks for Memory shadow generations and promotion."""

import struct
import unittest
from unittest.mock import patch

from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusStorageError,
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


class MemoryRebuildContract:
    facts = MemoryCorpusContract.facts
    publish = MemoryCorpusContract.publish

    def setup_build(self, *, count=2):
        facts = self.facts(count=count)
        self.publish(facts)
        owner, _, source, _ = facts
        target = self.facts(dimensions=4)[2]
        with self.provider.session() as session, session.transaction() as scope:
            job = session.runtime.create_job(job_type="memory.revectorize.v1", payload={})
            state = session.memory_corpus.begin_rebuild(
                owner=owner,
                job_id=job.id,
                source_generation_pin=source.generation_pin,
                target=target,
                scope=scope,
            )
        return facts, state

    def call(self, method, owner, **kwargs):
        with self.provider.session() as session, session.transaction() as scope:
            return getattr(session.memory_corpus, method)(owner=owner, scope=scope, **kwargs)

    def read(self, owner, job_id):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.memory_corpus.read_rebuild(owner=owner, job_id=job_id)

    def batch(self, owner, state, *, limit=8):
        page = self.call("read_rebuild_page", owner, expected=state, limit=limit)
        vectors = tuple(struct.pack("<4f", 0, 1, 0, 0) for _ in page)
        return self.call("commit_rebuild_page", owner, expected=state, page=page, vectors=vectors)

    def assert_active(self, owner, generation, count):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            snap = session.memory_corpus.snapshot(owner=owner)
            self.assertEqual(snap.generation, generation)
            page = session.memory_corpus.read_page(
                owner=owner,
                generation_pin=generation.generation_pin,
                high_water_sequence=snap.high_water_sequence,
                exclude_causal_id="other",
            )
            self.assertEqual(len(page), count)
            self.assertTrue(
                all(
                    len(row.item.vector_f32le) == generation.vector_space.dimensions * 4
                    for row in page
                )
            )

    def test_reopen_resume_keeps_source_readable_until_atomic_promotion(self):
        facts, state = self.setup_build()
        owner, observation, source, _ = facts
        self.assertEqual(state.state, "building")
        state = self.batch(owner, state, limit=1)
        self.assertEqual(self.read(owner, state.job_id), state)
        self.assert_active(owner, source, 2)
        state = self.batch(owner, state, limit=1)
        state = self.call("ready_rebuild", owner, expected=state)
        self.assertEqual(state.state, "ready")
        self.assert_active(owner, source, 2)
        promoted = self.call("promote_rebuild", owner, job_id=state.job_id)
        self.assertEqual(promoted.state, "promoted")
        self.assertEqual(promoted.promotion_high_water, promoted.checkpoint_sequence)
        self.assert_active(owner, state.target, 2)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.memory_corpus.verify_rebuild_promoted(owner=owner, job_id=state.job_id),
                promoted,
            )
            receipt = session.memory_corpus.read_receipt(
                owner=owner, observation_id=observation.observation_id
            )
            self.assertEqual(receipt.generation_pin, source.generation_pin)
            self.assertEqual(receipt.items, facts[3])
        # New observations now use the promoted model dimensions in the same DB.
        self.publish(
            self.facts(owner=owner, generation=state.target, dimensions=4, count=1),
            expected_pin=state.target.generation_pin,
        )
        self.assert_active(owner, state.target, 3)

    def test_bad_batch_and_stale_checkpoint_cannot_partially_commit(self):
        facts, state = self.setup_build()
        owner = facts[0]
        page = self.call("read_rebuild_page", owner, expected=state)
        good = struct.pack("<4f", 1, 0, 0, 0)
        with self.assertRaises(MemoryCorpusStorageError):
            self.call(
                "commit_rebuild_page", owner, expected=state, page=page, vectors=(good, b"bad")
            )
        self.assertEqual(self.read(owner, state.job_id), state)
        self.assertEqual(self.call("read_rebuild_page", owner, expected=state), page)
        next_state = self.batch(owner, state)
        with self.assertRaises(MemoryCorpusStorageError):
            self.call("commit_rebuild_page", owner, expected=state, page=page, vectors=(good, good))
        self.assertEqual(self.read(owner, state.job_id), next_state)
        with self.assertRaises(MemoryCorpusStorageError):
            self.call("read_rebuild_page", owner, expected=next_state, limit=33)

    def test_failed_promotion_rolls_back_active_pointer_receipt_and_fence(self):
        facts, state = self.setup_build(count=1)
        owner, _, source, _ = facts
        state = self.batch(owner, state)
        state = self.call("ready_rebuild", owner, expected=state)
        with self.provider.session() as session, session.transaction() as scope:
            store = session.memory_corpus
            with (
                patch.object(type(store), "_finish_rebuild", side_effect=RuntimeError("injected")),
                self.assertRaises(RuntimeError),
            ):
                store.promote_rebuild(owner=owner, job_id=state.job_id, scope=scope)
            self.assertEqual(store.snapshot(owner=owner).generation, source)
            self.assertEqual(store.read_rebuild(owner=owner, job_id=state.job_id), state)
            self.assertEqual(store._write_fence(store._key(owner))["phase"], "ready")
        promoted = self.call("promote_rebuild", owner, job_id=state.job_id)
        with self.assertRaises(MemoryCorpusStorageError):
            self.call(
                "abandon_rebuild",
                owner,
                job_id=state.job_id,
                source_generation_pin=source.generation_pin,
            )
        self.assertEqual(self.read(owner, state.job_id), promoted)


class SQLiteMemoryRebuildTests(MemoryRebuildContract, SQLiteVectorFixture, unittest.TestCase):
    pass


class PostgreSQLMemoryRebuildTests(
    MemoryRebuildContract, PostgreSQLVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleMemoryRebuildTests(MemoryRebuildContract, OracleVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLMemoryRebuildTests(MemoryRebuildContract, MySQLVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerMemoryRebuildTests(MemoryRebuildContract, SQLServerVectorFixture, unittest.TestCase):
    pass
