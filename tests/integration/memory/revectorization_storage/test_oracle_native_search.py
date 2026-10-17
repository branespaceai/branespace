"""Real selected-store Memory nomination after admitted rebuild and promotion."""

import base64
import importlib
import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.memory.provider_databases.corpus_controller import (
    SelectedMemoryCorpusController,
)
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.ports.memory.corpus import MemoryCorpusStorageError, MemoryForgetAction
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable
from tests.integration.memory.revectorization_storage import (
    test_oracle_native_provisioning as helpers,
)
from tests.integration.memory.revectorization_storage.native_oracle_probe import vector
from tests.integration.relevance.storage.fixture import OracleVectorFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

if ORACLE_AVAILABLE:
    from branespace.data_layer.oracle.agents.memory.native_layout import layout_name
    from branespace.data_layer.oracle.agents.memory.native_provisioning import (
        OracleMemoryNativeVectorLayoutProvisioner,
    )
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import execute, row, rows


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeMemorySearchTests(OracleVectorFixture, unittest.TestCase):
    facts, publish = (
        helpers.OracleMemoryNativeProvisioningTests.facts,
        helpers.OracleMemoryNativeProvisioningTests.publish,
    )
    prepared_request = helpers.OracleMemoryNativeProvisioningTests.prepared_request
    ready_index_request, commit_vectors = (
        helpers.OracleMemoryNativeProvisioningTests.ready_index_request,
        helpers.OracleMemoryNativeProvisioningTests.commit_vectors,
    )

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with cls.admin() as connection, connection.cursor() as cursor:
            for view in ("V_$SQL", "V_$SQL_PLAN"):
                cursor.execute(f"GRANT SELECT ON SYS.{view} TO {cls.owner.user}")

    def setUp(self):
        super().setUp()
        self.revision = CoreStorageRevision(
            self.initialization_identity, 1, "2" * 64, self.initialization_identity.bootstrap_digest
        )
        self.provisioner = OracleMemoryNativeVectorLayoutProvisioner(
            self.owner, self.runtime, self.revision
        )

    def promoted(self, *, empty=False):
        request, owner, ready = self.ready_index_request(empty=empty)
        self.provisioner.build_rebuild_index(request)
        with self.provider.session() as session, session.transaction() as scope:
            session.memory_corpus.promote_rebuild(owner=owner, job_id=request.job_id, scope=scope)
        return request, owner, ready.target

    def query(self, owner, generation, *, high_water=None, profile=None, **kwargs):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store = session.memory_corpus
            snapshot = store.snapshot(owner=owner)
            current = store.native_search_profile(
                owner=owner, generation_pin=generation.generation_pin
            )
            return store.search_native(
                owner=owner,
                generation_pin=generation.generation_pin,
                high_water_sequence=snapshot.high_water_sequence
                if high_water is None
                else high_water,
                exclude_causal_id="excluded",
                profile=current if profile is None else profile,
                query_f32le=vector(generation.vector_space.dimensions),
                **kwargs,
            )

    def retain_group(self, owner, generation, *, angle=0.04, excluded=False):
        _, observation, _, items = self.facts(owner=owner, generation=generation, count=8)
        if excluded:
            observation = replace(observation, causal_exclusion_id="excluded")
        items = tuple(
            replace(v, vector_f32le=vector(generation.vector_space.dimensions, angle))
            for v in items
        )
        self.publish(
            (owner, observation, generation, items), expected_pin=generation.generation_pin
        )
        return items

    def assert_native_plan(self, request):
        with open_connection(self.owner) as connection:
            statement = row(
                connection,
                "SELECT sql_id,child_number FROM v$sql WHERE parsing_schema_name=:owner "
                "AND parsing_user_id=(SELECT user_id FROM all_users WHERE username=:principal) "
                "AND INSTR(sql_text,:marker)>0 ORDER BY last_active_time DESC FETCH FIRST 1 ROW ONLY",
                {
                    "owner": self.owner.user,
                    "principal": self.runtime.user,
                    "marker": "MEMORY_NATIVE_" + layout_name(request.job_id),
                },
            )
            self.assertIsNotNone(statement)
            plan = rows(
                connection,
                "SELECT operation,options,object_name FROM v$sql_plan "
                "WHERE sql_id=:id AND child_number=:child ORDER BY id",
                {"id": statement["sql_id"], "child": statement["child_number"]},
            )
        self.assertTrue(any(v["operation"] == "VECTOR INDEX" for v in plan), plan)
        print(
            "Native Memory executed plan:",
            [(v["operation"], v["options"]) for v in plan],
            flush=True,
        )

    def test_native_topk_filters_before_limit_and_reopens(self):
        request, owner, generation = self.promoted()
        self.retain_group(owner, generation, angle=0, excluded=True)
        forgotten = self.retain_group(owner, generation, angle=0.001)
        with self.provider.session() as session, session.transaction() as scope:
            for item in forgotten:
                session.memory_corpus.record_forget(
                    owner=owner,
                    action=MemoryForgetAction(str(uuid4()), item.memory_id, item.revision),
                    outcome="forgotten",
                    scope=scope,
                )
        for _ in range(8):
            self.retain_group(owner, generation)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            high_water = session.memory_corpus.snapshot(owner=owner).high_water_sequence
        future = self.retain_group(owner, generation, angle=0.002)
        found = self.query(owner, generation, high_water=high_water, limit=32)
        self.assertEqual(len(found), 32)
        self.assertTrue(
            all(
                v.mutation_sequence <= high_water and v.causal_exclusion_id != "excluded"
                for v in found
            )
        )
        self.assertFalse(
            {v.item.memory_id for v in found} & {v.memory_id for v in (*future, *forgotten)}
        )
        self.assert_native_plan(request)
        self.assertEqual(len(self.query(owner, generation, high_water=high_water, limit=8)), 8)

    def test_changed_profile_wrong_owner_and_unpromoted_generation_are_rejected(self):
        request, owner, generation = self.promoted()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            profile = session.memory_corpus.native_search_profile(
                owner=owner, generation_pin=generation.generation_pin
            )
        with self.assertRaises(MemoryCorpusStorageError):
            self.query(
                owner, generation, profile=replace(profile, index_kind_digest="sha256:" + "0" * 64)
            )
        with self.assertRaises(MemoryCorpusStorageError):
            self.query(replace(owner, memory_scope_id="foreign"), generation)
        with self.assertRaises(MemoryCorpusStorageError):
            self.query(owner, replace(generation, generation_pin="foreign"))
        with self.assertRaises(MemoryCorpusStorageError):
            self.query(owner, generation, limit=33)

    def test_missing_index_fails_without_exact_scan_or_repair(self):
        request, owner, generation = self.promoted()
        with open_connection(self.owner) as connection:
            execute(connection, f'DROP INDEX "{layout_name(request.job_id)}_A"')
        with self.assertRaises(MemoryCorpusStorageError):
            self.query(owner, generation)

    def test_empty_index_remains_searchable_after_retention(self):
        request, owner, generation = self.promoted(empty=True)
        self.assertEqual(self.query(owner, generation), ())
        items = self.retain_group(owner, generation)
        self.assertEqual({v.item for v in self.query(owner, generation)}, set(items))
        self.assert_native_plan(request)

    def test_changed_physical_recipe_and_runtime_metadata_mutation_are_rejected(self):
        request, owner, generation = self.promoted()
        table = layout_name(request.job_id)
        with open_connection(self.runtime) as connection:
            with self.assertRaises(self.native_error):
                execute(
                    connection,
                    "DELETE FROM memory_vector_index_metadata WHERE layout_id=:job",
                    {"job": request.job_id},
                )
            connection.rollback()
        with open_connection(self.owner) as connection:
            execute(connection, f'DROP INDEX "{table}_A"')
            execute(
                connection,
                f'CREATE VECTOR INDEX "{table}_A" ON "{table}"(vector_data) '
                "ORGANIZATION NEIGHBOR PARTITIONS DISTANCE EUCLIDEAN WITH TARGET ACCURACY 95 "
                "PARAMETERS(TYPE IVF,NEIGHBOR PARTITIONS 8) PARALLEL 1 ONLINE",
            )
        with self.assertRaises(NativeVectorLayoutUnavailable):
            self.query(owner, generation)

    def test_actual_plugin_recall_uses_native_query_and_current_authority(self):
        if not os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE"):
            self.skipTest("Memory source not configured")
        recall = importlib.import_module("memory_runtime.selected_corpus").recall
        request, owner, generation = self.promoted()
        items = self.retain_group(owner, generation)
        confirmations = []
        expected = dict(
            generation_pin=generation.generation_pin,
            embedding_provider_id=generation.vector_space.payload["provider_id"],
            embedding_model_id=generation.vector_space.model_id,
            vector_space_schema_id=generation.vector_space.payload["schema_id"],
            vector_space_digest=generation.vector_space.digest,
        )

        def confirm(**facts):
            self.assertEqual(facts, expected)
            confirmations.append(facts)

        allowed = [True]

        def authority():
            if not allowed[0]:
                raise PermissionError("synthetic revoked")

        with SelectedMemoryCorpusController(
            storage_provider=self.provider,
            owner=owner,
            purpose="recall",
            generation_pin=generation.generation_pin,
            causal_exclusion_id="excluded",
            require_authority=authority,
        ) as controller:

            def embed():
                controller.require_outside_transaction()
                return SimpleNamespace(
                    vector_space=generation.vector_space,
                    payload={
                        "vectors": [
                            {
                                "data": base64.b64encode(
                                    vector(generation.vector_space.dimensions)
                                ).decode()
                            }
                        ]
                    },
                )

            context = SimpleNamespace(
                provider_database=controller.provider_context,
                embedding_generation=SimpleNamespace(state="active", confirm_current=confirm),
                embed_query=embed,
            )
            from branespace.data_layer.oracle.substrate.memory_corpus import OracleMemoryCorpusStore

            with patch.object(
                OracleMemoryCorpusStore, "read_page", side_effect=AssertionError("scan")
            ):
                result = recall(None, context)
            self.assertTrue(result["items"])
            self.assertEqual(len({v["text"] for v in result["items"]}), len(result["items"]))
            self.assertTrue({v["text"] for v in result["items"]} <= {v.proposition for v in items})
            self.assertGreaterEqual(len(confirmations), 3)
            allowed[0] = False
            with self.assertRaises(
                importlib.import_module("memory_runtime.strategy").LocalVectorMemoryError
            ):
                recall(None, context)
        self.assert_native_plan(request)

    def test_readiness_retries_only_read_snapshot_and_restores_driver_timeout(self):
        from branespace.data_layer.oracle.agents.memory.native_indexes import require_readable_index
        from branespace.data_layer.oracle.database import statements

        request, _owner, generation = self.promoted()
        attempts = []
        original = statements.rows

        def read(connection, statement, parameters):
            self.assertTrue(statement.startswith("SELECT"))
            attempts.append(statement)
            if len(attempts) == 1:
                raise self.native_error(SimpleNamespace(code=1466))
            return original(connection, statement, parameters)

        with open_connection(self.owner) as connection:
            previous = connection.call_timeout
            with patch.object(statements, "rows", side_effect=read):
                require_readable_index(
                    connection, layout_name(request.job_id), generation.vector_space.dimensions
                )
            self.assertEqual(len(attempts), 2)
            self.assertEqual(connection.call_timeout, previous)
            with (
                patch.object(
                    statements, "rows", side_effect=self.native_error(SimpleNamespace(code=942))
                ) as read,
                self.assertRaises(self.native_error),
            ):
                require_readable_index(
                    connection, layout_name(request.job_id), generation.vector_space.dimensions
                )
            self.assertEqual(read.call_count, 1)
            self.assertEqual(connection.call_timeout, previous)
