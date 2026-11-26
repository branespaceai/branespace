"""Bounded canonical domain-record materialization for host projections."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from contextlib import ExitStack, nullcontext
from pathlib import Path
from typing import Any

from branespace.app.services.agents.conversations.messages.content import (
    MessageContentReader,
    message_content_batch,
)
from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.domain_records.dtos import DomainRecordRelevanceSource
from branespace.app.services.extensions.domain_records.queries import (
    DomainRecordQueryUnavailable,
    read_domain_record_relevance_source,
)
from branespace.app.services.models.provider_options.embedding_metadata import (
    supports_image_documents,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.domain_records.changes import (
    MAX_RELEVANCE_DOMAIN_RECORD_CHANGES,
    DomainRecordRelevanceChange,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    SemanticFacetDeclaration,
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.models.model_embedding_multimodal import (
    MODEL_EMBED_MULTIMODAL_MAX_INPUT_COUNT,
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_AREA_PIXELS,
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_BYTES,
)
from branespace.kernel.domain.relevance.message_source import (
    MAX_MESSAGE_SOURCE_PAGE,
    MessageRelevanceChange,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.substrate.message_content import message_content_payload_from_bytes
from branespace.kernel.domain.substrate.objects import ObjectId

from ..persistence.projections import projection_storage_snapshot
from ..sources.canonical import canonical_source_corpus_revision, is_message_source
from ..sources.materialization import (
    RelevanceMaterializationState,
    materialize_domain_record_text_facet,
)
from ..sources.message_images import generated_image_position, read_message_image
from .contracts import (
    MAX_RELEVANCE_HOST_PROJECTION_BATCH_ITEMS,
    MAX_RELEVANCE_HOST_PROJECTION_BATCH_TOMBSTONES,
    MAX_RELEVANCE_HOST_PROJECTION_BATCH_UTF8_BYTES,
    MAX_RELEVANCE_HOST_PROJECTION_LINEAGE_LINKS,
    RELEVANCE_HOST_PROJECTION_BATCH_DIGEST_PROTOCOL,
    PreparedRelevanceHostProjection,
    RelevanceHostProjectionBatch,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionRouteDrifted,
    RelevanceHostProjectionSourceAdvanced,
    _canonical_digest,
    _is_digest,
)

MAX_RELEVANCE_HOST_PROJECTION_ITEM_CHARACTERS = 32_768

_EVENT_FIELDS = frozenset(
    {
        "schema_version",
        "declaring_plugin_id",
        "record_type_id",
        "declaration_digest",
        "action_id",
        "record_id",
        "revision",
        "version_brane_id",
        "content_object_id",
    }
)


def prepare_with_relevance_host_projection_batch(owner, *, record):
    """Consume a warm text plan in its existing host-only observation.

    A ranking miss or native preparation keeps the ordinary later capture.
    The captured batch is returned only after fresh source/grant confirmation.
    """
    batch = captured_revision = None

    def capture(storage, prepared):
        nonlocal batch, captured_revision
        if (
            prepared.source_coordinate.corpus_revision != record.checkpoint.target_corpus_revision
            or not is_message_source(prepared.source)
            or supports_image_documents(
                prepared.provider_plan.document_embedding_child.binding.vector_space
            )
        ):
            return
        owner._planner.require_supported_facets(prepared)
        changes = _read_batch_changes(owner, record, prepared, storage)
        batch = materialize_relevance_host_projection_batch(
            **_batch_arguments(owner, record, prepared),
            changes=changes,
            require_current=storage.source._require_current,
            selected_storage=storage,
        )
        captured_revision = prepared.source_coordinate.corpus_revision

    def confirm(authority, *, storage=None):
        if storage is not None or captured_revision is None:
            return owner._require_authorization(authority, storage=storage)
        with owner._read_storage() as selected:
            observed = owner._require_authorization(authority, storage=selected)
            if (
                canonical_source_corpus_revision(record, storage=selected.source)
                != captured_revision
            ):
                raise RelevanceHostProjectionSourceAdvanced(
                    "source corpus advanced before batch release"
                )
            return observed

    prepared = owner._planner.prepare_for_record(
        record,
        require_maintenance_authorization=confirm,
        consume_prepared=capture,
    )
    return prepared, batch


def build_relevance_host_projection_batch(owner, *, record, prepared):
    """Own the batch's host inputs, then recheck authority before releasing them.

    A text batch shares one immutable observation for its grant, change feed,
    ownership and content. No provider or file decoder runs in that observation.
    Images and plugin records keep their independent materialization boundaries.
    """

    def require_current():
        owner._require_authorization(prepared.maintenance_authority_scope)

    message_source = is_message_source(prepared.source)
    share_text = message_source and not supports_image_documents(
        prepared.provider_plan.document_embedding_child.binding.vector_space
    )
    arguments = _batch_arguments(owner, record, prepared)
    with owner._read_storage() as storage:
        changes = _read_batch_changes(owner, record, prepared, storage)
        if share_text:
            batch = materialize_relevance_host_projection_batch(
                **arguments,
                changes=changes,
                require_current=storage.source._require_current,
                selected_storage=storage,
            )
    # Read phases freeze permissions too; their storage confirmation does not
    # establish that a concurrent revocation has not committed meanwhile.
    require_current()
    if not message_source:
        return _materialize_core_record_batch(
            owner, record=record, prepared=prepared, changes=changes
        )
    if share_text:
        return batch
    return materialize_relevance_host_projection_batch(
        **arguments, changes=changes, require_current=require_current
    )


def build_revalidated_relevance_host_projection_batch(owner, *, record, prepared):
    """Capture text inputs in the existing final host-plan observation.

    The planner still closes that observation and independently confirms its
    authority before invoking a provider. Other materializers keep their own
    callback and file-decoder boundaries.
    """
    text_only = is_message_source(prepared.source) and not supports_image_documents(
        prepared.provider_plan.document_embedding_child.binding.vector_space
    )
    batch = None if text_only else owner._build_batch(record=record, prepared=prepared)
    captured_revision, capture_number, confirmed_capture = None, 0, 0

    def capture(storage, authorization):
        nonlocal batch, captured_revision, capture_number
        captured_revision = authorization.source_coordinate.corpus_revision
        capture_number += 1
        changes = _read_batch_changes(owner, record, prepared, storage)
        batch = materialize_relevance_host_projection_batch(
            **_batch_arguments(owner, record, prepared),
            changes=changes,
            require_current=storage.source._require_current,
            selected_storage=storage,
        )

    def confirm_inputs(authority, *, storage=None):
        nonlocal confirmed_capture
        if storage is not None:
            return owner._require_authorization(authority, storage=storage)
        with owner._read_storage() as selected:
            observed = owner._require_authorization(authority, storage=selected)
            if (
                captured_revision is not None
                and canonical_source_corpus_revision(record, storage=selected.source)
                != captured_revision
            ):
                raise RelevanceHostProjectionSourceAdvanced(
                    "source corpus advanced before batch release"
                )
        confirmed_capture = capture_number
        return observed

    current = owner._planner.revalidate_prepared(
        record=record,
        prepared=prepared,
        require_maintenance_authorization=(
            confirm_inputs if text_only else owner._require_authorization
        ),
        **({"require_current_facts": capture} if text_only else {}),
    )
    # Cold provider planning can require a second host capture after its
    # callback. That final capture needs its own fresh release check too.
    if text_only and confirmed_capture != capture_number:
        confirm_inputs(prepared.maintenance_authority_scope)
    if batch is None:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "Projection batch observation is missing"
        )
    return current, batch


def _materialize_core_record_batch(owner, *, record, prepared, changes):
    """One original Core snapshot for all DB-only record material, then fresh release proof."""
    from branespace.app.services.extensions.domain_records.authority import (
        core_local_record_storage_scope,
    )
    from branespace.app.services.extensions.domain_records.semantic_snapshots import (
        _read_relevance_sources_in_snapshot,
    )

    with core_local_record_storage_scope(owner._app_home, owner._record_storage) as retained:
        provider, history, principal = retained.provider, retained.history, retained.principal
        if provider is not owner._storage.provider or history != owner._storage.history:
            raise RelevanceHostProjectionMaintenanceUnavailable("Record material owner differs.")
        with retained.snapshot() as session:
            # This actual session is yielded here by the retained record owner.
            # Only fixed host DB participants join it; no provider/file callback runs.
            selected = owner._storage.bind_session(session)
            owner._require_authorization(prepared.maintenance_authority_scope, storage=selected)
            coordinates = []
            for change in changes:
                payload = _event_payload(change)
                if payload["declaring_plugin_id"] == prepared.source.source_plugin_id:
                    coordinates.append(
                        (
                            payload["declaring_plugin_id"],
                            payload["record_type_id"],
                            payload["record_id"],
                        )
                    )
            sources, captured_revision = _read_relevance_sources_in_snapshot(
                session,
                app_home=owner._app_home,
                source_roots=owner._plugin_source_roots,
                records=prepared.activated_records,
                selectors=tuple(dict.fromkeys(coordinates)),
                principal=principal,
            )
            batch = materialize_relevance_host_projection_batch(
                **_batch_arguments(owner, record, prepared),
                changes=changes,
                require_current=selected.source._require_current,
                record_sources=sources,
            )
        if (
            retained is not owner._record_storage
            or retained.provider is not provider
            or retained.history != history
            or retained.principal != principal
            or owner._storage.provider is not provider
            or owner._storage.history != history
        ):
            raise RelevanceHostProjectionMaintenanceUnavailable("Record material owner changed.")
    with owner._read_storage() as selected:
        owner._require_authorization(prepared.maintenance_authority_scope, storage=selected)
        if canonical_source_corpus_revision(record, storage=selected.source) != captured_revision:
            raise RelevanceHostProjectionSourceAdvanced(
                "Record corpus advanced before batch release."
            )
    return batch


def _batch_arguments(owner, record, prepared):
    return dict(
        app_home=owner._app_home,
        plugin_source_roots=owner._plugin_source_roots,
        prepared=prepared,
        target_generation_digest=record.target_generation_digest,
        record_storage=owner._record_storage,
        source_storage=owner._storage,
    )


def _read_batch_changes(owner, record, prepared, storage):
    owner._require_authorization(prepared.maintenance_authority_scope, storage=storage)
    message_source = is_message_source(prepared.source)
    source = storage.source.messages if message_source else storage.source.record_changes
    changes = source.list_changes(
        after_revision=record.checkpoint.indexed_through_revision,
        through_revision=record.checkpoint.target_corpus_revision,
        limit=MAX_RELEVANCE_DOMAIN_RECORD_CHANGES,
    )
    if message_source:
        storage.source.require_messages_material_authority(
            tuple(change.source for change in changes),
            cleanup_only=frozenset(
                change.source.message_id for change in changes if not change.source.eligible
            ),
        )
    else:
        identities = tuple(
            dict.fromkeys(
                change.event.payload.get("record_id")
                for change in changes
                if change.event.payload.get("declaring_plugin_id")
                == prepared.source.source_plugin_id
            )
        )
        storage.source.require_owned_records(identities)
    return changes


def materialize_relevance_host_projection_batch(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    prepared: PreparedRelevanceHostProjection,
    changes: tuple[DomainRecordRelevanceChange | MessageRelevanceChange, ...],
    target_generation_digest: str,
    require_current: Callable[[], None],
    record_storage=None,
    source_storage=None,
    selected_storage=None,
    record_sources=None,
) -> RelevanceHostProjectionBatch:
    """Materialize complete mutation/facet units without splitting a record event."""

    if (
        type(prepared) is not PreparedRelevanceHostProjection
        or type(changes) is not tuple
        or not changes
        or not all(
            type(item)
            is (
                MessageRelevanceChange
                if is_message_source(prepared.source)
                else DomainRecordRelevanceChange
            )
            for item in changes
        )
        or not _is_digest(target_generation_digest)
    ):
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "relevance projection batch inputs are unavailable"
        )
    home = resolve_home(app_home)
    roots = tuple(Path(root).expanduser().resolve() for root in plugin_source_roots)
    multimodal = supports_image_documents(
        prepared.provider_plan.document_embedding_child.binding.vector_space
    )
    if selected_storage is not None and (not is_message_source(prepared.source) or multimodal):
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "Only text message materialization can share the source observation"
        )
    max_items = (
        MODEL_EMBED_MULTIMODAL_MAX_INPUT_COUNT
        if multimodal
        else MAX_RELEVANCE_HOST_PROJECTION_BATCH_ITEMS
    )
    max_bytes = MAX_RELEVANCE_HOST_PROJECTION_BATCH_UTF8_BYTES
    expected = changes[0].corpus_revision
    items: list[Mapping[str, Any]] = []
    tombstones: list[Mapping[str, Any]] = []
    aggregate_bytes = 0
    aggregate_raster_bytes = aggregate_pixels = 0
    through_revision = expected - 1
    # Text-only batches keep one coherent database snapshot. Image decoding
    # retains the separate before/after file-custody checks outside that snapshot.
    message_snapshot = (
        (
            nullcontext(selected_storage)
            if selected_storage is not None
            else projection_storage_snapshot(storage=source_storage)
        )
        if is_message_source(prepared.source) and not multimodal
        else nullcontext()
    )
    with message_snapshot as snapshot, ExitStack() as content_lifetime:
        message_sources = None
        message_content_store = None
        if snapshot is not None:
            require_current()
            message_sources = _text_message_sources(snapshot.source, changes)
            if message_sources is not None:
                selectors = tuple(
                    (change.source.message_id, change.source.content_object_id)
                    for change in changes
                    if change.source.eligible
                    and change.source.changed_event_sequence <= change.event_sequence
                )
                message_content_store = content_lifetime.enter_context(
                    message_content_batch(
                        snapshot.source.session.structured_content,
                        selectors,
                    )
                )
        for change in changes:
            require_current()
            if change.corpus_revision != expected:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "relevance change feed is not contiguous"
                )
            expected += 1
            event_items, event_tombstones, event_bytes = _materialize_change(
                app_home=home,
                plugin_source_roots=roots,
                prepared=prepared,
                change=change,
                require_current=require_current,
                record_storage=record_storage,
                record_sources=record_sources,
                source_storage=source_storage,
                message_storage=None if snapshot is None else snapshot.source,
                message_sources=message_sources,
                message_content_store=message_content_store,
            )
            rasters = [
                item["document_material"] for item in event_items if "document_material" in item
            ]
            raster_bytes = sum(block["size_bytes"] for block in rasters)
            pixels = sum(block["width_pixels"] * block["height_pixels"] for block in rasters)
            exceeds = (
                len(items) + len(event_items) > max_items
                or len(tombstones) + len(event_tombstones)
                > MAX_RELEVANCE_HOST_PROJECTION_BATCH_TOMBSTONES
                or aggregate_bytes + event_bytes > max_bytes
                or aggregate_raster_bytes + raster_bytes
                > MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_BYTES
                or aggregate_pixels + pixels
                > MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_AREA_PIXELS
            )
            if exceeds:
                if through_revision < changes[0].corpus_revision:
                    raise RelevanceHostProjectionMaintenanceUnavailable(
                        "one relevance mutation exceeds the sealed batch bounds"
                    )
                break
            items.extend(event_items)
            tombstones.extend(event_tombstones)
            aggregate_bytes += event_bytes
            aggregate_raster_bytes += raster_bytes
            aggregate_pixels += pixels
            through_revision = change.corpus_revision
    if through_revision < changes[0].corpus_revision:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "relevance projection batch made no progress"
        )
    payload = {
        "protocol": RELEVANCE_HOST_PROJECTION_BATCH_DIGEST_PROTOCOL,
        "target_generation_digest": target_generation_digest,
        "from_revision": changes[0].corpus_revision,
        "through_revision": through_revision,
        "items": [dict(item) for item in items],
        "tombstones": [dict(item) for item in tombstones],
    }
    return RelevanceHostProjectionBatch(
        from_revision=changes[0].corpus_revision,
        through_revision=through_revision,
        items=tuple(freeze_json_like(dict(item)) for item in items),
        tombstones=tuple(freeze_json_like(dict(item)) for item in tombstones),
        batch_digest=_canonical_digest(payload),
    )


def _materialize_change(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    prepared: PreparedRelevanceHostProjection,
    change: DomainRecordRelevanceChange | MessageRelevanceChange,
    require_current: Callable[[], None],
    record_storage=None,
    source_storage=None,
    message_storage=None,
    message_sources=None,
    message_content_store=None,
    record_sources=None,
) -> tuple[
    tuple[Mapping[str, Any], ...],
    tuple[Mapping[str, Any], ...],
    int,
]:
    if isinstance(change, MessageRelevanceChange):
        return _materialize_message(
            app_home,
            prepared,
            change,
            source_storage=source_storage,
            message_storage=message_storage,
            message_sources=message_sources,
            message_content_store=message_content_store,
        )
    payload = _event_payload(change)
    if payload["declaring_plugin_id"] != prepared.source.source_plugin_id:
        return (), (), 0
    records = tuple(
        item
        for item in prepared.activated_records
        if item.declaration.record_type_id == payload["record_type_id"]
        and item.declaration_digest == payload["declaration_digest"]
    )
    if len(records) != 1:
        raise RelevanceHostProjectionRouteDrifted(
            "domain-record event declaration is no longer current"
        )
    activated = records[0]
    if change.event.event_type not in {
        activated.declaration.created_event_type,
        activated.declaration.replaced_event_type,
        activated.declaration.tombstoned_event_type,
    }:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "domain-record event type is unavailable"
        )
    require_current()
    try:
        current = (
            record_sources.get(
                (
                    activated.declaring_plugin_id,
                    activated.declaration.record_type_id,
                    payload["record_id"],
                )
            )
            if record_sources is not None
            else read_domain_record_relevance_source(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                declaring_plugin_id=activated.declaring_plugin_id,
                record_type_id=activated.declaration.record_type_id,
                declaration_digest=activated.declaration_digest,
                record_id=payload["record_id"],
                storage=record_storage,
            )
        )
    except DomainRecordQueryUnavailable as exc:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "canonical domain-record reread is unavailable"
        ) from exc
    if current is None:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "canonical domain-record row is unavailable"
        )
    if current.changed_event_sequence > change.event.sequence:
        return (), (), 0
    if current.changed_event_sequence < change.event.sequence:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "canonical domain-record currentness moved backwards"
        )
    _require_event_matches_current(
        change=change,
        payload=payload,
        activated=activated,
        current=current,
    )
    matched_facets = tuple(
        facet
        for facet in prepared.source.semantic_facets
        if records_for_relevance_facet((activated,), facet)
    )
    items: list[Mapping[str, Any]] = []
    tombstones: list[Mapping[str, Any]] = []
    aggregate_bytes = 0
    for facet in matched_facets:
        require_current()
        result = materialize_domain_record_text_facet(
            activated=activated,
            facet=facet,
            read_current_record=lambda value=current: value,
        )
        facet_value = {
            "source_plugin_id": prepared.source.source_plugin_id,
            "facet_id": facet.facet_id,
            "facet_declaration_digest": semantic_facet_declaration_digest(
                prepared.source.source_plugin_id,
                facet,
            ),
        }
        if result.state is RelevanceMaterializationState.MATERIALIZED:
            material = result.material
            assert material is not None
            if (
                len(material.text) > MAX_RELEVANCE_HOST_PROJECTION_ITEM_CHARACTERS
                or len(material.source_lineage) > MAX_RELEVANCE_HOST_PROJECTION_LINEAGE_LINKS
            ):
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "semantic facet exceeds the sealed worker bounds"
                )
            aggregate_bytes += len(material.text.encode("utf-8", errors="strict"))
            items.append(
                freeze_json_like(
                    {
                        "document_text": material.text,
                        "target": dict(material.target),
                        "facet": facet_value,
                        "presentable_parent": dict(material.presentable_parent),
                        "source_lineage": [dict(item) for item in material.source_lineage],
                        "evidence": {
                            "evidence_type_id": "relevance.material.v1",
                            "evidence_digest": material.material_digest,
                        },
                    }
                )
            )
        elif result.state is RelevanceMaterializationState.INELIGIBLE:
            tombstones.append(
                freeze_json_like(
                    {
                        "target": _current_reference(activated, current),
                        "facet": facet_value,
                    }
                )
            )
        elif result.state is RelevanceMaterializationState.UNSUPPORTED:
            raise RelevanceHostProjectionRouteDrifted(
                "semantic facet materialization is unsupported"
            )
        else:
            raise RelevanceHostProjectionMaintenanceUnavailable(
                "semantic facet materialization is unavailable"
            )
    return tuple(items), tuple(tombstones), aggregate_bytes


def _text_message_sources(storage, changes):
    """Validate this text batch once inside its already-owned source snapshot.

    Metadata and content authority precede the bounded body probes. Bodies
    retain their original incremental consumption limits, and no provider or
    file decoder runs while these facts are used.
    """
    read = getattr(storage, "current_message_rows", None)
    if not callable(read) or len(changes) > MAX_MESSAGE_SOURCE_PAGE:
        return None
    sources = tuple(
        change.source
        for change in changes
        if change.source.eligible and change.source.changed_event_sequence <= change.event_sequence
    )
    current = read(tuple(source.message_id for source in sources))
    if type(current) is not dict or any(
        current.get(source.message_id) != source for source in sources
    ):
        raise RelevanceHostProjectionMaintenanceUnavailable("Message source changed")
    storage.require_messages_material_authority(tuple(current.values()))
    return current


def _read_message_content(storage, source, *, message_sources=None, message_content_store=None):
    if message_sources is None:
        storage.require_message_material_authority(source)
        current = storage.messages.get(source.message_id)
    else:
        current = message_sources.get(source.message_id)
    if current != source:
        raise RelevanceHostProjectionMaintenanceUnavailable("Message source changed")
    objects = (
        storage.session.structured_content
        if message_content_store is None
        else message_content_store
    )
    return MessageContentReader(objects, source.message_id).get_bounded(
        ObjectId(source.content_object_id), max_bytes=1_048_576
    )


def _materialize_message(
    app_home: Path,
    prepared: PreparedRelevanceHostProjection,
    change: MessageRelevanceChange,
    *,
    source_storage=None,
    message_storage=None,
    message_sources=None,
    message_content_store=None,
) -> tuple[tuple[Mapping[str, Any], ...], tuple[Mapping[str, Any], ...], int]:
    source = change.source
    if source.changed_event_sequence > change.event_sequence:
        return (), (), 0
    items, tombstones = [], []
    text = ""
    if source.eligible:
        if message_storage is None:
            with projection_storage_snapshot(storage=source_storage) as snapshot:
                raw = _read_message_content(snapshot.source, source)
        else:
            raw = _read_message_content(
                message_storage,
                source,
                message_sources=message_sources,
                message_content_store=message_content_store,
            )
        if raw is None:
            raise RelevanceHostProjectionMaintenanceUnavailable("message content is unavailable")
        content = message_content_payload_from_bytes(raw)
        text = "\n\n".join(block["text"] for block in content["blocks"])
        if len(text) > MAX_RELEVANCE_HOST_PROJECTION_ITEM_CHARACTERS:
            raise RelevanceHostProjectionMaintenanceUnavailable("message exceeds embedding bounds")
    multimodal = supports_image_documents(
        prepared.provider_plan.document_embedding_child.binding.vector_space
    )
    for facet in prepared.source.semantic_facets:
        facet_value = {
            "source_plugin_id": prepared.source.source_plugin_id,
            "facet_id": facet.facet_id,
            "facet_declaration_digest": semantic_facet_declaration_digest(
                prepared.source.source_plugin_id, facet
            ),
        }
        position = generated_image_position(facet)
        if position is not None:
            image = (
                read_message_image(
                    app_home=app_home, source=source, position=position, storage=source_storage
                )
                if multimodal and source.eligible
                else None
            )
            if image is None:
                tombstones.append(
                    freeze_json_like({"target": source.reference, "facet": facet_value})
                )
                continue
            block, provenance = image
            items.append(
                freeze_json_like(
                    {
                        "document_material": block,
                        "target": source.reference,
                        "facet": facet_value,
                        "presentable_parent": source.reference,
                        "source_lineage": [],
                        "evidence": {
                            "evidence_type_id": "relevance.material.raster_image.v1",
                            "evidence_digest": _canonical_digest(
                                {
                                    "target": source.reference,
                                    "facet": facet_value,
                                    **provenance,
                                }
                            ),
                        },
                    }
                )
            )
            continue
        if source.eligible and text:
            items.append(
                freeze_json_like(
                    {
                        "document_text": text,
                        "target": source.reference,
                        "facet": facet_value,
                        "presentable_parent": source.reference,
                        "source_lineage": [],
                        "evidence": {
                            "evidence_type_id": "relevance.material.v1",
                            "evidence_digest": _canonical_digest(
                                {
                                    "target": source.reference,
                                    "content_object_id": source.content_object_id,
                                    "facet": facet_value,
                                }
                            ),
                        },
                    }
                )
            )
        else:
            tombstones.append(freeze_json_like({"target": source.reference, "facet": facet_value}))
    return (
        tuple(items),
        tuple(tombstones),
        sum(
            len(item["document_text"].encode("utf-8")) for item in items if "document_text" in item
        ),
    )


def _event_payload(change: DomainRecordRelevanceChange) -> dict[str, Any]:
    payload = dict(change.event.payload)
    try:
        if frozenset(payload) != _EVENT_FIELDS or payload["schema_version"] != 1:
            raise ValueError
        if any(
            type(payload[name]) is not str
            or not payload[name]
            or payload[name] != payload[name].strip()
            for name in (
                "declaring_plugin_id",
                "record_type_id",
                "declaration_digest",
                "action_id",
                "record_id",
                "version_brane_id",
                "content_object_id",
            )
        ):
            raise ValueError
        if not _is_digest(payload["declaration_digest"]):
            raise ValueError
        for name in ("action_id", "record_id", "version_brane_id"):
            if str(uuid.UUID(payload[name])) != payload[name]:
                raise ValueError
        if type(payload["revision"]) is not int or payload["revision"] < 1:
            raise ValueError
    except AttributeError, TypeError, ValueError:
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "domain-record relevance event payload is unavailable"
        ) from None
    return payload


def _require_event_matches_current(
    *,
    change: DomainRecordRelevanceChange,
    payload: Mapping[str, Any],
    activated: ActivatedDomainRecordType,
    current: DomainRecordRelevanceSource,
) -> None:
    expected_event_type = (
        activated.declaration.tombstoned_event_type
        if current.lifecycle_state == "tombstoned"
        else (
            activated.declaration.created_event_type
            if current.revision == 1
            else activated.declaration.replaced_event_type
        )
    )
    if (
        change.event.event_type != expected_event_type
        or payload["declaring_plugin_id"] != current.declaring_plugin_id
        or payload["record_type_id"] != current.record_type_id
        or payload["declaration_digest"] != current.declaration_digest
        or payload["record_id"] != current.record_id
        or payload["revision"] != current.revision
        or payload["version_brane_id"] != current.current_version_brane_id
    ):
        raise RelevanceHostProjectionMaintenanceUnavailable(
            "domain-record event does not match canonical current state"
        )


def _current_reference(
    activated: ActivatedDomainRecordType,
    current: DomainRecordRelevanceSource,
) -> dict[str, Any]:
    return {
        "authority_id": f"{activated.declaring_plugin_id}/local",
        "brane_type_id": activated.declaration.stable_brane_type,
        "brane_id": current.record_id,
        "version_brane_type_id": activated.declaration.version_brane_type,
        "version_brane_id": current.current_version_brane_id,
    }


def records_for_relevance_facet(
    records: tuple[ActivatedDomainRecordType, ...],
    facet: SemanticFacetDeclaration,
) -> tuple[ActivatedDomainRecordType, ...]:
    return tuple(
        record
        for record in records
        if facet.stable_brane_type == record.declaration.stable_brane_type
        and facet.version_brane_type == record.declaration.version_brane_type
        and facet.has_version_relation_type == record.declaration.has_version_relation_type
        and facet.presentable_source_relation_type == record.declaration.has_version_relation_type
    )


__all__ = (
    "MAX_RELEVANCE_HOST_PROJECTION_ITEM_CHARACTERS",
    "materialize_relevance_host_projection_batch",
)
