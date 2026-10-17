"""Native Oracle feasibility on the real selected Memory corpus, not release evidence."""

import json
import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.memory.corpus import MemoryForgetAction
from tests.integration.memory.revectorization_storage.native_oracle_probe import (
    NativeMemoryOracleProbe,
    vector,
)
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

if ORACLE_AVAILABLE:
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import execute, row
    from branespace.data_layer.oracle.models.native_vector_values import to_native


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeMemoryLayoutTests(NativeMemoryOracleProbe, unittest.TestCase):
    def test_native_candidates_filter_tombstones_causal_context_and_high_water_before_limit(self):
        owner, _, generation, excluded = self.group(causal="excluded", angle=0.0)
        _, _, _, forgotten = self.group(owner=owner, generation=generation, angle=0.001)
        for item in forgotten:
            self.forget(owner, item)
        eligible = []
        for _ in range(8):
            eligible.extend(self.group(owner=owner, generation=generation)[3])
        high_water = self.high_water(owner)
        future = self.group(owner=owner, generation=generation, angle=0.002)[3]
        layout = self.layout(owner, generation)
        found, elapsed = self.search(layout, high_water=high_water, excluded="excluded")
        found_ids = {value["memory_id"] for value in found}
        exact, _ = self.search(layout, high_water=high_water, excluded="excluded", mode="exact")
        plain, _ = self.search(layout, high_water=high_water, excluded="excluded", mode="plain")
        plan = self.executed_plan(layout)
        print(
            json.dumps(
                {
                    "rows": 88,
                    "dimensions": 768,
                    "candidate_count": len(found),
                    "exact_candidates": len(exact),
                    "non_iterative_candidates": len(plain),
                    "query_seconds": round(elapsed, 4),
                    "executed_plan": plan,
                }
            ),
            flush=True,
        )
        self.assertEqual(len(found), 8)
        self.assertEqual(len(found_ids), 8)
        self.assertTrue(found_ids <= {item.memory_id for item in eligible})
        self.assertFalse(found_ids & {item.memory_id for item in (*excluded, *forgotten, *future)})
        self.assertEqual(len(exact), 8)
        self.assertTrue(
            {value["memory_id"] for value in exact} <= {item.memory_id for item in eligible}
        )
        self.assert_native_plan(layout)
        self.assertEqual(self.search(layout, high_water=high_water, owner_key="0" * 64)[0], ())

    def test_dimensions_and_same_width_models_get_separate_fk_bound_native_layouts(self):
        layouts = []
        for dimensions, model in ((768, "first"), (1536, "second"), (1536, "third")):
            owner, observation, generation, items = self.facts(dimensions=dimensions, count=2)
            space = ModelEmbeddingVectorSpace.from_payload(
                {**generation.vector_space.payload, "model_id": model}
            )
            generation = replace(generation, vector_space=space)
            self.publish((owner, observation, generation, items))
            layout = self.layout(owner, generation)
            layouts.append(layout)
            found, _ = self.search(layout, high_water=self.high_water(owner))
            self.assertEqual({v["memory_id"] for v in found}, {v.memory_id for v in items})
            self.assert_native_plan(layout)
            extra = self.group(owner=owner, generation=generation, count=1)[3][0]
            with open_connection(self.owner) as connection:
                self.assertEqual(
                    row(
                        connection,
                        (
                            f'SELECT VECTOR_DIMENSION_COUNT(vector_data) AS dimensions FROM "{layout.table}" '
                            "FETCH FIRST 1 ROW ONLY"
                        ),
                    )["dimensions"],
                    dimensions,
                )
                for memory_id, raw, key in (
                    (str(uuid4()), vector(dimensions), layout.scope_key),
                    (items[0].memory_id, vector(dimensions), "0" * 64),
                    (extra.memory_id, vector(4), layout.scope_key),
                ):
                    with self.assertRaises(self.native_error):
                        execute(
                            connection,
                            f'INSERT INTO "{layout.table}" VALUES(:owner_key,:pin,:item,1,:raw)',
                            {
                                "owner_key": key,
                                "pin": layout.generation_pin,
                                "item": memory_id,
                                "raw": to_native(raw),
                            },
                        )
                    connection.rollback()
                self.assertEqual(
                    row(connection, f'SELECT COUNT(*) AS n FROM "{layout.table}"')["n"], 2
                )
        self.assertEqual(len({layout.table for layout in layouts}), 3)
        # Equal-width foreign facts satisfy the source FK but must still fail
        # this layout's exact owner/generation constraint.
        with (
            open_connection(self.owner) as connection,
            self.assertRaises(self.native_error) as error,
        ):
            execute(
                connection, f'INSERT INTO "{layouts[1].table}" SELECT * FROM "{layouts[2].table}"'
            )
        self.assertEqual(error.exception.args[0].code, 2290)

    def test_old_and_shadow_generations_switch_query_eligibility_only_on_promotion(self):
        owner, _, source, items = self.group(dimensions=3, count=2)
        source_layout = self.layout(owner, source)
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
            page = session.memory_corpus.read_rebuild_page(owner=owner, expected=state, scope=scope)
            state = session.memory_corpus.commit_rebuild_page(
                owner=owner,
                expected=state,
                page=page,
                vectors=tuple(vector(4) for _ in page),
                scope=scope,
            )
            state = session.memory_corpus.ready_rebuild(owner=owner, expected=state, scope=scope)
        target_layout = self.layout(owner, target)
        high_water = self.high_water(owner)
        self.assertEqual(len(self.search(source_layout, high_water=high_water)[0]), 2)
        self.assertEqual(self.search(target_layout, high_water=high_water)[0], ())
        with self.provider.session() as session, session.transaction() as scope:
            session.memory_corpus.promote_rebuild(owner=owner, job_id=job.id, scope=scope)
        self.assertEqual(self.search(source_layout, high_water=high_water)[0], ())
        self.assertEqual(
            {v["memory_id"] for v in self.search(target_layout, high_water=high_water)[0]},
            {v.memory_id for v in items},
        )
        self.assert_native_plan(target_layout)

    def test_forget_rollback_and_commit_and_source_delete_preserve_native_visibility(self):
        owner, _, generation, items = self.group(count=2)
        layout = self.layout(owner, generation)
        high_water = self.high_water(owner)
        action = MemoryForgetAction(str(uuid4()), items[0].memory_id, 1)
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.memory_corpus.record_forget(
                owner=owner, action=action, outcome="forgotten", scope=scope
            )
            raise RuntimeError("rollback")
        self.assertEqual(len(self.search(layout, high_water=high_water)[0]), 2)
        self.forget(owner, items[0])
        self.assertEqual(
            [v["memory_id"] for v in self.search(layout, high_water=high_water)[0]],
            [items[1].memory_id],
        )
        with open_connection(self.owner) as connection:
            execute(
                connection,
                (
                    "DELETE FROM memory_corpus_vectors WHERE scope_key=:owner_key "
                    "AND generation_pin=:pin AND memory_id=:item"
                ),
                {
                    "owner_key": layout.scope_key,
                    "pin": layout.generation_pin,
                    "item": items[1].memory_id,
                },
            )
            connection.commit()
            self.assertEqual(
                row(
                    connection,
                    f'SELECT COUNT(*) AS n FROM "{layout.table}" WHERE memory_id=:item',
                    {"item": items[1].memory_id},
                )["n"],
                0,
            )
        self.assertEqual(self.search(layout, high_water=high_water)[0], ())
        with (
            open_connection(self.runtime) as connection,
            self.assertRaises(self.native_error) as error,
        ):
            execute(connection, "CREATE TABLE MEMORY_PROBE_FORBIDDEN_DDL(id NUMBER)")
        self.assertEqual(error.exception.args[0].code, 1031)
