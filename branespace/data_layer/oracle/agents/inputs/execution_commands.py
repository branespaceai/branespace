"""Native relational Agent/router commands and exact unresolved binding choices."""

from branespace.data_layer.common.agent_custody.inputs.execution_fields import (
    binding_choices,
    capture_execution,
    execution_profile,
    group_requests,
    insert_execution,
    read_execution,
    tool_profile,
    verify_binding,
)
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError


def input_statement(template):
    """Fill at most 15 native markers. The driver binds values separately."""
    return template.format(*(f":{i}" for i in range(1, 16)))


class ExecutionCommandStore:
    def __init__(self, owner):
        self._owner = owner

    def _tool_profile(self, preset_id, revision, *, capture=False):
        return tool_profile(self, input_statement, preset_id, revision, capture=capture)

    def _verify_binding(self, row, binding, witnesses):
        return verify_binding(self, row, binding, witnesses)

    def _profile(self, kind, preset_id, revision, *, capture=False):
        return execution_profile(self, input_statement, kind, preset_id, revision, capture=capture)

    def _choices(self, kind, profile, event_id, binding_ids, *, capture=False):
        return binding_choices(
            self, input_statement, kind, profile, event_id, binding_ids, capture=capture
        )

    def capture(self, kind, command):
        return capture_execution(self, kind, command)

    def insert(self, identity, kind, command, choices):
        return insert_execution(self, input_statement, identity, kind, command, choices)

    def read(self, identity, kind):
        return read_execution(self, input_statement, identity, kind)

    @staticmethod
    def _group(requests, rows):
        return group_requests(requests, rows)

    def _binding_links(self, identity):
        return self._owner._rows(
            "SELECT l.request_position,b.binding_digest,b.binding_id,b.source_event_id,"
            "b.binding_position FROM personal_execution_read_bindings l JOIN "
            "captured_tool_binding_references b ON b.binding_digest=l.binding_digest WHERE "
            "l.object_id=:1 ORDER BY l.request_position,b.binding_digest FETCH FIRST 1025 ROWS ONLY",
            (identity,),
        )

    @staticmethod
    def _ordered(rows):
        if tuple(v["position"] for v in rows) != tuple(range(1, len(rows) + 1)):
            raise ObjectStoreIntegrityError("Captured command child order is invalid.")

    def _insert_argument(self, identity, request_position, position, text):
        from branespace.data_layer.oracle.database.records import insert

        insert(
            self._owner._connection,
            "personal_execution_read_arguments",
            {
                "object_id": identity,
                "request_position": request_position,
                "position": position,
                "arguments_json": text,
            },
            clob_parameters=("arguments_json",),
        )

    def _arguments(self, identity):
        from oracledb import DB_TYPE_CLOB

        def locator(cursor, metadata):
            # Keep JSON-marked CLOBs bounded; the driver must not decode them eagerly.
            if metadata.type_code == DB_TYPE_CLOB:
                return cursor.var(DB_TYPE_CLOB, arraysize=cursor.arraysize)

        with self._owner._connection.cursor() as cursor:
            cursor.outputtypehandler = locator
            cursor.execute(
                "SELECT request_position,position,arguments_json FROM personal_execution_read_arguments "
                "WHERE object_id=:1 ORDER BY request_position,position FETCH FIRST 33 ROWS ONLY",
                (identity,),
                fetch_lobs=True,
            )
            return tuple(
                dict(request_position=r, position=p, arguments_json=t.read(1, 131072))
                for r, p, t in cursor
            )

    def _routing(self):
        from branespace.data_layer.oracle.agents.profiles.routing import OracleRoutingProfileStore

        return OracleRoutingProfileStore(self._owner._connection, self._owner._transactions)
