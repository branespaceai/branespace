"""Disposable SQLite interval candidate; not a production storage implementation.

Source mutations here are deterministic test inputs, not a canonical event API.
Pins are process-local custody records; release authority is a conservative
namespace revision fence, not the product's authorization or receipt protocol.
"""

import sqlite3
from typing import NamedTuple

from .prototypes import Database


class Head(NamedTuple):
    source_revision: int
    published_revision: int
    generation: int
    epoch: int
    source_count: int
    published_count: int
    next_generation: int


class VersionDatabase(Database):
    """Reuse the first experiment's counters, with a separate schema."""

    def __init__(self, path):
        self.connection = sqlite3.connect(path, isolation_level=None)
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.active = None
        self.connection.create_function("measure_write", 2, self._write)
        self.connection.set_progress_handler(self._step, 1)
        self.connection.executescript(
            "CREATE TABLE heads(owner TEXT,privacy TEXT,source_revision INTEGER,"
            "published_revision INTEGER,generation INTEGER,epoch INTEGER,"
            "source_count INTEGER,published_count INTEGER,next_generation INTEGER,"
            "PRIMARY KEY(owner,privacy));"
            "CREATE TABLE sources(owner TEXT,privacy TEXT,source INTEGER,version TEXT,"
            "PRIMARY KEY(owner,privacy,source));"
            "CREATE TABLE changes(owner TEXT,privacy TEXT,revision INTEGER,source INTEGER,"
            "PRIMARY KEY(owner,privacy,revision));"
            "CREATE TABLE generations(owner TEXT,privacy TEXT,id INTEGER,epoch INTEGER,"
            "source_revision INTEGER,state TEXT,base INTEGER,member_count INTEGER,"
            "PRIMARY KEY(owner,privacy,id));"
            "CREATE INDEX generation_state ON generations(owner,privacy,state);"
            "CREATE TABLE payloads(owner TEXT,privacy TEXT,source INTEGER,version TEXT,"
            "data BLOB NOT NULL,PRIMARY KEY(owner,privacy,source,version));"
            "CREATE TABLE members(owner TEXT,privacy TEXT,source INTEGER,start INTEGER,"
            "version TEXT,finish INTEGER,PRIMARY KEY(owner,privacy,source,start),"
            "FOREIGN KEY(owner,privacy,source,version) "
            "REFERENCES payloads(owner,privacy,source,version));"
            "CREATE UNIQUE INDEX member_current ON members(owner,privacy,source) "
            "WHERE finish IS NULL;"
            "CREATE INDEX member_payload ON members(owner,privacy,source,version);"
            "CREATE TABLE pending(owner TEXT,privacy TEXT,generation INTEGER,source INTEGER,"
            "version TEXT,PRIMARY KEY(owner,privacy,generation,source),"
            "FOREIGN KEY(owner,privacy,generation) REFERENCES generations(owner,privacy,id) "
            "ON DELETE CASCADE,FOREIGN KEY(owner,privacy,source,version) "
            "REFERENCES payloads(owner,privacy,source,version));"
            "CREATE INDEX pending_payload ON pending(owner,privacy,source,version);"
            "CREATE TABLE dirty(owner TEXT,privacy TEXT,source INTEGER,"
            "PRIMARY KEY(owner,privacy,source));"
            "CREATE TABLE held(owner TEXT,privacy TEXT,pin INTEGER,source INTEGER,"
            "PRIMARY KEY(owner,privacy,pin,source));"
        )
        for table in (
            "heads",
            "sources",
            "changes",
            "generations",
            "payloads",
            "members",
            "pending",
            "dirty",
            "held",
        ):
            for action in ("INSERT", "UPDATE", "DELETE"):
                reference = "OLD" if action == "DELETE" else "NEW"
                size = f"length({reference}.data)" if table == "payloads" else "0"
                category = "payload" if table == "payloads" else "metadata"
                self.connection.execute(
                    f"CREATE TRIGGER measure_{table}_{action} AFTER {action} ON {table} "
                    f"BEGIN SELECT measure_write('{category}_{action.lower()}',{size}); END"
                )


class VersionedMembership:
    name = "shared_intervals_v2"

    def __init__(self, database):
        self.db = database
        self.pins = {}
        self.cache = {}

    def initialize(self, scope, vectors):
        with self.db.transaction():
            self.db.execute(
                "INSERT INTO heads VALUES (?,?,0,0,0,0,?,?,1)", (*scope, len(vectors), len(vectors))
            )
            self.db.execute(
                "INSERT INTO generations VALUES (?,?,0,0,0,'published',NULL,?)",
                (*scope, len(vectors)),
            )
            self.db.many(
                "INSERT INTO sources VALUES (?,?,?,?)",
                ((*scope, source, version) for source, version, _ in vectors),
            )
            self.db.many(
                "INSERT INTO payloads VALUES (?,?,?,?,?)", ((*scope, *vector) for vector in vectors)
            )
            self.db.many(
                "INSERT INTO members VALUES (?,?,?,0,?,NULL)",
                ((*scope, source, version) for source, version, _ in vectors),
            )
        self.pins[scope] = {}

    def head(self, scope):
        rows = self.db.read(
            "SELECT source_revision,published_revision,generation,epoch,source_count,"
            "published_count,next_generation FROM heads WHERE owner=? AND privacy=?",
            scope,
        )
        if not rows:
            raise ValueError("Unknown namespace")
        return Head(*rows[0])

    def _generation(self, scope, generation):
        rows = self.db.read(
            "SELECT epoch,source_revision,state,base,member_count FROM generations "
            "WHERE owner=? AND privacy=? AND id=?",
            (*scope, generation),
        )
        if not rows:
            raise ValueError("Unknown generation in namespace")
        return rows[0]

    def mutate(self, scope, source, version, expected_revision):
        """Advance test source truth independently of projection admission."""
        with self.db.transaction():
            head = self.head(scope)
            if head.source_revision != expected_revision:
                raise ValueError("Source revision changed")
            old = self.db.read(
                "SELECT version FROM sources WHERE owner=? AND privacy=? AND source=?",
                (*scope, source),
            )
            if not old:
                raise ValueError("This bounded fixture only mutates existing source IDs")
            self.db.execute(
                "UPDATE sources SET version=? WHERE owner=? AND privacy=? AND source=?",
                (version, *scope, source),
            )
            self.db.execute(
                "UPDATE heads SET source_revision=source_revision+1,"
                "source_count=source_count+? WHERE owner=? AND privacy=?",
                (int(version is not None) - int(old[0][0] is not None), *scope),
            )
            self.db.execute(
                "INSERT INTO changes VALUES (?,?,?,?)", (*scope, head.source_revision + 1, source)
            )

    def _pending_capacity(self, scope):
        states = self.db.read(
            "SELECT state FROM generations WHERE owner=? AND privacy=? "
            "AND state IN ('staged','unknown') LIMIT 3",
            scope,
        )
        if ("unknown",) in states:
            raise ValueError("Unknown operation fences namespace projection work")
        if len(states) >= 2:
            raise ValueError("Pending capacity")

    def stage(self, scope, targets):
        """targets supplies exact changed source IDs and intended immutable versions."""
        with self.db.transaction():
            head = self.head(scope)
            self._pending_capacity(scope)
            changes = self.db.read(
                "SELECT source FROM changes WHERE owner=? AND privacy=? "
                "AND revision>? AND revision<=? ORDER BY revision LIMIT 65",
                (*scope, head.published_revision, head.source_revision),
            )
            if len(changes) > 64:
                raise ValueError("Change backlog exceeds this experiment's preparation limit")
            if not changes or set(targets) != {row[0] for row in changes}:
                raise ValueError("Preparation must cover every outstanding changed source")
            generation = head.next_generation
            self.db.execute(
                "INSERT INTO generations VALUES (?,?,?,NULL,?,'staged',?,NULL)",
                (*scope, generation, head.source_revision, head.generation),
            )
            self.db.execute(
                "UPDATE heads SET next_generation=next_generation+1 WHERE owner=? AND privacy=?",
                scope,
            )
            for source, (version, payload) in targets.items():
                current = self.db.read(
                    "SELECT version FROM sources WHERE owner=? AND privacy=? AND source=?",
                    (*scope, source),
                )
                if current != [(version,)]:
                    raise ValueError("Prepared version differs from source head")
                if version is None:
                    if payload is not None:
                        raise ValueError("Tombstone carries no payload")
                else:
                    if not isinstance(payload, bytes) or len(payload) != 64:
                        raise ValueError("Fixture vectors contain exactly 16 float32 components")
                    # Compare the one addressed version in SQLite. No old blob is returned
                    # to Python. This is not a claim of zero physical blob reads inside SQLite.
                    existing = self.db.read(
                        "SELECT data=? FROM payloads WHERE owner=? "
                        "AND privacy=? AND source=? AND version=?",
                        (payload, *scope, source, version),
                    )
                    if existing and existing != [(1,)]:
                        raise ValueError("Immutable version label reused with different bytes")
                    if not existing:
                        self.db.execute(
                            "INSERT INTO payloads VALUES (?,?,?,?,?)",
                            (*scope, source, version, payload),
                        )
                self.db.execute(
                    "INSERT INTO pending VALUES (?,?,?,?,?)", (*scope, generation, source, version)
                )
        return generation

    def publish(self, scope, generation):
        with self.db.transaction():
            head = self.head(scope)
            _, revision, state, base, _ = self._generation(scope, generation)
            if state != "staged":
                raise ValueError("Only staged operations may publish")
            if self.db.read(
                "SELECT id FROM generations WHERE owner=? AND privacy=? "
                "AND state='unknown' LIMIT 1",
                scope,
            ):
                raise ValueError("Unknown operation fences namespace publication")
            if base != head.generation or revision != head.source_revision:
                raise ValueError("Stale base or source revision")
            changes = self.db.read(
                "SELECT source,version FROM pending WHERE owner=? AND privacy=? AND generation=?",
                (*scope, generation),
            )
            count = head.published_count
            epoch = head.epoch + 1
            for source, version in changes:
                old = self.db.read(
                    "SELECT version FROM members WHERE owner=? AND privacy=? "
                    "AND source=? AND finish IS NULL",
                    (*scope, source),
                )
                old_version = old[0][0] if old else None
                if old_version != version:
                    self.db.execute(
                        "UPDATE members SET finish=? WHERE owner=? AND privacy=? "
                        "AND source=? AND finish IS NULL",
                        (epoch, *scope, source),
                    )
                    if version is not None:
                        self.db.execute(
                            "INSERT INTO members VALUES (?,?,?,?,?,NULL)",
                            (*scope, source, epoch, version),
                        )
                    count += int(version is not None) - int(old_version is not None)
                self.db.execute("INSERT OR IGNORE INTO dirty VALUES (?,?,?)", (*scope, source))
            self.db.execute(
                "UPDATE heads SET published_revision=?,generation=?,epoch=?,"
                "published_count=? WHERE owner=? AND privacy=?",
                (revision, generation, epoch, count, *scope),
            )
            self.db.execute(
                "UPDATE generations SET state='published',epoch=?,member_count=? "
                "WHERE owner=? AND privacy=? AND id=?",
                (epoch, count, *scope, generation),
            )
            self.db.execute(
                "DELETE FROM pending WHERE owner=? AND privacy=? AND generation=?",
                (*scope, generation),
            )

    def pin(self, scope, generation):
        self.head(scope)
        epoch, _, state, _, _ = self._generation(scope, generation)
        if state != "published":
            raise ValueError("Only published views can be pinned")
        if generation not in self.pins[scope] and len(self.pins[scope]) >= 2:
            raise ValueError("Pin capacity")
        self.pins[scope][generation] = epoch

    def release_pin(self, scope, generation):
        if generation not in self.pins[scope]:
            raise ValueError("Unknown pin")
        with self.db.transaction():
            self.db.execute(
                "INSERT OR IGNORE INTO dirty SELECT owner,privacy,source FROM held "
                "WHERE owner=? AND privacy=? AND pin=?",
                (*scope, generation),
            )
            self.db.execute(
                "DELETE FROM held WHERE owner=? AND privacy=? AND pin=?", (*scope, generation)
            )
        del self.pins[scope][generation]

    def inspect_membership(self, scope, generation):
        """Internal exact custody oracle. This method does not authorize result release."""
        head = self.head(scope)
        if generation != head.generation and generation not in self.pins[scope]:
            raise ValueError("Generation is neither current nor pinned")
        epoch, _, state, _, count = self._generation(scope, generation)
        if state != "published":
            raise ValueError("Only published membership is visible")
        key = (*scope, generation, epoch)
        if key not in self.cache:
            rows = self.db.read(
                "SELECT m.source,m.version,p.data FROM members m JOIN payloads p "
                "ON p.owner=m.owner AND p.privacy=m.privacy AND p.source=m.source "
                "AND p.version=m.version WHERE m.owner=? AND m.privacy=? AND m.start<=? "
                "AND (m.finish IS NULL OR m.finish>?) ORDER BY m.source",
                (*scope, epoch, epoch),
                payload=True,
            )
            if len(rows) != count:
                raise AssertionError("Incremental count differs from exact membership")
            self.cache[key] = tuple(rows)
        return self.cache[key]

    def release_view(self, scope, generation):
        head = self.head(scope)
        if generation != head.generation or head.published_revision != head.source_revision:
            raise ValueError("Current source revision is not published; result release refused")
        return self.inspect_membership(scope, generation)

    def unknown(self, scope, generation):
        with self.db.transaction():
            if self._generation(scope, generation)[2] != "staged":
                raise ValueError("Only staged operations can become unknown")
            self.db.execute(
                "UPDATE generations SET state='unknown' WHERE owner=? AND privacy=? AND id=?",
                (*scope, generation),
            )

    def abandon(self, scope, generation):
        with self.db.transaction():
            if self._generation(scope, generation)[2] != "staged":
                raise ValueError("Only a known staged operation may be abandoned")
            self.db.execute(
                "INSERT OR IGNORE INTO dirty SELECT owner,privacy,source FROM pending "
                "WHERE owner=? AND privacy=? AND generation=?",
                (*scope, generation),
            )
            self.db.execute(
                "DELETE FROM generations WHERE owner=? AND privacy=? AND id=?", (*scope, generation)
            )

    def reclaim(self, scope):
        with self.db.transaction():
            head = self.head(scope)
            generations = self.db.read(
                "SELECT id FROM generations WHERE owner=? AND privacy=? AND state='published'",
                scope,
            )
            retained = {head.generation, *self.pins[scope]}
            for (generation,) in generations:
                if generation not in retained:
                    self.db.execute(
                        "DELETE FROM generations WHERE owner=? AND privacy=? AND id=?",
                        (*scope, generation),
                    )
            dirty = self.db.read(
                "SELECT source FROM dirty WHERE owner=? AND privacy=? ORDER BY source LIMIT 64",
                scope,
            )
            for (source,) in dirty:
                intervals = self.db.read(
                    "SELECT start,finish FROM members WHERE owner=? "
                    "AND privacy=? AND source=? AND finish IS NOT NULL",
                    (*scope, source),
                )
                for start, finish in intervals:
                    protectors = [
                        pin for pin, epoch in self.pins[scope].items() if start <= epoch < finish
                    ]
                    if protectors:
                        for pin in protectors:
                            self.db.execute(
                                "INSERT OR IGNORE INTO held VALUES (?,?,?,?)", (*scope, pin, source)
                            )
                    else:
                        self.db.execute(
                            "DELETE FROM members WHERE owner=? AND privacy=? "
                            "AND source=? AND start=?",
                            (*scope, source, start),
                        )
                self.db.execute(
                    "DELETE FROM payloads WHERE owner=? AND privacy=? AND source=? "
                    "AND NOT EXISTS (SELECT 1 FROM members m WHERE m.owner=payloads.owner "
                    "AND m.privacy=payloads.privacy AND m.source=payloads.source "
                    "AND m.version=payloads.version) AND NOT EXISTS "
                    "(SELECT 1 FROM pending p WHERE p.owner=payloads.owner "
                    "AND p.privacy=payloads.privacy AND p.source=payloads.source "
                    "AND p.version=payloads.version)",
                    (*scope, source),
                )
                self.db.execute(
                    "DELETE FROM dirty WHERE owner=? AND privacy=? AND source=?", (*scope, source)
                )
            self.db.execute(
                "DELETE FROM changes WHERE owner=? AND privacy=? AND revision<=?",
                (*scope, head.published_revision),
            )
        self.cache = {
            key: value
            for key, value in self.cache.items()
            if key[:2] != scope or key[2] in retained
        }
