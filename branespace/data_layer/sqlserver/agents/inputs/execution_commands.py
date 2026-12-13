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
    return template.format(*(f"%({i})s" for i in range(1, 16)))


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
            "SELECT TOP (1025) l.request_position,b.binding_digest,b.binding_id,b.source_event_id,"
            "b.binding_position FROM personal_execution_read_bindings l JOIN "
            "captured_tool_binding_references b ON b.binding_digest=l.binding_digest WHERE "
            "l.object_id=%(1)s ORDER BY l.request_position,b.binding_digest",
            (identity,),
        )

    @staticmethod
    def _ordered(rows):
        if tuple(v["position"] for v in rows) != tuple(range(1, len(rows) + 1)):
            raise ObjectStoreIntegrityError("Captured command child order is invalid.")

    def _insert_argument(self, identity, request_position, position, text):
        self._owner._execute(
            "INSERT INTO personal_execution_read_arguments(object_id,request_position,position,"
            "arguments_json) VALUES (%(1)s,%(2)s,%(3)s,%(4)s)",
            (identity, request_position, position, text),
        )

    def _arguments(self, identity):
        return self._owner._rows(
            "SELECT TOP (33) request_position,position,LEFT(arguments_json,131072) AS "
            "arguments_json FROM personal_execution_read_arguments WHERE object_id=%(1)s ORDER BY "
            "request_position,position",
            (identity,),
        )

    def _routing(self):
        from branespace.data_layer.sqlserver.agents.profiles.routing import (
            SQLServerRoutingProfileStore,
        )

        return SQLServerRoutingProfileStore(self._owner._connection, self._owner._transactions)
