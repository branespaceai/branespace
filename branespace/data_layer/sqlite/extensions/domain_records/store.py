from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from enum import StrEnum

from branespace.kernel.domain.extensions.domain_records import (
    MAX_ACTIVATED_DOMAIN_RECORD_TYPES,
)

_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_SHA256_OBJECT_ID_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class DomainRecordProjectionConflict(RuntimeError):
    """Raised when a disposable record projection is no longer current."""


class DomainRecordCorpusAdvanced(DomainRecordProjectionConflict):
    """A committed source revision overtook a read-only cardinality snapshot."""


class DomainRecordLifecycleState(StrEnum):
    ACTIVE = "active"
    TOMBSTONED = "tombstoned"


@dataclass(frozen=True, slots=True)
class DomainRecordCurrentRow:
    declaring_plugin_id: str
    record_type_id: str
    record_id: str
    declaration_digest: str
    stable_brane_type: str
    version_brane_type: str
    revision: int
    current_version_brane_id: str
    content_object_id: str
    lifecycle_state: DomainRecordLifecycleState
    label: str
    summary: str
    semantic_text: str
    created_event_id: str
    created_event_sequence: int
    created_event_at: str
    changed_event_id: str
    changed_event_sequence: int
    changed_event_at: str

    def __post_init__(self) -> None:
        for field_name in (
            "declaring_plugin_id",
            "record_type_id",
            "record_id",
            "stable_brane_type",
            "version_brane_type",
            "current_version_brane_id",
            "created_event_id",
            "created_event_at",
            "changed_event_id",
            "changed_event_at",
        ):
            _require_unpadded(field_name, getattr(self, field_name))
        if _SHA256_DIGEST_PATTERN.fullmatch(self.declaration_digest) is None:
            raise ValueError("declaration_digest must be a sha256 digest.")
        if _SHA256_OBJECT_ID_PATTERN.fullmatch(self.content_object_id) is None:
            raise ValueError("content_object_id must be a SHA-256 object id.")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("revision must be a positive integer.")
        if type(self.created_event_sequence) is not int or self.created_event_sequence < 1:
            raise ValueError("created_event_sequence must be a positive integer.")
        if (
            type(self.changed_event_sequence) is not int
            or self.changed_event_sequence < self.created_event_sequence
        ):
            raise ValueError("changed_event_sequence must not precede record creation.")
        if not isinstance(self.lifecycle_state, DomainRecordLifecycleState):
            object.__setattr__(
                self,
                "lifecycle_state",
                DomainRecordLifecycleState(self.lifecycle_state),
            )
        _require_bounded_text("label", self.label, maximum_utf8_bytes=4_096, allow_empty=False)
        _require_bounded_text("summary", self.summary, maximum_utf8_bytes=4_096)
        _require_bounded_text("semantic_text", self.semantic_text, maximum_utf8_bytes=2_048)


class SQLiteDomainRecordProjectionStore:
    """Mutable current-state projection; callers own the surrounding transaction."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def create(self, row: DomainRecordCurrentRow) -> DomainRecordCurrentRow:
        if type(row) is not DomainRecordCurrentRow:
            raise TypeError("row must be a DomainRecordCurrentRow.")
        if row.revision != 1 or row.lifecycle_state is not DomainRecordLifecycleState.ACTIVE:
            raise ValueError("new domain record projection must be active revision one.")
        self._connection.execute(
            """
            INSERT INTO plugin_domain_record_current (
                declaring_plugin_id,
                record_type_id,
                record_id,
                declaration_digest,
                stable_brane_type,
                version_brane_type,
                revision,
                current_version_brane_id,
                content_object_id,
                lifecycle_state,
                label,
                summary,
                semantic_text,
                created_event_id,
                created_event_sequence,
                created_event_at,
                changed_event_id,
                changed_event_sequence,
                changed_event_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row.declaring_plugin_id,
                row.record_type_id,
                row.record_id,
                row.declaration_digest,
                row.stable_brane_type,
                row.version_brane_type,
                row.revision,
                row.current_version_brane_id,
                row.content_object_id,
                row.label,
                row.summary,
                row.semantic_text,
                row.created_event_id,
                row.created_event_sequence,
                row.created_event_at,
                row.changed_event_id,
                row.changed_event_sequence,
                row.changed_event_at,
            ),
        )
        return self._required(
            declaring_plugin_id=row.declaring_plugin_id,
            record_type_id=row.record_type_id,
            record_id=row.record_id,
        )

    def replace(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        record_id: str,
        declaration_digest: str,
        expected_revision: int,
        current_version_brane_id: str,
        content_object_id: str,
        label: str,
        summary: str,
        semantic_text: str,
        changed_event_id: str,
        changed_event_sequence: int,
        changed_event_at: str,
    ) -> DomainRecordCurrentRow:
        current = self.get(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            record_id=record_id,
        )
        if current is None:
            raise DomainRecordProjectionConflict("domain record projection was not found.")
        candidate = DomainRecordCurrentRow(
            declaring_plugin_id=current.declaring_plugin_id,
            record_type_id=current.record_type_id,
            record_id=current.record_id,
            declaration_digest=declaration_digest,
            stable_brane_type=current.stable_brane_type,
            version_brane_type=current.version_brane_type,
            revision=_next_revision(expected_revision),
            current_version_brane_id=current_version_brane_id,
            content_object_id=content_object_id,
            lifecycle_state=DomainRecordLifecycleState.ACTIVE,
            label=label,
            summary=summary,
            semantic_text=semantic_text,
            created_event_id=current.created_event_id,
            created_event_sequence=current.created_event_sequence,
            created_event_at=current.created_event_at,
            changed_event_id=changed_event_id,
            changed_event_sequence=changed_event_sequence,
            changed_event_at=changed_event_at,
        )
        cursor = self._connection.execute(
            """
            UPDATE plugin_domain_record_current
            SET declaration_digest = ?,
                revision = ?,
                current_version_brane_id = ?,
                content_object_id = ?,
                label = ?,
                summary = ?,
                semantic_text = ?,
                changed_event_id = ?,
                changed_event_sequence = ?,
                changed_event_at = ?
            WHERE declaring_plugin_id = ?
              AND record_type_id = ?
              AND record_id = ?
              AND declaration_digest = ?
              AND lifecycle_state = 'active'
              AND revision = ?
            """,
            (
                candidate.declaration_digest,
                candidate.revision,
                candidate.current_version_brane_id,
                candidate.content_object_id,
                candidate.label,
                candidate.summary,
                candidate.semantic_text,
                candidate.changed_event_id,
                candidate.changed_event_sequence,
                candidate.changed_event_at,
                candidate.declaring_plugin_id,
                candidate.record_type_id,
                candidate.record_id,
                declaration_digest,
                expected_revision,
            ),
        )
        if cursor.rowcount != 1:
            raise DomainRecordProjectionConflict("domain record revision is no longer current.")
        return self._required(
            declaring_plugin_id=candidate.declaring_plugin_id,
            record_type_id=candidate.record_type_id,
            record_id=candidate.record_id,
        )

    def tombstone(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        record_id: str,
        declaration_digest: str,
        expected_revision: int,
        changed_event_id: str,
        changed_event_sequence: int,
        changed_event_at: str,
    ) -> DomainRecordCurrentRow:
        _require_unpadded("changed_event_id", changed_event_id)
        _require_unpadded("changed_event_at", changed_event_at)
        if type(changed_event_sequence) is not int or changed_event_sequence < 1:
            raise ValueError("changed_event_sequence must be a positive integer.")
        cursor = self._connection.execute(
            """
            UPDATE plugin_domain_record_current
            SET lifecycle_state = 'tombstoned',
                changed_event_id = ?,
                changed_event_sequence = ?,
                changed_event_at = ?
            WHERE declaring_plugin_id = ?
              AND record_type_id = ?
              AND record_id = ?
              AND declaration_digest = ?
              AND lifecycle_state = 'active'
              AND revision = ?
            """,
            (
                changed_event_id,
                changed_event_sequence,
                changed_event_at,
                declaring_plugin_id,
                record_type_id,
                record_id,
                declaration_digest,
                expected_revision,
            ),
        )
        if cursor.rowcount != 1:
            raise DomainRecordProjectionConflict("domain record revision is no longer current.")
        return self._required(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            record_id=record_id,
        )

    def get(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        record_id: str,
    ) -> DomainRecordCurrentRow | None:
        values = _identity_values(declaring_plugin_id, record_type_id, record_id)
        row = self._connection.execute(
            _SELECT_CURRENT
            + " WHERE declaring_plugin_id = ? AND record_type_id = ? AND record_id = ?",
            values,
        ).fetchone()
        return None if row is None else _row_from_sqlite(row)

    def list_page(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        limit: int,
        after_changed_event_sequence: int | None = None,
        after_record_id: str | None = None,
    ) -> tuple[DomainRecordCurrentRow, ...]:
        declaring_plugin_id = _require_unpadded("declaring_plugin_id", declaring_plugin_id)
        record_type_id = _require_unpadded("record_type_id", record_type_id)
        if _SHA256_DIGEST_PATTERN.fullmatch(declaration_digest) is None:
            raise ValueError("declaration_digest must be a sha256 digest.")
        if type(limit) is not int or not 1 <= limit <= 51:
            raise ValueError("limit must be between one and fifty-one.")
        if (after_changed_event_sequence is None) is not (after_record_id is None):
            raise ValueError("domain record cursor fields must be provided together.")
        values: list[object] = [declaring_plugin_id, record_type_id, declaration_digest]
        cursor_clause = ""
        if after_changed_event_sequence is not None:
            if type(after_changed_event_sequence) is not int or after_changed_event_sequence < 1:
                raise ValueError("cursor event sequence must be positive.")
            cursor_record_id = _require_unpadded("after_record_id", after_record_id)
            cursor_clause = (
                " AND (changed_event_sequence < ? "
                "OR (changed_event_sequence = ? AND record_id > ?))"
            )
            values.extend(
                (after_changed_event_sequence, after_changed_event_sequence, cursor_record_id)
            )
        rows = self._connection.execute(
            _SELECT_CURRENT
            + " WHERE declaring_plugin_id = ? AND record_type_id = ?"
            + " AND declaration_digest = ? AND lifecycle_state = 'active'"
            + cursor_clause
            + " ORDER BY changed_event_sequence DESC, record_id ASC LIMIT ?",
            (*values, limit),
        ).fetchall()
        return tuple(_row_from_sqlite(row) for row in rows)

    def list_semantic_snapshot(
        self,
        *,
        limit: int,
    ) -> tuple[DomainRecordCurrentRow, ...]:
        """Read a deterministic bounded active corpus window for derived projections."""

        if type(limit) is not int or not 1 <= limit <= 257:
            raise ValueError("semantic snapshot limit must be between one and 257.")
        rows = self._connection.execute(
            _SELECT_CURRENT
            + " WHERE lifecycle_state = 'active'"
            + " ORDER BY changed_event_sequence DESC, record_type_id ASC, record_id ASC"
            + " LIMIT ?",
            (limit,),
        ).fetchall()
        return tuple(_row_from_sqlite(row) for row in rows)

    def list_semantic_snapshot_for_plugin(
        self,
        *,
        declaring_plugin_id: str,
        declaration_identities: tuple[tuple[str, str], ...],
        limit: int,
    ) -> tuple[DomainRecordCurrentRow, ...]:
        """Read one plugin's bounded active lane for authority-fair admission."""

        declaring_plugin_id = _require_unpadded(
            "declaring_plugin_id",
            declaring_plugin_id,
        )
        if not isinstance(declaration_identities, tuple) or not declaration_identities:
            raise ValueError("semantic snapshot declarations must be a non-empty tuple.")
        normalized_identities: list[tuple[str, str]] = []
        for identity in declaration_identities:
            if not isinstance(identity, tuple) or len(identity) != 2:
                raise ValueError("semantic snapshot declaration identity is invalid.")
            record_type_id = _require_unpadded("record_type_id", identity[0])
            declaration_digest = identity[1]
            if _SHA256_DIGEST_PATTERN.fullmatch(declaration_digest) is None:
                raise ValueError("declaration_digest must be a sha256 digest.")
            normalized_identities.append((record_type_id, declaration_digest))
        if len(set(normalized_identities)) != len(normalized_identities):
            raise ValueError("semantic snapshot declaration identities must be unique.")
        if type(limit) is not int or not 1 <= limit <= 257:
            raise ValueError("semantic snapshot limit must be between one and 257.")
        declaration_clause = " OR ".join(
            "(record_type_id = ? AND declaration_digest = ?)" for _identity in normalized_identities
        )
        declaration_values = tuple(
            value for identity in normalized_identities for value in identity
        )
        rows = self._connection.execute(
            _SELECT_CURRENT
            + " WHERE declaring_plugin_id = ? AND lifecycle_state = 'active'"
            + f" AND ({declaration_clause})"
            + " ORDER BY changed_event_sequence DESC, record_type_id ASC, record_id ASC"
            + " LIMIT ?",
            (declaring_plugin_id, *declaration_values, limit),
        ).fetchall()
        return tuple(_row_from_sqlite(row) for row in rows)

    def count_active_records_for_declarations(
        self,
        *,
        declaring_plugin_id: str,
        declaration_identities: tuple[tuple[str, str], ...],
        expected_corpus_revision: int,
    ) -> tuple[int, ...]:
        """Count exact active declaration lanes at one corpus revision snapshot."""

        declaring_plugin_id = _require_unpadded(
            "declaring_plugin_id",
            declaring_plugin_id,
        )
        if (
            type(declaration_identities) is not tuple
            or not 1 <= len(declaration_identities) <= MAX_ACTIVATED_DOMAIN_RECORD_TYPES
            or type(expected_corpus_revision) is not int
            or expected_corpus_revision < 0
        ):
            raise ValueError("active declaration count inputs are invalid.")
        normalized: list[tuple[str, str]] = []
        for identity in declaration_identities:
            if type(identity) is not tuple or len(identity) != 2:
                raise ValueError("active declaration count identity is invalid.")
            record_type_id = _require_unpadded("record_type_id", identity[0])
            declaration_digest = identity[1]
            if (
                type(declaration_digest) is not str
                or _SHA256_DIGEST_PATTERN.fullmatch(declaration_digest) is None
            ):
                raise ValueError("declaration_digest must be a sha256 digest.")
            normalized.append((record_type_id, declaration_digest))
        if len(set(normalized)) != len(normalized):
            raise ValueError("active declaration count identities must be unique.")

        requested_rows = ", ".join("(?, ?, ?)" for _identity in normalized)
        requested_values = tuple(
            value for ordinal, identity in enumerate(normalized) for value in (ordinal, *identity)
        )
        rows = self._connection.execute(
            f"""
            WITH requested(ordinal, record_type_id, declaration_digest) AS (
                VALUES {requested_rows}
            )
            SELECT requested.ordinal, COUNT(current.record_id) AS active_count
            FROM requested
            JOIN plugin_domain_record_corpus_revision AS corpus
              ON corpus.singleton = 1
             AND corpus.revision = ?
            LEFT JOIN plugin_domain_record_current AS current
              ON current.declaring_plugin_id = ?
             AND current.record_type_id = requested.record_type_id
             AND current.declaration_digest = requested.declaration_digest
             AND current.lifecycle_state = 'active'
            GROUP BY requested.ordinal
            ORDER BY requested.ordinal
            """,
            (*requested_values, expected_corpus_revision, declaring_plugin_id),
        ).fetchall()
        if len(rows) != len(normalized) or tuple(int(row["ordinal"]) for row in rows) != tuple(
            range(len(normalized))
        ):
            if self.corpus_revision()[0] > expected_corpus_revision:
                raise DomainRecordCorpusAdvanced(
                    "domain record corpus advanced before declaration count."
                )
            raise DomainRecordProjectionConflict(
                "domain record corpus revision changed before declaration count."
            )
        return tuple(int(row["active_count"]) for row in rows)

    def advance_corpus_revision(self, *, source_event_sequence: int) -> int:
        if type(source_event_sequence) is not int or source_event_sequence < 1:
            raise ValueError("source_event_sequence must be positive.")
        row = self._connection.execute(
            """
            UPDATE plugin_domain_record_corpus_revision
            SET revision = revision + 1,
                latest_event_sequence = ?
            WHERE singleton = 1
              AND latest_event_sequence < ?
            RETURNING revision
            """,
            (source_event_sequence, source_event_sequence),
        ).fetchone()
        if row is None:
            raise DomainRecordProjectionConflict(
                "domain record corpus revision is no longer current."
            )
        revision = int(row["revision"])
        self._connection.execute(
            """
            INSERT INTO plugin_domain_record_corpus_events (
                corpus_revision,
                source_event_sequence
            ) VALUES (?, ?)
            """,
            (revision, source_event_sequence),
        )
        return revision

    def corpus_revision(self) -> tuple[int, int]:
        row = self._connection.execute(
            """
            SELECT revision, latest_event_sequence
            FROM plugin_domain_record_corpus_revision
            WHERE singleton = 1
            """
        ).fetchone()
        if row is None:
            raise DomainRecordProjectionConflict("domain record corpus revision is unavailable.")
        return int(row["revision"]), int(row["latest_event_sequence"])

    def _required(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        record_id: str,
    ) -> DomainRecordCurrentRow:
        row = self.get(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            record_id=record_id,
        )
        if row is None:
            raise DomainRecordProjectionConflict("domain record projection was not persisted.")
        return row


_SELECT_CURRENT = """
SELECT
    declaring_plugin_id,
    record_type_id,
    record_id,
    declaration_digest,
    stable_brane_type,
    version_brane_type,
    revision,
    current_version_brane_id,
    content_object_id,
    lifecycle_state,
    label,
    summary,
    semantic_text,
    created_event_id,
    created_event_sequence,
    created_event_at,
    changed_event_id,
    changed_event_sequence,
    changed_event_at
FROM plugin_domain_record_current
"""


def _identity_values(
    declaring_plugin_id: str,
    record_type_id: str,
    record_id: str,
) -> tuple[str, str, str]:
    return (
        _require_unpadded("declaring_plugin_id", declaring_plugin_id),
        _require_unpadded("record_type_id", record_type_id),
        _require_unpadded("record_id", record_id),
    )


def _row_from_sqlite(row: sqlite3.Row) -> DomainRecordCurrentRow:
    return DomainRecordCurrentRow(
        declaring_plugin_id=row["declaring_plugin_id"],
        record_type_id=row["record_type_id"],
        record_id=row["record_id"],
        declaration_digest=row["declaration_digest"],
        stable_brane_type=row["stable_brane_type"],
        version_brane_type=row["version_brane_type"],
        revision=row["revision"],
        current_version_brane_id=row["current_version_brane_id"],
        content_object_id=row["content_object_id"],
        lifecycle_state=DomainRecordLifecycleState(row["lifecycle_state"]),
        label=row["label"],
        summary=row["summary"],
        semantic_text=row["semantic_text"],
        created_event_id=row["created_event_id"],
        created_event_sequence=row["created_event_sequence"],
        created_event_at=row["created_event_at"],
        changed_event_id=row["changed_event_id"],
        changed_event_sequence=row["changed_event_sequence"],
        changed_event_at=row["changed_event_at"],
    )


def _next_revision(expected_revision: int) -> int:
    if type(expected_revision) is not int or not 1 <= expected_revision < (1 << 63) - 1:
        raise ValueError("expected_revision is outside the supported range.")
    return expected_revision + 1


def _require_unpadded(field_name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{field_name} must be an unpadded string.")
    return value


def _require_bounded_text(
    field_name: str,
    value: object,
    *,
    maximum_utf8_bytes: int,
    allow_empty: bool = True,
) -> str:
    if type(value) is not str or (not allow_empty and not value):
        raise ValueError(f"{field_name} must be a string.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise ValueError(f"{field_name} must contain Unicode scalar values.") from None
    if len(encoded) > maximum_utf8_bytes:
        raise ValueError(f"{field_name} exceeds its UTF-8 limit.")
    return value
