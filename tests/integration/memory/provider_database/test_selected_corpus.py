"""Real selected-store publication, atomic rollback, scope isolation and reopening."""

import re
import struct
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusGeneration,
    MemoryCorpusOwner,
    MemoryCorpusStorageError,
    MemoryForgetAction,
    MemoryObservationIdentity,
    MemoryRetainedItem,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.integration.relevance.storage.test_message_vectors import vector_space
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class MemoryCorpusContract:
    def facts(self, *, dimensions=3, owner=None, generation=None, count=2):
        owner = owner or MemoryCorpusOwner("test.memory." + uuid4().hex, "scope")
        observation = MemoryObservationIdentity(str(uuid4()), "sha256:" + "a" * 64, str(uuid4()))
        generation = generation or MemoryCorpusGeneration(
            str(uuid4()), vector_space(dimensions), "settings-1"
        )
        items = tuple(
            MemoryRetainedItem(
                str(uuid4()),
                1,
                "Synthetic memory " + str(i),
                struct.pack("<" + str(dimensions) + "f", 1.0, *([0.0] * (dimensions - 1))),
            )
            for i in range(count)
        )
        return owner, observation, generation, items

    def publish(self, facts, *, expected_pin=None, equivalent_wordings=None):
        owner, observation, generation, items = facts
        with self.provider.session() as session, session.transaction() as scope:
            store = session.memory_corpus
            store.reserve(
                owner=owner,
                observation=observation,
                expected_generation_pin=expected_pin,
                scope=scope,
            )
            proposal = dict(
                owner=owner,
                observation=observation,
                expected_generation_pin=expected_pin,
                generation=generation,
                items=items,
                scope=scope,
            )
            if equivalent_wordings is None:
                return store.retain(**proposal)
            return store.retain_new(**proposal, equivalent_wordings=equivalent_wordings)

    def test_retained_text_vectors_receipt_reopen_in_selected_database(self):
        facts = self.facts()
        owner, obs, generation, items = facts
        # Exercise non-ASCII text, the exact maximum text bound and binary float bytes.
        items = (
            replace(items[0], proposition="Žluťoučký 🧠" + "x" * (8192 - len("Žluťoučký 🧠"))),
            items[1],
        )
        receipt = self.publish((owner, obs, generation, items))
        self.assertEqual(receipt.items, items)
        with self.provider.session() as session, session.read_snapshot():
            snap = session.memory_corpus.snapshot(owner=owner)
            self.assertEqual(snap.generation, generation)
            self.assertGreater(snap.high_water_sequence, 0)
            self.assertEqual(
                session.memory_corpus.read_receipt(owner=owner, observation_id=obs.observation_id),
                receipt,
            )
            page = session.memory_corpus.read_page(
                owner=owner,
                generation_pin=generation.generation_pin,
                high_water_sequence=snap.high_water_sequence,
                exclude_causal_id="different",
            )
            self.assertEqual({value.item for value in page}, set(items))
        # No provider-private SQLite artifact or vector sidecar is created.
        self.assertEqual(
            sorted(path.relative_to(self.home).as_posix() for path in self.home.rglob("*.sqlite3")),
            ["instance.sqlite3"] if self.engine == "sqlite" else [],
        )
        self.assertFalse((self.home / "data" / "plugins").exists())

    def test_equivalent_wordings_suppress_only_active_facts_in_the_same_scope(self):
        owner, first, generation, seed = self.facts(count=1)
        # Exercise historical receipts, non-ASCII and the long Oracle CLOB bind path.
        fact = "Žluťoučký 🧠" + "a" * 5000
        seed = (replace(seed[0], proposition=fact),)
        self.publish((owner, first, generation, seed))
        _, second, _, proposed = self.facts(owner=owner, generation=generation)
        groups = ((proposed[0].proposition, fact), (proposed[1].proposition,))
        facts = owner, second, generation, proposed
        options = dict(expected_pin=generation.generation_pin, equivalent_wordings=groups)
        receipt = self.publish(facts, **options)
        self.assertEqual(receipt.items, (proposed[1],))
        self.assertEqual(self.publish(facts, **options), receipt)
        other, _, _, _ = self.facts()
        self.assertEqual(
            self.publish((other, second, generation, proposed), equivalent_wordings=groups).items,
            proposed,
        )
        _, third, _, more = self.facts(owner=owner, generation=generation)
        repeated = self.publish((owner, third, generation, more), **options)
        self.assertEqual((repeated.disposition, repeated.items), ("declined", ()))

        with self.provider.session() as session, session.transaction() as scope:
            action = MemoryForgetAction(str(uuid4()), seed[0].memory_id, 1)
            session.memory_corpus.record_forget(
                owner=owner, action=action, outcome="forgotten", scope=scope
            )
        # Replaying a mixed original observation returns its exact receipt,
        # regardless of what happened to the independently stored duplicate.
        self.assertEqual(self.publish(facts, **options), receipt)
        _, fourth, _, fresh = self.facts(owner=owner, generation=generation)
        learned = self.publish((owner, fourth, generation, fresh), **options)
        self.assertEqual(learned.items, (fresh[0],))

    def test_concurrent_equivalent_observations_keep_one_active_fact(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        seed = self.facts(count=1)
        owner, _, generation, _ = seed
        self.publish(seed)
        ready = Barrier(2)

        def observe():
            _, observation, _, (item,) = self.facts(owner=owner, generation=generation, count=1)
            item = replace(item, proposition="Independent shared fact.")
            ready.wait(timeout=20)
            return self.publish(
                (owner, observation, generation, (item,)),
                expected_pin=generation.generation_pin,
                equivalent_wordings=((item.proposition,),),
            ).disposition

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(observe) for _ in range(2)]
            self.assertCountEqual([result.result() for result in results], ["retained", "declined"])

    def test_idempotent_publication_and_conflicting_binding_or_bytes(self):
        facts = self.facts()
        owner, obs, generation, items = facts
        receipt = self.publish(facts)
        self.assertEqual(self.publish(facts, expected_pin=generation.generation_pin), receipt)
        for changed in (
            replace(obs, operation_binding_digest="sha256:" + "b" * 64),
            replace(obs, causal_exclusion_id="other"),
        ):
            with self.assertRaises(MemoryCorpusStorageError):
                self.publish(
                    (owner, changed, generation, items), expected_pin=generation.generation_pin
                )
        with self.assertRaises(MemoryCorpusStorageError):
            self.publish(
                (owner, obs, generation, (replace(items[0], proposition="conflict"), items[1])),
                expected_pin=generation.generation_pin,
            )

    def test_failed_batch_rolls_back_generation_text_vectors_and_receipt(self):
        owner, obs, generation, items = self.facts()
        with self.provider.session() as session, session.transaction() as scope:
            store = session.memory_corpus
            store.reserve(owner=owner, observation=obs, expected_generation_pin=None, scope=scope)
            real = store._insert_items

            def inserted_then_fail(*args):
                real(*args)
                raise RuntimeError("Synthetic failure after complete insert")

            with (
                patch.object(store, "_insert_items", side_effect=inserted_then_fail),
                self.assertRaisesRegex(RuntimeError, "Synthetic failure"),
            ):
                store.retain(
                    owner=owner,
                    observation=obs,
                    expected_generation_pin=None,
                    generation=generation,
                    items=items,
                    scope=scope,
                )
            self.assertIsNone(store.snapshot(owner=owner).generation)
            self.assertEqual(
                store.read_receipt(owner=owner, observation_id=obs.observation_id).disposition,
                "reserved",
            )
        self.publish((owner, obs, generation, items))

    def test_decline_replay_does_not_create_generation_or_vectors(self):
        owner, obs, generation, items = self.facts()
        with self.provider.session() as session, session.transaction() as scope:
            store = session.memory_corpus
            store.reserve(owner=owner, observation=obs, expected_generation_pin=None, scope=scope)
            receipt = store.decline(
                owner=owner, observation=obs, expected_generation_pin=None, scope=scope
            )
            self.assertEqual(receipt.disposition, "declined")
            self.assertEqual(
                store.decline(
                    owner=owner, observation=obs, expected_generation_pin=None, scope=scope
                ),
                receipt,
            )
            self.assertEqual(
                store.retain(
                    owner=owner,
                    observation=obs,
                    expected_generation_pin=None,
                    generation=generation,
                    items=items,
                    scope=scope,
                ),
                receipt,
            )
            self.assertIsNone(store.snapshot(owner=owner).generation)

    def test_plugin_and_scope_isolation_with_identical_operation_ids(self):
        owner, obs, generation, items = self.facts()
        self.publish((owner, obs, generation, items))
        for other in (
            replace(owner, plugin_id=owner.plugin_id + ".other"),
            replace(owner, memory_scope_id="other"),
        ):
            with self.provider.session() as session, session.read_snapshot():
                self.assertIsNone(
                    session.memory_corpus.read_receipt(
                        owner=other, observation_id=obs.observation_id
                    )
                )
                self.assertIsNone(session.memory_corpus.snapshot(owner=other).generation)
            other_items = tuple(replace(item, proposition="Other scope") for item in items)
            self.publish((other, obs, generation, other_items))
        with self.provider.session() as session, session.read_snapshot():
            self.assertEqual(
                session.memory_corpus.read_receipt(
                    owner=owner, observation_id=obs.observation_id
                ).items,
                items,
            )

    def test_snapshot_keyset_paging_exclusion_and_high_water(self):
        first = self.facts(count=3)
        owner, obs, generation, items = first
        self.publish(first)
        with self.provider.session() as session, session.read_snapshot():
            snapshot = session.memory_corpus.snapshot(owner=owner)
        second = self.facts(owner=owner, generation=generation, count=1)
        self.publish(second, expected_pin=generation.generation_pin)
        with self.provider.session() as session, session.read_snapshot():
            store = session.memory_corpus
            kwargs = dict(
                owner=owner,
                generation_pin=generation.generation_pin,
                high_water_sequence=snapshot.high_water_sequence,
                exclude_causal_id="other",
                limit=1,
            )
            seen = []
            after = None
            while page := store.read_page(**kwargs, after=after):
                seen.extend(value.item.memory_id for value in page)
                after = page[-1].cursor
            self.assertEqual(seen, sorted(item.memory_id for item in items))
            kwargs["exclude_causal_id"] = obs.causal_exclusion_id
            self.assertEqual(store.read_page(**kwargs), ())

    def test_corpus_snapshot_reads_generation_and_high_water_in_one_statement(self):
        owner, observation, generation, items = self.facts()
        for populated in (False, True):
            if populated:
                self.publish((owner, observation, generation, items))
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
            with (
                self.provider.session() as session,
                session.read_snapshot(),
                meter.enabled(),
                meter.measure("snapshot"),
            ):
                snapshot = session.memory_corpus.snapshot(owner=owner)
            report = meter.report()
            self.assertTrue(report["valid"])
            self.assertEqual(report["windows"]["snapshot"]["product"]["execute"], 1)
            self.assertEqual(snapshot.generation, generation if populated else None)
            self.assertEqual(snapshot.high_water_sequence > 0, populated)

    def test_observation_and_pin_are_read_at_the_same_cut(self):
        facts = self.facts(count=8)
        owner, observation, generation, _ = facts
        receipt = self.publish(facts)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store = session.memory_corpus
            with patch.object(store, "_rows", wraps=store._rows) as reads:
                snapshot, actual = store.snapshot_with_observation(
                    owner=owner,
                    observation_id=observation.observation_id,
                    expected_generation_pin=generation.generation_pin,
                )
                self.assertEqual(reads.call_count, 1)
            self.assertEqual(actual, receipt)
            self.assertEqual(snapshot, store.snapshot(owner=owner))
            self.assertEqual(
                store.snapshot_with_observation(
                    owner=owner,
                    observation_id=observation.observation_id,
                    expected_generation_pin=None,
                ),
                (snapshot, None),
            )

    def test_retained_receipt_reads_all_eight_items_in_one_statement(self):
        facts = self.facts(count=8)
        owner, observation, _, _ = facts
        published = self.publish(facts)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        with (
            self.provider.session() as session,
            session.read_snapshot(),
            meter.enabled(),
            meter.measure("receipt"),
        ):
            actual = session.memory_corpus.read_receipt(
                owner=owner, observation_id=observation.observation_id
            )
        self.assertEqual(actual, published)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertEqual(report["windows"]["receipt"]["product"]["execute"], 1)

    def test_stale_generation_and_unrelated_transaction_are_rejected(self):
        facts = self.facts()
        owner, obs, generation, items = facts
        self.publish(facts)
        with self.assertRaises(MemoryCorpusStorageError):
            self.publish(self.facts(owner=owner, generation=generation))
        with self.provider.session() as session:
            with session.transaction() as scope:
                pass
            with self.assertRaises(TransactionScopeError):
                session.memory_corpus.reserve(
                    owner=owner,
                    observation=obs,
                    expected_generation_pin=generation.generation_pin,
                    scope=scope,
                )

    def test_different_embedding_dimensions_coexist_without_schema_changes(self):
        plugin_id = "test.memory." + uuid4().hex
        publications = []
        for dimensions in (3, 768, 1536, 8192):
            owner = MemoryCorpusOwner(plugin_id, "scope-" + str(dimensions))
            facts = self.facts(owner=owner, dimensions=dimensions, count=1)
            self.publish(facts)
            publications.append(facts)
        with self.provider.session() as session, session.read_snapshot():
            for owner, _observation, generation, items in publications:
                snap = session.memory_corpus.snapshot(owner=owner)
                self.assertEqual(snap.generation, generation)
                page = session.memory_corpus.read_page(
                    owner=owner,
                    generation_pin=generation.generation_pin,
                    high_water_sequence=snap.high_water_sequence,
                    exclude_causal_id="other",
                )
                self.assertEqual(tuple(value.item for value in page), items)

    def native_statement(self, store, statement, values):
        index = 0

        def marker(_):
            nonlocal index
            index += 1
            return {
                "sqlite": "?",
                "postgresql": "%s",
                "oracle": ":" + str(index),
                "mysql": "%(" + str(index) + ")s",
                "sqlserver": "%(" + str(index) + ")s",
            }[self.engine]

        store._execute(re.sub(r"\?", marker, statement), values)

    def test_missing_vector_cannot_become_a_successful_partial_receipt(self):
        owner, obs, generation, items = facts = self.facts()
        self.publish(facts)
        with self.provider.session() as session, session.transaction():
            store = session.memory_corpus
            # Deliberately corrupt only this disposable fixture, retaining its receipt.
            self.native_statement(
                store,
                "DELETE FROM memory_corpus_vectors WHERE scope_key=? AND memory_id=?",
                (store._key(owner), items[-1].memory_id),
            )
            with self.assertRaises(MemoryCorpusStorageError):
                store.read_receipt(owner=owner, observation_id=obs.observation_id)

    def test_native_vector_dimensions_and_revision_foreign_key(self):
        owner, obs, generation, items = facts = self.facts()
        self.publish(facts)
        statement = (
            "INSERT INTO memory_corpus_vectors(scope_key,generation_pin,memory_id,revision,vector_data) "
            "VALUES (?,?,?,?,?)"
        )
        with self.provider.session() as session, session.transaction():
            store = session.memory_corpus
            key = store._key(owner)
            # Remove one exact test vector so a duplicate key cannot mask dimension validation.
            self.native_statement(
                store,
                "DELETE FROM memory_corpus_vectors WHERE scope_key=? AND memory_id=?",
                (key, items[0].memory_id),
            )
            with self.assertRaises(self.native_error), store._atomic():
                self.native_statement(
                    store,
                    statement,
                    (
                        key,
                        generation.generation_pin,
                        items[0].memory_id,
                        1,
                        store._encode(struct.pack("<2f", 1.0, 0.0)),
                    ),
                )
            with self.assertRaises(self.native_error), store._atomic():
                self.native_statement(
                    store,
                    statement,
                    (
                        key,
                        generation.generation_pin,
                        str(uuid4()),
                        1,
                        store._encode(items[0].vector_f32le),
                    ),
                )

    def test_dimension_mismatch_and_orphan_revision_are_rejected(self):
        facts = self.facts()
        owner, obs, generation, items = facts
        with self.assertRaises(RuntimeError):
            self.publish(
                (
                    owner,
                    obs,
                    generation,
                    (replace(items[0], vector_f32le=struct.pack("<2f", 1.0, 0.0)),),
                )
            )
        with (
            self.provider.session() as session,
            self.assertRaises(self.native_error),
            session.transaction(),
        ):
            store = session.memory_corpus
            store._insert_items(
                store._key(owner), obs.observation_id, generation.generation_pin, items
            )


class SQLiteMemoryCorpusTests(MemoryCorpusContract, SQLiteVectorFixture, unittest.TestCase):
    engine = "sqlite"

    def test_decline_reuses_only_a_still_locked_reservation(self):
        owner, observation, _, _ = self.facts()
        with self.provider.phase_session() as visit, visit.transaction() as (session, scope):
            store = session.memory_corpus
            args = dict(
                owner=owner, observation=observation, expected_generation_pin=None, scope=scope
            )
            with self.assertRaisesRegex(ValueError, "undo"), store._atomic():
                store.reserve(**args)
                raise ValueError("undo")
            with patch.object(store, "_lock_scope", wraps=store._lock_scope) as lock:
                with self.assertRaises(MemoryCorpusStorageError):
                    store.decline(**args)
                lock.assert_called_once()
            store.reserve(**args)
            with patch.object(store, "_lock_scope", wraps=store._lock_scope) as lock:
                self.assertEqual(store.decline(**args).disposition, "declined")
                lock.assert_not_called()


class PostgreSQLMemoryCorpusTests(MemoryCorpusContract, PostgreSQLVectorFixture, unittest.TestCase):
    engine = "postgresql"


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleMemoryCorpusTests(MemoryCorpusContract, OracleVectorFixture, unittest.TestCase):
    engine = "oracle"


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLMemoryCorpusTests(MemoryCorpusContract, MySQLVectorFixture, unittest.TestCase):
    engine = "mysql"


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerMemoryCorpusTests(MemoryCorpusContract, SQLServerVectorFixture, unittest.TestCase):
    engine = "sqlserver"
