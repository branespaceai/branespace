"""Ordered fields for catalog, selection and OAuth graph reads.

The two event and relation layouts preserve existing positional row contracts.
"""

_EVENT_DETAILS = ("event_type", "actor_id", "source", "payload_json", "created_at")
EVENT_ID_FIRST = ("id", "sequence", *_EVENT_DETAILS)
EVENT_SEQUENCE_FIRST = ("sequence", "id", *_EVENT_DETAILS)
CONNECTION = (
    "connection_id",
    "display_name",
    "connection_type_id",
    "declaring_plugin_id",
    "connection_type_digest",
    "status",
    "settings_json",
    "secret_refs_json",
    "created_at",
    "updated_at",
    "disabled_at",
    "deleted_at",
)
BRANE = ("id", "brane_type", "source_event_id", "created_at")
_RELATION_IDENTITY = ("id", "relation_type", "source_event_id")
RELATION = (*_RELATION_IDENTITY, "created_at", "weight", "schema_version")
RELATION_CREATED_LAST = (*_RELATION_IDENTITY, "weight", "schema_version", "created_at")
PARTICIPANT = ("relation_id", "position", "role", "target_type", "target_id")
ADJACENCY = (
    "anchor_target_type",
    "anchor_target_id",
    "relation_type",
    "source_event_sequence",
    "relation_id",
    "peer_role",
    "peer_target_type",
    "peer_target_id",
    "relation_created_at",
    "source_event_id",
)
