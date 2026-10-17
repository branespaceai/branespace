"""Disposable physical-layout experiment, not a production provisioning owner.

Publish Memory through the selected adapter. Only this fixture's operator creates
native derived tables/indexes; the restricted runtime executes the candidate SQL.
No production API, Job authority or release eligibility is inferred from the probe.
"""

import math
import struct
import time
from dataclasses import dataclass, replace
from uuid import uuid4

from branespace.kernel.ports.memory.corpus import MemoryForgetAction
from tests.integration.memory.provider_database.test_selected_corpus import MemoryCorpusContract
from tests.integration.relevance.storage.fixture import OracleVectorFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE

if ORACLE_AVAILABLE:
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.statements import execute, row, rows
    from branespace.data_layer.oracle.models.native_vector_values import to_native
    from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork


@dataclass(frozen=True)
class ProbeLayout:
    table: str
    index: str
    scope_key: str
    generation_pin: str
    dimensions: int


def vector(dimensions, angle=0.0):
    return struct.pack(
        f"<{dimensions}f", math.cos(angle), math.sin(angle), *([0.0] * (dimensions - 2))
    )


def candidate_sql(layout, mode="iterative"):
    # Every eligibility predicate is inside the native top-k statement. Text and
    # vector hydration/reranking would remain separate, bounded plugin behavior.
    if mode not in {"iterative", "plain", "exact"}:
        raise ValueError("Unknown test query mode")
    hint = (
        ""
        if mode == "exact"
        else (
            "/*+ "
            + ("IVF_ITERATION " if mode == "iterative" else "")
            + f"VECTOR_INDEX_TRANSFORM(v {layout.index} PRE_FILTER_WITHOUT_JOIN_BACK) */ "
        )
    )
    # An accuracy target alone can underfill after filtering. The explicit
    # minimum also exercises iterative search; its plan is verified below.
    tail = {
        "exact": "FETCH EXACT FIRST :candidate_count ROWS ONLY",
        "plain": "FETCH APPROXIMATE FIRST :candidate_count ROWS ONLY WITH TARGET ACCURACY 95",
        "iterative": "FETCH FIRST :candidate_count TO :candidate_count ROWS ONLY WITH TARGET ACCURACY 95",
    }[mode]
    return (
        f"SELECT {hint}/* MEMORY_PROBE_{layout.table}_{mode} */ v.memory_id,v.revision "
        f'FROM "{layout.table}" v '
        "JOIN memory_corpus_active a ON a.scope_key=v.scope_key AND a.generation_pin=v.generation_pin "
        "JOIN memory_corpus_items i ON i.scope_key=v.scope_key AND i.memory_id=v.memory_id "
        "AND i.current_revision=v.revision "
        "JOIN memory_corpus_revisions r ON r.scope_key=v.scope_key AND r.memory_id=v.memory_id "
        "AND r.revision=v.revision "
        "JOIN memory_corpus_retentions t ON t.scope_key=r.scope_key AND t.observation_id=r.observation_id "
        "JOIN memory_corpus_observations o ON o.scope_key=t.scope_key AND o.observation_id=t.observation_id "
        "LEFT JOIN memory_corpus_tombstones d ON d.scope_key=v.scope_key AND d.memory_id=v.memory_id "
        "WHERE v.scope_key=:owner_key AND v.generation_pin=:pin "
        "AND t.mutation_sequence<=:high_water AND o.causal_exclusion_id<>:excluded "
        "AND d.memory_id IS NULL "
        "ORDER BY VECTOR_DISTANCE(v.vector_data,:query_vector,COSINE) " + tail
    )


class NativeMemoryOracleProbe(OracleVectorFixture):
    facts = MemoryCorpusContract.facts
    publish = MemoryCorpusContract.publish

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Plan inspection belongs only to the created fixture owner.
        with cls.admin() as connection, connection.cursor() as cursor:
            for view in ("V_$SQL", "V_$SQL_PLAN"):
                cursor.execute(f"GRANT SELECT ON SYS.{view} TO {cls.owner.user}")

    def group(
        self, *, owner=None, generation=None, dimensions=768, count=8, angle=0.04, causal=None
    ):
        owner, observation, target, items = self.facts(
            dimensions=dimensions, owner=owner, generation=generation, count=count
        )
        if causal is not None:
            observation = replace(observation, causal_exclusion_id=causal)
        items = tuple(
            replace(
                item, vector_f32le=vector(target.vector_space.dimensions, angle + position * 0.0001)
            )
            for position, item in enumerate(items)
        )
        self.publish(
            (owner, observation, target, items),
            expected_pin=None if generation is None else generation.generation_pin,
        )
        return owner, observation, target, items

    def high_water(self, owner):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.memory_corpus.snapshot(owner=owner).high_water_sequence

    def layout(self, owner, generation):
        table = "MVA_" + uuid4().hex[:20].upper()
        with open_connection(self.owner) as connection:
            key = row(
                connection,
                "SELECT scope_key FROM memory_corpus_scopes WHERE plugin_id=:plugin AND memory_scope_id=:scope_id",
                {"plugin": owner.plugin_id, "scope_id": owner.memory_scope_id},
            )["scope_key"]
            layout = ProbeLayout(
                table,
                table + "_I",
                key,
                generation.generation_pin,
                generation.vector_space.dimensions,
            )
            connection.call_timeout = 60_000
            execute(
                connection,
                (
                    f'CREATE TABLE "{table}" ('
                    "scope_key VARCHAR2(64 CHAR) NOT NULL,generation_pin VARCHAR2(255 CHAR) NOT NULL,"
                    "memory_id VARCHAR2(255 CHAR) NOT NULL,revision NUMBER(19) NOT NULL,"
                    f"vector_data VECTOR({layout.dimensions},FLOAT32,DENSE) NOT NULL,"
                    "PRIMARY KEY(scope_key,generation_pin,memory_id,revision),"
                    f"CHECK(scope_key='{key}' AND generation_pin='{generation.generation_pin}'),"
                    "FOREIGN KEY(scope_key,generation_pin,memory_id,revision) "
                    "REFERENCES memory_corpus_vectors(scope_key,generation_pin,memory_id,revision) ON DELETE CASCADE)"
                ),
            )
            execute(
                connection,
                (
                    f'INSERT INTO "{table}" SELECT scope_key,generation_pin,memory_id,revision,vector_data '
                    "FROM memory_corpus_vectors WHERE scope_key=:owner_key AND generation_pin=:pin"
                ),
                {"owner_key": key, "pin": generation.generation_pin},
            )
            connection.commit()
            execute(connection, f'GRANT SELECT ON "{table}" TO "{self.runtime.user}"')
            execute(
                connection,
                (
                    f'CREATE VECTOR INDEX "{layout.index}" ON "{table}"(vector_data) '
                    "ORGANIZATION NEIGHBOR PARTITIONS DISTANCE COSINE WITH TARGET ACCURACY 95 "
                    "PARAMETERS(TYPE IVF,NEIGHBOR PARTITIONS 8) PARALLEL 1 ONLINE"
                ),
            )
            self.settle_readiness(connection, layout)
        return layout

    def settle_readiness(self, connection, layout):
        # Fixture setup mirrors the established migration readiness rule. Only
        # new read snapshots retry ORA-01466; no DDL or publication is replayed.
        deadline = time.monotonic() + 5
        original_timeout = connection.call_timeout
        transactions = OracleUnitOfWork(connection, readonly=True)
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Native Memory fixture read readiness timed out")
                connection.call_timeout = max(1, int(remaining * 1000))
                try:
                    with transactions.read_snapshot():
                        rows(connection, f'SELECT 1 FROM "{layout.table}" FETCH FIRST 1 ROW ONLY')
                    return
                except self.native_error as error:
                    if error.args[0].code != 1466 or time.monotonic() >= deadline:
                        raise
                    time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        finally:
            connection.call_timeout = original_timeout

    def search(
        self,
        layout,
        *,
        high_water,
        excluded="not-excluded",
        limit=8,
        owner_key=None,
        mode="iterative",
    ):
        with open_connection(self.runtime) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                start = time.monotonic()
                result = self.query_rows(
                    connection,
                    candidate_sql(layout, mode),
                    {
                        "owner_key": layout.scope_key if owner_key is None else owner_key,
                        "pin": layout.generation_pin,
                        "high_water": high_water,
                        "excluded": excluded,
                        "query_vector": to_native(vector(layout.dimensions)),
                        "candidate_count": limit,
                    },
                )
                elapsed = time.monotonic() - start
        return result, elapsed

    def executed_plan(self, layout):
        with open_connection(self.owner) as connection:
            executed = row(
                connection,
                (
                    "SELECT sql_id,child_number FROM v$sql WHERE parsing_schema_name=:owner "
                    "AND parsing_user_id=(SELECT user_id FROM all_users WHERE username=:principal) "
                    "AND INSTR(sql_text,:marker)>0 ORDER BY last_active_time DESC FETCH FIRST 1 ROW ONLY"
                ),
                {
                    "owner": self.owner.user,
                    "principal": self.runtime.user,
                    "marker": "MEMORY_PROBE_" + layout.table + "_iterative",
                },
            )
            self.assertIsNotNone(executed)
            plan = rows(
                connection,
                (
                    "SELECT operation,options,object_name FROM v$sql_plan "
                    "WHERE sql_id=:id AND child_number=:child ORDER BY id"
                ),
                {"id": executed["sql_id"], "child": executed["child_number"]},
            )
        return plan

    def assert_native_plan(self, layout):
        plan = self.executed_plan(layout)
        self.assertTrue(
            any(
                value["operation"] == "VECTOR INDEX"
                and value["options"] == "IVF ITERATOR"
                and value["object_name"] == layout.index
                for value in plan
            ),
            plan,
        )
        self.assertTrue(
            any(
                (value["object_name"] or "").startswith("VECTOR$" + layout.index + "$")
                and "IVF_FLAT_CENTROID_PARTITIONS" in value["object_name"]
                for value in plan
            ),
            plan,
        )
        return plan

    def forget(self, owner, item):
        action = MemoryForgetAction(str(uuid4()), item.memory_id, item.revision)
        with self.provider.session() as session, session.transaction() as scope:
            session.memory_corpus.record_forget(
                owner=owner, action=action, outcome="forgotten", scope=scope
            )

    def query_rows(self, connection, statement, parameters):
        try:
            return rows(connection, statement, parameters)
        except self.native_error as error:
            # Preserve bounded diagnostics before the production connection
            # boundary sanitizes native errors. Never print source contents.
            detail = error.args[0]
            raise AssertionError(
                f"Native Memory probe query failed: code={detail.code} offset={detail.offset}"
            ) from None
