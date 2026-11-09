"""Exact canonical source capture for selected projection persistence."""

from branespace.kernel.domain.domain_records.changes import (
    CORE_LOCAL_DOMAIN_RECORD_SOURCE_AUTHORITY_ID,
    DOMAIN_RECORD_EVENT_SOURCE,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.relevance.message_vectors import (
    MessageRasterFacet,
    MessageVectorCandidate,
)
from branespace.kernel.ports.relevance.projection_generations import ProjectionSourceTombstone
from branespace.kernel.ports.relevance.record_vectors import RecordVectorReference
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
    ProjectionStorageUnavailable,
)

from ..maintenance.contracts import (
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceMaterialIneligible,
)
from ..sources.message_images import require_message_image_material_authority


def require_material_sources_current(*, source, items, tombstones, storage):
    """Validate distinct sources once in this caller-owned snapshot.

    Facets share their source's ownership, but each live image retains its own
    artifact proof. Any live facet requires live authority: cleanup authority
    for another facet of that source cannot authorize disclosure. Nothing is
    retained across this call or the next provider/model boundary. Live material
    must also remain semantically eligible; ownership alone does not admit it.
    """
    if _require_observed_text_material(
        source=source,
        items=items,
        tombstones=tombstones,
        storage=storage,
    ):
        return
    grouped = {}
    for item, tombstone in (
        *((item, False) for item in items),
        *((item, True) for item in tombstones),
    ):
        grouped.setdefault(item["target"]["brane_id"], []).append((item, tombstone))
    if source.source_plugin_id != MESSAGE_SOURCE_PLUGIN_ID:
        storage.source.require_owned_records(tuple(grouped))
        return
    messages = {}
    for identity in grouped:
        message = storage.source.messages.get(identity)
        if message is None:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance source authority is unavailable"
            )
        messages[identity] = message
    storage.source.require_messages_material_authority(
        tuple(messages.values()),
        cleanup_only=frozenset(
            identity for identity, facets in grouped.items() if all(flag for _, flag in facets)
        ),
    )
    for identity, message in messages.items():
        for item, tombstone in grouped[identity]:
            if not tombstone:
                if message.eligible is False:
                    raise RelevanceMaterialIneligible(
                        "relevance source material is ineligible"
                    )
                if message.eligible is not True:
                    raise RelevanceHostProjectionMaintenanceUnavailable(
                        "source eligibility is unavailable"
                    )
                require_message_image_material_authority(
                    storage.source, source=message, item=item, declaration=source
                )


def text_material_request(*, source, items, tombstones, principal, history):
    """Choose only the concrete initial-history live text authority lane."""
    from branespace.kernel.ports.relevance.projection_current import ProjectionTextMaterialRequest

    if (
        source.source_plugin_id != MESSAGE_SOURCE_PLUGIN_ID
        or history.transition_event_id is not None
    ):
        return None
    identities = set()
    for item in items:
        if (
            item.get("facet", {}).get("facet_id") != "message.text"
            or "document_text" not in item
            or "document_material" in item
            or item.get("target", {}).get("authority_id") != MESSAGE_SOURCE_AUTHORITY_ID
        ):
            return None
        identities.add(item["target"]["brane_id"])
    if not 1 <= len(identities) <= 64 or any(
        item["target"]["brane_id"] not in identities for item in tombstones
    ):
        return None
    return ProjectionTextMaterialRequest(principal, tuple(sorted(identities)))


def _require_observed_text_material(*, source, items, tombstones, storage):
    current = storage.current_operation
    if current is None or current.request.material is None:
        return False
    expected = text_material_request(
        source=source,
        items=items,
        tombstones=tombstones,
        principal=storage.source.principal,
        history=storage.source.history,
    )
    if expected is None or current.request.material != expected:
        # A smaller/larger or another source batch cannot borrow these facts.
        return False
    facts = current.read().material
    if facts is None or tuple(value.message_id for value in facts) != expected.message_ids:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "relevance source authority is unavailable"
        )
    for value in facts:
        ownership = value.ownership
        if (
            value.conversation_id is None
            or ownership is None
            or ownership.resource_id != value.conversation_id
            or (ownership.principal_id, ownership.private_space_id)
            != (expected.principal.principal_id, expected.principal.private_space_id)
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "relevance source authority is unavailable"
            )
        if value.eligible is False:
            raise RelevanceMaterialIneligible("relevance source material is ineligible")
        if value.eligible is not True:
            raise RelevanceHostProjectionMaintenanceUnavailable("source eligibility is unavailable")
    return True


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
    if source.source_plugin_id != MESSAGE_SOURCE_PLUGIN_ID:
        return (), _capture_record_vector_sources(
            source=source,
            activated_records=activated_records,
            target_authority_id=target_authority_id,
            items=items,
            storage=storage,
        )
    facets = {
        item.facet_id: semantic_facet_declaration_digest(source.source_plugin_id, item)
        for item in source.semantic_facets
    }
    for item in items:
        target, facet = item["target"], item["facet"]
        if (
            target["authority_id"] != target_authority_id
            or facet["source_plugin_id"] != source.source_plugin_id
            or facets.get(facet["facet_id"]) != facet["facet_declaration_digest"]
        ):
            raise ProjectionStorageUnavailable("Selected vector material differs.")
    read = getattr(storage.source, "current_message_rows", None)
    current = (
        read(tuple(item["target"]["brane_id"] for item in items)) if callable(read) else None
    )
    messages = []
    for item in items:
        target, facet = item["target"], item["facet"]
        message = (
            storage.source.messages.get(target["brane_id"])
            if current is None else current.get(target["brane_id"])
        )
        if message is None or message.reference != target:
            raise ProjectionStorageUnavailable("Exact message source changed.")
        image_facet = None
        if "document_material" in item:
            require_message_image_material_authority(
                storage.source,
                source=message,
                item=item,
                declaration=source,
            )
            image_facet = MessageRasterFacet(
                facet["facet_id"],
                facet["facet_declaration_digest"],
                item["evidence"]["evidence_digest"],
            )
        elif "document_text" not in item or facet["facet_id"] != "message.text":
            raise ProjectionStorageUnavailable("Selected message material differs.")
        messages.append(
            MessageVectorCandidate(
                message.message_id,
                ObjectId(message.content_object_id),
                image_facet,
            )
        )
    return tuple(messages), ()


def capture_vector_tombstones(*, source, activated_records, target_authority_id, tombstones):
    """Close typed coordinates from the host's already-authorized sealed batch.

    This pure capture does not cache cleanup authority. The adapter checks the
    current source version again inside the completed operation's writer.
    """
    if len(tombstones) > 256:
        raise ProjectionStorageUnavailable("Selected tombstone batch exceeds its bound.")
    facets = {
        item.facet_id: semantic_facet_declaration_digest(source.source_plugin_id, item)
        for item in source.semantic_facets
    }
    captured = {}
    for item in tombstones:
        target, facet = item["target"], item["facet"]
        if (
            target["authority_id"] != target_authority_id
            or facet["source_plugin_id"] != source.source_plugin_id
            or facets.get(facet["facet_id"]) != facet["facet_declaration_digest"]
        ):
            raise ProjectionStorageUnavailable("Selected tombstone source differs.")
        if source.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID:
            valid = (
                target["brane_type_id"] == target["version_brane_type_id"] == "core.message"
                and target["brane_id"] == target["version_brane_id"]
            )
        else:
            valid = (
                sum(
                    value.declaration.stable_brane_type == target["brane_type_id"]
                    and value.declaration.version_brane_type == target["version_brane_type_id"]
                    and value.declaring_plugin_id == source.source_plugin_id
                    for value in activated_records
                )
                == 1
            )
        if not valid:
            raise ProjectionStorageUnavailable("Selected tombstone declaration differs.")
        value = ProjectionSourceTombstone(
            target["brane_id"],
            target["version_brane_id"],
            facet["facet_id"],
            facet["facet_declaration_digest"],
        )
        if value.key in captured and captured[value.key] != value:
            raise ProjectionStorageUnavailable("Selected tombstone versions conflict.")
        captured[value.key] = value
    return tuple(captured.values())


def _capture_record_vector_sources(
    *, source, activated_records, target_authority_id, items, storage
):
    selected = []
    for item in items:
        target, facet = item["target"], item["facet"]
        if (
            "document_text" not in item
            or target["authority_id"] != target_authority_id
            or facet["source_plugin_id"] != source.source_plugin_id
        ):
            raise ProjectionStorageUnavailable("Selected vector material differs.")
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
        selector = (
            source.source_plugin_id,
            declaration.declaration.record_type_id,
            target["brane_id"],
        )
        selected.append((selector, declaration, target, facet))
    current_rows = storage.source.current_record_rows(value[0] for value in selected)
    records = []
    for selector, declaration, target, facet in selected:
        row = current_rows[selector]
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
    return tuple(records)
