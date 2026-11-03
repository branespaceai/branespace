"""SQLite-only append representations with measured work and explicit view custody.

These private experiment methods do not implement ProjectionStateStorageV1.
Canonical events, effect receipts, permissions and native ANN are out of scope.
"""

import sqlite3
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field


@dataclass
class Work:
    counts: Counter = field(default_factory=Counter)

    def report(self):
        return dict(sorted(self.counts.items()))


class Database:
    def __init__(self, path):
        self.connection = sqlite3.connect(path, isolation_level=None)
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.active = None
        self.connection.create_function("measure_write", 2, self._write)
        self.connection.set_progress_handler(self._step, 1)
        self.connection.executescript(
            "CREATE TABLE generations(id INTEGER PRIMARY KEY,epoch INTEGER,state TEXT NOT NULL,"
            "base INTEGER);"
            "CREATE INDEX generation_state ON generations(state);"
            "CREATE TABLE head(id INTEGER PRIMARY KEY CHECK(id=1),generation INTEGER,epoch INTEGER);"
            "CREATE TABLE payloads(owner INTEGER,item INTEGER,data BLOB NOT NULL,"
            "PRIMARY KEY(owner,item));"
            "CREATE TABLE members(item INTEGER PRIMARY KEY,stage INTEGER,epoch INTEGER,"
            "FOREIGN KEY(stage) REFERENCES generations(id));"
            "CREATE INDEX member_stage ON members(stage);"
            "CREATE INDEX member_epoch ON members(epoch);"
            "CREATE TABLE segments(id INTEGER PRIMARY KEY);"
            "CREATE TABLE refs(generation INTEGER,segment INTEGER,"
            "PRIMARY KEY(generation,segment),"
            "FOREIGN KEY(generation) REFERENCES generations(id) ON DELETE CASCADE,"
            "FOREIGN KEY(segment) REFERENCES segments(id));"
            "CREATE INDEX refs_segment ON refs(segment);"
        )
        for table in ("generations", "head", "payloads", "members", "segments", "refs"):
            for action in ("INSERT", "UPDATE", "DELETE"):
                reference = "OLD" if action == "DELETE" else "NEW"
                size = f"length({reference}.data)" if table == "payloads" else "0"
                category = "payload" if table == "payloads" else "metadata"
                self.connection.execute(
                    f"CREATE TRIGGER measure_{table}_{action} AFTER {action} ON {table} "
                    f"BEGIN SELECT measure_write('{category}_{action.lower()}',{size}); END"
                )

    def _step(self):
        if self.active is not None:
            self.active.counts["vm_steps"] += 1
        return 0

    def _write(self, kind, size):
        if self.active is not None:
            self.active.counts[kind] += 1
            if size:
                self.active.counts[kind + "_bytes"] += size

    def execute(self, statement, parameters=()):
        if self.active is not None:
            self.active.counts["dispatches"] += 1
        return self.connection.execute(statement, parameters)

    def many(self, statement, parameters):
        if self.active is not None:
            self.active.counts["dispatches"] += 1
        return self.connection.executemany(statement, parameters)

    def read(self, statement, parameters=(), *, payload=False):
        values = self.execute(statement, parameters).fetchall()
        if self.active is not None:
            self.active.counts["rows_returned"] += len(values)
            if payload:
                self.active.counts["payload_rows_returned"] += len(values)
                self.active.counts["payload_bytes_returned"] += sum(len(row[-1]) for row in values)
        return values

    @contextmanager
    def window(self):
        if self.active is not None:
            raise RuntimeError("Nested measurement window")
        self.active = work = Work()
        try:
            yield work
        finally:
            self.active = None

    @contextmanager
    def transaction(self):
        self.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.execute("ROLLBACK")
            raise
        else:
            self.execute("COMMIT")

    def close(self):
        self.connection.close()


class Representation:
    """Small research lifecycle shared only to hold the workload constant."""

    name = "isolated"

    def __init__(self, database):
        self.db = database
        self.current = 0
        self.epoch = 0
        self.next_generation = 1
        self.pins = set()
        self.cache = {}

    def initialize(self, vectors):
        with self.db.transaction():
            self.db.execute("INSERT INTO generations VALUES (0,0,'published',NULL)")
            self.db.execute("INSERT INTO head VALUES (1,0,0)")
            self._initialize(vectors)

    def _initialize(self, vectors):
        self._insert(0, vectors)

    def _insert(self, owner, vectors):
        self.db.many("INSERT INTO payloads VALUES (?,?,?)", ((owner, *v) for v in vectors))

    def pin(self, generation):
        if generation not in self.pins and len(self.pins) >= 2:
            raise ValueError("Pin capacity")
        if self.db.read("SELECT state FROM generations WHERE id=?", (generation,)) != [
            ("published",)
        ]:
            raise ValueError("Only published views may be pinned")
        self.pins.add(generation)

    def release(self, generation):
        self.pins.remove(generation)

    def stage(self, vectors):
        with self.db.transaction():
            states = self.db.read(
                "SELECT state FROM generations WHERE state IN ('staged','unknown')"
            )
            if ("unknown",) in states:
                raise ValueError("Unknown operation fences new work")
            if len(states) >= 2:
                raise ValueError("Pending capacity")
            generation = self.next_generation
            self.db.execute(
                "INSERT INTO generations VALUES (?,NULL,'staged',?)", (generation, self.current)
            )
            self._stage(generation, vectors)
        self.next_generation += 1
        return generation

    def _stage(self, generation, vectors):
        self.db.execute(
            "INSERT INTO payloads SELECT ?,item,data FROM payloads WHERE owner=?",
            (generation, self.current),
        )
        self._insert(generation, vectors)

    def compact(self, generation):
        """The isolated/shared candidates require no compaction for this append screen."""

    def publish(self, generation):
        with self.db.transaction():
            self._require_stage(generation)
            if self.db.read("SELECT id FROM generations WHERE state='unknown' LIMIT 1"):
                raise ValueError("Unknown operation fences publication")
            if self.db.read("SELECT base FROM generations WHERE id=?", (generation,)) != [
                (self.current,)
            ]:
                raise ValueError("Captured base changed")
            self._publish(generation)
            self.db.execute(
                "UPDATE generations SET epoch=?,state='published' WHERE id=?",
                (self.epoch + 1, generation),
            )
            changed = self.db.execute(
                "UPDATE head SET generation=?,epoch=? WHERE id=1 AND generation=?",
                (generation, self.epoch + 1, self.current),
            ).rowcount
            if changed != 1:
                raise ValueError("Publication conflict")
        self.current, self.epoch = generation, self.epoch + 1

    def _publish(self, generation):
        pass

    def _require_stage(self, generation):
        if self.db.read("SELECT state FROM generations WHERE id=?", (generation,)) != [("staged",)]:
            raise ValueError("Exact staged operation required")

    def unknown(self, generation):
        with self.db.transaction():
            self._require_stage(generation)
            self.db.execute("UPDATE generations SET state='unknown' WHERE id=?", (generation,))

    def abandon(self, generation):
        with self.db.transaction():
            self._require_stage(generation)
            self._delete(generation)
            self.db.execute("DELETE FROM generations WHERE id=?", (generation,))

    def _delete(self, generation):
        self.db.execute("DELETE FROM payloads WHERE owner=?", (generation,))

    def reclaim(self):
        with self.db.transaction():
            retained = self.pins | {self.current}
            for (generation,) in self.db.read("SELECT id FROM generations WHERE state='published'"):
                if generation not in retained:
                    self._delete(generation)
                    self.db.execute("DELETE FROM generations WHERE id=?", (generation,))
            self._reclaim_storage()
        self.cache = {key: value for key, value in self.cache.items() if key[0] in retained}

    def _reclaim_storage(self):
        pass

    def read_view(self, generation):
        if generation != self.current and generation not in self.pins:
            raise ValueError("No view custody")
        header = self.db.read("SELECT epoch,state FROM generations WHERE id=?", (generation,))
        if len(header) != 1 or header[0][1] != "published":
            raise ValueError("Published generation required")
        key = generation, header[0][0]
        if key not in self.cache:
            self.cache[key] = tuple(sorted(self._read(generation, header[0][0])))
        return self.cache[key]

    def _read(self, generation, epoch):
        return self.db.read(
            "SELECT item,data FROM payloads WHERE owner=?", (generation,), payload=True
        )

    def fanout(self, generation):
        return 1

    def live_counts(self):
        return {
            table: self.db.read(f"SELECT COUNT(*) FROM {table}")[0][0]
            for table in ("payloads", "generations", "members", "segments", "refs")
        }


class SharedMembership(Representation):
    name = "shared"

    def _initialize(self, vectors):
        self._insert(0, vectors)
        self.db.many("INSERT INTO members VALUES (?,NULL,0)", ((item,) for item, _ in vectors))

    def _stage(self, generation, vectors):
        self._insert(0, vectors)
        self.db.many(
            "INSERT INTO members VALUES (?,?,NULL)", ((item, generation) for item, _ in vectors)
        )

    def _publish(self, generation):
        self.db.execute(
            "UPDATE members SET epoch=?,stage=NULL WHERE stage=?", (self.epoch + 1, generation)
        )

    def _delete(self, generation):
        self.db.execute(
            "DELETE FROM payloads WHERE owner=0 AND item IN "
            "(SELECT item FROM members WHERE stage=?)",
            (generation,),
        )
        self.db.execute("DELETE FROM members WHERE stage=?", (generation,))

    def _read(self, generation, epoch):
        return self.db.read(
            "SELECT m.item,p.data FROM members m JOIN payloads p "
            "ON p.owner=0 AND p.item=m.item WHERE m.epoch<=?",
            (epoch,),
            payload=True,
        )


class FourSegments(Representation):
    name = "segments"

    def _initialize(self, vectors):
        self.db.execute("INSERT INTO segments VALUES (0)")
        self.db.execute("INSERT INTO refs VALUES (0,0)")
        self._insert(0, vectors)

    def _stage(self, generation, vectors):
        self.db.execute("INSERT INTO segments VALUES (?)", (generation,))
        self._insert(generation, vectors)
        self.db.execute(
            "INSERT INTO refs SELECT ?,segment FROM refs WHERE generation=?",
            (generation, self.current),
        )
        self.db.execute("INSERT INTO refs VALUES (?,?)", (generation, generation))

    def compact(self, generation):
        with self.db.transaction():
            segments = self.db.read("SELECT segment FROM refs WHERE generation=?", (generation,))
            if len(segments) <= 4:
                return
            target = -generation
            self.db.execute("INSERT INTO segments VALUES (?)", (target,))
            self.db.execute(
                "INSERT INTO payloads SELECT ?,item,data FROM payloads WHERE owner IN "
                "(SELECT segment FROM refs WHERE generation=?)",
                (target, generation),
            )
            self.db.execute("DELETE FROM refs WHERE generation=?", (generation,))
            self.db.execute("INSERT INTO refs VALUES (?,?)", (generation, target))

    def _delete(self, generation):
        self.db.execute("DELETE FROM refs WHERE generation=?", (generation,))

    def _reclaim_storage(self):
        for (segment,) in self.db.read(
            "SELECT id FROM segments WHERE NOT EXISTS "
            "(SELECT 1 FROM refs WHERE segment=segments.id)"
        ):
            self.db.execute("DELETE FROM payloads WHERE owner=?", (segment,))
            self.db.execute("DELETE FROM segments WHERE id=?", (segment,))

    def _read(self, generation, epoch):
        return self.db.read(
            "SELECT p.item,p.data FROM refs r JOIN payloads p ON p.owner=r.segment "
            "WHERE r.generation=?",
            (generation,),
            payload=True,
        )

    def fanout(self, generation):
        return self.db.read("SELECT COUNT(*) FROM refs WHERE generation=?", (generation,))[0][0]
