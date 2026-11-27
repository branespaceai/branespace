"""Read complete native field sets once per prepared layout in a page snapshot."""

from collections import defaultdict

from branespace.data_layer.common.domain_record_fields.page_native import chunks
from branespace.data_layer.common.domain_record_fields.rows import (
    MAX_FIELD_ROWS,
    FieldRow,
    RecordFieldRows,
    reconstruct_record,
)
from branespace.kernel.domain.domain_records.pages import RecordDocumentEvidence
from branespace.kernel.domain.domain_records.storage import (
    RecordFieldsIntegrityError,
    RecordVersion,
)

_VERSION_COLUMNS = (
    "record_id",
    "revision",
    "version_id",
    "content_object_id",
    "lifecycle_event_id",
)


class PageFields:
    def __init__(self, native, field_store, request):
        self.native, self.store, self.request = native, field_store, request
        self.layouts = {}

    def layout(self, record_type_id):
        if record_type_id not in self.layouts:
            # Receipts and full native object roster are re-proven for this acquisition.
            self.layouts[record_type_id] = self.store._fields(self.request, record_type_id).layout
        return self.layouts[record_type_id]

    def documents(self, record_type_id, versions):
        if not versions:
            return ()
        native, layout = self.native, self.layout(record_type_id)
        expected = {version.version_id: version for version in versions}
        if len(expected) != len(versions):
            raise RecordFieldsIntegrityError("Record page repeats a native version.")
        collected = defaultdict(list)
        roots = {}
        for table in layout.tables:
            columns = (*table.keys, *table.value_columns)
            if table == layout.root:
                columns += tuple(name for name in _VERSION_COLUMNS if name not in columns)
            select = ",".join(native.identifier(name) for name in columns)
            texts = ()
            if native.engine == "oracle":
                from branespace.data_layer.oracle.extensions.record_schema import clob_columns

                texts = clob_columns(table, layout)
                select += "".join(
                    f",DBMS_LOB.GETLENGTH({native.identifier(name)}) AS l_{name}" for name in texts
                )
            for ids in chunks(tuple(expected)):
                values = {"v" + str(i): value for i, value in enumerate(ids)}
                bound = ",".join(native.bind(name) for name in values)
                sql = (
                    f"SELECT {select} FROM {native.table(table.name)} "
                    f"WHERE {native.identifier('version_id')} IN ({bound}) "
                    f"ORDER BY {','.join(native.identifier(name) for name in table.keys)}"
                )
                rows = native.rows(sql, values, limit=MAX_FIELD_ROWS, overflow=True)
                for row in rows:
                    version_id = row["version_id"]
                    if version_id not in expected:
                        raise RecordFieldsIntegrityError("Unrequested native record version.")
                    if table == layout.root:
                        version = RecordVersion(*(row[name] for name in _VERSION_COLUMNS))
                        if version_id in roots or version.key != expected[version_id]:
                            raise RecordFieldsIntegrityError(
                                "Native record version coordinate differs."
                            )
                        roots[version_id] = version
                    data = tuple(
                        self._value(table, name, row, texts) for name in table.value_columns
                    )
                    collected[version_id].append(
                        FieldRow(table.name, tuple(row[name] for name in table.keys[1:]), data)
                    )
                    if len(collected[version_id]) > MAX_FIELD_ROWS:
                        raise RecordFieldsIntegrityError("Native record row budget exceeded.")
        if set(roots) != set(expected):
            raise RecordFieldsIntegrityError("Native record page is missing a root.")
        return tuple(
            RecordDocumentEvidence(
                version,
                reconstruct_record(
                    layout,
                    RecordFieldRows(layout.layout_digest, tuple(collected[version.version_id])),
                    expected_content_identity=version.content_object_id,
                ),
            )
            for version in versions
        )

    def _value(self, table, name, row, texts):
        value = row[name]
        if self.native.engine == "postgresql":
            from branespace.data_layer.postgresql.extensions.record_schema import (
                decode_text,
                text_columns,
            )

            if name in text_columns(table) and value is not None:
                return decode_text(value)
        if (
            self.native.engine == "oracle"
            and name in texts
            and value is None
            and row["l_" + name] == 0
        ):
            return ""
        return value

    def historical(self, record_type_id, coordinates):
        if not coordinates:
            return ()
        native, layout = self.native, self.layout(record_type_id)
        found = {}
        for chunk in chunks(tuple(sorted(set(coordinates)))):
            values, predicates = {}, []
            for index, (record_id, revision) in enumerate(chunk):
                left, right = "r" + str(index), "v" + str(index)
                values.update({left: record_id, right: revision})
                predicates.append(
                    f"(record_id={native.bind(left)} AND revision={native.bind(right)})"
                )
            sql = (
                f"SELECT {','.join(_VERSION_COLUMNS)} FROM {native.table(layout.root.name)} "
                f"WHERE {' OR '.join(predicates)} ORDER BY record_id,revision"
            )
            for row in native.rows(sql, values, limit=len(chunk)):
                version = RecordVersion(*(row[name] for name in _VERSION_COLUMNS))
                key = version.record_id, version.revision
                if key not in chunk or key in found:
                    raise RecordFieldsIntegrityError("Historical record coordinate differs.")
                found[key] = version
        if set(found) != set(coordinates):
            raise RecordFieldsIntegrityError("Historical record target is missing.")
        return tuple(found[key] for key in sorted(found))
