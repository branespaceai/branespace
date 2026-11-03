"""Disposable Oracle 23.26.3+ IVF artifact gate; no production imports."""

import struct
import time
from array import array

import oracledb

from .native_ann_data import EPOCH, REVISION, assess, components, distance


def plan_metrics(nodes, table):
    leaves = [
        row
        for row in nodes
        if table.upper() + "_ANN" in (row["object_name"] or "")
        and "CENTROID_PARTITIONS" in row["object_name"]
    ]
    root = next((row for row in nodes if row["id"] == 0), None)
    # Output rows are candidate work only before any leaf-local filter. Oracle
    # does not expose rows removed by that filter; do not invent a zero count.
    observable = bool(leaves) and all(
        row["filter_predicates"] is None and row["last_output_rows"] is not None for row in leaves
    )
    root_observed = root is not None and root["last_cr_buffer_gets"] is not None
    return {
        # IVF may hash-join nominated rowids to a full base-table scan. That
        # lookup is extra work, but is not an exact-distance fallback: only
        # the selected native partitions feed the distance-sort candidates.
        "ann_plan": bool(leaves)
        and any("FLAT_CENTROIDS" in (row["object_name"] or "") for row in nodes)
        and any("STOPKEY" in (row["options"] or "") for row in nodes),
        "base_table_scan_rows": sum(
            row["last_output_rows"] or 0
            for row in nodes
            if row["object_name"] == table.upper() and row["options"] == "FULL"
        ),
        "candidate_rows": sum(row["last_output_rows"] or 0 for row in leaves)
        if observable
        else None,
        "logical_reads": None
        if not root_observed
        else ((root["last_cr_buffer_gets"] or 0) + (root["last_cu_buffer_gets"] or 0)),
        "spill_bytes": sum(row["last_tempseg_size"] or 0 for row in nodes)
        if root_observed
        else None,
        "plan": [
            {key: value for key, value in row.items() if key != "filter_predicates"}
            | {"has_filter": row["filter_predicates"] is not None}
            for row in nodes
        ],
        "unavailable_metrics": ["internal vector distance evaluations", "server peak query memory"]
        + ([] if observable else ["candidate rows removed within native partition scan"]),
    }


class OracleGate:
    def __init__(self, credentials):
        self.dispatches = 0
        self.connection = oracledb.connect(**credentials, tcp_connect_timeout=3, retry_count=0)
        self.connection.autocommit = True
        self.connection.call_timeout = 5000
        self.version = self.connection.version
        parts = tuple(int(value) for value in self.version.split(".")[:3])
        if parts[0] != 23 or parts < (23, 26, 3):
            raise RuntimeError("Unsupported native ANN profile")

    def close(self):
        self.connection.close()

    def execute(self, statement, parameters=None):
        self.dispatches += 1
        with self.connection.cursor() as cursor:
            cursor.execute(statement, parameters or {})
            if cursor.description is None:
                return []
            return cursor.fetchall()

    def build(self, table, rows):
        if table not in {"col_a", "col_b"}:
            raise ValueError("Invalid disposable table")
        for name in (table + "_members", table + "_head", table):
            if self.execute(
                "SELECT 1 FROM user_tables WHERE table_name=:name", {"name": name.upper()}
            ):
                self.execute(f"DROP TABLE {name} PURGE")
        self.execute(
            f"CREATE TABLE {table}(identity VARCHAR2(71) PRIMARY KEY,category VARCHAR2(16) "
            "NOT NULL,payload RAW(64) NOT NULL,embedding VECTOR(16,FLOAT32,DENSE) NOT NULL)"
        )
        self.execute(
            f"CREATE TABLE {table}_members(identity VARCHAR2(71) PRIMARY KEY "
            f"REFERENCES {table},start_epoch NUMBER NOT NULL,end_epoch NUMBER)"
        )
        self.execute(f"CREATE TABLE {table}_head(epoch NUMBER,revision NUMBER)")
        self.execute(f"INSERT INTO {table}_head VALUES(2,100)")
        with self.connection.cursor() as cursor:
            cursor.setinputsizes(71, 16, oracledb.DB_TYPE_RAW, oracledb.DB_TYPE_VECTOR)
            for offset in range(0, len(rows), 512):
                cursor.executemany(
                    f"INSERT INTO {table} VALUES(:1,:2,:3,:4)",
                    [
                        (
                            row.identity,
                            row.category,
                            row.payload,
                            array("f", components(row.payload)),
                        )
                        for row in rows[offset : offset + 512]
                    ],
                )
        with self.connection.cursor() as cursor:
            cursor.executemany(
                f"INSERT INTO {table}_members VALUES(:1,:2,:3)",
                [(row.identity, row.start, row.end) for row in rows if row.start is not None],
            )
        start = time.monotonic()
        self.connection.call_timeout = 120000
        try:
            self.execute(
                f"CREATE VECTOR INDEX {table}_ann ON {table}(embedding) "
                "ORGANIZATION NEIGHBOR PARTITIONS DISTANCE COSINE WITH TARGET ACCURACY 95 "
                "PARAMETERS(TYPE IVF,NEIGHBOR PARTITIONS 8) PARALLEL 1 ONLINE"
            )
            with self.connection.cursor() as cursor:
                for name in (table, table + "_members"):
                    cursor.callproc(
                        "DBMS_STATS.GATHER_TABLE_STATS", [self.connection.username, name.upper()]
                    )
        finally:
            self.connection.call_timeout = 5000
        segments = self.execute(
            "SELECT segment_name,bytes FROM user_segments WHERE segment_name=:collection_name "
            "OR segment_name LIKE :pattern",
            {"collection_name": table.upper(), "pattern": "%" + table.upper() + "_ANN%"},
        )
        return {"index_build_seconds": time.monotonic() - start, "segments": segments}

    def query(self, table, query, *, before_release=None):
        dispatches = self.dispatches
        statement = (
            f"SELECT /*+ GATHER_PLAN_STATISTICS VECTOR_INDEX_TRANSFORM(a {table}_ann "
            f"PRE_FILTER_WITHOUT_JOIN_BACK) */ a.identity FROM {table} a "
            f"JOIN {table}_members m ON m.identity=a.identity WHERE m.start_epoch<=2 "
            "AND (m.end_epoch IS NULL OR m.end_epoch>2) "
            "ORDER BY VECTOR_DISTANCE(a.embedding,:query_vector,COSINE) "
            "FETCH APPROXIMATE FIRST 20 ROWS ONLY WITH TARGET ACCURACY 95"
        )
        head = self.execute(f"SELECT epoch,revision FROM {table}_head")[0]
        start = time.monotonic()
        identities = [
            row[0]
            for row in self.execute(statement, {"query_vector": array("f", components(query))})
        ]
        placeholders = ",".join(f":i{i}" for i in range(len(identities))) or "NULL"
        values = self.execute(
            f"SELECT identity,payload FROM {table} WHERE identity IN ({placeholders})",
            {f"i{i}": identity for i, identity in enumerate(identities)},
        )
        if before_release is not None:
            before_release()
        released = self.execute(f"SELECT epoch,revision FROM {table}_head")[0]
        if head != (EPOCH, REVISION) or released != head:
            raise ValueError("Prototype release revision changed")
        elapsed = time.monotonic() - start
        ordinary_dispatches = self.dispatches - dispatches
        instrumentation_start = self.dispatches
        sql_id, child = self.execute(
            "SELECT sql_id,child_number FROM v$sql WHERE sql_text=:text "
            "AND parsing_schema_name=USER ORDER BY last_active_time DESC FETCH FIRST 1 ROW ONLY",
            {"text": statement},
        )[0]
        columns = (
            "id",
            "operation",
            "options",
            "object_name",
            "last_starts",
            "last_output_rows",
            "last_cr_buffer_gets",
            "last_cu_buffer_gets",
            "last_disk_reads",
            "last_tempseg_size",
            "filter_predicates",
        )
        nodes = [
            dict(zip(columns, row, strict=True))
            for row in self.execute(
                "SELECT " + ",".join(columns) + " FROM v$sql_plan_statistics_all "
                "WHERE sql_id=:sql_id AND child_number=:child ORDER BY id",
                {"sql_id": sql_id, "child": child},
            )
        ]
        return (
            identities,
            dict(values),
            {
                **plan_metrics(nodes, table),
                "elapsed_seconds": elapsed,
                "dispatches": ordinary_dispatches,
                "instrumentation_dispatches": self.dispatches - instrumentation_start,
                "payload_bytes": sum(len(value) for _, value in values),
            },
        )

    def members(self, table, epoch):
        return dict(
            self.execute(
                f"SELECT a.identity,a.payload FROM {table} a JOIN {table}_members m "
                "ON m.identity=a.identity WHERE m.start_epoch<=:epoch "
                "AND (m.end_epoch IS NULL OR m.end_epoch>:epoch)",
                {"epoch": epoch},
            )
        )

    def validate_exact_control(self, rows, queries):
        """Independent measurement diagnostic; exact work never passes ANN gates."""
        expected = {row.identity: row.payload for row in rows}
        native = self.execute("SELECT identity,payload,embedding FROM col_b")
        if len(native) != len(expected) or any(
            expected.get(identity) != payload or struct.pack("<16f", *embedding) != payload
            for identity, payload, embedding in native
        ):
            raise AssertionError("Native control vector bytes differ from supplied bytes")
        measurements = []
        for query in queries:
            ranked = self.execute(
                "SELECT identity,VECTOR_DISTANCE(embedding,:query_vector,COSINE) "
                "AS native_distance FROM col_b ORDER BY native_distance,identity "
                "FETCH EXACT FIRST 256 ROWS ONLY",
                {"query_vector": array("f", components(query))},
            )
            error = max(
                abs(value - distance(expected[identity], query)) for identity, value in ranked
            )
            top = [identity for identity, _ in ranked[:20]]
            quality = assess(rows, query, top)
            if len(ranked) != 256 or error > 1e-6 or quality["recall"] != 1:
                raise AssertionError("Native exact control differs from Python cosine oracle")
            measurements.append(
                {"max_distance_error": error, "native_top20": top, "quality": quality}
            )
        return {
            "native_vector_bytes": "identical",
            "rows": len(native),
            "distance_tolerance": 1e-6,
            "queries": measurements,
            "scope": "measurement validation only; no ANN retry or acceptance",
        }

    def change_revision(self, table):
        self.execute(f"UPDATE {table}_head SET revision=revision+1")

    def reclaim(self, table):
        self.execute(f"DELETE FROM {table}_members WHERE end_epoch<=2")
        self.execute(f"DELETE FROM {table} WHERE category IN ('obsolete','deleted','abandoned')")
        return self.execute(f"SELECT category,COUNT(*) FROM {table} GROUP BY category")
