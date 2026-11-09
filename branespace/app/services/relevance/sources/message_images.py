"""Bounded canonical material for plugin-declared generated-message image facets.

An image remains an artifact brane. Its message facet leads a relevance result
back to the producing conversation; the seal includes the immutable artifact
version and content digest. This adapter neither selects models nor ranks.
"""

import base64
import hashlib
import io
import warnings
from collections.abc import Sequence
from pathlib import Path

from branespace.app.services.artifacts.graph import (
    require_owned_generated_artifact,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnOutputArtifact,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.relevance_declarations import (
    SemanticMaterialKind,
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.models.model_embedding_multimodal import (
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_AREA_PIXELS,
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_BYTES,
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNK_BYTES,
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_EDGE_PIXELS,
)
from branespace.kernel.domain.substrate.objects import ObjectId

from ..persistence.projections import projection_storage_snapshot

GENERATED_IMAGE_RECIPE = "message.generated_image.original_static.v1"


def generated_image_position(facet) -> int | None:
    if facet.material_kind is not SemanticMaterialKind.RASTER_IMAGE:
        return None
    if facet.representation_recipe_id != GENERATED_IMAGE_RECIPE:
        raise ValueError("message image representation is unsupported")
    # These are the four slots admitted by the canonical completed-turn
    # contract. The source plugin declares which of them are semantic facets.
    selectors = tuple(f"/output_artifacts/{index}" for index in range(4))
    if facet.material_selector not in selectors:
        raise ValueError("message image selector is unsupported")
    return selectors.index(facet.material_selector) + 1


def read_message_image(*, app_home: Path, source, position: int, storage):
    if not source.eligible or source.role != "assistant":
        return None
    with projection_storage_snapshot(storage=storage) as snapshot:
        artifact = _message_image_artifact(snapshot.source, source=source, position=position)
    if artifact is None or not artifact.media_type.startswith("image/"):
        return None
    raw = LocalObjectStore(root=app_home / "objects").get_bounded(
        ObjectId(artifact.content_object_id),
        max_bytes=MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_BYTES,
    )
    if raw is None or len(raw) != artifact.size_bytes:
        raise ValueError("message image content is unavailable")
    block = raster_block(raw, artifact.media_type)
    # File I/O and decoding happen outside the database snapshot. Recheck the
    # captured history, private owner and exact graph before releasing material.
    with projection_storage_snapshot(storage=storage) as snapshot:
        if _message_image_artifact(snapshot.source, source=source, position=position) != artifact:
            raise ValueError("message image source changed")
    return block, _provenance(artifact)


def _provenance(artifact):
    return {
        "artifact_id": artifact.artifact_id,
        "artifact_version_id": artifact.artifact_version_id,
        "content_object_id": artifact.content_object_id,
        "content_digest": "sha256:" + artifact.content_object_id,
        "representation_recipe_id": GENERATED_IMAGE_RECIPE,
    }


def require_message_image_evidence(
    storage, *, source, facet, evidence, source_plugin_id, semantic_facets
):
    """Validate retained raster provenance before vectors or claims leave their owner.

    Rebuild the sealed material identity from canonical graph facts in the
    caller's snapshot. No file read, model call or retained authority answer.
    """
    candidates = tuple(item for item in semantic_facets if item.facet_id == facet["facet_id"])
    if len(candidates) != 1 or (position := generated_image_position(candidates[0])) is None:
        raise ValueError("message image facet is unavailable")
    expected_facet = {
        "source_plugin_id": source_plugin_id,
        "facet_id": candidates[0].facet_id,
        "facet_declaration_digest": semantic_facet_declaration_digest(
            source_plugin_id, candidates[0]
        ),
    }
    if facet != expected_facet:
        raise ValueError("message image facet changed")
    artifact = _message_image_artifact(storage, source=source, position=position)
    if artifact is None or not artifact.media_type.startswith("image/"):
        raise ValueError("message image source is unavailable")
    digest = (
        "sha256:"
        + hashlib.sha256(
            canonical_json_bytes(
                {"target": source.reference, "facet": facet, **_provenance(artifact)}
            )
        ).hexdigest()
    )
    if evidence != {
        "evidence_type_id": "relevance.material.raster_image.v1",
        "evidence_digest": digest,
    }:
        raise ValueError("message image evidence changed")


def _message_image_artifact(storage, *, source, position):
    if type(position) is not int or not 1 <= position <= 4:
        raise ValueError("message image position is unavailable")
    if not source.eligible or source.role != "assistant":
        raise ValueError("message image source is unavailable")
    storage.require_message_material_authority(source)
    if storage.messages.get(source.message_id) != source or not source.eligible:
        raise ValueError("message image source changed")
    event = storage.events.get_event_at_sequence(source.source_event_sequence)
    if (
        event is None
        or event.source != "kernel.conversation.runtime"
        or event.event_type != "kernel.conversation.turn.completed"
        or event.payload.get("output_message_id") != source.message_id
        or event.payload.get("output_content_object_id") != source.content_object_id
        or event.payload.get("conversation_id") != source.conversation_id
        or event.payload.get("turn_id") != source.turn_id
    ):
        raise ValueError("message image source changed")
    artifacts = event.payload.get("output_artifacts", ())
    if (
        not isinstance(artifacts, Sequence)
        or isinstance(artifacts, (str, bytes))
        or len(artifacts) > 4
    ):
        raise ValueError("message image source exceeds its bound")
    if position > len(artifacts):
        return None
    artifact = AgentSessionTurnOutputArtifact(**dict(artifacts[position - 1]))
    if artifact.position != position:
        raise ValueError("message image position changed")
    require_owned_generated_artifact(
        storage.session,
        storage.principal,
        artifact=artifact,
        turn_id=source.turn_id,
        completion_sequence=event.sequence,
    )
    return artifact


def require_message_image_material_authority(storage, *, source, item, declaration):
    """Recheck a sealed raster at each existing provider/model disclosure fence."""
    block = item.get("document_material")
    if block is None:
        return
    candidates = tuple(
        facet
        for facet in declaration.semantic_facets
        if facet.facet_id == item["facet"]["facet_id"]
    )
    if len(candidates) != 1 or (position := generated_image_position(candidates[0])) is None:
        raise ValueError("message image facet is unavailable")
    facet = {
        "source_plugin_id": declaration.source_plugin_id,
        "facet_id": candidates[0].facet_id,
        "facet_declaration_digest": semantic_facet_declaration_digest(
            declaration.source_plugin_id, candidates[0]
        ),
    }
    if (
        item["target"] != source.reference
        or item["presentable_parent"] != source.reference
        or item["facet"] != facet
    ):
        raise ValueError("message image coordinate changed")
    artifact = _message_image_artifact(storage, source=source, position=position)
    if artifact is None:
        raise ValueError("message image source is unavailable")
    evidence = (
        "sha256:"
        + hashlib.sha256(
            canonical_json_bytes(
                {"target": source.reference, "facet": item["facet"], **_provenance(artifact)}
            )
        ).hexdigest()
    )
    if (
        block.get("type") != "raster_image"
        or block.get("sha256") != "sha256:" + artifact.content_object_id
        or block.get("media_type") != artifact.media_type
        or block.get("size_bytes") != artifact.size_bytes
        or item["evidence"]["evidence_type_id"] != "relevance.material.raster_image.v1"
        or item["evidence"]["evidence_digest"] != evidence
    ):
        raise ValueError("message image material changed")


def raster_block(raw: bytes, media_type: str) -> dict:
    """Verify bounded static raster bytes without resizing or rewriting them."""
    from PIL import Image

    formats = {
        "image/png": "PNG",
        "image/jpeg": "JPEG",
        "image/webp": "WEBP",
        "image/avif": "AVIF",
        "image/bmp": "BMP",
        "image/gif": "GIF",
    }
    if (
        type(raw) is not bytes
        or not raw
        or len(raw) > MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_BYTES
        or media_type not in formats
    ):
        raise ValueError("raster material is unsupported or exceeds its bound")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw), formats=[formats[media_type]]) as image:
                width, height = image.size
                if (
                    not 0 < width <= MODEL_EMBED_MULTIMODAL_MAX_RASTER_EDGE_PIXELS
                    or not 0 < height <= MODEL_EMBED_MULTIMODAL_MAX_RASTER_EDGE_PIXELS
                    or width * height > MODEL_EMBED_MULTIMODAL_MAX_RASTER_AREA_PIXELS
                    or getattr(image, "n_frames", 1) != 1
                ):
                    raise ValueError
                image.verify()
            # Verify container and pixel stream; never select an animation frame
            # or apply a provider's orientation, resize, color or pooling policy.
            with Image.open(io.BytesIO(raw), formats=[formats[media_type]]) as image:
                image.load()
    except Exception:
        raise ValueError("raster material could not be verified") from None
    chunk = MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNK_BYTES
    return {
        "type": "raster_image",
        "media_type": media_type,
        "encoding": "base64_chunks",
        "data_base64_chunks": [
            base64.b64encode(raw[i : i + chunk]).decode("ascii") for i in range(0, len(raw), chunk)
        ],
        "size_bytes": len(raw),
        "sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "width_pixels": width,
        "height_pixels": height,
    }
