"""Saved owner inventory and explicit selected-plugin dependency edges."""

from contextlib import closing

from branespace.data_layer.sqlite.agents.composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.agents.routing_presets.store import SQLiteRoutingProfileStore
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.extensions.plugin_settings.store import SQLitePluginSettingsStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)


def read_inventory(path, plugin_ids):
    profiles, routers = [], []
    with closing(connect_readonly_database(path)) as db, sqlite_read_snapshot(db):
        settings_store = SQLitePluginSettingsStore(db)
        settings = {
            key: value
            for key in plugin_ids
            if (value := settings_store.get(plugin_id=key)) is not None
        }
        for kind, family, store in (
            (
                "basic_profile",
                AGENT_RUN_COMPOSITION_PRESET_FAMILY,
                SQLiteAgentRunCompositionPresetStore(db),
            ),
            (
                "agent_profile",
                SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
                SQLiteSequentialAgentRunCompositionPresetStore(db),
            ),
        ):
            after = None
            while True:
                page = store.list_records(
                    limit=100,
                    after_preset_id=after,
                    include_deleted=False,
                    **({"function_tools_only": True} if kind == "agent_profile" else {}),
                )
                profiles.extend((kind, family, record) for record in page)
                if len(page) < 100:
                    break
                after = page[-1].preset_id
        after = None
        store = SQLiteRoutingProfileStore(db)
        while True:
            page = store.list_records(limit=100, after_profile_id=after)
            routers.extend(page)
            if len(page) < 100:
                break
            after = page[-1].profile_id
    return settings, tuple(profiles), tuple(routers)


def profile_dependencies(record):
    doc = record.document
    values = {doc.agent_provider_plugin_id, doc.model_provider_plugin_id}
    for name in (
        "memory_plugin_id",
        "image_generation_provider_plugin_id",
        "web_search_provider_plugin_id",
    ):
        value = getattr(doc, name, None)
        if value is not None:
            values.add(value)
    bindings = getattr(doc, "function_tool_bindings", None)
    if bindings is not None:
        for binding in bindings.bindings:
            values.update(
                (
                    binding.payload["provider_plugin_id"],
                    binding.payload["contract_steward_plugin_id"],
                )
            )
    return values


def expand_dependencies(values, settings_edges):
    result = set(values)
    pending = list(values)
    while pending:
        for dependency in settings_edges.get(pending.pop(), ()):
            if dependency not in result:
                result.add(dependency)
                pending.append(dependency)
    return result
