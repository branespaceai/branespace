"""Plugin preview declarations, bound reads, no-follow file access and still-image admission."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
import zlib
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from PIL import Image, ImageFile, PngImagePlugin, WebPImagePlugin

from branespace.app.runtime.plugins import artifact_filesystem, catalog_metadata
from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.runtime.plugins.catalog_metadata import (
    PluginCatalogPreview,
    read_plugin_catalog,
    read_plugin_catalog_metadata,
    read_plugin_catalog_preview,
)
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.server.features.extensions.plugin_management import composition
from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginListReader,
)
from branespace.app.services.extensions.management.lifecycle import preview
from branespace.app.services.extensions.management.lifecycle.preview import (
    plugin_preview_descriptor,
    read_plugin_preview,
    static_webp_size,
    still_image_media_type,
)
from branespace.app.services.governance.local_access.http_command_authority.service import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.plugin_management import routes
from tests.integration.extensions.lifecycle.test_http_plugin_lifecycle import route_app
from tests.support.architecture.paths import PROJECT_ROOT
from tests.support.http.fakes import StaticStatusService

MANIFEST = (PROJECT_ROOT / "plugins/core.settings/plugin.json").read_bytes()
PLUGIN_ID = json.loads(MANIFEST)["id"]
TOKEN = "preview-secret"
AUTHORIZATION = {"Authorization": f"Bearer {TOKEN}"}
UNAVAILABLE = {"detail": "plugin.preview_unavailable"}
EXIF = Image.Exif()
EXIF[0x0112] = 1


def encode(image: Image.Image, image_format: str, **options: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, image_format, **options)
    return buffer.getvalue()


def solid(width: int, height: int, mode: str = "RGB", color: object = (200, 80, 40)) -> Image.Image:
    return Image.new(mode, (width, height), color)


def chunk(kind: bytes, payload: bytes) -> bytes:
    return kind + len(payload).to_bytes(4, "little") + payload + bytes(len(payload) % 2)


def riff(*chunks: bytes) -> bytes:
    body = b"WEBP" + b"".join(chunks)
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def vp8x(width: int, height: int, flags: int = 0, *, size: int = 10, reserved=bytes(3)) -> bytes:
    fields = bytes([flags]) + reserved + (width - 1).to_bytes(3, "little")
    return chunk(b"VP8X", (fields + (height - 1).to_bytes(3, "little") + bytes(2))[:size])


def vp8l_header(width: int, height: int, version: int = 0) -> bytes:
    """A payload that declares a size for the guard; it is not a decodable bitstream."""
    bits = (width - 1) | (height - 1) << 14 | version << 29
    return b"\x2f" + bits.to_bytes(4, "little") + bytes(8)


def vp8_header(width: int, height: int) -> bytes:
    sizes = width.to_bytes(2, "little") + height.to_bytes(2, "little")
    return (0x30).to_bytes(3, "little") + b"\x9d\x01\x2a" + sizes + bytes(6)


def retag(frame: bytes, tag: int) -> bytes:
    return tag.to_bytes(3, "little") + frame[3:]


def anmf(frame: bytes) -> bytes:
    size = (63).to_bytes(3, "little") + (47).to_bytes(3, "little")
    return bytes(6) + size + (100).to_bytes(3, "little") + b"\0" + chunk(b"VP8L", frame)


def chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    found, offset = [], 12
    while offset < len(data):
        size = int.from_bytes(data[offset + 4 : offset + 8], "little")
        found.append((data[offset : offset + 4], data[offset + 8 : offset + 8 + size]))
        offset += 8 + size + size % 2
    return found


def kinds(data: bytes) -> list[bytes]:
    return [kind for kind, _ in chunks(data)]


def payload(data: bytes, kind: bytes) -> bytes:
    return next(body for found, body in chunks(data) if found == kind)


def png_with(png: bytes, kind: bytes, replacement: bytes) -> bytes:
    """Replace one PNG chunk's data and recompute its CRC, so only the pixels are wrong."""
    out, offset = bytearray(png[:8]), 8
    while offset < len(png):
        length = int.from_bytes(png[offset : offset + 4], "big")
        tag = png[offset + 4 : offset + 8]
        body = replacement if tag == kind else png[offset + 8 : offset + 8 + length]
        out += len(body).to_bytes(4, "big") + tag + body
        out += zlib.crc32(tag + body).to_bytes(4, "big")
        offset += 12 + length
    return bytes(out)


@contextmanager
def pillow_spies():
    decoder_type = WebPImagePlugin._webp.WebPAnimDecoder
    with (
        patch.object(Image, "open", wraps=Image.open) as opened,
        patch.object(WebPImagePlugin._webp, "WebPAnimDecoder", wraps=decoder_type) as decoder,
    ):
        yield opened, decoder


class PreviewFixture(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.plugins = self.root / "plugins"
        self.directory = self.plugins / "settings"
        (self.directory / "registry").mkdir(parents=True)
        self.manifest = self.directory / "plugin.json"
        self.manifest.write_bytes(MANIFEST)
        self.image = self.directory / "registry" / "preview.png"
        self.image.write_bytes(encode(solid(64, 48), "PNG"))
        self.prose = {
            "schema_version": 1,
            "plugin_id": PLUGIN_ID,
            "summary": "Shared settings contracts.",
            "description": "Defines settings contracts.",
        }
        self.metadata = self.prose | {
            "schema_version": 2,
            "preview": {"path": "registry/preview.png", "alt": "  The settings panel "},
        }
        self.write()

    def write(self, value: object = None) -> None:
        text = value if isinstance(value, str) else json.dumps(value or self.metadata)
        (self.directory / "catalog.json").write_text(text)

    def catalog(self):
        return read_plugin_catalog(self.manifest, PLUGIN_ID)


class PluginCatalogPreviewDeclarationTests(PreviewFixture):
    def test_version_two_adds_an_optional_preview_and_keeps_the_prose_contract(self) -> None:
        catalog = self.catalog()
        self.assertEqual(
            catalog.preview, PluginCatalogPreview("registry/preview.png", "The settings panel")
        )
        self.assertEqual(
            read_plugin_catalog_metadata(self.manifest, PLUGIN_ID),
            {"summary": "Shared settings contracts.", "description": "Defines settings contracts."},
        )
        for value in (self.prose, self.prose | {"schema_version": 2}):
            with self.subTest(version=value["schema_version"]):
                self.write(value)
                catalog = self.catalog()
                self.assertEqual(catalog.summary, "Shared settings contracts.")
                self.assertIsNone(catalog.preview)

    def test_unknown_top_level_and_duplicate_keys_reject_the_whole_sidecar(self) -> None:
        text = json.dumps(self.metadata)
        for value in (
            self.prose | {"preview": self.metadata["preview"]},
            self.metadata | {"command": "do not run"},
            self.metadata | {"schema_version": 3},
            self.metadata | {"schema_version": True},
            self.metadata | {"schema_version": "2"},
            self.metadata | {"schema_version": 2.0},
            text.replace('"summary":', '"summary": "first", "summary":', 1),
            text.replace('"alt":', '"alt": "first", "alt":', 1),
        ):
            with self.subTest(value=value):
                self.write(value)
                self.assertIsNone(self.catalog())
                self.assertEqual(read_plugin_catalog_metadata(self.manifest, PLUGIN_ID), {})

    def test_malformed_preview_declarations_hide_only_the_preview(self) -> None:
        path = "registry/preview.png"
        for value in (
            None,
            path,
            [],
            {"path": path},
            {"alt": "A view"},
            {"path": path, "alt": "A view", "width": 640},
            {"path": 1, "alt": "A view"},
            {"path": path, "alt": 1},
            {"path": path, "alt": "   "},
            {"path": path, "alt": "é" * 129},
            {"path": path, "alt": "two\nlines"},
            {"path": path, "alt": "delete\x7f"},
            {"path": path, "alt": "\ud800"},
        ):
            with self.subTest(preview=value):
                self.write(self.metadata | {"preview": value})
                catalog = self.catalog()
                self.assertEqual(catalog.description, "Defines settings contracts.")
                self.assertIsNone(catalog.preview)
        self.write(self.metadata | {"preview": {"path": path, "alt": "é" * 128}})
        self.assertEqual(self.catalog().preview.alt, "é" * 128)

    def test_preview_paths_are_canonical_relative_and_portable(self) -> None:
        accepted = (
            "preview.png",
            "registry/preview.png",
            "a/b/c/d/e/f/g/h.png",
            "é.png",
            "a" * 240,
        )
        rejected = (
            "",
            "/preview.png",
            "registry/",
            "registry//preview.png",
            "./preview.png",
            "../preview.png",
            "registry/../preview.png",
            "registry\\preview.png",
            "C:preview.png",
            "nul\x00.png",
            "tab\t.png",
            "preview.png.",
            "preview.png ",
            "CON",
            "con.png",
            "registry/com1.png",
            "LPT9.txt",
            "a/b/c/d/e/f/g/h/i.png",
            "a" * 241,
            "é.png",
        )
        for path in accepted + rejected:
            with self.subTest(path=path):
                self.write(self.metadata | {"preview": {"path": path, "alt": "A view"}})
                declared = self.catalog().preview
                self.assertEqual(declared is not None, path in accepted)

    def test_root_sidecar_precedence_and_plugin_folder_path_base(self) -> None:
        (self.directory / "catalog.json").unlink()
        (self.directory / "registry" / "catalog.json").write_text(json.dumps(self.metadata))
        declared = self.catalog().preview
        self.assertEqual(declared.path, "registry/preview.png")
        self.assertEqual(
            read_plugin_catalog_preview(self.plugins, ("settings",), PLUGIN_ID, lambda _: True),
            self.image.read_bytes(),
        )
        self.write("{")
        self.assertIsNone(self.catalog())

    def test_alt_text_is_trimmed_exactly_as_the_shell_trims_it(self) -> None:
        for alt in ("﻿Screenshot", "﻿ ﻿Screenshot　﻿"):
            with self.subTest(alt=alt):
                self.write(self.metadata | {"preview": {"path": "preview.png", "alt": alt}})
                self.assertEqual(self.catalog().preview.alt, "Screenshot")
        self.write(self.metadata | {"preview": {"path": "preview.png", "alt": "﻿ ﻿"}})
        self.assertIsNone(self.catalog().preview)


class PluginPreviewFileAccessTests(PreviewFixture):
    def read(self, root: Path | None = None, folders=("settings",)) -> bytes | None:
        return read_plugin_catalog_preview(root or self.plugins, folders, PLUGIN_ID, lambda _: True)

    def test_admit_vets_the_declaration_before_the_image_is_opened(self) -> None:
        seen: list[PluginCatalogPreview] = []
        opened = Mock(wraps=catalog_metadata._read_stable_regular_file)
        with patch.object(catalog_metadata, "_read_stable_regular_file", opened):
            result = read_plugin_catalog_preview(
                self.plugins, ("settings",), PLUGIN_ID, lambda declared: seen.append(declared)
            )
        self.assertIsNone(result)
        self.assertEqual(seen, [PluginCatalogPreview("registry/preview.png", "The settings panel")])
        opened.assert_not_called()

    def test_reads_regular_files_up_to_the_byte_limit(self) -> None:
        self.assertEqual(self.read(), self.image.read_bytes())
        self.image.write_bytes(bytes(524_288))
        self.assertEqual(len(self.read()), 524_288)
        self.image.write_bytes(bytes(524_289))
        self.assertIsNone(self.read())
        self.image.unlink()
        self.assertIsNone(self.read())

    def test_never_follows_a_link_at_any_component(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "preview.png").write_bytes(self.image.read_bytes())
        self.image.unlink()
        self.image.symlink_to(outside / "preview.png")
        self.assertIsNone(self.read())
        registry = self.directory / "registry"
        shutil.rmtree(registry)
        registry.symlink_to(outside, target_is_directory=True)
        self.assertIsNone(self.read())
        real = self.root / "real" / "settings"
        (real / "registry").mkdir(parents=True)
        (real / "catalog.json").write_text(json.dumps(self.metadata))
        (real / "registry" / "preview.png").write_bytes(b"image")
        self.assertEqual(self.read(self.root / "real"), b"image")
        (self.root / "real" / "linked").symlink_to(real, target_is_directory=True)
        self.assertIsNone(self.read(self.root / "real", ("linked",)))
        (self.root / "linked-root").symlink_to(self.root / "real", target_is_directory=True)
        self.assertIsNone(self.read(self.root / "linked-root"))

    def test_rejects_special_files_without_blocking(self) -> None:
        self.image.unlink()
        os.mkfifo(self.image)
        result: list[bytes | None] = []
        worker = threading.Thread(target=lambda: result.append(self.read()), daemon=True)
        worker.start()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result, [None])
        self.image.unlink()
        self.image.mkdir()
        self.assertIsNone(self.read())
        self.image.rmdir()
        (self.root / "elsewhere.png").write_bytes(b"image")
        os.link(self.root / "elsewhere.png", self.image)
        self.assertIsNone(self.read())

    def test_rejects_a_file_or_folder_replaced_during_the_read(self) -> None:
        replacement = self.root / "replacement.png"
        replacement.write_bytes(encode(solid(8, 8), "PNG"))
        read_bounded = artifact_filesystem._read_bounded_file

        def replace_file(*args, **kwargs):
            os.replace(replacement, self.image)
            return read_bounded(*args, **kwargs)

        expected = replacement.read_bytes()
        with patch.object(
            artifact_filesystem, "_read_bounded_file", side_effect=replace_file
        ) as hook:
            self.assertIsNone(self.read())
        hook.assert_called_once()
        self.assertEqual(self.read(), expected)
        read_stable = catalog_metadata._read_stable_regular_file

        def replace_folder(*args, **kwargs):
            registry, moved = self.directory / "registry", self.root / "moved"
            os.rename(registry, moved)
            registry.symlink_to(moved, target_is_directory=True)
            return read_stable(*args, **kwargs)

        with patch.object(
            catalog_metadata, "_read_stable_regular_file", side_effect=replace_folder
        ):
            self.assertIsNone(self.read())
        self.assertTrue((self.directory / "registry").is_symlink())
        self.assertEqual((self.root / "moved" / "preview.png").read_bytes(), expected)

    def test_missing_platform_primitives_leave_no_preview(self) -> None:
        native = SimpleNamespace(O_RDONLY=os.O_RDONLY, O_DIRECTORY=os.O_DIRECTORY, open=Mock())
        with patch.object(catalog_metadata, "os", native):
            self.assertIsNone(self.read())
        native.open.assert_not_called()
        with patch.object(catalog_metadata.os, "open", side_effect=NotImplementedError):
            self.assertIsNone(self.read())


class SourceGroupingRaceTests(unittest.TestCase):
    """A grouping folder replaced by a link at any point never yields an outside image."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sources, self.group = self.root / "sources", self.root / "sources" / "group"
        (self.group / "plugin").mkdir(parents=True)
        (self.root / "outside" / "plugin").mkdir(parents=True)
        (self.group / "plugin" / "plugin.json").write_bytes(MANIFEST)
        sidecar = {"schema_version": 2, "plugin_id": PLUGIN_ID, "summary": "S", "description": "D"}
        sidecar["preview"] = {"path": "preview.png", "alt": "Preview"}
        (self.group / "plugin" / "catalog.json").write_text(json.dumps(sidecar))
        self.inside = encode(solid(8, 8, color=(0, 0, 255)), "PNG")
        (self.group / "plugin" / "preview.png").write_bytes(self.inside)
        # The outside folder holds only an image: no manifest and no sidecar.
        (self.root / "outside" / "plugin" / "preview.png").write_bytes(encode(solid(8, 8), "PNG"))
        record = discover_source_plugins((self.sources,)).records[0]
        self.digest = plugin_preview_descriptor(
            plugin_id=PLUGIN_ID,
            manifest_path=record.manifest_path,
            source_manifest_digest=manifest_contract_digest(record.manifest),
            preview=read_plugin_catalog(record.manifest_path, PLUGIN_ID).preview,
        ).descriptor_digest

    def serve(self, root: Path | None = None) -> bytes | None:
        roots = (root or self.sources,)
        image = read_plugin_preview(
            plugin_source_roots=roots, plugin_id=PLUGIN_ID, descriptor_digest=self.digest
        )
        return None if image is None else image.content

    def test_grouped_plugins_and_linked_roots_are_served_from_inside_the_root(self) -> None:
        self.assertEqual(self.serve(), self.inside)
        (self.root / "linked").symlink_to(self.sources, target_is_directory=True)
        self.assertEqual(self.serve(self.root / "linked"), self.inside)

    def test_replacing_the_grouping_folder_at_any_boundary_serves_no_outside_image(self) -> None:
        def swapping(original):
            def hook(*args, **kwargs):
                self.group.rename(self.root / "saved-group")
                self.group.symlink_to(self.root / "outside", target_is_directory=True)
                return original(*args, **kwargs)

            return hook

        for module, name in (
            (preview, "read_plugin_catalog_preview"),
            (preview, "plugin_preview_descriptor"),
            (catalog_metadata, "_read_stable_regular_file"),
        ):
            with self.subTest(boundary=name):
                original = getattr(module, name)
                with patch.object(module, name, side_effect=swapping(original)) as hook:
                    self.assertIsNone(self.serve())
                hook.assert_called_once()
                self.assertTrue(self.group.is_symlink())
                self.group.unlink()
                (self.root / "saved-group").rename(self.group)
                self.assertEqual(self.serve(), self.inside)


class StillImageAdmissionTests(unittest.TestCase):
    def test_admits_bounded_still_png_and_jpeg_identified_from_their_bytes(self) -> None:
        for image_format, media_type in (("PNG", "image/png"), ("JPEG", "image/jpeg")):
            for size in ((64, 48), (4096, 1), (1, 4096), (2048, 2048)):
                with self.subTest(image_format=image_format, size=size):
                    data = encode(solid(*size), image_format)
                    self.assertEqual(still_image_media_type(data), media_type)

    def test_png_animation_containers_are_refused_even_with_one_frame(self) -> None:
        still = encode(solid(8, 8), "PNG")

        def png_chunk(tag: bytes, body: bytes) -> bytes:
            crc = zlib.crc32(tag + body).to_bytes(4, "big")
            return len(body).to_bytes(4, "big") + tag + body + crc

        control = png_chunk(b"acTL", (1).to_bytes(4, "big") + bytes(4))
        timing = (100).to_bytes(2, "big") + (1000).to_bytes(2, "big") + bytes(2)
        frame = png_chunk(b"fcTL", bytes(4) + (8).to_bytes(4, "big") * 2 + bytes(8) + timing)
        apng = still[:33] + control + frame + still[33:]
        with Image.open(io.BytesIO(apng)) as image:
            self.assertEqual((image.n_frames, image.get_format_mimetype()), (1, "image/apng"))
        self.assertIsNone(still_image_media_type(apng))
        self.assertEqual(still_image_media_type(still), "image/png")

    def test_rejects_oversized_animated_damaged_and_other_formats(self) -> None:
        noise = Image.effect_noise((64, 48), 80).convert("RGB")
        png, jpeg = encode(noise, "PNG"), encode(noise, "JPEG", quality=90)
        other = solid(64, 48, color=(20, 160, 90))
        declared = (65535).to_bytes(4, "big") * 2 + bytes([8, 6, 0, 0, 0])
        huge = png_with(png, b"IHDR", declared)
        for name, data in {
            "PNG 4097 wide": encode(solid(4097, 1), "PNG"),
            "PNG 4097 tall": encode(solid(1, 4097), "PNG"),
            "PNG 2049 square": encode(solid(2049, 2049), "PNG"),
            "JPEG 2049 square": encode(solid(2049, 2049), "JPEG"),
            "PNG declaring 65535 square": huge,
            "animated PNG": encode(solid(64, 48), "PNG", save_all=True, append_images=[other]),
            "multi-picture JPEG": encode(
                solid(64, 48), "MPO", save_all=True, append_images=[other]
            ),
            "truncated PNG header": png[:20],
            "truncated JPEG header": jpeg[:10],
            # A zlib header over garbage: chunk CRCs and verify() pass, only the decode fails.
            "PNG with damaged pixel data": png_with(png, b"IDAT", b"x\x9c" + bytes(range(256))),
            "JPEG cut inside its scan": jpeg[: len(jpeg) // 2],
            "GIF": encode(solid(8, 8), "GIF"),
            "BMP": encode(solid(8, 8), "BMP"),
            "SVG": b"<svg xmlns='http://www.w3.org/2000/svg'/>",
            "text": b"not an image",
            "empty": b"",
            "over the byte limit": b"\x89PNG\r\n\x1a\n" + bytes(524_281),
        }.items():
            with self.subTest(name):
                self.assertIsNone(still_image_media_type(data))

    def test_signature_selects_exactly_one_pillow_format(self) -> None:
        for data, formats in (
            (encode(solid(8, 8), "PNG"), ("PNG",)),
            (encode(solid(8, 8), "JPEG"), ("JPEG",)),
            (encode(solid(8, 8), "WEBP", lossless=True), ("WEBP",)),
        ):
            with self.subTest(formats=formats), pillow_spies() as (opened, _):
                self.assertIsNotNone(still_image_media_type(data))
                self.assertEqual(
                    {call.kwargs["formats"] for call in opened.call_args_list}, {formats}
                )
        wave = b"RIFF" + (36).to_bytes(4, "little") + b"WAVEfmt " + bytes(28)
        with pillow_spies() as (opened, decoder):
            self.assertIsNone(still_image_media_type(wave))
        opened.assert_not_called()
        decoder.assert_not_called()

    def test_validation_changes_no_process_wide_pillow_limit(self) -> None:
        def limits():
            return (
                Image.MAX_IMAGE_PIXELS,
                ImageFile.LOAD_TRUNCATED_IMAGES,
                PngImagePlugin.MAX_TEXT_CHUNK,
                PngImagePlugin.MAX_TEXT_MEMORY,
            )

        before = limits()
        for image_format in ("PNG", "JPEG", "WEBP"):
            still_image_media_type(encode(solid(64, 48), image_format))
        still_image_media_type(encode(solid(4097, 1), "PNG"))
        self.assertEqual(limits(), before)


class WebPAllocationGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        rgb, rgba = solid(64, 48), solid(64, 48, "RGBA", (200, 80, 40, 128))
        lossy, lossless, alpha = (
            encode(rgb, "WEBP", quality=80),
            encode(rgb, "WEBP", lossless=True),
            encode(rgba, "WEBP", quality=80),
        )
        cls.layouts = {
            "simple VP8": (lossy, [b"VP8 "]),
            "simple VP8L": (lossless, [b"VP8L"]),
            "simple VP8L with alpha": (encode(rgba, "WEBP", lossless=True), [b"VP8L"]),
            "VP8X ALPH VP8": (alpha, [b"VP8X", b"ALPH", b"VP8 "]),
            "VP8X VP8 EXIF": (
                encode(rgb, "WEBP", quality=80, exif=EXIF.tobytes()),
                [b"VP8X", b"VP8 ", b"EXIF"],
            ),
            "VP8X ICCP VP8L": (
                encode(rgb, "WEBP", lossless=True, icc_profile=bytes(128)),
                [b"VP8X", b"ICCP", b"VP8L"],
            ),
        }
        cls.vp8, cls.vp8l = payload(lossy, b"VP8 "), payload(lossless, b"VP8L")
        cls.vp8_alpha, cls.alph = payload(alpha, b"VP8 "), payload(alpha, b"ALPH")

    def assert_admitted(self, data: bytes, size: tuple[int, int]) -> None:
        with pillow_spies() as (_, decoder):
            self.assertEqual(still_image_media_type(data), "image/webp")
        decoder.assert_called()
        self.assertEqual(static_webp_size(data), size)
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual(image.size, size)

    def assert_refused(self, data: bytes) -> None:
        with pillow_spies() as (opened, decoder):
            self.assertIsNone(still_image_media_type(data))
        opened.assert_not_called()
        decoder.assert_not_called()

    def test_all_written_layouts_and_edge_sizes_proceed_normally(self) -> None:
        for name, (data, layout) in self.layouts.items():
            with self.subTest(name):
                self.assertEqual(kinds(data), layout)
                self.assert_admitted(data, (64, 48))
        for size in ((4096, 1), (1, 4096), (2048, 2048)):
            with self.subTest(size=size):
                data = encode(solid(*size), "WEBP", lossless=True)
                self.assertEqual(kinds(data), [b"VP8L"])
                self.assert_admitted(data, size)
        scaled = bytearray(self.vp8)
        scaled[7] |= 0xC0
        self.assert_admitted(riff(chunk(b"VP8 ", bytes(scaled))), (64, 48))

    def test_tolerated_metadata_and_unknown_chunks_stay_admitted(self) -> None:
        image = chunk(b"VP8L", self.vp8l)
        filler = 524_288 - len(riff(image)) - 8
        for name, data in {
            "reserved field": riff(vp8x(64, 48, reserved=b"\x01\x02\x03"), image),
            "ICCP after the image": riff(vp8x(64, 48, 0x20), image, chunk(b"ICCP", bytes(128))),
            "unknown before the image": riff(vp8x(64, 48), chunk(b"ABCD", b"xy"), image),
            "EXIF after a simple image": riff(image, chunk(b"EXIF", EXIF.tobytes())),
            "padded to the byte limit": riff(image, chunk(b"ABCD", bytes(filler))),
        }.items():
            with self.subTest(name):
                self.assertLessEqual(len(data), 524_288)
                self.assert_admitted(data, (64, 48))
        self.assertEqual(len(riff(image, chunk(b"ABCD", bytes(filler)))), 524_288)

    def test_oversized_declarations_never_reach_pillow(self) -> None:
        small = chunk(b"VP8L", vp8l_header(64, 48))
        for name, data in {
            "VP8L 4097 wide": riff(chunk(b"VP8L", vp8l_header(4097, 1))),
            "VP8L 4097 tall": riff(chunk(b"VP8L", vp8l_header(1, 4097))),
            "VP8L 2049 square": riff(chunk(b"VP8L", vp8l_header(2049, 2049))),
            "VP8L 16383 square": riff(chunk(b"VP8L", vp8l_header(16383, 16383))),
            "VP8 4097 wide": riff(chunk(b"VP8 ", vp8_header(4097, 16))),
            "canvas 4097 wide": riff(vp8x(4097, 1), chunk(b"VP8L", vp8l_header(4097, 1))),
            "canvas 65536 by 65535": riff(vp8x(65536, 65535), small),
            "canvas 16777216 wide": riff(vp8x(16_777_216, 1), small),
            "image larger than canvas": riff(vp8x(64, 48), chunk(b"VP8L", vp8l_header(65, 48))),
        }.items():
            with self.subTest(name):
                self.assert_refused(data)

    def test_animation_containers_never_reach_pillow_even_with_one_frame(self) -> None:
        frames = [solid(64, 48, color=(20, 160, 90))]
        animated = encode(solid(64, 48), "WEBP", save_all=True, append_images=frames, duration=100)
        self.assertTrue({b"ANIM", b"ANMF"} <= set(kinds(animated)))
        anim, frame = chunk(b"ANIM", bytes(6)), chunk(b"ANMF", anmf(self.vp8l))
        image = chunk(b"VP8L", self.vp8l)
        for name, data in {
            "two frames": animated,
            "one frame with the flag": riff(vp8x(64, 48, 0x02), anim, frame),
            "frames without the flag": riff(vp8x(64, 48), anim, frame),
            "still image then a frame": riff(vp8x(64, 48), image, frame),
            "animation header with a still image": riff(vp8x(64, 48), anim, image),
        }.items():
            with self.subTest(name):
                self.assert_refused(data)

    def test_malformed_and_contradictory_headers_never_reach_pillow(self) -> None:
        image = chunk(b"VP8L", self.vp8l)
        base = riff(image)
        tag = int.from_bytes(self.vp8[:3], "little")
        unpadded = b"WEBP" + b"VP8L" + (13).to_bytes(4, "little") + vp8l_header(64, 48)
        alpha_flag = vp8x(64, 48, 0x10)
        cases = {
            "under 20 bytes": base[:19],
            "RIFF size above the length": b"RIFF"
            + (len(base) - 6).to_bytes(4, "little")
            + base[8:],
            "RIFF size below the length": base + bytes(2),
            "cut chunk header": riff(image, b"ABCD"),
            "payload past the end": riff(b"VP8L" + (1000).to_bytes(4, "little") + self.vp8l),
            "missing pad byte": b"RIFF" + len(unpadded).to_bytes(4, "little") + unpadded,
            "first chunk ALPH": riff(chunk(b"ALPH", self.alph), image),
            "first chunk ICCP": riff(chunk(b"ICCP", bytes(8)), image),
            "first chunk unknown": riff(chunk(b"ABCD", b"xy"), image),
            "lowercase VP8x": riff(chunk(b"VP8x", bytes(10)), image),
            "VP8X of 9 bytes": riff(vp8x(64, 48, size=9), image),
            "VP8X of 12 bytes": riff(vp8x(64, 48, size=12), image),
            "VP8X repeated": riff(vp8x(64, 48), vp8x(64, 48), image),
            "VP8X not first": riff(image, vp8x(64, 48)),
            "no image": riff(vp8x(64, 48, 0x08), chunk(b"EXIF", EXIF.tobytes())),
            "two images": riff(vp8x(64, 48), image, image),
            "two simple images": riff(image, image),
            "ALPH in a simple file": riff(
                chunk(b"VP8 ", self.vp8_alpha), chunk(b"ALPH", self.alph)
            ),
            "ALPH with VP8L": riff(alpha_flag, chunk(b"ALPH", self.alph), image),
            "ALPH after the image": riff(
                alpha_flag, chunk(b"VP8 ", self.vp8_alpha), chunk(b"ALPH", self.alph)
            ),
            "ALPH apart from VP8": riff(
                alpha_flag,
                chunk(b"ALPH", self.alph),
                chunk(b"ABCD", b"xy"),
                chunk(b"VP8 ", self.vp8_alpha),
            ),
            "VP8 too short": riff(chunk(b"VP8 ", self.vp8[:9])),
            "VP8 inter frame": riff(chunk(b"VP8 ", retag(self.vp8, tag | 0x01))),
            "VP8 hidden frame": riff(chunk(b"VP8 ", retag(self.vp8, tag & ~0x10))),
            "VP8 version 4": riff(chunk(b"VP8 ", retag(self.vp8, tag & ~0x0E | 4 << 1))),
            "VP8 partition overrun": riff(
                chunk(b"VP8 ", retag(self.vp8, tag & 0x1F | len(self.vp8) << 5))
            ),
            "VP8 start code": riff(chunk(b"VP8 ", self.vp8[:3] + bytes(3) + self.vp8[6:])),
            "VP8 zero width": riff(chunk(b"VP8 ", self.vp8[:6] + bytes(2) + self.vp8[8:])),
            "VP8L too short": riff(chunk(b"VP8L", self.vp8l[:4])),
            "VP8L signature": riff(chunk(b"VP8L", b"\x2e" + self.vp8l[1:])),
            "VP8L version": riff(chunk(b"VP8L", vp8l_header(64, 48, version=1))),
        }
        cases |= {
            f"reserved flag {flag:#04x}": riff(vp8x(64, 48, flag), image)
            for flag in (0x01, 0x40, 0x80)
        }
        for name, data in cases.items():
            with self.subTest(name):
                self.assert_refused(data)

    def test_files_over_the_byte_limit_never_reach_the_guard(self) -> None:
        oversize = riff(chunk(b"VP8L", self.vp8l), chunk(b"ABCD", bytes(524_288)))
        guard = Mock(wraps=preview.static_webp_size)
        with patch.object(preview, "static_webp_size", guard), pillow_spies() as (opened, _):
            self.assertIsNone(still_image_media_type(oversize))
        guard.assert_not_called()
        opened.assert_not_called()


class UnusedStorage:
    def session(self, **kwargs):
        raise AssertionError("preview reads must not open storage")


class PluginPreviewRouteTests(PreviewFixture):
    def setUp(self) -> None:
        super().setUp()
        self.home = self.root / "home"

    def reader(self, *roots: Path, storage_provider: object = None) -> AppPluginListReader:
        return AppPluginListReader(
            storage_provider=storage_provider
            or SQLiteConversationStorageProvider(database_path(self.home)),
            app_home=self.home,
            plugin_source_roots=roots or (self.plugins,),
        )

    @contextmanager
    def client(self, reader: AppPluginListReader | None = None):
        verifier = LocalHttpCommandAuthorityVerifier(
            expected_token=TOKEN, authority_scope="local-node:test"
        )
        app = route_app(command=object(), reader=reader or self.reader(), verifier=verifier)
        with TestClient(app) as client:
            yield client

    def entry(self, client: TestClient) -> dict:
        return client.get("/api/v1/plugins").json()["entries"][0]

    def fetch(self, client: TestClient, digest: str, plugin_id: str = PLUGIN_ID, **options):
        options.setdefault("headers", AUTHORIZATION)
        options.setdefault("params", {"descriptor_digest": digest})
        return client.get(f"/api/v1/plugins/{plugin_id}/preview", **options)

    def assert_unavailable(self, response) -> None:
        self.assertEqual((response.status_code, response.json()), (404, UNAVAILABLE))

    def test_inventory_projects_the_declaration_and_its_derived_binding(self) -> None:
        with self.client() as client:
            entry = self.entry(client)
            # Cross-boundary: the Shell consumes exactly this projection (pluginSystemClient.test).
            self.metadata["preview"]["alt"] = "﻿Screenshot"
            self.write()
            canonical = self.entry(client)["preview"]
            self.assertEqual(canonical["alt"], "Screenshot")
            self.assertEqual(self.fetch(client, canonical["descriptor_digest"]).status_code, 200)
            self.write(self.prose)
            self.assertIsNone(self.entry(client)["preview"])
        binding = canonical_json_bytes(
            {
                "domain": "branespace.plugin_catalog_preview.v1",
                "plugin_id": PLUGIN_ID,
                "manifest_path": entry["manifest_path"],
                "source_manifest_digest": entry["source_manifest_digest"],
                "path": "registry/preview.png",
                "alt": "The settings panel",
            }
        )
        digest = "sha256:" + hashlib.sha256(binding).hexdigest()
        self.assertEqual(
            entry["preview"], {"alt": "The settings panel", "descriptor_digest": digest}
        )
        self.assertFalse(self.home.exists())

    def test_serves_validated_bytes_with_their_detected_type_and_no_store(self) -> None:
        renamed = self.directory / "registry" / "preview.jpg"
        self.image.rename(renamed)
        self.metadata["preview"]["path"] = "registry/preview.jpg"
        self.write()
        with self.client() as client:
            response = self.fetch(client, self.entry(client)["preview"]["descriptor_digest"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, renamed.read_bytes())
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")

    def test_authority_is_admitted_first_with_existing_semantics(self) -> None:
        missing = "Exactly one Authorization header is required."
        with self.client() as client:
            digest = self.entry(client)["preview"]["descriptor_digest"]
            for headers, detail in (
                ({}, missing),
                ({"Authorization": "Bearer wrong"}, "local HTTP command authority rejected."),
                ([("Authorization", f"Bearer {TOKEN}"), ("Authorization", "Bearer x")], missing),
            ):
                with self.subTest(detail=detail, count=len(headers)):
                    response = self.fetch(client, digest, headers=headers)
                    self.assertEqual(
                        (response.status_code, response.json()["detail"]), (401, detail)
                    )
            self.assertEqual(self.fetch(client, "malformed", headers={}).status_code, 401)
        services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            plugin_list_reader=self.reader(),
        )
        with TestClient(create_asgi_app(services=services)) as client:
            self.assertEqual(self.fetch(client, digest).status_code, 503)

    def test_malformed_requests_are_rejected_before_any_read(self) -> None:
        valid = "sha256:" + "a" * 64
        discover = Mock(side_effect=AssertionError("no discovery"))
        with patch.object(preview, "discover_source_plugins", discover), self.client() as client:
            for plugin_id, params in (
                ("Not A Plugin", {"descriptor_digest": valid}),
                (PLUGIN_ID, {}),
                (PLUGIN_ID, {"descriptor_digest": "sha256:XYZ"}),
                (PLUGIN_ID, {"descriptor_digest": valid.upper()}),
                (PLUGIN_ID, [("descriptor_digest", valid), ("descriptor_digest", valid)]),
            ):
                with self.subTest(plugin_id=plugin_id, params=params):
                    response = self.fetch(client, valid, plugin_id, params=params)
                    self.assertEqual(response.status_code, 422)
        discover.assert_not_called()

    def test_any_changed_source_or_declaration_is_one_quiet_not_found(self) -> None:
        with self.client() as client:
            digest = self.entry(client)["preview"]["descriptor_digest"]
            self.assert_unavailable(self.fetch(client, digest, "example.missing_plugin"))
            self.image.rename(self.directory / "preview.png")
            self.metadata["preview"]["path"] = "preview.png"
            self.write()
            self.assert_unavailable(self.fetch(client, digest))
            digest, previous = self.entry(client)["preview"]["descriptor_digest"], digest
            self.assertNotEqual(digest, previous)
            self.assertEqual(self.fetch(client, digest).status_code, 200)
            self.metadata["preview"]["alt"] = "Another view"
            self.write()
            self.assert_unavailable(self.fetch(client, digest))
            entry = self.entry(client)
            manifest = json.loads(MANIFEST) | {"version": "9.9.9"}
            self.manifest.write_text(json.dumps(manifest))
            self.assert_unavailable(self.fetch(client, entry["preview"]["descriptor_digest"]))
            changed = self.entry(client)
            self.assertNotEqual(changed["source_manifest_digest"], entry["source_manifest_digest"])
            self.directory.rename(self.plugins / "moved")
            self.assert_unavailable(self.fetch(client, changed["preview"]["descriptor_digest"]))
            moved = self.entry(client)
            self.assertEqual(
                self.fetch(client, moved["preview"]["descriptor_digest"]).status_code, 200
            )

    def test_conflicting_sources_and_unusable_files_are_not_found(self) -> None:
        with self.client() as client:
            digest = self.entry(client)["preview"]["descriptor_digest"]
        shutil.copytree(self.directory, self.root / "twin" / "settings")
        with self.client(self.reader(self.plugins, self.root / "twin")) as client:
            self.assert_unavailable(self.fetch(client, digest))
        with self.client() as client:
            for damage in ("text", "missing", "version one"):
                with self.subTest(damage):
                    if damage == "text":
                        self.image.write_text("not an image")
                    elif damage == "missing":
                        self.image.unlink()
                    else:
                        self.write(self.prose)
                    self.assert_unavailable(self.fetch(client, digest))

    def test_new_bytes_at_the_same_path_are_served_on_the_next_read(self) -> None:
        with self.client() as client:
            digest = self.entry(client)["preview"]["descriptor_digest"]
            first = self.fetch(client, digest).content
            self.image.write_bytes(encode(solid(64, 48, color=(1, 2, 3)), "PNG"))
            second = self.fetch(client, digest)
        self.assertEqual(second.status_code, 200)
        self.assertNotEqual(second.content, first)
        self.assertEqual(second.content, self.image.read_bytes())

    def test_reads_run_in_the_worker_pool_without_storage_lifecycle_or_runtime(self) -> None:
        with self.client() as client:
            digest = self.entry(client)["preview"]["descriptor_digest"]
        offload = Mock(side_effect=routes.run_in_threadpool)
        reader = self.reader(storage_provider=UnusedStorage())
        with (
            patch.object(composition, "configuration_facts_for_home", side_effect=AssertionError),
            patch.object(AppPluginListReader, "_current_runtime_loaded_plugin_ids", None),
            patch.object(routes, "run_in_threadpool", offload),
            self.client(reader) as client,
        ):
            response = self.fetch(client, digest)
        self.assertEqual(response.status_code, 200)
        self.assertIs(offload.call_args.args[0].__func__, AppPluginListReader.read_plugin_preview)

    def test_inventory_never_opens_the_image_or_loads_pillow(self) -> None:
        with self.client() as client:
            for state in ("missing", "fifo", "unreadable"):
                with self.subTest(state):
                    if self.image.exists() or self.image.is_symlink():
                        self.image.unlink()
                    if state == "fifo":
                        os.mkfifo(self.image)
                    elif state == "unreadable":
                        self.image.write_bytes(b"image")
                        self.image.chmod(0)
                    self.assertIsNotNone(self.entry(client)["preview"])
        self.image.unlink()
        self.image.write_bytes(encode(solid(64, 48), "PNG"))
        script = textwrap.dedent(
            """
            import json, sys
            from pathlib import Path
            opened = []
            sys.addaudithook(lambda event, args: event == "open"
                             and str(args[0]).endswith("preview.png") and opened.append(args[0]))
            from branespace.app.server.features.extensions.plugin_management import composition
            from branespace.data_layer.sqlite.agents.conversation_turns import provider
            from branespace.data_layer.sqlite.database.manager import database_path
            root, home = Path(sys.argv[1]), Path(sys.argv[2])
            storage = provider.SQLiteConversationStorageProvider(database_path(home))
            reader = composition.AppPluginListReader(
                storage_provider=storage, app_home=home, plugin_source_roots=(root,))
            before = "PIL" in sys.modules
            entry = reader.list_plugins().entries[0]
            result = {"before": before, "listed": "PIL" in sys.modules, "opens": list(opened)}
            opened.clear()
            digest = entry.preview.descriptor_digest
            reader.read_plugin_preview(plugin_id=entry.plugin_id, descriptor_digest=digest)
            result |= {"read_opens": len(opened), "read": "PIL" in sys.modules}
            print(json.dumps(result))
            """
        )
        environment = os.environ | {"PYTHONPATH": str(PROJECT_ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
        completed = subprocess.run(
            [sys.executable, "-B", "-c", script, str(self.plugins), str(self.home)],
            capture_output=True,
            text=True,
            env=environment,
            timeout=120,
            check=True,
        )
        result = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertEqual(
            result, {"before": False, "listed": False, "opens": [], "read_opens": 1, "read": True}
        )

    def test_declarations_add_no_identity_and_runtime_artifacts_cover_their_bytes(self) -> None:
        self.write(self.prose)
        with self.client() as client:
            before = self.entry(client)
            self.write()
            after = self.entry(client)
        self.assertIsNone(before.pop("preview"))
        self.assertIsNotNone(after.pop("preview"))
        self.assertEqual(after, before)
        (self.root / "stage-home").mkdir()

        def revision() -> str:
            return stage_plugin_runtime_artifacts(
                app_home=self.root / "stage-home",
                plugin_id=PLUGIN_ID,
                source_root=self.directory,
                artifact_paths=("registry/preview.png",),
            ).runtime_artifact_revision

        first = revision()
        self.assertEqual(revision(), first)
        self.image.write_bytes(encode(solid(64, 48, color=(9, 9, 9)), "PNG"))
        self.assertNotEqual(revision(), first)


if __name__ == "__main__":
    unittest.main()
