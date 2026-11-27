"""Set acquisition of exact current schedule definitions and captured native fields."""

from branespace.data_layer.common.agent_custody.scheduling.command_profiles import CommandProfiles
from branespace.data_layer.common.agent_custody.scheduling.command_rows import CommandRows
from branespace.data_layer.common.agent_custody.scheduling.command_values import (
    controlled_value,
    ordinary_value,
)
from branespace.kernel.domain.agents.scheduling.definitions import ScheduleMetadata
from branespace.kernel.domain.agents.scheduling.records import (
    MAX_SCHEDULES,
    SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
    ScheduleConflict,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId, StoredObject


def read_definitions(reader, definitions):
    """No authority cache: every fact belongs to the reader's coherent observation."""
    if len(definitions) > MAX_SCHEDULES:
        raise ScheduleConflict("Schedule definitions exceed the collection bound.")
    if not definitions:
        return {}
    columns = "t.definition_id,t.schedule_id,t.content_object_id,o.size_bytes,c.command_kind,"
    columns += ",".join(
        "m." + name for name in ScheduleMetadata.__dataclass_fields__ if name != "family"
    )
    headers = {
        row["definition_id"]: row
        for row in reader.selected(
            "scheduled_task_definitions",
            "definition_id",
            definitions,
            columns=columns,
            joins=f"JOIN {reader.table('structured_content_references')} r ON r.brane_id=t.schedule_id "
            "AND r.object_id=t.content_object_id "
            f"JOIN {reader.table('structured_content_objects')} o ON o.object_id=r.object_id "
            f"JOIN {reader.table('scheduled_definition_metadata')} m ON m.object_id=t.content_object_id "
            f"JOIN {reader.table('personal_command_kinds')} c ON c.object_id=t.content_object_id",
            extra=" AND r.schema_id=" + reader.bind("schema"),
            parameters={"schema": SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID},
        )
    }
    if set(headers) != set(definitions):
        raise ScheduleConflict("Schedule definition fields or reference are unavailable.")
    kinds = {}
    for key, row in headers.items():
        if any(
            row[name] != definitions[key][name] for name in ("schedule_id", "content_object_id")
        ):
            raise ScheduleConflict("Schedule definition coordinate differs from canonical facts.")
        stored = StoredObject(ObjectId(row["content_object_id"]), row["size_bytes"])
        if stored.size_bytes > 65_536:
            raise ScheduleConflict("Scheduled instructions exceed their read bound.")
        kinds[row["content_object_id"]] = row["command_kind"]
    rows = CommandRows(reader, kinds)
    profiles = CommandProfiles(reader, rows.ordinary, rows.tools, rows.routers, rows.bindings)
    commands = {
        identity: ordinary_value(identity, rows, profiles)
        if kind in {"ordinary", "ordinary_text"}
        else controlled_value(identity, rows, profiles)
        for identity, kind in kinds.items()
    }
    values = {}
    for key, header in headers.items():
        fields = {
            name: header[name] for name in ScheduleMetadata.__dataclass_fields__ if name != "family"
        }
        fields["once_at"] = fields["once_at"] or ""
        fields["family"] = (
            "ordinary" if header["command_kind"] == "ordinary_text" else header["command_kind"]
        )
        metadata = ScheduleMetadata(**fields)
        command = commands[header["content_object_id"]]
        value = metadata.payload(command["submission"])
        raw = canonical_json_bytes(value)
        if (
            command["family"] != metadata.family
            or "surface" in command
            or len(raw) != header["size_bytes"]
            or ObjectId.from_bytes(raw).value != header["content_object_id"]
        ):
            raise ScheduleConflict("Schedule fields differ from captured intent.")
        values[key] = value
    return values
