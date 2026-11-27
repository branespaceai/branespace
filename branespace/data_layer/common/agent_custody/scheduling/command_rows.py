"""Bounded native field sets for captured schedule execution commands."""

from branespace.kernel.domain.agents.sessions.session_turns import MAX_CONTEXTUAL_ARTIFACTS
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError


def grouped(reader, table, identities, *, columns="t.*", joins="", bound=1, order=None):
    result = {identity: [] for identity in identities}
    for row in reader.selected(
        table,
        "object_id",
        identities,
        columns=columns,
        joins=joins,
        per_identity=bound,
        order=order or "t.object_id",
    ):
        identity = row.pop("object_id")
        rows = result[identity]
        if len(rows) >= bound:
            raise ObjectStoreIntegrityError("Captured command children exceed their bound.")
        rows.append(row)
    return result


def single(reader, table, identities):
    return {
        identity: rows[0] for identity, rows in grouped(reader, table, identities).items() if rows
    }


def text_slice(reader, column, bound):
    name = "SUBSTRING" if reader.engine == "sqlserver" else "SUBSTR"
    return f"{name}({column},1,{bound})"


class CommandRows:
    def __init__(self, reader, kinds):
        self.kinds = kinds
        ordinary = {key for key, kind in kinds.items() if kind in {"ordinary", "ordinary_text"}}
        tools = {key for key, kind in kinds.items() if kind == "function_tools"}
        routers = {key for key, kind in kinds.items() if kind == "routing"}
        controlled = tools | routers
        self.ordinary = single(reader, "personal_ordinary_commands", ordinary)
        self.tools = single(reader, "personal_tool_commands", tools)
        self.routers = single(reader, "personal_router_commands", routers)
        self.controls = single(reader, "personal_execution_controls", controlled)
        if (
            set(self.ordinary) != ordinary
            or set(self.tools) != tools
            or set(self.routers) != routers
            or set(self.controls) != controlled
            or ordinary | controlled != set(kinds)
        ):
            raise ObjectStoreIntegrityError("Captured command selection is unavailable.")
        self.texts = grouped(
            reader,
            "personal_command_text_blocks",
            kinds,
            columns="t.object_id,t.position,"
            + text_slice(reader, "t.block_text", 16_384)
            + " AS block_text",
            bound=32,
            order="t.object_id,t.position",
        )
        if reader.engine == "oracle":
            for rows in self.texts.values():
                for row in rows:
                    if row["block_text"] is None:
                        row["block_text"] = ""
        self.attachments = grouped(
            reader,
            "personal_command_attachments",
            kinds,
            columns="t.object_id,t.position,v.artifact_id,t.artifact_version_id,v.content_object_id,"
            "t.display_name,t.media_type,o.size_bytes",
            joins=f"JOIN {reader.table('captured_artifact_versions')} v ON v.artifact_version_id=t.artifact_version_id "
            f"JOIN {reader.table('captured_file_objects')} o ON o.object_id=v.content_object_id",
            bound=MAX_CONTEXTUAL_ARTIFACTS,
            order="t.object_id,t.position",
        )
        self.limits = single(reader, "personal_command_run_defaults", ordinary)
        self.ordinary_operators = grouped(
            reader,
            "personal_command_response_operators",
            set(self.limits),
            bound=32,
            order="t.object_id,t.position",
        )
        self.requests = grouped(
            reader,
            "personal_execution_read_requests",
            controlled,
            bound=32,
            order="t.object_id,t.position",
        )
        self.arguments = grouped(
            reader,
            "personal_execution_read_arguments",
            controlled,
            columns="t.object_id,t.request_position,t.position,"
            + text_slice(reader, "t.arguments_json", 131_072)
            + " AS arguments_json",
            bound=32,
            order="t.object_id,t.request_position,t.position",
        )
        self.bindings = grouped(
            reader,
            "personal_execution_read_bindings",
            controlled,
            columns="t.object_id,t.request_position,b.binding_digest,b.binding_id,b.source_event_id,b.binding_position",
            joins=f"JOIN {reader.table('captured_tool_binding_references')} b ON b.binding_digest=t.binding_digest",
            bound=1024,
            order="t.object_id,t.request_position,b.binding_digest",
        )
        self.controlled_operators = grouped(
            reader,
            "personal_execution_response_operators",
            controlled,
            bound=32,
            order="t.object_id,t.position",
        )
