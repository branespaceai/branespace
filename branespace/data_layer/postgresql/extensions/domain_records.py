from __future__ import annotations

from psycopg import Connection
from psycopg.pq import TransactionStatus

from branespace.data_layer.common.domain_record_fields.current_set import (
    decode_rows,
    require_owned_ids,
)
from branespace.data_layer.common.domain_record_fields.rows import (
    MAX_FIELD_ROWS,
    FieldRow,
    RecordFieldRows,
    content_identity,
    decompose_record,
    reconstruct_record,
)
from branespace.data_layer.postgresql.extensions.record_schema import (
    decode_text,
    encode_text,
    identifier,
    schema_plan,
    text_columns,
)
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
from branespace.kernel.domain.domain_records.storage import (
    RecordFieldsIntegrityError,
    RecordSchemaUnavailable,
    RecordVersion,
    RecordVersionKey,
)
from branespace.kernel.domain.extensions.domain_records import (
    MAX_ACTIVATED_DOMAIN_RECORD_TYPES,
    validate_domain_record_document,
    validate_domain_record_revision,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError

from .record_recovery import SchemaCatalog


class PostgreSQLDomainRecordProjectionStore:
    """Mutable current-state projection; callers own the surrounding transaction."""

    def __init__(
        self, connection: Connection, *, transactions=None, ownership=None, principal_scope=None
    ) -> None:
        self._connection = connection
        self._transactions = transactions
        self._ownership, self._principal_scope = ownership, principal_scope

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
            f"own.resource_id = {alias}.record_id AND own.principal_id = %s "
            "AND own.private_space_id = %s)"
        )

    def _private_values(self):
        if self._principal_scope is None:
            return ()
        return (self._principal_scope.principal_id, self._principal_scope.private_space_id)

    def _require_owned(self, record_id):
        if (
            self._principal_scope is not None
            and self._ownership.get_owned(record_id, self._principal_scope) is None
        ):
            raise ResourceAuthorityError("Private record authority is unavailable.")

    def _row(self, row):
        self._require_owned(row["record_id"])
        return self._decode_row(row)

    @staticmethod
    def _decode_row(row):
        return _row_from_postgresql(row)

    def _require_write(self):
        if self._transactions is not None:
            self._transactions.require_writable(self._connection)

    def create(self, row: DomainRecordCurrentRow) -> DomainRecordCurrentRow:
        if type(row) is not DomainRecordCurrentRow:
            raise TypeError("row must be a DomainRecordCurrentRow.")
        if row.revision != 1 or row.lifecycle_state is not DomainRecordLifecycleState.ACTIVE:
            raise ValueError("new domain record projection must be active revision one.")
        self._require_write()
        self._require_owned(row.record_id)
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
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'active', %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
        cursor = self._connection.execute(
            """
            UPDATE plugin_domain_record_current
            SET declaration_digest = %s,
                revision = %s,
                current_version_brane_id = %s,
                content_object_id = %s,
                label = %s,
                summary = %s,
                semantic_text = %s,
                changed_event_id = %s,
                changed_event_sequence = %s,
                changed_event_at = %s
            WHERE declaring_plugin_id = %s
              AND record_type_id = %s
              AND record_id = %s
              AND declaration_digest = %s
              AND lifecycle_state = 'active'
              AND revision = %s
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
        self._require_write()
        self._require_owned(record_id)
        _require_unpadded("changed_event_id", changed_event_id)
        _require_unpadded("changed_event_at", changed_event_at)
        if type(changed_event_sequence) is not int or changed_event_sequence < 1:
            raise ValueError("changed_event_sequence must be a positive integer.")
        cursor = self._connection.execute(
            """
            UPDATE plugin_domain_record_current
            SET lifecycle_state = 'tombstoned',
                changed_event_id = %s,
                changed_event_sequence = %s,
                changed_event_at = %s
            WHERE declaring_plugin_id = %s
              AND record_type_id = %s
              AND record_id = %s
              AND declaration_digest = %s
              AND lifecycle_state = 'active'
              AND revision = %s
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
            + " WHERE declaring_plugin_id = %s AND record_type_id = %s AND record_id = %s"
            + self._private_clause(),
            (*values, *self._private_values()),
        ).fetchone()
        return None if row is None else self._row(row)

    def list_page(
        self,
        *,
        declaring_plugin_id,
        record_type_id,
        declaration_digest,
        limit,
        after_changed_event_sequence=None,
        after_record_id=None,
    ):
        return tuple(
            self._row(row)
            for row in self._page_rows(
                declaring_plugin_id=declaring_plugin_id,
                record_type_id=record_type_id,
                declaration_digest=declaration_digest,
                limit=limit,
                after_changed_event_sequence=after_changed_event_sequence,
                after_record_id=after_record_id,
            )
        )

    def read_page_evidence(self, request):
        from branespace.data_layer.common.domain_record_fields.page import read_page

        fields = PostgreSQLDomainRecordFieldStore(
            self._connection,
            transactions=self._transactions,
            ownership=self._ownership,
            principal=self._principal_scope,
        )
        return read_page(self, request, engine="postgresql", fields=fields)

    def read_set_evidence(self, request):
        from branespace.data_layer.common.domain_record_fields.page import read_set

        fields = PostgreSQLDomainRecordFieldStore(
            self._connection,
            transactions=self._transactions,
            ownership=self._ownership,
            principal=self._principal_scope,
        )
        return read_set(self, request, engine="postgresql", fields=fields)

    def get_many(self, selectors):
        from branespace.data_layer.common.domain_record_fields.current_set import read_many

        return read_many(self, selectors, engine="postgresql")

    def _page_rows(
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
                " AND (changed_event_sequence < %s "
                "OR (changed_event_sequence = %s AND record_id > %s))"
            )
            values.extend(
                (after_changed_event_sequence, after_changed_event_sequence, cursor_record_id)
            )
        rows = self._connection.execute(
            _SELECT_CURRENT
            + " WHERE declaring_plugin_id = %s AND record_type_id = %s"
            + " AND declaration_digest = %s AND lifecycle_state = 'active'"
            + cursor_clause
            + self._private_clause()
            + " ORDER BY changed_event_sequence DESC, record_id ASC LIMIT %s",
            (*values, *self._private_values(), limit),
        ).fetchall()
        return tuple(rows)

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
            + self._private_clause()
            + " ORDER BY changed_event_sequence DESC, record_type_id ASC, record_id ASC"
            + " LIMIT %s",
            (*self._private_values(), limit),
        ).fetchall()
        return decode_rows(self, rows)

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
            "(record_type_id = %s AND declaration_digest = %s)"
            for _identity in normalized_identities
        )
        declaration_values = tuple(
            value for identity in normalized_identities for value in identity
        )
        rows = self._connection.execute(
            _SELECT_CURRENT
            + " WHERE declaring_plugin_id = %s AND lifecycle_state = 'active'"
            + f" AND ({declaration_clause})"
            + self._private_clause()
            + " ORDER BY changed_event_sequence DESC, record_type_id ASC, record_id ASC"
            + " LIMIT %s",
            (declaring_plugin_id, *declaration_values, *self._private_values(), limit),
        ).fetchall()
        return decode_rows(self, rows)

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

        if self._principal_scope is not None:
            # A derived ownership row is a selection predicate, not canonical
            # authority. Validate matching IDs before releasing a private count.
            clause = " OR ".join(
                "(record_type_id = %s AND declaration_digest = %s)" for _ in normalized
            )
            ids = self._connection.execute(
                "SELECT record_id FROM plugin_domain_record_current WHERE declaring_plugin_id = %s"
                " AND lifecycle_state = 'active' AND (" + clause + ")" + self._private_clause(),
                (
                    declaring_plugin_id,
                    *(value for identity in normalized for value in identity),
                    *self._private_values(),
                ),
            )
            try:
                require_owned_ids(self, (item["record_id"] for item in ids))
            finally:
                ids.close()

        requested_rows = ", ".join("(%s, %s, %s)" for _identity in normalized)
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
             AND corpus.revision = %s
            LEFT JOIN plugin_domain_record_current AS current
              ON current.declaring_plugin_id = %s
             AND current.record_type_id = requested.record_type_id
             AND current.declaration_digest = requested.declaration_digest
             AND current.lifecycle_state = 'active'
             {self._private_clause("current")}
            GROUP BY requested.ordinal
            ORDER BY requested.ordinal
            """,
            (
                *requested_values,
                expected_corpus_revision,
                declaring_plugin_id,
                *self._private_values(),
            ),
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
        self._require_write()
        if type(source_event_sequence) is not int or source_event_sequence < 1:
            raise ValueError("source_event_sequence must be positive.")
        row = self._connection.execute(
            """
            UPDATE plugin_domain_record_corpus_revision
            SET revision = revision + 1,
                latest_event_sequence = %s
            WHERE singleton = 1
              AND latest_event_sequence < %s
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
            ) VALUES (%s, %s)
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


def _row_from_postgresql(row: dict) -> DomainRecordCurrentRow:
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


class PostgreSQLRecordFields:
    def __init__(self, connection, *, layout, principal: PrincipalScope):
        if type(principal) is not PrincipalScope:
            raise RecordFieldsIntegrityError("Native record private scope is required.")
        self.connection, self.layout, self.principal = connection, layout, principal

    def _require_transaction(self):
        if self.connection.info.transaction_status != TransactionStatus.INTRANS:
            raise RecordFieldsIntegrityError("Native record fields require a coherent transaction.")

    def _require_owner(self, record_id):
        if (
            self.connection.execute(
                "SELECT 1 FROM resource_ownerships WHERE resource_id=%s AND principal_id=%s AND private_space_id=%s",
                (record_id, self.principal.principal_id, self.principal.private_space_id),
            ).fetchone()
            is None
        ):
            raise RecordFieldsIntegrityError("Native record owner is unavailable.")

    def publish(self, version: RecordVersion, document):
        self._require_transaction()
        if type(version) is not RecordVersion:
            raise RecordFieldsIntegrityError("Native record version is required.")
        self._require_owner(version.record_id)
        # One immutable snapshot binds the row values and the canonical digest.
        document = validate_domain_record_document(self.layout.declaration, document)
        fields = decompose_record(self.layout, document)
        if content_identity(self.layout, document) != version.content_object_id:
            raise RecordFieldsIntegrityError("Native record content identity differs.")
        if version.revision == 1:
            self.connection.execute(
                f"INSERT INTO {identifier(self.layout.root.name + '_id')}(record_id) VALUES (%s)",
                (version.record_id,),
            )
        tables = {table.name: table for table in self.layout.tables}
        for row in fields.rows:
            table = tables[row.table]
            columns = (*table.keys, *table.value_columns)
            encoded = tuple(
                encode_text(value) if column in text_columns(table) and value is not None else value
                for column, value in zip(table.value_columns, row.values, strict=True)
            )
            values = (version.version_id, *row.positions, *encoded)
            if table is self.layout.root:
                columns += ("record_id", "revision", "content_object_id", "lifecycle_event_id")
                values += (
                    version.record_id,
                    version.revision,
                    version.content_object_id,
                    version.lifecycle_event_id,
                )
            self.connection.execute(
                f"INSERT INTO {identifier(table.name)}({','.join(map(identifier, columns))}) "
                f"VALUES ({','.join('%s' for _ in values)})",
                values,
            )

    def resolve_version(self, record_id, revision):
        self._require_transaction()
        validate_domain_record_uuid("record_id", record_id)
        validate_domain_record_revision(revision)
        self._require_owner(record_id)
        root = self.connection.execute(
            "SELECT record_id,revision,version_id,content_object_id,lifecycle_event_id "
            f"FROM {identifier(self.layout.root.name)} "
            "WHERE record_id=%s AND revision=%s",
            (record_id, revision),
        ).fetchone()
        if root is None:
            return None
        version = RecordVersion(
            *tuple(
                root[key]
                for key in (
                    "record_id",
                    "revision",
                    "version_id",
                    "content_object_id",
                    "lifecycle_event_id",
                )
            )
        )
        if version.record_id != record_id or version.revision != revision:
            raise RecordFieldsIntegrityError("Native record version coordinate differs.")
        return version

    def read(self, version: RecordVersionKey):
        self._require_transaction()
        if type(version) is not RecordVersionKey:
            raise RecordFieldsIntegrityError("Native record version is required.")
        self._require_owner(version.record_id)
        root = self.connection.execute(
            f"SELECT record_id,revision,content_object_id,lifecycle_event_id FROM {identifier(self.layout.root.name)} "
            "WHERE version_id=%s",
            (version.version_id,),
        ).fetchone()
        if root is None or tuple(
            root[name] for name in ("record_id", "revision", "content_object_id")
        ) != (
            version.record_id,
            version.revision,
            version.content_object_id,
        ):
            raise RecordFieldsIntegrityError("Native record version coordinate differs.")
        rows = []
        for table in self.layout.tables:
            columns = (*table.keys[1:], *table.value_columns)
            # Empty object rows still carry their exact version key.
            select = ",".join(map(identifier, columns)) if columns else "version_id"
            native = self.connection.execute(
                f"SELECT {select} FROM {identifier(table.name)} WHERE version_id=%s LIMIT %s",
                (version.version_id, MAX_FIELD_ROWS + 1 - len(rows)),
            ).fetchall()
            for row in native:
                positions = tuple(row[key] for key in table.keys[1:])
                values = tuple(
                    decode_text(row[name])
                    if name in text_columns(table) and row[name] is not None
                    else row[name]
                    for name in table.value_columns
                )
                rows.append(FieldRow(table.name, positions, values))
            if len(rows) > MAX_FIELD_ROWS:
                raise RecordFieldsIntegrityError("Native record row budget exceeded.")
        return reconstruct_record(
            self.layout,
            RecordFieldRows(self.layout.layout_digest, tuple(rows)),
            expected_content_identity=version.content_object_id,
        )


class PostgreSQLDomainRecordFieldStore:
    def __init__(self, connection, *, transactions, ownership, principal=None):
        self._connection = connection
        self._transactions, self._ownership, self._principal = transactions, ownership, principal
        self._compiled = None

    def for_private_scope(self, principal):
        self._ownership.require_private_scope(principal)
        return type(self)(
            self._connection,
            transactions=self._transactions,
            ownership=self._ownership,
            principal=principal,
        )

    def require_prepared(self, request):
        return SchemaCatalog(self._connection).require_prepared(request)

    def _fields(self, request, record_type_id):
        if self._principal is None:
            raise RecordSchemaUnavailable("Native record access requires a private owner.")
        self._ownership.require_private_scope(self._principal)
        # Only pure immutable layout compilation is reused within this session.
        # Receipt, owner and selected-history checks still run for each operation.
        if self._compiled is None or self._compiled.request != request:
            self._compiled = schema_plan(request)
        plan = self._compiled
        catalog = SchemaCatalog(self._connection)
        prepared = catalog.preparation(plan)
        if prepared is None or prepared["completion_event_id"] is None:
            raise RecordSchemaUnavailable("Native record preparation is unsettled.")
        matches = tuple(
            (layout, objects)
            for layout, objects in zip(plan.layouts, plan.objects, strict=True)
            if layout.declaration.record_type_id == record_type_id
        )
        if len(matches) != 1:
            raise RecordSchemaUnavailable("Native record declaration is unavailable.")
        layout, objects = matches[0]
        retained = catalog.layout(layout, objects)
        if retained is None or retained["completion_event_id"] is None:
            raise RecordSchemaUnavailable("Native record layout is unsettled.")
        return PostgreSQLRecordFields(self._connection, layout=layout, principal=self._principal)

    def publish(self, *, request, record_type_id, version, document, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._fields(request, record_type_id).publish(version, document)

    def resolve_version(self, *, request, record_type_id, record_id, revision):
        return self._fields(request, record_type_id).resolve_version(record_id, revision)

    def read(self, *, request, record_type_id, version):
        return self._fields(request, record_type_id).read(version)
