"""Native field DML for a prepared layout; never creates schema or commits.

Host activation/maintenance integration and prepared-catalog admission remain
separate consumers. Constructing this adapter grants no runtime eligibility.
"""

from branespace.data_layer.common.domain_record_fields.rows import (
    MAX_FIELD_ROWS,
    FieldRow,
    RecordFieldRows,
    content_identity,
    decompose_record,
    reconstruct_record,
)
from branespace.kernel.domain.domain_records.storage import (
    RecordFieldsIntegrityError,
    RecordVersion,
    RecordVersionKey,
)
from branespace.kernel.domain.extensions.domain_records import (
    validate_domain_record_document,
    validate_domain_record_revision,
    validate_domain_record_uuid,
)
from branespace.kernel.domain.governance.identity import PrincipalScope

from .field_schema import identifier


class SQLiteRecordFields:
    def __init__(self, connection, *, layout, principal: PrincipalScope):
        if type(principal) is not PrincipalScope:
            raise RecordFieldsIntegrityError("Native record private scope is required.")
        self.connection, self.layout, self.principal = connection, layout, principal

    def _require_transaction(self):
        if not self.connection.in_transaction:
            raise RecordFieldsIntegrityError("Native record fields require a coherent transaction.")

    def _require_owner(self, record_id):
        if (
            self.connection.execute(
                "SELECT 1 FROM resource_ownerships WHERE resource_id=? AND principal_id=? AND private_space_id=?",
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
                f"INSERT INTO {identifier(self.layout.root.name + '_id')}(record_id) VALUES (?)",
                (version.record_id,),
            )
        tables = {table.name: table for table in self.layout.tables}
        for row in fields.rows:
            table = tables[row.table]
            columns = (*table.keys, *table.value_columns)
            values = (version.version_id, *row.positions, *row.values)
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
                f"VALUES ({','.join('?' for _ in values)})",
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
            "WHERE record_id=? AND revision=?",
            (record_id, revision),
        ).fetchone()
        if root is None:
            return None
        version = RecordVersion(*tuple(root))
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
            "WHERE version_id=?",
            (version.version_id,),
        ).fetchone()
        if root is None or tuple(root[:3]) != (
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
                f"SELECT {select} FROM {identifier(table.name)} WHERE version_id=? LIMIT ?",
                (version.version_id, MAX_FIELD_ROWS + 1 - len(rows)),
            ).fetchall()
            for row in native:
                positions = tuple(row[: len(table.keys) - 1])
                values = tuple(row[len(table.keys) - 1 :]) if columns else ()
                rows.append(FieldRow(table.name, positions, values))
            if len(rows) > MAX_FIELD_ROWS:
                raise RecordFieldsIntegrityError("Native record row budget exceeded.")
        return reconstruct_record(
            self.layout,
            RecordFieldRows(self.layout.layout_digest, tuple(rows)),
            expected_content_identity=version.content_object_id,
        )
