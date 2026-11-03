"""Private v3 experiment: canonical source identity is not vector artifact identity.

The source oracle represents host-captured canonical facts; it is not vector-
owned truth. Artifact hashes identify derived bytes, never grant effect authority.
"""

import hashlib
import json
import sqlite3
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .versioned import VersionDatabase, VersionedMembership

SPACE = "sha256:" + "1" * 64
FACET = "sha256:" + "2" * 64


@dataclass(frozen=True)
class CanonicalReference:
    source: int
    version: str
    content_id: str


@dataclass(frozen=True)
class DerivedArtifact:
    source: CanonicalReference
    space: str
    facet: str
    identity: str
    payload: bytes


def artifact_id(scope, source, space, facet, payload):
    fields = [
        *scope,
        source.source,
        source.version,
        source.content_id,
        space,
        facet,
        hashlib.sha256(payload).hexdigest(),
    ]
    encoded = json.dumps(fields, ensure_ascii=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def prepare(scope, source, payload):
    return DerivedArtifact(
        source, SPACE, FACET, artifact_id(scope, source, SPACE, FACET, payload), payload
    )


class ArtifactDatabase(VersionDatabase):
    def __init__(self, path):
        super().__init__(path)
        self.connection.executescript(
            "CREATE TABLE artifacts(owner TEXT,privacy TEXT,source INTEGER,identity TEXT,"
            "source_version TEXT,content_id TEXT,space TEXT,facet TEXT,"
            "PRIMARY KEY(owner,privacy,source,identity),"
            "FOREIGN KEY(owner,privacy,source,identity) "
            "REFERENCES payloads(owner,privacy,source,version) ON DELETE CASCADE);"
        )
        for action in ("INSERT", "UPDATE", "DELETE"):
            self.connection.execute(
                f"CREATE TRIGGER measure_artifacts_{action} AFTER {action} ON artifacts "
                f"BEGIN SELECT measure_write('metadata_{action.lower()}',0); END"
            )


class ArtifactMembership(VersionedMembership):
    name = "shared_artifacts_v3"

    def __init__(self, database, canonical_source_oracle):
        super().__init__(database)
        self.canonical_source_oracle = canonical_source_oracle

    def _retain_artifact(self, scope, artifact):
        source = artifact.source
        self.db.execute(
            "INSERT INTO payloads VALUES (?,?,?,?,?)",
            (*scope, source.source, artifact.identity, artifact.payload),
        )
        self.db.execute(
            "INSERT INTO artifacts VALUES (?,?,?,?,?,?,?,?)",
            (
                *scope,
                source.source,
                artifact.identity,
                source.version,
                source.content_id,
                artifact.space,
                artifact.facet,
            ),
        )

    def initialize(self, scope, vectors):
        artifacts = [
            prepare(scope, self.canonical_source_oracle(scope, source, version), payload)
            for source, version, payload in vectors
        ]
        super().initialize(
            scope, tuple((a.source.source, a.identity, a.payload) for a in artifacts)
        )
        with self.db.transaction():
            for artifact in artifacts:
                source = artifact.source
                self.db.execute(
                    "UPDATE sources SET version=? WHERE owner=? AND privacy=? AND source=?",
                    (source.version, *scope, source.source),
                )
                self.db.execute(
                    "INSERT INTO artifacts VALUES (?,?,?,?,?,?,?,?)",
                    (
                        *scope,
                        source.source,
                        artifact.identity,
                        source.version,
                        source.content_id,
                        artifact.space,
                        artifact.facet,
                    ),
                )

    def stage(self, scope, targets):
        """Exact changed sources map to an already-admitted artifact, or a tombstone.

        Unlike v2, this private proposal separates source and output identities.
        No existing public storage API has been reinterpreted or implemented.
        """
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
            for source_id, artifact in targets.items():
                current = self.db.read(
                    "SELECT version FROM sources WHERE owner=? AND privacy=? AND source=?",
                    (*scope, source_id),
                )
                if artifact is None:
                    if current != [(None,)]:
                        raise ValueError("Tombstone differs from canonical current source")
                    identity = None
                else:
                    if not isinstance(artifact, DerivedArtifact):
                        raise ValueError("Expected a proposed derived-artifact input")
                    reference = artifact.source
                    if (
                        reference.source != source_id
                        or current != [(reference.version,)]
                        or reference
                        != self.canonical_source_oracle(scope, source_id, reference.version)
                    ):
                        raise ValueError("Canonical source binding differs")
                    if artifact.space != SPACE or artifact.facet != FACET:
                        raise ValueError("Captured vector space or facet differs")
                    if (
                        not isinstance(artifact.payload, bytes)
                        or len(artifact.payload) != 64
                        or artifact.identity
                        != artifact_id(
                            scope, reference, artifact.space, artifact.facet, artifact.payload
                        )
                    ):
                        raise ValueError(
                            "Derived artifact identity differs from exact bytes/lineage"
                        )
                    identity = artifact.identity
                    existing = self.db.read(
                        "SELECT data=? FROM payloads WHERE owner=? "
                        "AND privacy=? AND source=? AND version=?",
                        (artifact.payload, *scope, source_id, identity),
                    )
                    if existing and existing != [(1,)]:
                        raise ValueError("Hash identity conflicts with retained artifact bytes")
                    if not existing:
                        self._retain_artifact(scope, artifact)
                self.db.execute(
                    "INSERT INTO pending VALUES (?,?,?,?,?)",
                    (*scope, generation, source_id, identity),
                )
        return generation

    def inspect_membership(self, scope, generation):
        head = self.head(scope)
        if generation != head.generation and generation not in self.pins[scope]:
            raise ValueError("Generation is neither current nor pinned")
        epoch, _, state, _, count = self._generation(scope, generation)
        if state != "published":
            raise ValueError("Only published membership is visible")
        key = (*scope, generation, epoch)
        if key not in self.cache:
            rows = self.db.read(
                "SELECT m.source,a.source_version,p.data FROM members m JOIN payloads p "
                "ON p.owner=m.owner AND p.privacy=m.privacy AND p.source=m.source "
                "AND p.version=m.version JOIN artifacts a ON a.owner=p.owner "
                "AND a.privacy=p.privacy AND a.source=p.source AND a.identity=p.version "
                "WHERE m.owner=? AND m.privacy=? AND m.start<=? "
                "AND (m.finish IS NULL OR m.finish>?) ORDER BY m.source",
                (*scope, epoch, epoch),
                payload=True,
            )
            if len(rows) != count:
                raise AssertionError("Incremental count differs from exact artifact membership")
            self.cache[key] = tuple(rows)
        return self.cache[key]


class SlotDatabase(ArtifactDatabase):
    """Private v4 SQLite state experiment; not a native ANN implementation."""

    def __init__(self, path):
        self.path = Path(path)
        if self.path.exists():
            self.connection = sqlite3.connect(path, isolation_level=None)
            self.connection.execute("PRAGMA foreign_keys=ON")
            self.active = None
            self.connection.create_function("measure_write", 2, self._write)
            self.connection.set_progress_handler(self._step, 1)
        else:
            super().__init__(path)
            self.connection.executescript(
                "CREATE TABLE slots(owner TEXT,privacy TEXT,slot INTEGER CHECK(slot IN(0,1)),"
                "generation INTEGER,seal INTEGER,state TEXT,pending INTEGER,"
                "PRIMARY KEY(owner,privacy,slot));"
                "CREATE TABLE serving_heads(owner TEXT,privacy TEXT,slot INTEGER,seal INTEGER,"
                "PRIMARY KEY(owner,privacy));"
                "CREATE TABLE serving(owner TEXT,privacy TEXT,slot INTEGER,source INTEGER,"
                "artifact TEXT,data BLOB,PRIMARY KEY(owner,privacy,slot,source),"
                "FOREIGN KEY(owner,privacy,source,artifact) "
                "REFERENCES payloads(owner,privacy,source,version));"
                "CREATE INDEX serving_artifact ON serving(owner,privacy,source,artifact);"
                "CREATE TABLE pins(owner TEXT,privacy TEXT,generation INTEGER,epoch INTEGER,"
                "state TEXT,PRIMARY KEY(owner,privacy,generation));"
                "CREATE TABLE operations(owner TEXT,privacy TEXT,generation INTEGER,"
                "expected_count INTEGER,output_count INTEGER,bytes INTEGER,grant_revision INTEGER,"
                "PRIMARY KEY(owner,privacy,generation));"
                "CREATE TABLE grants(owner TEXT,privacy TEXT,revision INTEGER,allowed INTEGER,"
                "PRIMARY KEY(owner,privacy));"
            )
            for table in ("slots", "serving_heads", "serving", "pins", "operations", "grants"):
                for action in ("INSERT", "UPDATE", "DELETE"):
                    ref = "OLD" if action == "DELETE" else "NEW"
                    size = f"length({ref}.data)" if table == "serving" else "0"
                    category = "serving" if table == "serving" else "metadata"
                    self.connection.execute(
                        f"CREATE TRIGGER measure_{table}_{action} AFTER {action} ON {table} "
                        f"BEGIN SELECT measure_write('{category}_{action.lower()}',{size}); END"
                    )
        self.connection.execute("PRAGMA journal_mode=WAL")
        self._savepoint = 0
        self._write_depth = 0
        self._unsettled_guards = []

    @contextmanager
    def transaction(self):
        nested = self.connection.in_transaction
        if nested and not self._write_depth:
            raise ValueError("A query snapshot cannot become a maintenance transaction")
        self._savepoint += 1
        self._write_depth += 1
        name = "nested_" + str(self._savepoint)
        self.execute("SAVEPOINT " + name if nested else "BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.execute("ROLLBACK TO " + name if nested else "ROLLBACK")
            if nested:
                self.execute("RELEASE " + name)
            raise
        else:
            self.execute("RELEASE " + name if nested else "COMMIT")
        finally:
            self._write_depth -= 1

    @contextmanager
    def guard(self, scope, slot, *, exclusive):
        # A real interprocess guard for this POSIX research fixture only.
        import fcntl

        identity = hashlib.sha256(json.dumps([*scope, slot]).encode()).hexdigest()
        path = self.path.with_name(self.path.name + "." + identity + ".lock")
        guard = path.open("a+b")
        try:
            mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
            try:
                fcntl.flock(guard, mode | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("Serving slot is busy; maintenance deferred") from None
            yield
        finally:
            if self.connection.in_transaction:
                self._unsettled_guards.append(guard)
            else:
                fcntl.flock(guard, fcntl.LOCK_UN)
                guard.close()

    def close(self):
        import fcntl

        self.connection.close()
        for guard in self._unsettled_guards:
            fcntl.flock(guard, fcntl.LOCK_UN)
            guard.close()
        self._unsettled_guards.clear()


class TwoSlotMembership(ArtifactMembership):
    """v4: immutable custody and two independently sealed current serving copies."""

    name = "two_slots_v4"
    MAX_CHANGES = 1024
    MAX_BYTES = 4 * 1024 * 1024

    def __init__(self, database, canonical_source_oracle):
        super().__init__(database, canonical_source_oracle)
        self.pins = {}
        for owner, privacy, generation, epoch in self.db.read(
            "SELECT owner,privacy,generation,epoch FROM pins WHERE state='active'"
        ):
            self.pins.setdefault((owner, privacy), {})[generation] = epoch
        for owner, privacy in self.db.read("SELECT owner,privacy FROM heads"):
            self.pins.setdefault((owner, privacy), {})

    def initialize(self, scope, vectors):
        with self.db.transaction():
            super().initialize(scope, vectors)
            self.db.execute("INSERT INTO grants VALUES (?,?,0,1)", scope)
            self.db.execute("INSERT INTO serving_heads VALUES (?,?,0,0)", scope)
            for slot in (0, 1):
                self.db.execute("INSERT INTO slots VALUES (?,?,?,0,0,'clean',NULL)", (*scope, slot))
                self.db.execute(
                    "INSERT INTO serving SELECT owner,privacy,?,source,version,data "
                    "FROM payloads WHERE owner=? AND privacy=?",
                    (slot, *scope),
                )

    def _slot(self, scope, *, pending=None, current=False):
        if pending is not None:
            suffix, values = "pending=?", (*scope, pending)
        else:
            generation = self.head(scope).generation
            suffix = (
                "generation=? AND state='clean' AND EXISTS(SELECT 1 FROM serving_heads h "
                "WHERE h.owner=slots.owner AND h.privacy=slots.privacy "
                "AND h.slot=slots.slot AND h.seal=slots.seal)"
            )
            values = (*scope, generation)
        rows = self.db.read(
            "SELECT slot,generation,seal,state,pending FROM slots WHERE owner=? AND privacy=? "
            "AND " + suffix + " ORDER BY slot",
            values,
        )
        if not rows or pending is not None and len(rows) != 1:
            raise ValueError("Exact serving slot is unavailable")
        return rows[0] if current or pending is not None else rows

    def _authority(self, scope):
        rows = self.db.read(
            "SELECT revision,allowed FROM grants WHERE owner=? AND privacy=?", scope
        )
        if len(rows) != 1 or rows[0][1] != 1:
            raise ValueError("Current synthetic grant is unavailable")
        return rows[0][0]

    def change_authority(self, scope, allowed):
        with self.db.transaction():
            self.db.execute(
                "UPDATE grants SET revision=revision+1,allowed=? WHERE owner=? AND privacy=?",
                (int(allowed), *scope),
            )

    def begin(self, scope):
        current = self._slot(scope, current=True)
        target = 1 - current[0]
        with self.db.guard(scope, target, exclusive=True), self.db.transaction():
            if self._slot(scope, current=True) != current:
                raise ValueError("Promotion changed before standby reservation")
            head = self.head(scope)
            self._pending_capacity(scope)
            if self.db.read(
                "SELECT 1 FROM slots WHERE owner=? AND privacy=? AND pending IS NOT NULL", scope
            ):
                raise ValueError("A standby operation already owns the only private slot")
            if self.db.read("SELECT 1 FROM dirty WHERE owner=? AND privacy=? LIMIT 1", scope):
                raise ValueError("Prior artifact cleanup must settle before successor admission")
            distance = head.source_revision - head.published_revision
            if not 1 <= distance <= self.MAX_CHANGES:
                raise ValueError("Generation change backlog exceeds the research envelope")
            changed = self.db.read(
                "SELECT DISTINCT source FROM changes WHERE owner=? AND privacy=? "
                "AND revision>? AND revision<=?",
                (*scope, head.published_revision, head.source_revision),
            )
            generation = head.next_generation
            self.db.execute(
                "INSERT INTO generations VALUES (?,?,?,NULL,?,'staged',?,NULL)",
                (*scope, generation, head.source_revision, head.generation),
            )
            self.db.execute(
                "INSERT INTO operations VALUES (?,?,?,?,?,0,?)",
                (*scope, generation, len(changed), head.published_count, self._authority(scope)),
            )
            self.db.execute(
                "UPDATE heads SET next_generation=next_generation+1 WHERE owner=? AND privacy=?",
                scope,
            )
            self.db.execute(
                "UPDATE slots SET state='catchup',pending=? WHERE owner=? AND privacy=? AND slot=?",
                (generation, *scope, target),
            )
        return generation

    def _place(self, scope, slot, source, identity):
        if identity is None:
            self.db.execute(
                "DELETE FROM serving WHERE owner=? AND privacy=? AND slot=? AND source=?",
                (*scope, slot, source),
            )
        else:
            self.db.execute(
                "INSERT INTO serving SELECT owner,privacy,?,source,version,data FROM payloads "
                "WHERE owner=? AND privacy=? AND source=? AND version=? "
                "ON CONFLICT(owner,privacy,slot,source) DO UPDATE SET artifact=excluded.artifact,data=excluded.data",
                (slot, *scope, source, identity),
            )
        self.db.execute("INSERT OR IGNORE INTO dirty VALUES (?,?,?)", (*scope, source))

    def catchup_page(self, scope, generation):
        slot = self._slot(scope, pending=generation)
        with self.db.guard(scope, slot[0], exclusive=True), self.db.transaction():
            slot = self._slot(scope, pending=generation)
            _, _, state, base, _ = self._generation(scope, generation)
            if state != "staged" or slot[3] != "catchup" or base != self.head(scope).generation:
                raise ValueError("Catch-up custody changed")
            rows = self.db.read(
                "SELECT source,version FROM pending WHERE owner=? AND privacy=? "
                "AND generation=? ORDER BY source LIMIT 32",
                (*scope, base),
            )
            for source, identity in rows:
                self._place(scope, slot[0], source, identity)
                self.db.execute(
                    "DELETE FROM pending WHERE owner=? AND privacy=? AND generation=? AND source=?",
                    (*scope, base, source),
                )
            done = not self.db.read(
                "SELECT 1 FROM pending WHERE owner=? AND privacy=? AND generation=? LIMIT 1",
                (*scope, base),
            )
            if done:
                self.db.execute(
                    "UPDATE slots SET generation=?,state='building' WHERE owner=? AND privacy=? AND slot=?",
                    (base, *scope, slot[0]),
                )
            return done

    def apply_page(self, scope, generation, targets):
        if not targets or len(targets) > 256 or sum(a is not None for a in targets.values()) > 32:
            raise ValueError("Application page exceeds the research bound")
        slot = self._slot(scope, pending=generation)
        with self.db.guard(scope, slot[0], exclusive=True), self.db.transaction():
            slot = self._slot(scope, pending=generation)
            head = self.head(scope)
            _, revision, state, base, _ = self._generation(scope, generation)
            if (
                state != "staged"
                or slot[3] != "building"
                or (base, revision) != (head.generation, head.source_revision)
            ):
                raise ValueError("Application source/base custody changed")
            operation = self.db.read(
                "SELECT bytes,grant_revision FROM operations WHERE owner=? AND privacy=? AND generation=?",
                (*scope, generation),
            )[0]
            if operation[1] != self._authority(scope):
                raise ValueError("Captured grant changed")
            payload_size = sum(len(a.payload) for a in targets.values() if a is not None)
            if operation[0] + payload_size > self.MAX_BYTES:
                raise ValueError("Pending generation byte capacity")
            for source, artifact in targets.items():
                if not self.db.read(
                    "SELECT 1 FROM changes WHERE owner=? AND privacy=? AND source=? "
                    "AND revision>? AND revision<=? LIMIT 1",
                    (*scope, source, head.published_revision, revision),
                ):
                    raise ValueError("Target is outside captured changed identities")
                if self.db.read(
                    "SELECT 1 FROM pending WHERE owner=? AND privacy=? AND generation=? AND source=?",
                    (*scope, generation, source),
                ):
                    raise ValueError("An acknowledged source is not replayed")
                current = self.db.read(
                    "SELECT version FROM sources WHERE owner=? AND privacy=? AND source=?",
                    (*scope, source),
                )[0][0]
                identity = self._admit(scope, source, current, artifact)
                old = self.db.read(
                    "SELECT version FROM members WHERE owner=? AND privacy=? AND source=? "
                    "AND start<=? AND (finish IS NULL OR finish>?)",
                    (*scope, source, head.epoch, head.epoch),
                )
                self.db.execute(
                    "UPDATE members SET finish=? WHERE owner=? AND privacy=? AND source=? AND finish IS NULL",
                    (head.epoch + 1, *scope, source),
                )
                if identity is not None:
                    self.db.execute(
                        "INSERT INTO members VALUES (?,?,?,?,?,NULL)",
                        (*scope, source, head.epoch + 1, identity),
                    )
                self._place(scope, slot[0], source, identity)
                self.db.execute(
                    "INSERT INTO pending VALUES (?,?,?,?,?)", (*scope, generation, source, identity)
                )
                self.db.execute(
                    "UPDATE operations SET output_count=output_count+? WHERE owner=? AND privacy=? AND generation=?",
                    (int(identity is not None) - int(bool(old)), *scope, generation),
                )
            self.db.execute(
                "UPDATE operations SET bytes=bytes+? WHERE owner=? AND privacy=? AND generation=?",
                (payload_size, *scope, generation),
            )

    def _admit(self, scope, source, current, artifact):
        if artifact is None:
            if current is not None:
                raise ValueError("Tombstone is not canonical")
            return None
        if (
            type(artifact) is not DerivedArtifact
            or artifact.source.source != source
            or artifact.source.version != current
            or artifact.source != self.canonical_source_oracle(scope, source, current)
            or artifact.space != SPACE
            or artifact.facet != FACET
            or len(artifact.payload) != 64
            or artifact.identity
            != artifact_id(scope, artifact.source, SPACE, FACET, artifact.payload)
        ):
            raise ValueError("Derived output does not match captured canonical source")
        exists = self.db.read(
            "SELECT data=? FROM payloads WHERE owner=? AND privacy=? AND source=? AND version=?",
            (artifact.payload, *scope, source, artifact.identity),
        )
        if exists and exists != [(1,)]:
            raise ValueError("Retained immutable bytes changed")
        if not exists:
            self._retain_artifact(scope, artifact)
        return artifact.identity

    def seal(self, scope, generation):
        slot = self._slot(scope, pending=generation)
        with self.db.guard(scope, slot[0], exclusive=True), self.db.transaction():
            slot = self._slot(scope, pending=generation)
            expected, count = self.db.read(
                "SELECT expected_count,output_count FROM operations "
                "WHERE owner=? AND privacy=? AND generation=?",
                (*scope, generation),
            )[0]
            actual = self.db.read(
                "SELECT COUNT(*) FROM pending WHERE owner=? AND privacy=? AND generation=?",
                (*scope, generation),
            )[0][0]
            if slot[3] != "building" or expected != actual:
                raise ValueError("Incomplete successor cannot be sealed")
            self.db.execute(
                "UPDATE slots SET seal=seal+1,state='sealed' WHERE owner=? AND privacy=? AND slot=?",
                (*scope, slot[0]),
            )
            self.db.execute(
                "UPDATE generations SET member_count=? WHERE owner=? AND privacy=? AND id=?",
                (count, *scope, generation),
            )

    def publish(self, scope, generation):
        slot = self._slot(scope, pending=generation)
        with self.db.guard(scope, slot[0], exclusive=True), self.db.transaction():
            slot = self._slot(scope, pending=generation)
            head = self.head(scope)
            _, revision, state, base, count = self._generation(scope, generation)
            grant = self.db.read(
                "SELECT grant_revision FROM operations WHERE owner=? AND privacy=? AND generation=?",
                (*scope, generation),
            )[0][0]
            if (
                slot[3] != "sealed"
                or state != "staged"
                or base != head.generation
                or revision != head.source_revision
                or grant != self._authority(scope)
            ):
                raise ValueError("Publication authority/base/source changed")
            self.db.execute(
                "UPDATE heads SET generation=?,epoch=epoch+1,published_revision=?,published_count=? "
                "WHERE owner=? AND privacy=?",
                (generation, revision, count, *scope),
            )
            self.db.execute(
                "UPDATE generations SET state='published',epoch=? WHERE owner=? AND privacy=? AND id=?",
                (head.epoch + 1, *scope, generation),
            )
            self.db.execute(
                "UPDATE slots SET generation=?,state='clean',pending=NULL WHERE owner=? AND privacy=? AND slot=?",
                (generation, *scope, slot[0]),
            )
            self.db.execute(
                "UPDATE serving_heads SET slot=?,seal=? WHERE owner=? AND privacy=?",
                (slot[0], slot[2], *scope),
            )
            self.db.execute(
                "DELETE FROM operations WHERE owner=? AND privacy=? AND generation=?",
                (*scope, generation),
            )

    def stage(self, scope, targets):
        generation = self.begin(scope)
        while not self.catchup_page(scope, generation):
            pass
        self.apply_page(scope, generation, targets)
        self.seal(scope, generation)
        return generation

    def drain_standby_page(self, scope):
        """Charge final catch-up without manufacturing a successor source mutation."""
        current = self._slot(scope, current=True)
        target = 1 - current[0]
        with self.db.guard(scope, target, exclusive=True), self.db.transaction():
            if self._slot(scope, current=True) != current or self.db.read(
                "SELECT 1 FROM slots WHERE owner=? AND privacy=? AND pending IS NOT NULL", scope
            ):
                raise ValueError("Standby custody changed")
            self._authority(scope)
            rows = self.db.read(
                "SELECT source,version FROM pending WHERE owner=? AND privacy=? "
                "AND generation=? ORDER BY source LIMIT 32",
                (*scope, current[1]),
            )
            for source, identity in rows:
                self._place(scope, target, source, identity)
                self.db.execute(
                    "DELETE FROM pending WHERE owner=? AND privacy=? AND generation=? AND source=?",
                    (*scope, current[1], source),
                )
            done = not self.db.read(
                "SELECT 1 FROM pending WHERE owner=? AND privacy=? AND generation=? LIMIT 1",
                (*scope, current[1]),
            )
            if done:
                self.db.execute(
                    "UPDATE slots SET generation=?,seal=seal+1 WHERE owner=? AND privacy=? AND slot=?",
                    (current[1], *scope, target),
                )
            return done

    def unknown(self, scope, generation):
        slot = self._slot(scope, pending=generation)
        with self.db.guard(scope, slot[0], exclusive=True), self.db.transaction():
            super().unknown(scope, generation)
            self.db.execute(
                "UPDATE slots SET state='unknown' WHERE owner=? AND privacy=? AND slot=?",
                (*scope, slot[0]),
            )

    def abandon_page(self, scope, generation):
        slot = self._slot(scope, pending=generation)
        with self.db.guard(scope, slot[0], exclusive=True), self.db.transaction():
            slot = self._slot(scope, pending=generation)
            _, _, state, base, _ = self._generation(scope, generation)
            head = self.head(scope)
            if state != "staged" or base != head.generation or slot[3] == "unknown":
                raise ValueError("Unknown or foreign successor cannot be automatically abandoned")
            self.db.execute(
                "UPDATE slots SET state='abandoning' WHERE owner=? AND privacy=? AND slot=?",
                (*scope, slot[0]),
            )
            rows = self.db.read(
                "SELECT source FROM pending WHERE owner=? AND privacy=? AND generation=? "
                "ORDER BY source LIMIT 32",
                (*scope, generation),
            )
            for (source,) in rows:
                self.db.execute(
                    "DELETE FROM members WHERE owner=? AND privacy=? AND source=? AND start=?",
                    (*scope, source, head.epoch + 1),
                )
                self.db.execute(
                    "UPDATE members SET finish=NULL WHERE owner=? AND privacy=? AND source=? AND finish=?",
                    (*scope, source, head.epoch + 1),
                )
                old = self.db.read(
                    "SELECT version FROM members WHERE owner=? AND privacy=? AND source=? AND finish IS NULL",
                    (*scope, source),
                )
                self._place(scope, slot[0], source, old[0][0] if old else None)
                self.db.execute(
                    "DELETE FROM pending WHERE owner=? AND privacy=? AND generation=? AND source=?",
                    (*scope, generation, source),
                )
            done = not self.db.read(
                "SELECT 1 FROM pending WHERE owner=? AND privacy=? AND generation=? LIMIT 1",
                (*scope, generation),
            )
            if done:
                # Catch-up may have stopped before the predecessor journal drained.
                # Its remaining references still describe the slot's missing rows.
                outstanding = self.db.read(
                    "SELECT 1 FROM pending WHERE owner=? AND privacy=? AND generation=? LIMIT 1",
                    (*scope, base),
                )
                self.db.execute(
                    "UPDATE slots SET state='clean',pending=NULL,seal=seal+1 WHERE owner=? AND privacy=? AND slot=?",
                    (*scope, slot[0]),
                )
                if not outstanding:
                    self.db.execute(
                        "UPDATE slots SET generation=? WHERE owner=? AND privacy=? AND slot=?",
                        (base, *scope, slot[0]),
                    )
                self.db.execute(
                    "DELETE FROM operations WHERE owner=? AND privacy=? AND generation=?",
                    (*scope, generation),
                )
                self.db.execute(
                    "DELETE FROM generations WHERE owner=? AND privacy=? AND id=?",
                    (*scope, generation),
                )
            return done

    def abandon(self, scope, generation):
        while not self.abandon_page(scope, generation):
            pass

    def pin(self, scope, generation):
        with self.db.transaction():
            epoch, _, state, _, _ = self._generation(scope, generation)
            retained = self.db.read(
                "SELECT generation,state FROM pins WHERE owner=? AND privacy=?", scope
            )
            if (
                state != "published"
                or (generation, "retiring") in retained
                or generation not in {g for g, _ in retained}
                and len(retained) >= 2
            ):
                raise ValueError("Historical pin capacity or generation changed")
            self.db.execute(
                "INSERT OR IGNORE INTO pins VALUES (?,?,?,?,'active')",
                (*scope, generation, epoch),
            )
        self.pins[scope][generation] = epoch

    def release_pin(self, scope, generation):
        if generation not in self.pins[scope]:
            raise ValueError("Unknown pin")
        with self.db.transaction():
            self.db.execute(
                "UPDATE pins SET state='retiring' WHERE owner=? AND privacy=? AND generation=?",
                (*scope, generation),
            )
        del self.pins[scope][generation]
        self.cache.clear()

    def reclaim(self, scope):
        """One bounded metadata/artifact cleanup callback; returns remaining work."""
        with self.db.transaction():
            head = self.head(scope)
            active_pins = dict(
                self.db.read(
                    "SELECT generation,epoch FROM pins WHERE owner=? AND privacy=? AND state='active'",
                    scope,
                )
            )
            slots = self.db.read(
                "SELECT DISTINCT generation FROM slots WHERE owner=? AND privacy=?", scope
            )
            protect = {head.generation: head.epoch, **active_pins}
            for (generation,) in slots:
                protect[generation] = self._generation(scope, generation)[0]
            retiring = self.db.read(
                "SELECT generation FROM pins WHERE owner=? AND privacy=? AND state='retiring' LIMIT 2",
                scope,
            )
            for (generation,) in retiring:
                held = self.db.read(
                    "SELECT source FROM held WHERE owner=? AND privacy=? AND pin=? ORDER BY source LIMIT 32",
                    (*scope, generation),
                )
                for (source,) in held:
                    self.db.execute("INSERT OR IGNORE INTO dirty VALUES (?,?,?)", (*scope, source))
                    self.db.execute(
                        "DELETE FROM held WHERE owner=? AND privacy=? AND pin=? AND source=?",
                        (*scope, generation, source),
                    )
                if not self.db.read(
                    "SELECT 1 FROM held WHERE owner=? AND privacy=? AND pin=? LIMIT 1",
                    (*scope, generation),
                ):
                    self.db.execute(
                        "DELETE FROM pins WHERE owner=? AND privacy=? AND generation=?",
                        (*scope, generation),
                    )
            dirty = self.db.read(
                "SELECT source FROM dirty WHERE owner=? AND privacy=? ORDER BY source LIMIT 32",
                scope,
            )
            for (source,) in dirty:
                intervals = self.db.read(
                    "SELECT start,finish FROM members WHERE owner=? AND privacy=? AND source=? AND finish IS NOT NULL",
                    (*scope, source),
                )
                for start, finish in intervals:
                    if any(
                        epoch is not None and start <= epoch < finish for epoch in protect.values()
                    ):
                        for pin, epoch in active_pins.items():
                            if start <= epoch < finish:
                                self.db.execute(
                                    "INSERT OR IGNORE INTO held VALUES (?,?,?,?)",
                                    (*scope, pin, source),
                                )
                    else:
                        self.db.execute(
                            "DELETE FROM members WHERE owner=? AND privacy=? AND source=? AND start=?",
                            (*scope, source, start),
                        )
                self.db.execute(
                    "DELETE FROM payloads WHERE owner=? AND privacy=? AND source=? "
                    "AND NOT EXISTS(SELECT 1 FROM members m WHERE m.owner=payloads.owner "
                    "AND m.privacy=payloads.privacy "
                    "AND m.source=payloads.source AND m.version=payloads.version) "
                    "AND NOT EXISTS(SELECT 1 FROM pending p WHERE p.owner=payloads.owner "
                    "AND p.privacy=payloads.privacy "
                    "AND p.source=payloads.source AND p.version=payloads.version) "
                    "AND NOT EXISTS(SELECT 1 FROM serving s WHERE s.owner=payloads.owner "
                    "AND s.privacy=payloads.privacy "
                    "AND s.source=payloads.source AND s.artifact=payloads.version)",
                    (*scope, source),
                )
                self.db.execute(
                    "DELETE FROM dirty WHERE owner=? AND privacy=? AND source=?", (*scope, source)
                )
            candidates = self.db.read(
                "SELECT id FROM generations WHERE owner=? AND privacy=? AND state='published' ORDER BY id LIMIT 32",
                scope,
            )
            for (generation,) in candidates:
                if generation not in protect and not self.db.read(
                    "SELECT 1 FROM pending WHERE owner=? AND privacy=? AND generation=? LIMIT 1",
                    (*scope, generation),
                ):
                    self.db.execute(
                        "DELETE FROM generations WHERE owner=? AND privacy=? AND id=?",
                        (*scope, generation),
                    )
            # A completed journal owns the exact pending rows; source change rows
            # are no longer needed after publication and are removed in pages.
            revisions = self.db.read(
                "SELECT revision FROM changes WHERE owner=? AND privacy=? AND revision<=? ORDER BY revision LIMIT 32",
                (*scope, head.published_revision),
            )
            for (revision,) in revisions:
                self.db.execute(
                    "DELETE FROM changes WHERE owner=? AND privacy=? AND revision=?",
                    (*scope, revision),
                )
            remaining = bool(
                self.db.read("SELECT 1 FROM dirty WHERE owner=? AND privacy=? LIMIT 1", scope)
                or self.db.read(
                    "SELECT 1 FROM pins WHERE owner=? AND privacy=? AND state='retiring' LIMIT 1",
                    scope,
                )
                or self.db.read(
                    "SELECT 1 FROM changes WHERE owner=? AND privacy=? AND revision<=? LIMIT 1",
                    (*scope, head.published_revision),
                )
            )
        self.cache.clear()
        return remaining

    def binding(self, scope):
        head = self.head(scope)
        slot = self._slot(scope, current=True)
        return (
            *scope,
            head.generation,
            slot[0],
            slot[2],
            head.published_revision,
            self._authority(scope),
        )

    @contextmanager
    def query(self, binding):
        scope, generation, slot, seal, revision, grant = binding[:2], *binding[2:]
        # Guard first, then snapshot: a previously opened old snapshot cannot
        # lend authority to a reused physical slot.
        with self.db.guard(scope, slot, exclusive=False):
            self.db.execute("BEGIN")
            active = True
            try:
                head = self.head(scope)
                headers = self.db.read(
                    "SELECT generation,seal,state FROM slots WHERE owner=? AND privacy=? AND slot=?",
                    (*scope, slot),
                )
                if (
                    head.generation != generation
                    or head.source_revision != revision
                    or head.published_revision != revision
                    or self._authority(scope) != grant
                    or headers != [(generation, seal, "clean")]
                    or self.db.read(
                        "SELECT slot,seal FROM serving_heads WHERE owner=? AND privacy=?", scope
                    )
                    != [(slot, seal)]
                ):
                    raise ValueError("Captured current serving binding is stale")

                def read():
                    if not active:
                        raise ValueError("Serving callback has retired")
                    return tuple(
                        self.db.read(
                            "SELECT source,artifact,data FROM serving "
                            "WHERE owner=? AND privacy=? AND slot=? ORDER BY source",
                            (*scope, slot),
                            payload=True,
                        )
                    )

                yield read
            finally:
                active = False
                primary = sys.exception()
                try:
                    self.db.execute("ROLLBACK")
                except BaseException:
                    if primary is None:
                        raise
                    primary.add_note("Research query cleanup was not confirmed; guard retained.")

    def release_current(self, binding):
        if binding != self.binding(binding[:2]):
            raise ValueError("Current result-release facts changed")
        head = self.head(binding[:2])
        if head.source_revision != head.published_revision:
            raise ValueError("Source is indexing-pending")
