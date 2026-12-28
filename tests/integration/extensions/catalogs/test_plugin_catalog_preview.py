"""Plugin preview declarations, bound reads, no-follow file access and still-image admission."""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from PIL import Image, ImageFile, PngImagePlugin, WebPImagePlugin

from branespace.app.runtime.plugins import catalog_metadata
from branespace.app.runtime.plugins.catalog_metadata import (
    PluginCatalogPreview,
    read_plugin_catalog,
    read_plugin_catalog_metadata,
    read_plugin_catalog_preview,
)
from branespace.app.runtime.plugins.sources import discover_source_plugins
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
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.integration.extensions.lifecycle.test_http_plugin_lifecycle import route_app
from tests.support.architecture.paths import PROJECT_ROOT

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


def retag(frame: bytes, tag: int) -> bytes:
    return tag.to_bytes(3, "little") + frame[3:]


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


class PluginPreviewFileAccessTests(PreviewFixture):
    def read(self, root: Path | None = None, folders=("settings",)) -> bytes | None:
        return read_plugin_catalog_preview(root or self.plugins, folders, PLUGIN_ID, lambda _: True)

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


class StillImageAdmissionTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
