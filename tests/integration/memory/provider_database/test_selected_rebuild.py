"""Disposable native custody checks for Memory shadow generations and promotion."""

import struct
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

    def test_rebuild_page_reads_and_publication_batches_do_not_grow_per_candidate(self):
        observed = []
        for count in (1, 8, 32):
            facts, state = self.setup_build(count=min(count, 8))
            owner, _, source, _ = facts
            for _ in range(max(0, count // 8 - 1)):
                self.publish(
                    self.facts(owner=owner, generation=source, count=8),
                    expected_pin=source.generation_pin,
                )
            page = self.call("read_rebuild_page", owner, expected=state, limit=32)
            self.assertEqual(len(page), count)
            vectors = tuple(struct.pack("<4f", 0, 1, 0, 0) for _ in page)
            with self.provider.session() as session, session.transaction() as scope:
                store = session.memory_corpus
                with (
                    patch.object(store, "_row", wraps=store._row) as one,
                    patch.object(store, "_rows", wraps=store._rows) as many,
                    patch.object(store, "_many", wraps=store._many) as writes,
                ):
                    advanced = store.commit_rebuild_page(
                        owner=owner, expected=state, page=page, vectors=vectors, scope=scope
                    )
                observed.append((one.call_count, many.call_count))
                self.assertEqual(writes.call_count, 1)
                self.assertEqual(advanced.cursor, page[-1].cursor)
            ready = self.call("ready_rebuild", owner, expected=advanced)
            self.assertEqual(ready.state, "ready")
            self.assertEqual(ready.checkpoint_sequence, page[-1].mutation_sequence)
        self.assertEqual(len(set(observed)), 1, observed)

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

    def test_build_catches_up_then_ready_fences_retention_and_forget(self):
        facts, state = self.setup_build(count=1)
        owner, _, source, items = facts
        state = self.batch(owner, state)
        appended = self.facts(owner=owner, generation=source, count=1)
        self.publish(appended, expected_pin=source.generation_pin)
        self.assertEqual(self.call("ready_rebuild", owner, expected=state), state)
        state = self.batch(owner, state)
        state = self.call("ready_rebuild", owner, expected=state)
        self.assertEqual(state.state, "ready")
        with self.assertRaises(MemoryCorpusStorageError):
            self.publish(
                self.facts(owner=owner, generation=source, count=1),
                expected_pin=source.generation_pin,
            )
        with self.assertRaises(MemoryCorpusStorageError):
            self.call(
                "record_forget",
                owner,
                action=MemoryForgetAction(str(uuid4()), items[0].memory_id, 1),
                outcome="forgotten",
            )
        with self.provider.session() as session, session.transaction() as scope:
            # A durable old receipt is still replayable; ready is not a global write ban.
            receipt = session.memory_corpus.retain(
                owner=owner,
                observation=appended[1],
                expected_generation_pin=source.generation_pin,
                generation=source,
                items=appended[3],
                scope=scope,
            )
            self.assertEqual(receipt.disposition, "retained")
        self.assertEqual(self.call("promote_rebuild", owner, job_id=state.job_id).state, "promoted")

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

    def test_job_owner_target_and_source_are_exact(self):
        facts, state = self.setup_build(count=1)
        owner, _, source, _ = facts
        self.assertEqual(
            self.call(
                "begin_rebuild",
                owner,
                job_id=state.job_id,
                source_generation_pin=source.generation_pin,
                target=state.target,
            ),
            state,
        )
        for changes in (
            {"source_generation_pin": "different"},
            {"target": replace(state.target, desired_settings_revision="changed")},
        ):
            kwargs = dict(
                job_id=state.job_id,
                source_generation_pin=source.generation_pin,
                target=state.target,
            )
            kwargs.update(changes)
            with self.assertRaises(MemoryCorpusStorageError):
                self.call("begin_rebuild", owner, **kwargs)
        with self.assertRaises(MemoryCorpusStorageError):
            self.read(MemoryCorpusOwner(owner.plugin_id, "wrong"), state.job_id)
        with self.provider.session() as session, session.transaction() as scope:
            other = session.runtime.create_job(job_type="memory.revectorize.v1", payload={})
            with self.assertRaises(MemoryCorpusStorageError):
                session.memory_corpus.begin_rebuild(
                    owner=owner,
                    job_id=other.id,
                    source_generation_pin=source.generation_pin,
                    target=self.facts(dimensions=4)[2],
                    scope=scope,
                )
        self.assertEqual(self.read(owner, state.job_id), state)

    def test_tombstones_are_not_rebuilt_and_abandonment_releases_fence(self):
        facts = self.facts()
        owner, _, source, items = facts
        self.publish(facts)
        action = MemoryForgetAction(str(uuid4()), items[0].memory_id, 1)
        self.call("record_forget", owner, action=action, outcome="forgotten")
        with self.provider.session() as session, session.transaction() as scope:
            job = session.runtime.create_job(job_type="memory.revectorize.v1", payload={})
            state = session.memory_corpus.begin_rebuild(
                owner=owner,
                job_id=job.id,
                source_generation_pin=source.generation_pin,
                target=self.facts(dimensions=4)[2],
                scope=scope,
            )
        page = self.call("read_rebuild_page", owner, expected=state)
        self.assertEqual([item.memory_id for item in page], [items[1].memory_id])
        state = self.batch(owner, state)
        state = self.call("ready_rebuild", owner, expected=state)
        abandoned = self.call(
            "abandon_rebuild",
            owner,
            job_id=state.job_id,
            source_generation_pin=source.generation_pin,
        )
        self.assertEqual(abandoned.state, "abandoned")
        self.assertEqual(
            self.call(
                "abandon_rebuild",
                owner,
                job_id=state.job_id,
                source_generation_pin=source.generation_pin,
            ),
            abandoned,
        )
        self.assert_active(owner, source, 1)
        self.publish(
            self.facts(owner=owner, generation=source, count=1), expected_pin=source.generation_pin
        )
        self.call(
            "record_forget",
            owner,
            action=MemoryForgetAction(str(uuid4()), items[1].memory_id, 1),
            outcome="forgotten",
        )
        with self.assertRaises(MemoryCorpusStorageError):
            self.call(
                "begin_rebuild",
                owner,
                job_id=state.job_id,
                source_generation_pin=source.generation_pin,
                target=state.target,
            )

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

    def test_native_origins_reject_nonexistent_job_and_wrong_target_owner(self):
        facts, state = self.setup_build(count=1)
        owner = facts[0]
        with (
            self.provider.session() as session,
            self.assertRaises(self.native_error),
            session.transaction(),
        ):
            store = session.memory_corpus
            store._insert_shadow_generation(
                store._key(owner), replace(state.target, generation_pin=str(uuid4())), str(uuid4())
            )
        with (
            self.provider.session() as session,
            self.assertRaises(self.native_error),
            session.transaction(),
        ):
            other = session.runtime.create_job(job_type="memory.revectorize.v1", payload={})
            store = session.memory_corpus
            store._insert_rebuild(
                store._key(owner),
                other.id,
                state.source.generation_pin,
                state.target.generation_pin,
                state.source_high_water,
            )
        self.assertEqual(self.read(owner, state.job_id), state)

    def test_native_rebuild_receipt_rejects_identity_and_terminal_rewrites(self):
        facts, state = self.setup_build(count=1)
        owner = facts[0]
        state = self.batch(owner, state)
        state = self.call("ready_rebuild", owner, expected=state)
        with (
            self.provider.session() as session,
            self.assertRaises(self.native_error),
            session.transaction(),
        ):
            session.memory_corpus._update_rebuild_checkpoint(state.job_id, "building", 0, None)
        promoted = self.call("promote_rebuild", owner, job_id=state.job_id)
        with (
            self.provider.session() as session,
            self.assertRaises(self.native_error),
            session.transaction(),
        ):
            session.memory_corpus._finish_rebuild(state.job_id, "abandoned", None)
        self.assertEqual(self.read(owner, state.job_id), promoted)


class SQLiteMemoryRebuildTests(MemoryRebuildContract, SQLiteVectorFixture, unittest.TestCase):
    pass


class PostgreSQLMemoryRebuildTests(
    MemoryRebuildContract, PostgreSQLVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE or ORACLE_REQUIRED, "Oracle fixture not configured")
class OracleMemoryRebuildTests(MemoryRebuildContract, OracleVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE or MYSQL_REQUIRED, "MySQL fixture not configured")
class MySQLMemoryRebuildTests(MemoryRebuildContract, MySQLVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE or SQLSERVER_REQUIRED, "SQL Server fixture not configured")
class SQLServerMemoryRebuildTests(MemoryRebuildContract, SQLServerVectorFixture, unittest.TestCase):
    pass
