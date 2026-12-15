"""Non-authorizing editor comparisons over already validated saved bindings.

These projections preserve a user's selection across expiring options, without
equating another account or silently accepting a changed tool definition. They
are never accepted as save selectors, grants, or invocation authority.
"""

from collections.abc import Mapping
from contextlib import nullcontext
from typing import Any

from branespace.app.services.governance.connections.lifecycle.storage import connection_storage
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest

_IDENTITY_FIELDS = (
    "source_class",
    "source_id",
    "provider_id",
    "provider_plugin_id",
    "projection_id",
    "remote_tool_id",
    "connection_binding_digest",
)
_TRANSIENT_FIELDS = frozenset(
    {
        "binding_id",
        "ordinal",
        # The definition digest includes the ordinal-derived tool alias. Its
        # actual name, description and argument schema remain in the comparison.
        "definition_digest",
        "tool_options_snapshot_id",
        "remote_client_options_snapshot_id",
        "observed_catalog_revision",
        "observed_catalog_digest",
    }
)


def tool_selection_metadata(binding: Mapping[str, Any], *, include_renewal=True) -> dict[str, str]:
    reviewed = {key: value for key, value in binding.items() if key not in _TRANSIENT_FIELDS}
    scope = {
        key: value
        for key, value in reviewed.items()
        if key not in ("model_tool_compatibility_digest", "model_options_observation_digest")
    }
    metadata = {
        "selection_key": tool_value_digest(
            "agent.tool.editor_selection.v1",
            {key: binding[key] for key in _IDENTITY_FIELDS},
        ),
        "review_digest": tool_value_digest("agent.tool.editor_review.v1", reviewed),
        "tool_scope_digest": tool_value_digest("agent.tool.editor_tool_scope.v1", scope),
    }
    if include_renewal and binding["source_class"] == "remote_mcp":
        # The Shell compares the visible description separately. Its derived
        # definition digest also includes it. Keep the tool ID, name, argument
        # schema, recipient and effective policy pinned independently.
        separate = {
            "activated_manifest_digest",
            "runtime_artifact_revision",
            "remote_client_binding_digest",
            "agent_tool_policy_digest",
            "public_description",
            "observed_remote_definition_digest",
        }
        metadata["gateway_renewal_digest"] = tool_value_digest(
            "agent.tool.editor_gateway_renewal.v1",
            {key: value for key, value in scope.items() if key not in separate},
        )
    return metadata


def saved_tool_connection_ids(
    *, home, bindings, storage_provider, storage_session=None
) -> dict[str, str]:
    """Project exact historical targets without making saved intent depend on readiness.

    A changed/expired catalog must not hide the Profile that needs repair. An
    unavailable historical coordinate stays absent; it is never guessed from
    the source's current account or used as authority for a catalog request.
    """
    selected = tuple(item for item in bindings if item["source_class"] == "remote_mcp")
    if not selected:
        return {}
    provider = connection_storage(storage_provider)
    with (
        (
            provider.session(readonly=True)
            if storage_session is None
            else nullcontext(storage_session)
        ) as session,
        session.read_snapshot() if storage_session is None else nullcontext(),
    ):
        session.require_coherent_read()
        catalogs = historical_tool_catalogs(session.catalog_operations, selected)
        return {key: record.payload["connection_id"] for key, record in catalogs.items()}


def historical_tool_catalogs(store, selected):
    """Resolve the original read receipts once per observation, without live discovery."""
    catalogs, observations = {}, {}
    try:
        for binding in selected:
            revision = binding["observed_catalog_revision"]
            if revision not in observations:
                try:
                    observations[revision] = store.historical_observation_at(revision)
                except Exception:
                    observations[revision] = None
            observation = observations[revision]
            if observation is None:
                continue
            record = observation.record.payload
            scope = record["authority_scope"]
            expected = {
                "source_id": scope["remote_source_id"],
                "remote_source_binding_digest": scope["remote_source_binding_digest"],
                "remote_client_binding_digest": scope["remote_client_binding_digest"],
                "connection_binding_digest": scope["connection_binding_digest"],
                "observed_catalog_digest": observation.terminal_fact["catalog_digest"],
            }
            if all(binding[key] == value for key, value in expected.items()):
                catalogs[binding["binding_id"]] = observation.record
    except Exception:
        # Inspection remains available even when a catalog's historical journal
        # cannot be recovered. Refresh/preparation must reject the missing target.
        return {}
    return catalogs
