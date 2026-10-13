"""Validate canonical registry-source snapshots and their existing lifecycle."""

from branespace.kernel.domain.extensions.registry_sources import (
    PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,
    PLUGIN_REGISTRY_SOURCE_DELETED_EVENT_TYPE,
    PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
    PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,
    PluginRegistrySourceDocument,
    PluginRegistrySourceRecord,
    PluginRegistrySourceStatus,
    PluginRegistrySourceValidationError,
    PluginRegistryTrustedKey,
    plugin_registry_source_event_payload,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import to_json_compatible


def record_from_registry_source_event(event: Event) -> PluginRegistrySourceRecord:
    """Decode one complete owner-authored fact, never a remote discovery claim."""
    try:
        if event.source != PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE:
            raise ValueError
        payload = to_json_compatible(event.payload)
        keys = tuple(PluginRegistryTrustedKey(**key) for key in payload["trusted_keys"])
        document = PluginRegistrySourceDocument(
            **{
                name: payload[name]
                for name in (
                    "kind",
                    "registry_id",
                    "display_name",
                    "base_url",
                    "api_base_url",
                    "protocol_version",
                    "anonymous_access",
                    "enabled",
                    "priority",
                    "allow_insecure_http",
                    "identity_digest",
                )
            },
            trusted_keys=keys,
        )
        record = PluginRegistrySourceRecord(
            **{
                name: payload[name]
                for name in (
                    "source_id",
                    "revision",
                    "status",
                    "created_at",
                    "updated_at",
                    "deleted_at",
                )
            },
            document=document,
        )
        expected = plugin_registry_source_event_payload(
            record,
            previous_revision=payload["previous_revision"],
            command_origin=payload["command_origin"],
            acquisition_fact_digest=payload.get("acquisition_fact_digest"),
        )
        if payload != to_json_compatible(expected):
            raise ValueError
        if (
            "acquisition_fact_digest" in payload
            and event.event_type != PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE
        ):
            raise ValueError
        if event.event_type == PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE:
            if (
                payload["previous_revision"] is not None
                or record.status is not PluginRegistrySourceStatus.ACTIVE
                or record.created_at != record.updated_at
            ):
                raise ValueError
        elif event.event_type == PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE:
            if (
                payload["previous_revision"] is None
                or record.status is not PluginRegistrySourceStatus.ACTIVE
            ):
                raise ValueError
        elif event.event_type == PLUGIN_REGISTRY_SOURCE_DELETED_EVENT_TYPE:
            if (
                payload["previous_revision"] is None
                or record.status is not PluginRegistrySourceStatus.DELETED
            ):
                raise ValueError
        else:
            raise ValueError
        return record
    except KeyError, TypeError, ValueError:
        raise PluginRegistrySourceValidationError(
            "Registry source canonical fact is invalid."
        ) from None


def validate_registry_source_transition(
    previous: PluginRegistrySourceRecord | None, event: Event
) -> PluginRegistrySourceRecord:
    """Apply the ADR-129 create/replace/tombstone rules to a streamed history."""
    record = record_from_registry_source_event(event)
    if previous is None:
        if event.event_type != PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE:
            raise PluginRegistrySourceValidationError("Registry source creation fact is missing.")
        return record
    if (
        previous.status is PluginRegistrySourceStatus.DELETED
        or event.event_type == PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE
        or record.source_id != previous.source_id
        or event.payload["previous_revision"] != previous.revision
        or record.revision == previous.revision
        or record.created_at != previous.created_at
        or record.updated_at < previous.updated_at
        or record.document.immutable_identity() != previous.document.immutable_identity()
        or (
            event.event_type == PLUGIN_REGISTRY_SOURCE_DELETED_EVENT_TYPE
            and record.document != previous.document
        )
        or (
            event.event_type == PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE
            and record.document == previous.document
            and "acquisition_fact_digest" not in event.payload
        )
        or ("acquisition_fact_digest" in event.payload and record.document != previous.document)
    ):
        raise PluginRegistrySourceValidationError("Registry source canonical history is invalid.")
    return record
