"""Atomic shadow-vector custody; the Memory plugin still drives each phase.

No model call, content selection policy, Job authorization or automatic retry
lives here. Each mutation belongs to one short selected-database transaction.
"""

from uuid import UUID

from branespace.data_layer.common.relevance.vectors.records import (
    require_vector_bytes,
    space_from_row,
)
from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusGeneration,
    MemoryCorpusStorageError,
    require_identifier,
)
from branespace.kernel.ports.memory.rebuild import MemoryRebuildCandidate, MemoryRebuildRecord


def require_job(job_id):
    try:
        if type(job_id) is not str or str(UUID(job_id)) != job_id:
            raise ValueError
    except ValueError, TypeError, AttributeError:
        raise MemoryCorpusStorageError("Memory rebuild Job is invalid.") from None


class MemoryCorpusRebuild:
    def _stored_generation(self, key, pin):
        row = self._generation_row(key, pin)
        if row is None:
            raise MemoryCorpusStorageError("Memory rebuild generation is unavailable.")
        return MemoryCorpusGeneration(
            row["generation_pin"], space_from_row(row), row["desired_settings_revision"]
        )

    def read_rebuild(self, *, owner, job_id):
        self._require_readable()
        require_job(job_id)
        key = self._key(owner)
        row = self._rebuild_row(job_id)
        if row is None:
            return None
        if row["scope_key"] != key:
            raise MemoryCorpusStorageError("Memory rebuild owner conflicts.")
        return MemoryRebuildRecord(
            job_id,
            self._stored_generation(key, row["source_generation_pin"]),
            self._stored_generation(key, row["target_generation_pin"]),
            row["state"],
            row["source_high_water"],
            row["checkpoint_sequence"],
            row["last_memory_id"],
            row["promotion_high_water"],
        )

    def _rebuild_current(self, owner, expected, scope, states):
        if type(expected) is not MemoryRebuildRecord:
            raise MemoryCorpusStorageError("Memory rebuild checkpoint is invalid.")
        key = self._locked_owner(owner, scope)
        current = self.read_rebuild(owner=owner, job_id=expected.job_id)
        if current != expected or current.state not in states:
            raise MemoryCorpusStorageError("Memory rebuild checkpoint changed.")
        self._expect(key, current.source.generation_pin)
        fence = self._write_fence(key)
        if fence is None or (fence["job_id"], fence["phase"]) != (current.job_id, current.state):
            raise MemoryCorpusStorageError("Memory rebuild write fence differs.")
        return key

    def begin_rebuild(self, *, owner, job_id, source_generation_pin, target, scope):
        require_job(job_id)
        require_identifier(source_generation_pin)
        if type(target) is not MemoryCorpusGeneration:
            raise MemoryCorpusStorageError("Memory rebuild target is invalid.")
        target.__post_init__()
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._atomic():
            key = self._locked_owner(owner, scope)
            source = self._expect(key, source_generation_pin)
            if (
                source is None
                or source.vector_space == target.vector_space
                or source.generation_pin == target.generation_pin
            ):
                raise MemoryCorpusStorageError("Memory rebuild target must differ.")
            current = self.read_rebuild(owner=owner, job_id=job_id)
            if current is not None:
                if current.source != source or current.target != target:
                    raise MemoryCorpusStorageError("Memory rebuild identity conflicts.")
                self._rebuild_current(owner, current, scope, {"building", "ready"})
                return current
            self.set_write_fence(owner=owner, job_id=job_id, phase="building", scope=scope)
            self._retain_space(target.vector_space)
            self._insert_shadow_generation(key, target, job_id)
            high_water, _ = self._rebuild_high_water(key)
            self._insert_rebuild(
                key, job_id, source.generation_pin, target.generation_pin, high_water
            )
            return self.read_rebuild(owner=owner, job_id=job_id)

    @staticmethod
    def _candidate(row):
        return MemoryRebuildCandidate(
            row["mutation_sequence"], row["memory_id"], row["revision"], row["proposition_text"]
        )

    def read_rebuild_page(self, *, owner, expected, limit=8, scope):
        if type(limit) is not int or not 1 <= limit <= 32:
            raise MemoryCorpusStorageError("Memory rebuild page bound is invalid.")
        key = self._rebuild_current(owner, expected, scope, {"building"})
        return tuple(
            self._candidate(row)
            for row in self._rebuild_candidates(
                key, expected.target.generation_pin, expected.cursor, limit
            )
        )

    def commit_rebuild_page(self, *, owner, expected, page, vectors, scope):
        if (
            type(page) is not tuple
            or type(vectors) is not tuple
            or not 1 <= len(page) <= 32
            or len(page) != len(vectors)
        ):
            raise MemoryCorpusStorageError("Memory rebuild batch is invalid.")
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._atomic():
            key = self._rebuild_current(owner, expected, scope, {"building"})
            previous = expected.cursor
            for candidate, raw in zip(page, vectors, strict=True):
                if type(candidate) is not MemoryRebuildCandidate or candidate.cursor <= previous:
                    raise MemoryCorpusStorageError("Memory rebuild batch order is invalid.")
                previous = candidate.cursor
                try:
                    require_vector_bytes(raw, expected.target.vector_space)
                except ValueError, TypeError:
                    raise MemoryCorpusStorageError("Memory rebuild vector is invalid.") from None
            current = {
                row["memory_id"]: row
                for row in self._rebuild_items(
                    key,
                    expected.target.generation_pin,
                    tuple(sorted({candidate.memory_id for candidate in page})),
                )
            }
            publications = []
            for candidate, raw in zip(page, vectors, strict=True):
                row = current.get(candidate.memory_id)
                if row is None or self._candidate(row) != candidate:
                    # A newer immutable revision is picked up on a later page.
                    continue
                if row["vector_data"] is None:
                    publications.append((candidate, raw))
                elif self._decode(row["vector_data"]) != raw:
                    raise MemoryCorpusStorageError("Memory rebuild vector receipt conflicts.")
            if publications:
                self._insert_rebuild_vectors(
                    key, expected.target.generation_pin, tuple(publications)
                )
            last = page[-1]
            self._update_rebuild_checkpoint(
                expected.job_id, "building", last.mutation_sequence, last.memory_id
            )
            return self.read_rebuild(owner=owner, job_id=expected.job_id)

    def _rebuild_missing(self, key, pin):
        return bool(self._rebuild_candidates(key, pin, (0, ""), 1))

    def _rebuild_high_water(self, key):
        row = self._rebuild_last_item(key)
        return (0, None) if row is None else (row["mutation_sequence"], row["memory_id"])

    def ready_rebuild(self, *, owner, expected, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._atomic():
            key = self._rebuild_current(owner, expected, scope, {"building"})
            if self._rebuild_missing(key, expected.target.generation_pin):
                return expected
            sequence, memory_id = self._rebuild_high_water(key)
            if sequence < expected.source_high_water:
                raise MemoryCorpusStorageError("Memory rebuild high-water conflicts.")
            self._update_rebuild_checkpoint(expected.job_id, "ready", sequence, memory_id)
            self.set_write_fence(owner=owner, job_id=expected.job_id, phase="ready", scope=scope)
            return self.read_rebuild(owner=owner, job_id=expected.job_id)

    def promote_rebuild(self, *, owner, job_id, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._atomic():
            current = self.read_rebuild(owner=owner, job_id=job_id)
            key = self._rebuild_current(owner, current, scope, {"ready"})
            sequence, memory_id = self._rebuild_high_water(key)
            if self._rebuild_missing(key, current.target.generation_pin) or (
                sequence,
                memory_id,
            ) != (current.checkpoint_sequence, current.last_memory_id):
                raise MemoryCorpusStorageError("Memory rebuild coverage changed.")
            self._switch_generation(
                key, current.source.generation_pin, current.target.generation_pin
            )
            self._finish_rebuild(job_id, "promoted", sequence)
            self.clear_write_fence(owner=owner, job_id=job_id, scope=scope)
            return self.read_rebuild(owner=owner, job_id=job_id)

    def verify_rebuild_promoted(self, *, owner, job_id):
        current = self.read_rebuild(owner=owner, job_id=job_id)
        if current is None or current.state != "promoted":
            raise MemoryCorpusStorageError("Memory rebuild promotion is unavailable.")
        key = self._key(owner)
        self._expect(key, current.target.generation_pin)
        if self._rebuild_missing(key, current.target.generation_pin):
            raise MemoryCorpusStorageError("Memory rebuild promoted coverage differs.")
        return current

    def abandon_rebuild(self, *, owner, job_id, source_generation_pin, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._atomic():
            key = self._locked_owner(owner, scope)
            self._expect(key, source_generation_pin)
            current = self.read_rebuild(owner=owner, job_id=job_id)
            if current is None:
                return None
            if (
                current.source.generation_pin != source_generation_pin
                or current.state == "promoted"
            ):
                raise MemoryCorpusStorageError("Memory rebuild abandonment conflicts.")
            if current.state != "abandoned":
                self._rebuild_current(owner, current, scope, {"building", "ready"})
                self._finish_rebuild(job_id, "abandoned", None)
                self.clear_write_fence(owner=owner, job_id=job_id, scope=scope)
            return self.read_rebuild(owner=owner, job_id=job_id)
