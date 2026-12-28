"""Focused PostgreSQL Memory native storage and catalog checks."""

import math
import os
import struct
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from psycopg import errors, sql

from branespace.data_layer.postgresql.agents.memory import native_publication
from branespace.data_layer.postgresql.agents.memory.initial_layout import (
    initial_layout_name,
    inspect_initial_layout,
)
from branespace.data_layer.postgresql.agents.memory.native_layout import object_lock_key
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.schema import _custody_lock, _initialization_lock
from branespace.data_layer.postgresql.models import native_vector_provisioning as steps
from branespace.data_layer.postgresql.runtime.privileges import grant_runtime_access
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.memory.corpus import MemoryCorpusStorageError, MemoryForgetAction
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutOutcomeUnknown
from tests.integration.memory.operations.native_vectors.postgresql_fixture import (
    PostgreSQLMemoryFixture,
)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "PostgreSQL fixture not configured"
)
class PostgreSQLInitialMemoryTests(PostgreSQLMemoryFixture, unittest.TestCase):
    def test_first_retention_and_native_recall_use_same_selected_database(self):
        request, items, _ = self.initial_request()
        receipt = self.provisioner.prepare_initial_layout(request)
        with patch.object(steps, "execute_ddl", side_effect=AssertionError("DDL repeated")):
            self.assertEqual(self.provisioner.prepare_initial_layout(request), receipt)
        with open_connection(self.operator) as connection:
            self.assertTrue(inspect_initial_layout(connection, request, allow_index=True))
        self.assertEqual(self.retain_initial(request, items).items, items)
        self.assertEqual({v.item for v in self.native_query(request, items)}, set(items))
        self.assertFalse(list(self.home.rglob("*.sqlite3")))

    def test_dimensions_and_equal_width_models_have_distinct_prepared_generations(self):
        names = []
        for dimensions, model in ((768, "model-a"), (1536, "model-b"), (768, "model-c")):
            request, items, _ = self.initial_request(dimensions=dimensions)
            space = replace(
                request.generation.vector_space,
                payload={**request.generation.vector_space.payload, "model_id": model},
            )
            request = replace(request, generation=replace(request.generation, vector_space=space))
            self.provisioner.prepare_initial_layout(request)
            names.append(initial_layout_name(request.operation_id))
            self.retain_initial(request, items)
            self.assertEqual({v.item for v in self.native_query(request, items)}, set(items))
        self.assertEqual(len(set(names)), 3)
        request, _, _ = self.initial_request(dimensions=2001)
        with (
            patch.object(steps, "execute_ddl", side_effect=AssertionError("unsupported DDL")),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.provisioner.prepare_initial_layout(request)

    def assert_reserved(self, request):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.memory_corpus.snapshot(owner=request.owner).generation)
            self.assertEqual(
                session.memory_corpus.read_receipt(
                    owner=request.owner, observation_id=request.observation.observation_id
                ).disposition,
                "reserved",
            )

    def test_lost_ack_for_each_ddl_step_reconciles_without_replay(self):
        for prefix, remaining in (("DO $tracked_table$", 2), ("GRANT ", 1), ("CREATE INDEX", 0)):
            with self.subTest(prefix=prefix):
                request, items, _ = self.initial_request()
                original = steps.execute_ddl
                fault = TimeoutError("synthetic acknowledgement loss")

                def lose(connection, statement, original=original, prefix=prefix, fault=fault):
                    original(connection, statement)
                    if statement.as_string(connection).startswith(prefix):
                        raise fault

                with (
                    patch.object(steps, "execute_ddl", side_effect=lose),
                    self.assertRaises(NativeVectorLayoutOutcomeUnknown) as raised,
                ):
                    self.provisioner.prepare_initial_layout(request)
                self.assertIs(raised.exception.__cause__, fault)
                with self.assertRaises(MemoryCorpusStorageError):
                    self.retain_initial(request, items)
                self.assert_reserved(request)
                recorded = []

                def execute(connection, statement, recorded=recorded, original=original):
                    recorded.append(statement.as_string(connection))
                    original(connection, statement)

                with patch.object(steps, "execute_ddl", side_effect=execute):
                    self.provisioner.prepare_initial_layout(request)
                self.assertEqual(len(recorded), remaining)
                self.assertFalse(any(v.startswith(prefix) for v in recorded))
                self.assertEqual(self.retain_initial(request, items).items, items)

    def test_unknown_absence_and_catalog_drift_do_not_authorize_recreation(self):
        request, _, _ = self.initial_request()
        fault = TimeoutError("synthetic before dispatch")
        with (
            patch.object(steps, "execute_ddl", side_effect=fault),
            self.assertRaises(NativeVectorLayoutOutcomeUnknown) as raised,
        ):
            self.provisioner.prepare_initial_layout(request)
        self.assertIs(raised.exception.__cause__, fault)
        with (
            patch.object(steps, "execute_ddl", side_effect=AssertionError("replayed")),
            self.assertRaisesRegex(NativeVectorLayoutOutcomeUnknown, "outcome is unresolved"),
        ):
            self.provisioner.prepare_initial_layout(request)
        request, items, _ = self.initial_request()
        self.provisioner.prepare_initial_layout(request)
        self.retain_initial(request, items)
        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("DROP INDEX {}").format(
                    sql.Identifier(initial_layout_name(request.operation_id) + "_a")
                )
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.native_query(request, items)

    def test_failed_native_insert_rolls_back_all_retention_and_receipt(self):
        request, items, _ = self.initial_request()
        self.provisioner.prepare_initial_layout(request)
        original = native_publication.publish_layout

        def fail(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("synthetic failure after insert")

        with (
            patch.object(native_publication, "publish_layout", side_effect=fail),
            self.assertRaises(RuntimeError),
        ):
            self.retain_initial(request, items)
        self.assert_reserved(request)
        with open_connection(self.operator) as connection:
            self.assertEqual(
                connection.execute(
                    sql.SQL("SELECT COUNT(*) AS n FROM {}").format(
                        sql.Identifier(initial_layout_name(request.operation_id))
                    )
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) AS n FROM memory_corpus_revisions").fetchone()[
                    "n"
                ],
                0,
            )
        self.assertEqual(self.retain_initial(request, items).items, items)

    def test_runtime_grants_and_foreign_keys_remain_narrow(self):
        request, items, _ = self.initial_request()
        self.provisioner.prepare_initial_layout(request)
        self.retain_initial(request, items)
        table = initial_layout_name(request.operation_id)
        with open_connection(self.operator) as connection:
            grant_runtime_access(connection, self.runtime)
        with open_connection(self.runtime) as connection:
            for statement in (
                "CREATE TABLE forbidden_native_ddl(id int)",
                "DELETE FROM memory_initial_vector_steps",
                "DELETE FROM memory_native_vector_layouts",
                sql.SQL("UPDATE {} SET revision=2").format(sql.Identifier(table)),
            ):
                with self.assertRaises(errors.InsufficientPrivilege):
                    connection.execute(statement)
            with self.assertRaises(errors.ForeignKeyViolation):
                connection.execute(
                    sql.SQL(
                        "INSERT INTO {} SELECT scope_key,generation_pin,%s,revision,vector_data FROM {} LIMIT 1"
                    ).format(sql.Identifier(table), sql.Identifier(table)),
                    (str(uuid4()),),
                )

    def test_wrong_operation_binding_or_prepared_generation_cannot_be_substituted(self):
        request, items, _ = self.initial_request()
        invalid = (
            replace(request, operation_id=str(uuid4())),
            replace(request, intent_event_id=str(uuid4())),
            replace(request, owner=replace(request.owner, memory_scope_id="foreign")),
            replace(
                request,
                observation=replace(
                    request.observation, operation_binding_digest="sha256:" + "f" * 64
                ),
            ),
        )
        for value in invalid:
            with (
                patch.object(steps, "execute_ddl", side_effect=AssertionError("foreign DDL")),
                self.assertRaises(CoreStorageUnavailable),
            ):
                self.provisioner.prepare_initial_layout(value)
        self.provisioner.prepare_initial_layout(request)
        for generation in (
            replace(request.generation, generation_pin="different"),
            replace(request.generation, desired_settings_revision="different"),
            replace(
                request.generation,
                vector_space=replace(
                    request.generation.vector_space,
                    payload={**request.generation.vector_space.payload, "model_id": "foreign"},
                ),
            ),
        ):
            with self.assertRaises(MemoryCorpusStorageError):
                self.retain_initial(replace(request, generation=generation), items)
            self.assert_reserved(request)

    def test_global_maintenance_and_exact_object_custody_exclude_preparation(self):
        request, _, _ = self.initial_request()
        for context in (
            lambda c: _initialization_lock(c, self.operator.namespace),
            lambda c: _custody_lock(
                c, object_lock_key(self.operator.namespace, request.operation_id)
            ),
        ):
            with (
                open_connection(self.operator) as connection,
                context(connection),
                self.assertRaises(CoreStorageUnavailable),
            ):
                self.provisioner.prepare_initial_layout(request)
        self.assert_reserved(request)

    def test_native_top_k_filters_forgotten_causal_and_newer_items_before_limit(self):
        request, items, _ = self.initial_request(dimensions=3)
        self.provisioner.prepare_initial_layout(request)
        self.retain_initial(request, items)
        expected = {v.memory_id for v in items}
        forgotten = []
        for group in range(12):
            facts = self.facts(
                owner=request.owner, generation=request.generation, count=8, dimensions=3
            )
            owner, observation, generation, values = facts
            angle = 0.01 * (group + 1)
            raw = struct.pack("<3f", math.cos(angle), math.sin(angle), 0)
            values = tuple(replace(v, vector_f32le=raw) for v in values)
            if group % 3 == 0:
                observation = replace(observation, causal_exclusion_id="excluded")
            elif group % 3 == 1:
                forgotten.extend(values)
            else:
                expected.update(v.memory_id for v in values)
            self.publish(
                (owner, observation, generation, values), expected_pin=generation.generation_pin
            )
        with self.provider.session() as session, session.transaction() as scope:
            for item in forgotten:
                session.memory_corpus.record_forget(
                    owner=request.owner,
                    action=MemoryForgetAction(str(uuid4()), item.memory_id, item.revision),
                    outcome="forgotten",
                    scope=scope,
                )
            high_water = session.memory_corpus.snapshot(owner=request.owner).high_water_sequence
        self.publish(
            self.facts(owner=request.owner, generation=request.generation, count=8, dimensions=3),
            expected_pin=request.generation.generation_pin,
        )
        found = self.native_query(request, items, limit=5, high_water_sequence=high_water)
        self.assertEqual(len(found), 5)
        self.assertTrue({v.item.memory_id for v in found} <= expected)
        self.assertTrue(all(v.mutation_sequence <= high_water for v in found))
