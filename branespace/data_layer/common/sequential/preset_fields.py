"""Ordered storage fields for sequential saved profile documents."""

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


def binding_mismatch(row, child, binding):
    return (
        child["preset_revision"] != row["revision"]
        or child["preset_family"] != row["family"]
        or child["binding_digest"] != binding.digest
        or any(
            child[key] != binding.payload[key] for key in ("ordinal", "binding_id", "source_class")
        )
    )
