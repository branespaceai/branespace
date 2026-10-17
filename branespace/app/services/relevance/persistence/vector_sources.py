"""Exact canonical source capture for selected projection persistence."""

from branespace.kernel.domain.domain_records.changes import (
    CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID,
    DOMAIN_RECORD_EVENT_SOURCE,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.message_vectors import MessageVectorCandidate
from branespace.kernel.ports.relevance.record_vectors import RecordVectorReference
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
    ProjectionStorageUnavailable,
)


def projection_source_kind(payload):
    coordinate = payload["source_authority_id"], payload["source_corpus_id"]
    if coordinate == (CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID, DOMAIN_RECORD_EVENT_SOURCE):
        return "record"
    if (
        coordinate == (MESSAGE_SOURCE_AUTHORITY_ID, MESSAGE_SOURCE_CORPUS_ID)
        and payload["source_plugin_id"] == MESSAGE_SOURCE_PLUGIN_ID
    ):
        return "message"
    raise ProjectionStorageUnavailable("Selected projection source is unsupported.")


def capture_vector_sources(*, source, activated_records, target_authority_id, items, storage):
    messages, records = [], []
    for item in items:
        target, facet = item["target"], item["facet"]
        if (
            "document_text" not in item
            or target["authority_id"] != target_authority_id
            or facet["source_plugin_id"] != source.source_plugin_id
        ):
            raise ProjectionStorageUnavailable("Selected vector material differs.")
        if source.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID:
            message = storage.source.messages.get(target["brane_id"])
            if (
                facet["facet_id"] != "message.text"
                or message is None
                or message.reference != target
            ):
                raise ProjectionStorageUnavailable("Exact message source changed.")
            messages.append(
                MessageVectorCandidate(message.message_id, ObjectId(message.content_object_id))
            )
            continue
        declarations = tuple(
            value
            for value in activated_records
            if (
                value.declaration.stable_brane_type == target["brane_type_id"]
                and value.declaration.version_brane_type == target["version_brane_type_id"]
                and value.declaring_plugin_id == source.source_plugin_id
            )
        )
        if len(declarations) != 1:
            raise ProjectionStorageUnavailable("Exact record declaration is unavailable.")
        declaration = declarations[0]
        row = storage.source.domain_records.get(
            declaring_plugin_id=source.source_plugin_id,
            record_type_id=declaration.declaration.record_type_id,
            record_id=target["brane_id"],
        )
        if (
            row is None
            or row.lifecycle_state != "active"
            or row.current_version_brane_id != target["version_brane_id"]
            or row.declaration_digest != declaration.declaration_digest
        ):
            raise ProjectionStorageUnavailable("Exact current record source changed.")
        records.append(
            RecordVectorReference(
                row.record_id,
                row.current_version_brane_id,
                ObjectId(row.content_object_id),
                facet["facet_id"],
                facet["facet_declaration_digest"],
            )
        )
    return tuple(messages), tuple(records)
