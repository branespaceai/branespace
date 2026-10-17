"""Native current-record projection with full-text coordinates and bounded selection."""

import heapq
from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
from itertools import groupby

from oracledb import Connection

from branespace.data_layer.oracle.database.snapshots import encode
from branespace.data_layer.oracle.database.statements import execute as native_execute
from branespace.data_layer.oracle.database.statements import iter_rows
from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.kernel.domain.domain_records.projections import (
    _SHA256_DIGEST_PATTERN,
    DomainRecordCorpusAdvanced,
    DomainRecordCurrentRow,
    DomainRecordLifecycleState,
    DomainRecordProjectionConflict,
    _identity_values,
    _next_revision,
    _require_unpadded,
)
from branespace.kernel.domain.extensions.domain_records import MAX_ACTIVATED_DOMAIN_RECORD_TYPES
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

# Direct CLOB-to-text fetches can return None for a zero-length CLOB.
# Retain native lengths so an actual NULL still fails row validation.
_RECORD_COLUMNS = (
    "plugin_domain_record_current.*,DBMS_LOB.GETLENGTH(summary) AS summary_chars,"
    "DBMS_LOB.GETLENGTH(semantic_text) AS semantic_text_chars"
)


def _key(*values):
    return sha256(encode(list(values)).encode("utf-8")).digest()


class OracleDomainRecordProjectionStore:
    """Mutable current-state projection; callers own the surrounding transaction."""

    def __init__(
        self, connection: Connection, *, transactions=None, ownership=None, principal_scope=None
    ) -> None:
        self._connection = connection
        self._transactions = transactions
        self._ownership, self._principal_scope = (ownership, principal_scope)

    def for_private_scope(self, principal_scope):
        if self._ownership is None or self._transactions is None:
            raise ResourceAuthorityError("Private record storage is unavailable.")
        self._ownership.require_private_scope(principal_scope)
        return type(self)(
            self._connection,
            transactions=self._transactions,
            ownership=self._ownership,
            principal_scope=principal_scope,
        )

    def _private_clause(self, alias="plugin_domain_record_current"):
        if self._principal_scope is None:
            return ""
        return (
            " AND EXISTS (SELECT 1 FROM resource_ownerships own WHERE "
            f"own.resource_id={alias}.record_id AND own.principal_id=:principal "
            "AND own.private_space_id=:space)"
        )

    def _private_values(self):
        return (
            {}
            if self._principal_scope is None
            else {
                "principal": self._principal_scope.principal_id,
                "space": self._principal_scope.private_space_id,
            }
        )

    def _require_owned(self, record_id):
        if (
            self._principal_scope is not None
            and self._ownership.get_owned(record_id, self._principal_scope) is None
        ):
            raise ResourceAuthorityError("Private record authority is unavailable.")

    def _row(self, row):
        self._require_owned(row["record_id"])
        record = _row_from_oracle(row)
        if row["storage_key"] != _key(
            record.declaring_plugin_id, record.record_type_id, record.record_id
        ):
            raise DomainRecordProjectionConflict("Domain record coordinate index is inconsistent.")
        return record

    def _require_write(self):
        if self._transactions is None:
            raise TransactionScopeError("Domain record writes require the selected writer.")
        self._transactions.require_writable(self._connection)

    def create(self, row: DomainRecordCurrentRow) -> DomainRecordCurrentRow:
        if type(row) is not DomainRecordCurrentRow:
            raise TypeError("row must be a DomainRecordCurrentRow.")
        if row.revision != 1 or row.lifecycle_state is not DomainRecordLifecycleState.ACTIVE:
            raise ValueError("new domain record projection must be active revision one.")
        self._require_write()
        self._require_owned(row.record_id)
        values = asdict(row) | {
            "storage_key": _key(row.declaring_plugin_id, row.record_type_id, row.record_id)
        }
        native_execute(
            self._connection,
            "INSERT INTO plugin_domain_record_current ("
            + ",".join(values)
            + ") VALUES ("
            + ",".join(":" + name for name in values)
            + ")",
            values,
            clob_parameters=(
                "declaring_plugin_id",
                "record_type_id",
                "stable_brane_type",
                "version_brane_type",
                "label",
                "summary",
                "semantic_text",
                "created_event_at",
                "changed_event_at",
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
        self._require_write()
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
        fields = (
            "declaration_digest",
            "revision",
            "current_version_brane_id",
            "content_object_id",
            "label",
            "summary",
            "semantic_text",
            "changed_event_id",
            "changed_event_sequence",
            "changed_event_at",
        )
        values = {name: getattr(candidate, name) for name in fields}
        values.update(
            storage_key=_key(declaring_plugin_id, record_type_id, record_id),
            expected=expected_revision,
        )
        changed = native_execute(
            self._connection,
            "UPDATE plugin_domain_record_current SET "
            + ",".join(name + "=:" + name for name in fields)
            + (
                " WHERE storage_key=:storage_key AND declaration_digest=:declaration_digest AND "
                "lifecycle_state='active' AND revision=:expected"
            ),
            values,
            clob_parameters=("label", "summary", "semantic_text", "changed_event_at"),
        )
        if changed != 1:
            raise DomainRecordProjectionConflict("domain record revision is no longer current.")
        return self._required(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            record_id=record_id,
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
        self._require_write()
        self._require_owned(record_id)
        _require_unpadded("changed_event_id", changed_event_id)
        _require_unpadded("changed_event_at", changed_event_at)
        if type(changed_event_sequence) is not int or changed_event_sequence < 1:
            raise ValueError("changed_event_sequence must be a positive integer.")
        current = self.get(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            record_id=record_id,
        )
        if current is None:
            raise DomainRecordProjectionConflict("domain record revision is no longer current.")
        changed = native_execute(
            self._connection,
            (
                "UPDATE plugin_domain_record_current SET "
                "lifecycle_state='tombstoned',changed_event_id=:event_id,changed_event_sequence=:sequence"
                ",changed_event_at=:stamp WHERE storage_key=:key AND declaration_digest=:digest AND "
                "lifecycle_state='active' AND revision=:revision"
            ),
            {
                "event_id": changed_event_id,
                "sequence": changed_event_sequence,
                "stamp": changed_event_at,
                "key": _key(declaring_plugin_id, record_type_id, record_id),
                "digest": declaration_digest,
                "revision": expected_revision,
            },
            clob_parameters=("stamp",),
        )
        if changed != 1:
            raise DomainRecordProjectionConflict("domain record revision is no longer current.")
        return self._required(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            record_id=record_id,
        )

    def get(
        self, *, declaring_plugin_id: str, record_type_id: str, record_id: str
    ) -> DomainRecordCurrentRow | None:
        values = _identity_values(declaring_plugin_id, record_type_id, record_id)
        stored = native_row(
            self._connection,
            f"SELECT {_RECORD_COLUMNS} FROM plugin_domain_record_current WHERE storage_key=:key"
            + self._private_clause(),
            {"key": _key(*values)} | self._private_values(),
        )
        if stored is None:
            return None
        record = self._row(stored)
        if (record.declaring_plugin_id, record.record_type_id, record.record_id) != values:
            raise DomainRecordProjectionConflict("Domain record coordinate index is inconsistent.")
        return record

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
        parameters = {
            "plugin": declaring_plugin_id,
            "record_type": record_type_id,
            "digest": declaration_digest,
            "row_limit": limit,
        } | self._private_values()
        cursor_clause = ""
        if after_changed_event_sequence is not None:
            if type(after_changed_event_sequence) is not int or after_changed_event_sequence < 1:
                raise ValueError("cursor event sequence must be positive.")
            cursor_record_id = _require_unpadded("after_record_id", after_record_id)
            cursor_clause = (
                " AND (changed_event_sequence<:sequence OR (changed_event_sequence=:sequence AND "
                "record_id>:record_id))"
            )
            parameters.update(sequence=after_changed_event_sequence, record_id=cursor_record_id)
        records = native_rows(
            self._connection,
            (
                f"SELECT {_RECORD_COLUMNS} FROM plugin_domain_record_current WHERE "
                "DBMS_LOB.COMPARE(declaring_plugin_id,:plugin)=0 AND "
                "DBMS_LOB.COMPARE(record_type_id,:record_type)=0 AND declaration_digest=:digest AND "
                "lifecycle_state='active'"
            )
            + cursor_clause
            + self._private_clause()
            + " ORDER BY changed_event_sequence DESC,record_id FETCH FIRST :row_limit ROWS ONLY",
            parameters,
            clob_parameters=("plugin", "record_type"),
        )
        return tuple(self._row(record) for record in records)

    def list_semantic_snapshot(self, *, limit: int) -> tuple[DomainRecordCurrentRow, ...]:
        """Read a deterministic bounded active corpus window for derived projections."""
        if type(limit) is not int or not 1 <= limit <= 257:
            raise ValueError("semantic snapshot limit must be between one and 257.")
        return self._semantic_page("", {}, (), limit)

    def list_semantic_snapshot_for_plugin(
        self,
        *,
        declaring_plugin_id: str,
        declaration_identities: tuple[tuple[str, str], ...],
        limit: int,
    ) -> tuple[DomainRecordCurrentRow, ...]:
        """Read one plugin's bounded active lane for authority-fair admission."""
        declaring_plugin_id = _require_unpadded("declaring_plugin_id", declaring_plugin_id)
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
        predicate = (
            " AND DBMS_LOB.COMPARE(declaring_plugin_id,:plugin)=0 AND EXISTS (SELECT 1 FROM "
            "JSON_TABLE(:declarations, '$[*]' COLUMNS (record_type CLOB PATH '$[0]', digest "
            "VARCHAR2(71) PATH '$[1]')) requested WHERE "
            "DBMS_LOB.COMPARE(record_type_id,requested.record_type)=0 AND "
            "declaration_digest=requested.digest)"
        )
        return self._semantic_page(
            predicate,
            {
                "plugin": declaring_plugin_id,
                "declarations": encode([list(item) for item in normalized_identities]),
            },
            ("plugin", "declarations"),
            limit,
        )

    def count_active_records_for_declarations(
        self,
        *,
        declaring_plugin_id: str,
        declaration_identities: tuple[tuple[str, str], ...],
        expected_corpus_revision: int,
    ) -> tuple[int, ...]:
        """Count exact active declaration lanes at one corpus revision snapshot."""
        declaring_plugin_id = _require_unpadded("declaring_plugin_id", declaring_plugin_id)
        if (
            type(declaration_identities) is not tuple
            or not 1 <= len(declaration_identities) <= MAX_ACTIVATED_DOMAIN_RECORD_TYPES
            or type(expected_corpus_revision) is not int
            or (expected_corpus_revision < 0)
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
        with self._transactions.coherent_read():
            revision = self.corpus_revision()[0]
            if revision != expected_corpus_revision:
                if revision > expected_corpus_revision:
                    raise DomainRecordCorpusAdvanced(
                        "domain record corpus advanced before declaration count."
                    )
                raise DomainRecordProjectionConflict(
                    "domain record corpus revision changed before declaration count."
                )
            requested = (
                "JSON_TABLE(:declarations, '$[*]' COLUMNS (ordinal FOR ORDINALITY, record_type CLOB PATH "
                "'$[0]', digest VARCHAR2(71) PATH '$[1]'))"
            )
            predicate = (
                "DBMS_LOB.COMPARE(record_view.declaring_plugin_id,:plugin)=0 AND "
                "DBMS_LOB.COMPARE(record_view.record_type_id,requested.record_type)=0 AND "
                "record_view.declaration_digest=requested.digest "
                "AND record_view.lifecycle_state='active'"
            ) + self._private_clause("record_view")
            parameters = {
                "declarations": encode([list(item) for item in normalized]),
                "plugin": declaring_plugin_id,
            } | self._private_values()
            if self._principal_scope is not None:
                with closing(
                    iter_rows(
                        self._connection,
                        "SELECT record_view.record_id FROM "
                        + requested
                        + " requested JOIN plugin_domain_record_current record_view ON "
                        + predicate,
                        parameters,
                        clob_parameters=("plugin", "declarations"),
                    )
                ) as identities:
                    for item in identities:
                        self._require_owned(item["record_id"])
            records = native_rows(
                self._connection,
                "SELECT requested.ordinal,COUNT(record_view.record_id) AS active_count FROM "
                + requested
                + " requested LEFT JOIN plugin_domain_record_current record_view ON "
                + predicate
                + " GROUP BY requested.ordinal ORDER BY requested.ordinal",
                parameters,
                clob_parameters=("plugin", "declarations"),
            )
            if len(records) != len(normalized) or tuple(
                record["ordinal"] for record in records
            ) != tuple(range(1, len(normalized) + 1)):
                raise DomainRecordProjectionConflict(
                    "domain record declaration counts are unavailable."
                )
            return tuple(record["active_count"] for record in records)

    def advance_corpus_revision(self, *, source_event_sequence: int) -> int:
        self._require_write()
        if type(source_event_sequence) is not int or source_event_sequence < 1:
            raise ValueError("source_event_sequence must be positive.")
        with self._transactions.savepoint():
            changed = native_execute(
                self._connection,
                (
                    "UPDATE plugin_domain_record_corpus_revision SET "
                    "revision=revision+1,latest_event_sequence=:sequence WHERE singleton=1 AND "
                    "latest_event_sequence<:sequence"
                ),
                {"sequence": source_event_sequence},
            )
            if changed != 1:
                raise DomainRecordProjectionConflict(
                    "domain record corpus revision is no longer current."
                )
            revision = self.corpus_revision()[0]
            native_execute(
                self._connection,
                (
                    "INSERT INTO plugin_domain_record_corpus_events(corpus_revision,source_event_sequence) "
                    "VALUES (:revision,:sequence)"
                ),
                {"revision": revision, "sequence": source_event_sequence},
            )
            return revision

    def corpus_revision(self) -> tuple[int, int]:
        record = native_row(
            self._connection,
            "SELECT revision,latest_event_sequence FROM plugin_domain_record_corpus_revision WHERE singleton=1",
        )
        if record is None:
            raise DomainRecordProjectionConflict("domain record corpus revision is unavailable.")
        return (int(record["revision"]), int(record["latest_event_sequence"]))

    def _required(
        self, *, declaring_plugin_id: str, record_type_id: str, record_id: str
    ) -> DomainRecordCurrentRow:
        row = self.get(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            record_id=record_id,
        )
        if row is None:
            raise DomainRecordProjectionConflict("domain record projection was not persisted.")
        return row

    def _semantic_page(self, predicate, parameters, clobs, limit):
        with self._transactions.coherent_read():
            statement = (
                (
                    "SELECT storage_key,record_type_id,record_id,changed_event_sequence FROM "
                    "plugin_domain_record_current WHERE lifecycle_state='active'"
                )
                + predicate
                + self._private_clause()
                + " ORDER BY changed_event_sequence DESC"
            )
            selected = []
            with closing(
                iter_rows(
                    self._connection,
                    statement,
                    parameters | self._private_values(),
                    clob_parameters=clobs,
                )
            ) as candidates:
                for _, group in groupby(
                    candidates, key=lambda item: item["changed_event_sequence"]
                ):
                    selected.extend(
                        heapq.nsmallest(
                            limit - len(selected),
                            group,
                            key=lambda item: (item["record_type_id"], item["record_id"]),
                        )
                    )
                    if len(selected) == limit:
                        break
            result = []
            for key in selected:
                record = native_row(
                    self._connection,
                    f"SELECT {_RECORD_COLUMNS} FROM plugin_domain_record_current WHERE storage_key=:key",
                    {"key": key["storage_key"]},
                )
                if record is None:
                    raise DomainRecordProjectionConflict("Domain record snapshot disappeared.")
                result.append(self._row(record))
            return tuple(result)


def _row_from_oracle(row: dict) -> DomainRecordCurrentRow:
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
        summary="" if row["summary"] is None and row["summary_chars"] == 0 else row["summary"],
        semantic_text=(
            ""
            if row["semantic_text"] is None and row["semantic_text_chars"] == 0
            else row["semantic_text"]
        ),
        created_event_id=row["created_event_id"],
        created_event_sequence=row["created_event_sequence"],
        created_event_at=row["created_event_at"],
        changed_event_id=row["changed_event_id"],
        changed_event_sequence=row["changed_event_sequence"],
        changed_event_at=row["changed_event_at"],
    )
