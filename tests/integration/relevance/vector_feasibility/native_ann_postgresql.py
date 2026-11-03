"""Disposable PostgreSQL 17 / pgvector 0.8.7 ANN gate; no production imports."""

import json
import sys
import time

import psycopg

from .native_ann_data import EPOCH, REVISION, components


def _vector(payload):
    return json.dumps(components(payload), separators=(",", ":"))


def plan_metrics(plan, table):
    def walk(node):
        yield node
        for child in node.get("Plans", ()):
            yield from walk(child)

    nodes = list(walk(plan))
    scans = [node for node in nodes if node.get("Index Name") == table + "_ann"]
    native = scans[0] if len(scans) == 1 else {}
    observed = "Actual Rows" in native and "Actual Loops" in native
    buffers_observed = "Shared Hit Blocks" in plan and "Shared Read Blocks" in plan
    return {
        "ann_plan": bool(native.get("Order By"))
        and native.get("Node Type") == "Index Scan"
        and not any(
            node.get("Node Type") == "Seq Scan" and node.get("Relation Name") == table
            for node in nodes
        ),
        "candidate_rows": None
        if not observed
        else (native.get("Actual Rows", 0) + native.get("Rows Removed by Filter", 0))
        * native.get("Actual Loops", 0),
        "logical_reads": None
        if not buffers_observed
        else sum(
            plan.get(name, 0)
            for name in (
                "Shared Hit Blocks",
                "Shared Read Blocks",
                "Local Hit Blocks",
                "Local Read Blocks",
            )
        ),
        "spill_bytes": None
        if not buffers_observed
        else sum(plan.get(name, 0) for name in ("Temp Read Blocks", "Temp Written Blocks")) * 8192,
        "plan": [
            {
                name: node[name]
                for name in (
                    "Node Type",
                    "Relation Name",
                    "Index Name",
                    "Actual Rows",
                    "Actual Loops",
                    "Rows Removed by Filter",
                    "Shared Hit Blocks",
                    "Shared Read Blocks",
                    "Temp Read Blocks",
                    "Temp Written Blocks",
                )
                if name in node
            }
            for node in nodes
        ],
        "unavailable_metrics": ["internal HNSW graph visits", "server peak query memory"],
    }


class PostgreSQLGate:
    def __init__(self, credentials):
        self.connection = psycopg.connect(**credentials, autocommit=True, connect_timeout=3)
        self.connection.execute("CREATE EXTENSION vector")
        self.version = self.connection.execute(
            "SELECT current_setting('server_version'), extversion FROM pg_extension "
            "WHERE extname='vector'"
        ).fetchone()
        if not self.version[0].startswith("17.") or self.version[1] != "0.8.7":
            raise RuntimeError("Unsupported native ANN profile")
        for command in (
            "SET enable_seqscan=off",
            "SET plan_cache_mode=force_custom_plan",
            "SET hnsw.ef_search=64",
            "SET hnsw.iterative_scan='strict_order'",
            "SET hnsw.max_scan_tuples=20000",
            "SET hnsw.scan_mem_multiplier=1",
            "SET work_mem='4MB'",
            "SET maintenance_work_mem='64MB'",
            "SET max_parallel_maintenance_workers=0",
            "SET statement_timeout=5000",
        ):
            self.connection.execute(command)

    def close(self):
        self.connection.close()

    def build(self, table, rows):
        if table not in {"col_a", "col_b"}:
            raise ValueError("Invalid disposable table")
        self.connection.execute(f"DROP TABLE IF EXISTS {table}_members, {table}_head, {table}")
        self.connection.execute(
            f"CREATE TABLE {table}(identity TEXT PRIMARY KEY, category TEXT NOT NULL, "
            "payload BYTEA NOT NULL, embedding VECTOR(16) NOT NULL)"
        )
        self.connection.execute(
            f"CREATE TABLE {table}_members(identity TEXT PRIMARY KEY REFERENCES {table}, "
            "start_epoch INTEGER NOT NULL,end_epoch INTEGER)"
        )
        self.connection.execute(f"CREATE TABLE {table}_head(epoch INTEGER,revision INTEGER)")
        self.connection.execute(f"INSERT INTO {table}_head VALUES (%s,%s)", (EPOCH, REVISION))
        with self.connection.cursor().copy(f"COPY {table} FROM STDIN") as copy:
            for row in rows:
                copy.write_row((row.identity, row.category, row.payload, _vector(row.payload)))
        with self.connection.cursor().copy(f"COPY {table}_members FROM STDIN") as copy:
            for row in rows:
                if row.start is not None:
                    copy.write_row((row.identity, row.start, row.end))
        self.connection.execute("SET statement_timeout=120000")
        start = time.monotonic()
        try:
            self.connection.execute(
                f"CREATE INDEX {table}_ann ON {table} USING hnsw(embedding vector_cosine_ops) "
                "WITH(m=16,ef_construction=64)"
            )
        finally:
            self.connection.execute("SET statement_timeout=5000")
        self.connection.execute(f"ANALYZE {table}")
        self.connection.execute(f"ANALYZE {table}_members")
        return {
            "index_build_seconds": time.monotonic() - start,
            "table_bytes": self.connection.execute("SELECT pg_table_size(%s)", (table,)).fetchone()[
                0
            ],
            "index_bytes": self.connection.execute(
                "SELECT pg_relation_size(%s)", (table + "_ann",)
            ).fetchone()[0],
        }

    def query(self, table, query, *, before_release=None):
        dispatches = 0

        def execute(statement, parameters=None):
            nonlocal dispatches
            dispatches += 1
            return self.connection.execute(statement, parameters)

        statement = (
            f"SELECT a.identity FROM {table} a WHERE EXISTS (SELECT 1 FROM {table}_members m "
            "WHERE m.identity=a.identity AND m.start_epoch<=2 "
            "AND (m.end_epoch IS NULL OR m.end_epoch>2) OFFSET 0) "
            "ORDER BY a.embedding <=> %s::vector LIMIT 20"
        )
        parameters = (_vector(query),)
        head = execute(f"SELECT epoch,revision FROM {table}_head").fetchone()
        start = time.monotonic()
        identities = [row[0] for row in execute(statement, parameters).fetchall()]
        values = execute(
            f"SELECT identity,payload FROM {table} WHERE identity=ANY(%s)", (identities,)
        ).fetchall()
        if before_release is not None:
            before_release()
        released = execute(f"SELECT epoch,revision FROM {table}_head").fetchone()
        if head != (EPOCH, REVISION) or released != head:
            raise ValueError("Prototype release revision changed")
        elapsed = time.monotonic() - start
        ordinary_dispatches = dispatches
        plan = execute("EXPLAIN(ANALYZE,BUFFERS,FORMAT JSON) " + statement, parameters).fetchone()[
            0
        ][0]["Plan"]
        return (
            identities,
            dict(values),
            {
                **plan_metrics(plan, table),
                "elapsed_seconds": elapsed,
                "dispatches": ordinary_dispatches,
                "instrumentation_dispatches": dispatches - ordinary_dispatches,
                "payload_bytes": sum(len(value) for _, value in values),
            },
        )

    def members(self, table, epoch):
        return dict(
            self.connection.execute(
                f"SELECT a.identity,a.payload FROM {table} a JOIN {table}_members m USING(identity) "
                "WHERE m.start_epoch<=%s AND (m.end_epoch IS NULL OR m.end_epoch>%s)",
                (epoch, epoch),
            ).fetchall()
        )

    def change_revision(self, table):
        self.connection.execute(f"UPDATE {table}_head SET revision=revision+1")

    def reclaim(self, table):
        self.connection.execute(f"DELETE FROM {table}_members WHERE end_epoch<=2")
        self.connection.execute(
            f"DELETE FROM {table} WHERE category IN ('obsolete','deleted','abandoned')"
        )
        return self.connection.execute(
            f"SELECT category,COUNT(*) FROM {table} GROUP BY category"
        ).fetchall()


class PostgreSQLSlotGate(PostgreSQLGate):
    """Separate v5 current-only two-slot experiment; no production storage API."""

    TABLES = ("col_a", "col_b")
    LOCKS = (80731001, 80731002)
    COUNTERS = (
        "calls",
        "rows",
        "shared_blks_hit",
        "shared_blks_read",
        "shared_blks_dirtied",
        "shared_blks_written",
        "local_blks_hit",
        "local_blks_read",
        "temp_blks_read",
        "temp_blks_written",
        "wal_records",
        "wal_fpi",
        "wal_bytes",
        "total_exec_time",
    )

    def __init__(self, credentials):
        super().__init__(credentials)
        self.credentials = credentials
        self.connection.execute("CREATE EXTENSION pg_stat_statements")
        self.connection.execute("CREATE EXTENSION pgstattuple")
        self.connection.execute("SET track_io_timing=on")
        self.placements = self.deletions = 0
        self.previous = ()
        self.binding = (0, 0, 0, 0)
        self._window = None

    def begin_window(self):
        if self._window is not None:
            raise RuntimeError("Overlapping measurement windows")
        self.connection.execute("SELECT pg_stat_statements_reset()")
        self._window = (
            time.monotonic(),
            self.connection.execute("SELECT pg_current_wal_insert_lsn()").fetchone()[0],
            self.placements,
            self.deletions,
        )

    def end_window(self):
        start, lsn, placements, deletions = self._window
        self._window = None
        elapsed = time.monotonic() - start
        rows = self.connection.execute(
            "SELECT query ILIKE 'EXPLAIN%' AS instrumentation,"
            + ",".join("COALESCE(SUM(" + name + "),0)" for name in self.COUNTERS)
            + " FROM pg_stat_statements WHERE dbid=(SELECT oid FROM pg_database "
            "WHERE datname=current_database()) AND query NOT ILIKE '%pg_stat_statements%' "
            "AND query NOT ILIKE '%pg_current_wal%' AND query NOT ILIKE '%pg_wal_lsn_diff%' "
            "GROUP BY 1"
        ).fetchall()
        groups = {
            bool(row[0]): {
                name: float(value) if name == "total_exec_time" else int(value)
                for name, value in zip(self.COUNTERS, row[1:], strict=True)
            }
            for row in rows
        }
        counters = groups.get(False, {})
        if not counters.get("calls"):
            raise RuntimeError("Native work observation did not record executed statements")
        return dict(
            elapsed_seconds=elapsed,
            **counters,
            instrumentation=groups.get(True, {name: 0 for name in self.COUNTERS}),
            wal_lsn_bytes=int(
                self.connection.execute(
                    "SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(),%s::pg_lsn)", (lsn,)
                ).fetchone()[0]
            ),
            serving_placements=self.placements - placements,
            serving_deletions=self.deletions - deletions,
        )

    def build_slots(self, rows):
        self.connection.execute(
            "DROP TABLE IF EXISTS col_a,col_b,slot_head,slot_seals,source_head,artifacts CASCADE"
        )
        self.connection.execute(
            "CREATE TABLE artifacts(identity TEXT PRIMARY KEY,source INTEGER NOT NULL,"
            "category TEXT NOT NULL,payload BYTEA NOT NULL,embedding VECTOR(16) NOT NULL) "
            "WITH(autovacuum_enabled=false)"
        )
        self.begin_window()
        with self.connection.cursor().copy("COPY artifacts FROM STDIN") as copy:
            for row in rows:
                copy.write_row(
                    (row.identity, row.source, row.category, row.payload, _vector(row.payload))
                )
        artifact_build = self.end_window()
        self.connection.execute(
            "CREATE TABLE slot_head(slot INTEGER,generation BIGINT,seal BIGINT,revision BIGINT)"
        )
        self.connection.execute(
            "CREATE TABLE slot_seals(slot INTEGER PRIMARY KEY,generation BIGINT,seal BIGINT)"
        )
        self.connection.execute("CREATE TABLE source_head(revision BIGINT)")
        self.connection.execute("INSERT INTO source_head VALUES(0)")
        self.connection.execute("INSERT INTO slot_head VALUES(0,0,0,0)")
        self.connection.execute("INSERT INTO slot_seals VALUES(0,0,0),(1,0,0)")
        self.previous, self.binding = (), (0, 0, 0, 0)
        self.placements = self.deletions = 0
        self.begin_window()
        self.connection.execute("SET statement_timeout=120000")
        try:
            for table in self.TABLES:
                self.connection.execute(
                    f"CREATE TABLE {table}(source INTEGER PRIMARY KEY, identity TEXT UNIQUE NOT NULL,"
                    "payload BYTEA NOT NULL,embedding VECTOR(16) NOT NULL) WITH(autovacuum_enabled=false)"
                )
                written = self.connection.execute(
                    f"INSERT INTO {table} SELECT source,identity,payload,embedding FROM artifacts "
                    "WHERE category='current'"
                ).rowcount
                self.placements += written
                self.connection.execute(
                    f"CREATE INDEX {table}_ann ON {table} USING hnsw(embedding vector_cosine_ops) "
                    "WITH(m=16,ef_construction=64)"
                )
                self.connection.execute(f"ANALYZE {table}")
        finally:
            self.connection.execute("SET statement_timeout=5000")
        return dict(artifact_initialization=artifact_build, serving_bulk_build=self.end_window())

    def _apply(self, slot, changes):
        table = self.TABLES[slot]
        for source, row in changes:
            if row is None:
                self.deletions += self.connection.execute(
                    f"DELETE FROM {table} WHERE source=%s", (source,)
                ).rowcount
            else:
                written = self.connection.execute(
                    f"INSERT INTO {table} SELECT source,identity,payload,embedding FROM artifacts "
                    "WHERE identity=%s ON CONFLICT(source) DO UPDATE SET identity=EXCLUDED.identity,"
                    "payload=EXCLUDED.payload,embedding=EXCLUDED.embedding",
                    (row.identity,),
                ).rowcount
                if written != 1:
                    raise AssertionError("Missing exact immutable artifact")
                self.placements += written

    def publish(self, changes, *, new_rows=()):
        if not 1 <= len(changes) <= 32:
            raise ValueError("Unbounded serving page")
        slot = 1 - self.binding[0]
        key = self.LOCKS[slot]
        self.begin_window()
        for row in new_rows:
            self.connection.execute(
                "INSERT INTO artifacts VALUES(%s,%s,%s,%s,%s::vector)",
                (row.identity, row.source, row.category, row.payload, _vector(row.payload)),
            )
        revision = self.connection.execute(
            "UPDATE source_head SET revision=revision+1 RETURNING revision"
        ).fetchone()[0]
        if not self.connection.execute("SELECT pg_try_advisory_lock(%s)", (key,)).fetchone()[0]:
            raise RuntimeError("Native slot is still held by a reader")
        try:
            with self.connection.transaction():
                self._apply(slot, self.previous)
                self._apply(slot, changes)
                generation = self.binding[1] + 1
                seal = self.connection.execute(
                    "UPDATE slot_seals SET generation=%s,seal=seal+1 WHERE slot=%s RETURNING seal",
                    (generation, slot),
                ).fetchone()[0]
                self.connection.execute(
                    "UPDATE slot_head SET slot=%s,generation=%s,seal=%s,revision=%s",
                    (slot, generation, seal, revision),
                )
            self.binding = (slot, generation, seal, revision)
            self.previous = tuple(changes)
        finally:
            if not self.connection.execute("SELECT pg_advisory_unlock(%s)", (key,)).fetchone()[0]:
                raise AssertionError("Native exclusive guard was lost")
        return self.end_window()

    def catch_up(self):
        slot = 1 - self.binding[0]
        self.begin_window()
        if not self.connection.execute(
            "SELECT pg_try_advisory_lock(%s)", (self.LOCKS[slot],)
        ).fetchone()[0]:
            raise RuntimeError("Native slot is still held by a reader")
        try:
            with self.connection.transaction():
                self._apply(slot, self.previous)
                self.connection.execute(
                    "UPDATE slot_seals SET generation=%s,seal=seal+1 WHERE slot=%s",
                    (self.binding[1], slot),
                )
            self.previous = ()
        finally:
            self.connection.execute("SELECT pg_advisory_unlock(%s)", (self.LOCKS[slot],))
        return self.end_window()

    def query_current(self, query, *, binding=None):
        binding = self.binding if binding is None else binding
        slot = binding[0]
        table, key = self.TABLES[slot], self.LOCKS[slot]
        data_dispatches, control_dispatches = 0, 0
        start = time.monotonic()
        self.connection.execute("SELECT pg_advisory_lock_shared(%s)", (key,))
        control_dispatches += 1
        snapshot_settled = False
        try:
            self.connection.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            control_dispatches += 1
            try:
                head = self.connection.execute(
                    "SELECT h.slot,h.generation,h.seal,h.revision FROM slot_head h "
                    "JOIN slot_seals s ON s.slot=h.slot AND s.generation=h.generation "
                    "AND s.seal=h.seal JOIN source_head r ON r.revision=h.revision"
                ).fetchone()
                data_dispatches += 1
                if head != binding:
                    raise ValueError("Stale exact slot binding")
                statement = (
                    f"SELECT identity FROM {table} ORDER BY embedding <=> %s::vector LIMIT 20"
                )
                parameters = (_vector(query),)
                identities = [row[0] for row in self.connection.execute(statement, parameters)]
                values = dict(
                    self.connection.execute(
                        f"SELECT identity,payload FROM {table} WHERE identity=ANY(%s)",
                        (identities,),
                    ).fetchall()
                )
                data_dispatches += 2
                instrument_start = time.monotonic()
                plan = self.connection.execute(
                    "EXPLAIN(ANALYZE,BUFFERS,FORMAT JSON) " + statement, parameters
                ).fetchone()[0][0]["Plan"]
                instrumentation_seconds = time.monotonic() - instrument_start
            finally:
                primary = sys.exception()
                try:
                    self.connection.execute("ROLLBACK")
                    snapshot_settled = True
                    control_dispatches += 1
                except BaseException:
                    if primary is not None:
                        raise primary from None
                    raise
            # Fresh release observation, after the old coherent snapshot settles.
            released = self.connection.execute(
                "SELECT h.slot,h.generation,h.seal,h.revision FROM slot_head h "
                "JOIN source_head r ON r.revision=h.revision"
            ).fetchone()
            data_dispatches += 1
            if released != binding:
                raise ValueError("Current source or serving generation changed before release")
        finally:
            primary = sys.exception()
            try:
                if not snapshot_settled:
                    # A failed boundary acknowledgement cannot authorize guard
                    # release. Native close is the remaining settlement route.
                    self.connection.close()
                else:
                    if not self.connection.execute(
                        "SELECT pg_advisory_unlock_shared(%s)", (key,)
                    ).fetchone()[0]:
                        raise AssertionError("Native shared guard was lost")
                    control_dispatches += 1
            except BaseException:
                if primary is not None:
                    raise primary from None
                raise
        return (
            identities,
            values,
            dict(
                **plan_metrics(plan, table),
                elapsed_seconds=time.monotonic() - start - instrumentation_seconds,
                instrumentation_elapsed_seconds=instrumentation_seconds,
                dispatches=data_dispatches,
                control_dispatches=control_dispatches,
                total_dispatches=data_dispatches + control_dispatches + 1,
                instrumentation_dispatches=1,
                payload_bytes=sum(map(len, values.values())),
            ),
        )

    def physical(self):
        result = {}
        for table in self.TABLES:
            heap = self.connection.execute(
                "SELECT table_len,tuple_count,tuple_len,dead_tuple_count,dead_tuple_len "
                "FROM pgstattuple(%s)",
                (table,),
            ).fetchone()
            result[table] = dict(
                zip(
                    (
                        "table_bytes",
                        "live_rows",
                        "live_tuple_bytes",
                        "dead_rows",
                        "dead_tuple_bytes",
                    ),
                    heap,
                    strict=True,
                )
            )
            result[table]["index_bytes"] = self.connection.execute(
                "SELECT pg_relation_size(%s)", (table + "_ann",)
            ).fetchone()[0]
        result["artifacts"] = self.connection.execute(
            "SELECT COUNT(*),COALESCE(SUM(octet_length(payload)),0),pg_total_relation_size('artifacts') "
            "FROM artifacts"
        ).fetchone()
        return result

    def maintain(self, n):
        self.begin_window()
        try:
            for slot, table in enumerate(self.TABLES):
                key = self.LOCKS[slot]
                if not self.connection.execute(
                    "SELECT pg_try_advisory_lock(%s)", (key,)
                ).fetchone()[0]:
                    raise RuntimeError("Reader prevents exact-slot native maintenance")
                completed = False
                try:
                    started = time.monotonic()
                    self.connection.execute("SET statement_timeout=120000")
                    self.connection.execute(f"REINDEX INDEX {table}_ann")
                    remaining = int((120 - (time.monotonic() - started)) * 1000)
                    if remaining <= 0:
                        raise TimeoutError("Native maintenance index deadline exceeded")
                    self.connection.execute(f"SET statement_timeout={remaining}")
                    self.connection.execute(f"VACUUM(ANALYZE) {table}")
                    completed = True
                finally:
                    if completed:
                        if not self.connection.execute(
                            "SELECT pg_advisory_unlock(%s)", (key,)
                        ).fetchone()[0]:
                            raise AssertionError("Native maintenance guard was lost")
                    else:
                        self.connection.close()
        finally:
            if not self.connection.closed:
                self.connection.execute("SET statement_timeout=5000")
        result = self.end_window()
        result["rebuild_live_vector_visits_floor"] = 2 * n
        return result

    def inspect_artifacts(self, rows):
        actual = dict(
            self.connection.execute(
                "SELECT identity,payload FROM artifacts WHERE identity=ANY(%s)",
                ([row.identity for row in rows],),
            ).fetchall()
        )
        if actual != {row.identity: row.payload for row in rows}:
            raise AssertionError("Historical or unpublished immutable custody changed")

    def guard_barrier(self):
        """Independent native backends are the deterministic lock barrier."""
        slot, generation, seal, revision = self.binding
        key = self.LOCKS[slot]
        with psycopg.connect(**self.credentials, autocommit=True) as reader:
            reader.execute("SET statement_timeout=5000")
            reader.execute("SELECT pg_advisory_lock_shared(%s)", (key,))
            try:
                reader.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
                old = reader.execute("SELECT * FROM slot_head").fetchone()
                next_slot = 1 - slot
                next_seal = self.connection.execute(
                    "SELECT seal FROM slot_seals WHERE slot=%s",
                    (next_slot,),
                ).fetchone()[0]
                self.connection.execute(
                    "UPDATE slot_head SET slot=%s,seal=%s", (next_slot, next_seal)
                )
                if self.connection.execute("SELECT pg_try_advisory_lock(%s)", (key,)).fetchone()[0]:
                    self.connection.execute("SELECT pg_advisory_unlock(%s)", (key,))
                    raise AssertionError("Reader did not fence former-slot reuse")
                self.connection.execute("UPDATE source_head SET revision=revision+1")
                if reader.execute("SELECT * FROM slot_head").fetchone() != old:
                    raise AssertionError("Coherent old reader mixed promotion")
                reader.execute("ROLLBACK")
            finally:
                reader.execute("SELECT pg_advisory_unlock_shared(%s)", (key,))
        if not self.connection.execute("SELECT pg_try_advisory_lock(%s)", (key,)).fetchone()[0]:
            raise AssertionError("Confirmed reader exit did not release reuse")
        # Reuse the exact former slot under its exclusive guard, keeping the
        # promoted source/generation coherent so only the stale seal differs.
        with self.connection.transaction():
            reused_seal = self.connection.execute(
                "UPDATE slot_seals SET generation=%s,seal=seal+1 WHERE slot=%s RETURNING seal",
                (generation + 1, slot),
            ).fetchone()[0]
            current_revision = self.connection.execute(
                "SELECT revision FROM source_head"
            ).fetchone()[0]
            self.connection.execute(
                "UPDATE slot_head SET slot=%s,generation=%s,seal=%s,revision=%s",
                (slot, generation + 1, reused_seal, current_revision),
            )
        self.connection.execute("SELECT pg_advisory_unlock(%s)", (key,))
        self.binding = (slot, generation + 1, reused_seal, current_revision)
        coherent = self.connection.execute(
            "SELECT h.slot,h.generation,h.seal,h.revision FROM slot_head h "
            "JOIN source_head r ON r.revision=h.revision"
        ).fetchone()
        if coherent != self.binding:
            raise AssertionError("Native guard test has no coherent current binding")
        try:
            self.query_current(
                bytes.fromhex("00" * 64), binding=(slot, generation + 1, seal, current_revision)
            )
        except ValueError as error:
            if str(error) != "Stale exact slot binding":
                raise
        else:
            raise AssertionError("Old slot controller was accepted")
        return dict(
            reader_blocked_reuse=True,
            source_change_committed=True,
            old_snapshot_coherent=True,
            settled_reader_allowed_reuse=True,
            stale_binding_refused=True,
        )
