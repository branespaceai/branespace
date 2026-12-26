"""Ordered storage fields for saved presets."""

COMMON_DOCUMENT_COLUMNS = (
    "display_name",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "model_provider_id",
    "model_provider_plugin_id",
    "model_id",
    "compaction_provider_id",
    "compaction_provider_plugin_id",
    "memory_mode",
    "memory_plugin_id",
    "memory_recall_provider_id",
    "memory_observe_provider_id",
    "memory_scope_id",
)
TOOL_SELECTION_COLUMNS = (
    "image_generation_provider_id",
    "image_generation_provider_plugin_id",
    "image_generation_model_id",
    "web_search_provider_id",
    "web_search_provider_plugin_id",
    "web_search_model_id",
)
DOCUMENT_COLUMNS = (
    "family",
    *COMMON_DOCUMENT_COLUMNS,
    "computer_resource_reference",
    "computer_selection_id",
    *TOOL_SELECTION_COLUMNS,
    "function_tool_binding_set_digest",
    "function_tool_execution_profile",
)


def document_arguments(row, document_fields):
    return {
        field.name: row[field.name]
        for field in document_fields
        if field.name
        not in {"computer_selection_id", "function_tool_bindings", "execution_profile"}
    }


def preset_metadata(row):
    return {
        name: row[name]
        for name in ("preset_id", "revision", "status", "created_at", "updated_at", "deleted_at")
    }


def preset_record(row, constructor, values, record_type):
    return record_type(
        preset_id=row["preset_id"],
        document=constructor(**values),
        revision=row["revision"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        deleted_at=row["deleted_at"],
    )


def binding_mismatch(row, child, binding):
    return (
        child["preset_revision"] != row["revision"]
        or child["preset_family"] != row["family"]
        or child["binding_digest"] != binding.digest
        or any(
            child[key] != binding.payload[key] for key in ("ordinal", "binding_id", "source_class")
        )
    )


def preset_parameters(preset_id, revision, timestamp):
    return {"preset_id": preset_id, "revision": revision, "timestamp": timestamp}


def creation_parameters(document_values, record):
    return document_values | {
        "preset_id": record.preset_id,
        "revision": record.revision,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def replacement_parameters(document_values, record, current):
    return document_values | {
        "revision": record.revision,
        "updated_at": record.updated_at,
        "preset_id": record.preset_id,
        "previous_revision": current.revision,
    }


def deletion_parameters(record, current):
    return {
        "revision": record.revision,
        "timestamp": record.updated_at,
        "preset_id": record.preset_id,
        "previous_revision": current.revision,
    }


def default_parameters(value):
    return {
        "preset_id": value.preset_id,
        "preset_revision": value.preset_revision,
        "set_at": value.set_at,
    }
