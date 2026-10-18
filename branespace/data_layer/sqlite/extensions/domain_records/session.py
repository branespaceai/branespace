"""The coherent host-only record-field port; no maintenance authority escapes."""

from branespace.data_layer.sqlite.extensions.domain_records.catalog import (
    SchemaCatalog,
    schema_plan,
)
from branespace.data_layer.sqlite.extensions.domain_records.fields import SQLiteRecordFields
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable


class SQLiteDomainRecordFieldStore:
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
        if prepared is None or prepared[1] is None:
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
        if retained is None or retained[1] is None:
            raise RecordSchemaUnavailable("Native record layout is unsettled.")
        return SQLiteRecordFields(self._connection, layout=layout, principal=self._principal)

    def publish(self, *, request, record_type_id, version, document, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._fields(request, record_type_id).publish(version, document)

    def resolve_version(self, *, request, record_type_id, record_id, revision):
        return self._fields(request, record_type_id).resolve_version(record_id, revision)

    def read(self, *, request, record_type_id, version):
        return self._fields(request, record_type_id).read(version)
