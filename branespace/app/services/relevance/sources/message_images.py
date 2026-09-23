"""Bounded canonical material for plugin-declared generated-message image facets.

An image remains an artifact brane. Its message facet leads a relevance result
back to the producing conversation; the seal includes the immutable artifact
version and content digest. This adapter neither selects models nor ranks.
"""

import base64
import hashlib
import io
import warnings
from pathlib import Path

from branespace.app.services.agents.sessions.context.artifact_graph import (
    _require_output_artifact_graph,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnOutputArtifact
from branespace.kernel.domain.extensions.relevance_declarations import SemanticMaterialKind
from branespace.kernel.domain.models.model_embedding_multimodal import (
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_AREA_PIXELS,
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_BYTES,
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNK_BYTES,
    MODEL_EMBED_MULTIMODAL_MAX_RASTER_EDGE_PIXELS,
)
from branespace.kernel.domain.substrate.objects import ObjectId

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


def read_message_image(*, app_home: Path, source, position: int):
    if not source.eligible or source.role != "assistant":
        return None
    sessions = SQLiteDatabaseSessionFactory(database_path(app_home))
    with sessions.readonly() as connection:
        event = SQLiteEventStore(connection).get_event_at_sequence(source.source_event_sequence)
        if (
            event is None
            or event.event_type != "kernel.conversation.turn.completed"
            or event.payload.get("output_message_id") != source.message_id
            or event.payload.get("conversation_id") != source.conversation_id
            or event.payload.get("turn_id") != source.turn_id
        ):
            raise ValueError("message image source changed")
        artifacts = event.payload.get("output_artifacts", ())
        if len(artifacts) > 4:
            raise ValueError("message image source exceeds its bound")
        if position > len(artifacts):
            return None
        artifact = AgentSessionTurnOutputArtifact(**dict(artifacts[position - 1]))
        if artifact.position != position:
            raise ValueError("message image position changed")
        _require_output_artifact_graph(connection, turn_id=source.turn_id, artifact=artifact)
    if not artifact.media_type.startswith("image/"):
        return None
    raw = LocalObjectStore(root=app_home / "objects").get_bounded(
        ObjectId(artifact.content_object_id),
        max_bytes=MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_BYTES,
    )
    if raw is None or len(raw) != artifact.size_bytes:
        raise ValueError("message image content is unavailable")
    block = raster_block(raw, artifact.media_type)
    return block, {
        "artifact_id": artifact.artifact_id,
        "artifact_version_id": artifact.artifact_version_id,
        "content_object_id": artifact.content_object_id,
        "content_digest": block["sha256"],
        "representation_recipe_id": GENERATED_IMAGE_RECIPE,
    }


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
