"""Exact routing profile projections inside the adapter's selected transaction."""

from branespace.kernel.domain.agents.presets.routing_presets import (
    ROUTING_PROFILE_EVENT_PREFIX,
    ROUTING_PROFILE_EVENT_SOURCE,
    ROUTING_PROFILE_FAMILY,
    RoutingProfileCandidate,
    RoutingProfileDocument,
    RoutingProfileRecord,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

SCALARS = (
    "profile_id",
    "revision",
    "status",
    "created_at",
    "updated_at",
    "deleted_at",
    "display_name",
    "router_provider_id",
    "router_plugin_id",
    "router_manifest_digest",
    "router_runtime_artifact_revision",
    "router_settings_revision",
    "compaction_provider_id",
    "compaction_provider_plugin_id",
    "context_strategy",
    "recent_context_tokens",
    "preparation_timeout_seconds",
    "source_event_id",
)


def read_candidates(store, rows):
    if not 1 <= len(rows) <= 32 or [v["position"] for v in rows] != list(range(1, len(rows) + 1)):
        raise ObjectStoreIntegrityError("Routing candidate order is invalid.")
    return tuple(
        RoutingProfileCandidate(
            row["alias"],
            *store._destination(
                model_revision=row["model_revision"],
                sequential_revision=row["sequential_revision"],
            ),
            row["description"] or "",
        )
        for row in rows
    )


def witnessed_record(store, root, candidates, fallback):
    document = RoutingProfileDocument(
        **{
            name: root[name]
            for name in RoutingProfileDocument.__dataclass_fields__
            if name not in {"candidates", "fallback_alias"}
        },
        candidates=candidates,
        fallback_alias=None if fallback is None else fallback["alias"],
    )
    record = RoutingProfileRecord(
        **{
            name: root[name]
            for name in RoutingProfileRecord.__dataclass_fields__
            if name != "document"
        },
        document=document,
    )
    event = store._models._events.get_event(root["source_event_id"])
    payload = {} if event is None else to_json_compatible(event.payload)
    if (
        event is None
        or event.source != ROUTING_PROFILE_EVENT_SOURCE
        or event.event_type
        not in {ROUTING_PROFILE_EVENT_PREFIX + kind for kind in ("created", "replaced", "deleted")}
        or set(payload) != {"family", "profile_id", "previous_revision", "command_origin", "record"}
        or payload["family"] != ROUTING_PROFILE_FAMILY
        or payload["profile_id"] != record.profile_id
        or payload["record"] != record.payload
    ):
        raise ObjectStoreIntegrityError("Routing projection differs from its canonical witness.")
    return record
