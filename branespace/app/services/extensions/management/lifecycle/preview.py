"""On-demand plugin preview reads, bound to the source and declaration the caller inspected.

Inventory never touches preview bytes. A read rediscovers the configured sources,
re-reads the one matching sidecar and serves the named file only as a bounded still
image. Image validation follows ``raster_block``: bounds before decoding, then
``verify()`` and one full decode, with Pillow imported only here and only on demand.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugins.catalog_metadata import (
    PLUGIN_PREVIEW_MAX_BYTES,
    PluginCatalogPreview,
    read_plugin_catalog_preview,
)
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest

from .dtos import PluginPreviewDescriptor, PluginPreviewImage

PLUGIN_PREVIEW_MAX_EDGE_PIXELS = 4_096
PLUGIN_PREVIEW_MAX_AREA_PIXELS = 4_194_304
_MEDIA_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


def plugin_preview_descriptor(
    *,
    plugin_id: str,
    manifest_path: str,
    source_manifest_digest: str,
    preview: PluginCatalogPreview,
) -> PluginPreviewDescriptor:
    """Derive the request binding; Core recomputes it per read and never stores or trusts it."""
    binding = canonical_json_bytes(
        {
            "domain": "branespace.plugin_catalog_preview.v1",
            "plugin_id": plugin_id,
            "manifest_path": manifest_path,
            "source_manifest_digest": source_manifest_digest,
            "path": preview.path,
            "alt": preview.alt,
        }
    )
    return PluginPreviewDescriptor(
        alt=preview.alt, descriptor_digest="sha256:" + hashlib.sha256(binding).hexdigest()
    )


def read_plugin_preview(
    *,
    plugin_source_roots: Iterable[str | Path],
    plugin_id: str,
    descriptor_digest: str,
) -> PluginPreviewImage | None:
    """Serve one preview only while its source and declaration match the caller's view."""
    records = [
        record
        for record in discover_source_plugins(plugin_source_roots).records
        if record.manifest.id == plugin_id
    ]
    if len(records) != 1:
        return None
    record = records[0]
    try:
        folders = Path(record.manifest_path).parent.relative_to(record.source_root).parts
    except ValueError:
        return None
    source_manifest_digest = manifest_contract_digest(record.manifest)

    def admit(declared: PluginCatalogPreview) -> bool:
        expected = plugin_preview_descriptor(
            plugin_id=plugin_id,
            manifest_path=record.manifest_path,
            source_manifest_digest=source_manifest_digest,
            preview=declared,
        )
        return expected.descriptor_digest == descriptor_digest

    # One no-follow chain from the resolved root covers grouping, plugin and image paths.
    content = read_plugin_catalog_preview(record.source_root, folders, plugin_id, admit)
    media_type = None if content is None else still_image_media_type(content)
    if content is None or media_type is None:
        return None
    return PluginPreviewImage(content=content, media_type=media_type)


def still_image_media_type(content: bytes) -> str | None:
    """Admit one bounded still PNG, JPEG or WebP, identified from its bytes.

    The signature selects exactly one Pillow format, so WebP bytes reach Pillow only
    after their declared canvas is bounded. Size and frames are checked before any decode.
    Pillow's media type must match exactly, which refuses animation containers such as
    APNG and multi-picture JPEG even when they hold a single frame.
    """
    if type(content) is not bytes or not 0 < len(content) <= PLUGIN_PREVIEW_MAX_BYTES:
        return None
    declared = None
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        image_format = "PNG"
    elif content.startswith(b"\xff\xd8\xff"):
        image_format = "JPEG"
    elif content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        image_format, declared = "WEBP", static_webp_size(content)
        if declared is None:
            return None
    else:
        return None
    try:
        # Importing the WebP plugin registers it, so open() never loads every other plugin.
        from PIL import Image, WebPImagePlugin  # noqa: F401

        with Image.open(io.BytesIO(content), formats=(image_format,)) as image:
            if (
                image.get_format_mimetype() != _MEDIA_TYPES[image_format]
                or not _within_limits(*image.size)
                or (declared is not None and declared != image.size)
                or getattr(image, "n_frames", 1) != 1
            ):
                return None
            image.verify()
        with Image.open(io.BytesIO(content), formats=(image_format,)) as image:
            image.load()
    except Exception:
        return None
    return _MEDIA_TYPES[image_format]


def static_webp_size(content: bytes) -> tuple[int, int] | None:
    """Bound a WebP's declared canvas before libwebp allocates it; Pillow validates the rest.

    Accepts one still image in the simple VP8 or VP8L layout or the extended VP8X layout.
    Rejects animation containers, even with one frame, and truncated or contradictory
    headers. Metadata and unknown chunks are ignored, as RFC 9649 asks of readers.
    """
    total = len(content)
    if not 20 <= total <= PLUGIN_PREVIEW_MAX_BYTES or content[:4] != b"RIFF":
        return None
    if content[8:12] != b"WEBP" or int.from_bytes(content[4:8], "little") + 8 != total:
        return None
    canvas: tuple[int, int] | None = None
    image: tuple[int, int] | None = None
    previous: bytes | None = None
    alpha = False
    offset = 12
    while offset < total:
        if total - offset < 8:
            return None
        kind = content[offset : offset + 4]
        start = offset + 8
        end = start + int.from_bytes(content[offset + 4 : start], "little")
        offset = end + (end - start) % 2
        if offset > total or kind in (b"ANIM", b"ANMF"):
            return None
        if kind == b"VP8X":
            # Only first; reserved flag bits (0xC1) and the animation flag (0x02) clear.
            if previous is not None or end - start != 10 or content[start] & 0xC3:
                return None
            canvas = (
                int.from_bytes(content[start + 4 : start + 7], "little") + 1,
                int.from_bytes(content[start + 7 : end], "little") + 1,
            )
        elif kind in (b"VP8 ", b"VP8L"):
            # One image; simple layouts start with it; ALPH directly precedes a VP8 image.
            if image is not None or (previous is not None and canvas is None):
                return None
            if alpha and (previous != b"ALPH" or kind != b"VP8 "):
                return None
            payload = content[start:end]
            image = _vp8_size(payload) if kind == b"VP8 " else _vp8l_size(payload)
            if image is None:
                return None
        elif kind == b"ALPH":
            if canvas is None or alpha or image is not None:
                return None
            alpha = True
        elif previous is None:
            return None
        previous = kind
    if image is None or (canvas is not None and canvas != image) or not _within_limits(*image):
        return None
    return image


def _vp8_size(payload: bytes) -> tuple[int, int] | None:
    """Read a VP8 key frame's size with libwebp's header checks; scale bits are ignored."""
    if len(payload) < 10 or payload[3:6] != b"\x9d\x01\x2a":
        return None
    tag = int.from_bytes(payload[:3], "little")
    if tag & 0x01 or (tag >> 1) & 0x07 > 3 or not tag & 0x10 or tag >> 5 >= len(payload):
        return None
    width = int.from_bytes(payload[6:8], "little") & 0x3FFF
    height = int.from_bytes(payload[8:10], "little") & 0x3FFF
    return (width, height) if width and height else None


def _vp8l_size(payload: bytes) -> tuple[int, int] | None:
    if len(payload) < 5 or payload[0] != 0x2F:
        return None
    bits = int.from_bytes(payload[1:5], "little")
    if bits >> 29:
        return None
    return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1


def _within_limits(width: int, height: int) -> bool:
    return (
        0 < width <= PLUGIN_PREVIEW_MAX_EDGE_PIXELS
        and 0 < height <= PLUGIN_PREVIEW_MAX_EDGE_PIXELS
        and width * height <= PLUGIN_PREVIEW_MAX_AREA_PIXELS
    )
