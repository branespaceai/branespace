from __future__ import annotations

import asyncio
import ctypes
import json
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from branespace.surfaces.http.features.artifacts import routes as artifact_routes
from branespace.surfaces.http.transport import request_validation


class _StreamRequest:
    def __init__(self, chunks: tuple[object, ...]) -> None:
        self._chunks = chunks

    async def stream(self):
        for chunk in self._chunks:
            yield chunk


def _chunked(payload: bytes, chunk_size: int) -> tuple[bytes, ...]:
    if not payload:
        return ()
    return tuple(payload[i : i + chunk_size] for i in range(0, len(payload), chunk_size))


def _make_recording_bytearray(records: list[tuple[int, bytes]]):
    class _RecordingByteArray(bytearray):
        def clear(self) -> None:
            records.append((len(self), bytes(self)))
            super().clear()

    return _RecordingByteArray


def _artifact_envelope(metadata: bytes, content: bytes) -> bytes:
    return len(metadata).to_bytes(4, "big") + metadata + content


class WipeBytearrayTests(unittest.TestCase):
    def test_empty_small_exact_and_partial_final_blocks_wipe_before_clear(self) -> None:
        block = request_validation._ZERO_WIPE_BLOCK_SIZE
        sizes = (0, 1, 17, block - 1, block, block + 1, block + 37, 2 * block, 3 * block + 13)
        for size in sizes:
            with self.subTest(size=size):
                records: list[tuple[int, bytes]] = []
                cls = _make_recording_bytearray(records)
                buf = cls(b"\xab" * size)
                request_validation.wipe_bytearray(buf)
                self.assertEqual(len(buf), 0)
                self.assertEqual(len(records), 1)
                recorded_len, snapshot = records[0]
                self.assertEqual(recorded_len, size)
                self.assertEqual(snapshot, b"\x00" * size)

    def test_bounded_overwrite_does_not_allocate_full_buffer_copy(self) -> None:
        # The peak is process-wide. Keep the test runner's tracing history intact.
        probe = textwrap.dedent(
            """\
            import tracemalloc
            from branespace.surfaces.http.transport.request_validation import wipe_bytearray

            buf = bytearray(b"Z") * (2 * 1024 * 1024 + 19)
            tracemalloc.stop()
            tracemalloc.start()
            wipe_bytearray(buf)
            print(len(buf), tracemalloc.get_traced_memory()[1])
            """
        )
        output = subprocess.check_output(
            [sys.executable, "-c", probe], cwd=Path(__file__).resolve().parents[4], text=True
        )
        length, peak = map(int, output.split())
        self.assertEqual(length, 0)
        self.assertLess(peak, request_validation._ZERO_WIPE_BLOCK_SIZE)

    def test_rejects_non_bytearray_buffer(self) -> None:
        for invalid in (b"abc", memoryview(bytearray(4)), [1, 2, 3]):
            with self.subTest(invalid=type(invalid).__name__), self.assertRaises(TypeError):
                request_validation.wipe_bytearray(invalid)  # type: ignore[arg-type]

    def test_overwrites_backing_buffer_in_place_without_reallocation(self) -> None:
        size = request_validation._ZERO_WIPE_BLOCK_SIZE + 29
        observed: dict[str, object] = {}

        class _AddressTrackedByteArray(bytearray):
            def clear(self) -> None:
                c_arr = (ctypes.c_ubyte * len(self)).from_buffer(self)
                observed["after_addr"] = ctypes.addressof(c_arr)
                observed["snapshot"] = bytes(c_arr)
                del c_arr
                super().clear()

        buf = _AddressTrackedByteArray(b"\xa5" * size)
        before_arr = (ctypes.c_ubyte * len(buf)).from_buffer(buf)
        before_addr = ctypes.addressof(before_arr)
        del before_arr

        request_validation.wipe_bytearray(buf)
        self.assertEqual(len(buf), 0)
        self.assertEqual(observed["after_addr"], before_addr)
        self.assertEqual(observed["snapshot"], b"\x00" * size)


class BoundedJsonRequestParserCleanupTests(unittest.TestCase):
    def test_empty_body_rejected_and_buffer_cleared(self) -> None:
        records: list[tuple[int, bytes]] = []
        headers = {"Cache-Control": "no-store"}
        with (
            patch.object(request_validation, "bytearray", _make_recording_bytearray(records)),
            self.assertRaises(HTTPException) as ctx,
        ):
            asyncio.run(
                request_validation.parse_bounded_json_body(
                    _StreamRequest(()),
                    maximum_bytes=1024,
                    headers=headers,
                )
            )
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(ctx.exception.detail, "Malformed JSON request body.")
        self.assertEqual(ctx.exception.headers, headers)
        self.assertEqual(records, [(0, b"")])

    def test_successful_parse_with_partial_final_block_wipes_populated_bytes_before_clear(
        self,
    ) -> None:
        block = request_validation._ZERO_WIPE_BLOCK_SIZE
        text = "x" * (block + 73)
        payload = json.dumps({"secret": text}).encode("utf-8")
        self.assertGreater(len(payload), block)
        self.assertNotEqual(len(payload) % block, 0)

        records: list[tuple[int, bytes]] = []
        with patch.object(request_validation, "bytearray", _make_recording_bytearray(records)):
            parsed = asyncio.run(
                request_validation.parse_bounded_json_body(
                    _StreamRequest(_chunked(payload, 16_384)),
                    maximum_bytes=len(payload),
                    reject_duplicate_keys=True,
                )
            )
        self.assertEqual(parsed, {"secret": text})
        self.assertEqual(len(records), 1)
        recorded_len, snapshot = records[0]
        self.assertEqual(recorded_len, len(payload))
        self.assertEqual(snapshot, b"\x00" * len(payload))

    def test_rejected_inputs_preserve_limits_errors_and_wipe_buffer(self) -> None:
        block = request_validation._ZERO_WIPE_BLOCK_SIZE
        headers = {"Cache-Control": "no-store"}

        # 1) Oversized payload across multiple blocks -> 413, wipes populated prefix before clear.
        prefix_chunk = b'{"k":"' + (b"a" * (block + 11))
        overflow_chunk = b"b" * 100
        records_413: list[tuple[int, bytes]] = []
        with (
            patch.object(request_validation, "bytearray", _make_recording_bytearray(records_413)),
            self.assertRaises(HTTPException) as ctx_413,
        ):
            asyncio.run(
                request_validation.parse_bounded_json_body(
                    _StreamRequest((prefix_chunk, overflow_chunk)),
                    maximum_bytes=len(prefix_chunk) + 10,
                    headers=headers,
                )
            )
        self.assertEqual(ctx_413.exception.status_code, 413)
        self.assertEqual(ctx_413.exception.detail, "JSON request body is too large.")
        self.assertEqual(ctx_413.exception.headers, headers)
        self.assertEqual(records_413, [(len(prefix_chunk), b"\x00" * len(prefix_chunk))])

        # 2) Malformed JSON -> 400, wipes entire buffered payload.
        malformed = b'{"bad": ' + (b"z" * (block + 5))
        records_400: list[tuple[int, bytes]] = []
        with (
            patch.object(request_validation, "bytearray", _make_recording_bytearray(records_400)),
            self.assertRaises(HTTPException) as ctx_400,
        ):
            asyncio.run(
                request_validation.parse_bounded_json_body(
                    _StreamRequest(_chunked(malformed, 8192)),
                    maximum_bytes=len(malformed) + 16,
                    headers=headers,
                )
            )
        self.assertEqual(ctx_400.exception.status_code, 400)
        self.assertEqual(ctx_400.exception.detail, "Malformed JSON request body.")
        self.assertEqual(records_400, [(len(malformed), b"\x00" * len(malformed))])

        # 3) Duplicate keys when reject_duplicate_keys=True -> 400, wipes buffer.
        duplicate = b'{"a":1,"a":2}'
        records_dup: list[tuple[int, bytes]] = []
        with (
            patch.object(request_validation, "bytearray", _make_recording_bytearray(records_dup)),
            self.assertRaises(HTTPException) as ctx_dup,
        ):
            asyncio.run(
                request_validation.parse_bounded_json_body(
                    _StreamRequest((duplicate,)),
                    maximum_bytes=256,
                    reject_duplicate_keys=True,
                )
            )
        self.assertEqual(ctx_dup.exception.status_code, 400)
        self.assertEqual(records_dup, [(len(duplicate), b"\x00" * len(duplicate))])

        # 4) Invalid stream chunk type -> 400, wipes already-read bytes.
        first = b'{"partial":'
        records_chunk: list[tuple[int, bytes]] = []
        with (
            patch.object(request_validation, "bytearray", _make_recording_bytearray(records_chunk)),
            self.assertRaises(HTTPException) as ctx_chunk,
        ):
            asyncio.run(
                request_validation.parse_bounded_json_body(
                    _StreamRequest((first, "not-bytes")),
                    maximum_bytes=256,
                )
            )
        self.assertEqual(ctx_chunk.exception.status_code, 400)
        self.assertEqual(records_chunk, [(len(first), b"\x00" * len(first))])

        # 5) Empty-chunk stream -> 400, cleared cleanly.
        records_empty_chunks: list[tuple[int, bytes]] = []
        with (
            patch.object(
                request_validation, "bytearray", _make_recording_bytearray(records_empty_chunks)
            ),
            self.assertRaises(HTTPException) as ctx_empty_chunks,
        ):
            asyncio.run(
                request_validation.parse_bounded_json_body(
                    _StreamRequest((b"", b"")),
                    maximum_bytes=256,
                )
            )
        self.assertEqual(ctx_empty_chunks.exception.status_code, 400)
        self.assertEqual(records_empty_chunks, [(0, b"")])

        # 6) Mid-stream asyncio.CancelledError propagates and wipes partial buffered bytes.
        partial = b'{"secret":"' + (b"s" * (block + 7))

        class _CancellingRequest:
            async def stream(self):
                yield partial
                raise asyncio.CancelledError

        records_cancel: list[tuple[int, bytes]] = []
        with (
            patch.object(
                request_validation, "bytearray", _make_recording_bytearray(records_cancel)
            ),
            self.assertRaises(asyncio.CancelledError),
        ):
            asyncio.run(
                request_validation.parse_bounded_json_body(
                    _CancellingRequest(),
                    maximum_bytes=len(partial) + 64,
                )
            )
        self.assertEqual(records_cancel, [(len(partial), b"\x00" * len(partial))])


class ArtifactImportParserCleanupTests(unittest.TestCase):
    def test_empty_body_rejected_and_buffer_cleared(self) -> None:
        records: list[tuple[int, bytes]] = []
        with (
            patch.object(artifact_routes, "bytearray", _make_recording_bytearray(records)),
            self.assertRaises(HTTPException) as ctx,
        ):
            asyncio.run(artifact_routes.parse_artifact_import_envelope(_StreamRequest(())))
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(ctx.exception.detail, "Malformed artifact import body.")
        self.assertEqual(ctx.exception.headers, {"Cache-Control": "no-store"})
        self.assertEqual(records, [(0, b"")])

    def test_successful_parse_with_partial_final_block_wipes_envelope_and_preserves_content(
        self,
    ) -> None:
        block = request_validation._ZERO_WIPE_BLOCK_SIZE
        meta_bytes = json.dumps(
            {"display_name": "report.bin", "media_type": "application/octet-stream"},
            separators=(",", ":"),
        ).encode("utf-8")
        content = bytes((i % 251) + 1 for i in range(block + 91))
        envelope = _artifact_envelope(meta_bytes, content)
        self.assertNotEqual(len(envelope) % block, 0)

        records: list[tuple[int, bytes]] = []
        with patch.object(artifact_routes, "bytearray", _make_recording_bytearray(records)):
            metadata, parsed_content = asyncio.run(
                artifact_routes.parse_artifact_import_envelope(
                    _StreamRequest(_chunked(envelope, 16_384))
                )
            )
        self.assertEqual(metadata.display_name, "report.bin")
        self.assertEqual(metadata.media_type, "application/octet-stream")
        self.assertEqual(parsed_content, content)
        self.assertEqual(records, [(len(envelope), b"\x00" * len(envelope))])

    def test_rejected_artifact_envelopes_preserve_limits_errors_and_wipe_buffer(self) -> None:
        meta_bytes = b'{"display_name":"huge.bin","media_type":"application/octet-stream"}'

        # 1) Content exceeds 16 MiB while total envelope fits under MAX_ARTIFACT_IMPORT_ENVELOPE_BYTES -> 413.
        oversized_content = b"\x7f" * (artifact_routes.MAX_ARTIFACT_CONTENT_BYTES + 1)
        envelope_413_content = _artifact_envelope(meta_bytes, oversized_content)
        self.assertLessEqual(
            len(envelope_413_content), artifact_routes.MAX_ARTIFACT_IMPORT_ENVELOPE_BYTES
        )
        records_content: list[tuple[int, bytes]] = []
        with (
            patch.object(artifact_routes, "bytearray", _make_recording_bytearray(records_content)),
            self.assertRaises(HTTPException) as ctx_content,
        ):
            asyncio.run(
                artifact_routes.parse_artifact_import_envelope(
                    _StreamRequest((envelope_413_content,))
                )
            )
        self.assertEqual(ctx_content.exception.status_code, 413)
        self.assertEqual(
            ctx_content.exception.detail, "Artifact content exceeds the 16 MiB import limit."
        )
        self.assertEqual(ctx_content.exception.headers, {"Cache-Control": "no-store"})
        self.assertEqual(len(records_content), 1)
        self.assertEqual(records_content[0][0], len(envelope_413_content))
        self.assertEqual(records_content[0][1], b"\x00" * len(envelope_413_content))

        # 2) Envelope exceeds MAX_ARTIFACT_IMPORT_ENVELOPE_BYTES -> 413, wipes already-read chunk.
        first = b"\x55" * (request_validation._ZERO_WIPE_BLOCK_SIZE + 5)
        huge_second = b"\x66" * artifact_routes.MAX_ARTIFACT_IMPORT_ENVELOPE_BYTES
        records_env: list[tuple[int, bytes]] = []
        with (
            patch.object(artifact_routes, "bytearray", _make_recording_bytearray(records_env)),
            self.assertRaises(HTTPException) as ctx_env,
        ):
            asyncio.run(
                artifact_routes.parse_artifact_import_envelope(_StreamRequest((first, huge_second)))
            )
        self.assertEqual(ctx_env.exception.status_code, 413)
        self.assertEqual(ctx_env.exception.detail, "Artifact import body is too large.")
        self.assertEqual(records_env, [(len(first), b"\x00" * len(first))])

        # 3) Invalid metadata length -> 422, wipes buffer.
        bad_len = (0).to_bytes(4, "big") + b"payload"
        records_422: list[tuple[int, bytes]] = []
        with (
            patch.object(artifact_routes, "bytearray", _make_recording_bytearray(records_422)),
            self.assertRaises(HTTPException) as ctx_422,
        ):
            asyncio.run(artifact_routes.parse_artifact_import_envelope(_StreamRequest((bad_len,))))
        self.assertEqual(ctx_422.exception.status_code, 422)
        self.assertEqual(ctx_422.exception.detail, "Artifact import metadata length is invalid.")
        self.assertEqual(records_422, [(len(bad_len), b"\x00" * len(bad_len))])

        # 4) Truncated envelope -> 400, wipes buffer.
        truncated = (50).to_bytes(4, "big") + b'{"display_name":"short"}'
        records_trunc: list[tuple[int, bytes]] = []
        with (
            patch.object(artifact_routes, "bytearray", _make_recording_bytearray(records_trunc)),
            self.assertRaises(HTTPException) as ctx_trunc,
        ):
            asyncio.run(
                artifact_routes.parse_artifact_import_envelope(_StreamRequest((truncated,)))
            )
        self.assertEqual(ctx_trunc.exception.status_code, 400)
        self.assertEqual(ctx_trunc.exception.detail, "Malformed artifact import body.")
        self.assertEqual(records_trunc, [(len(truncated), b"\x00" * len(truncated))])

        # 5) Malformed metadata JSON -> 400, wipes buffer.
        bad_meta = _artifact_envelope(b'{"display_name":', b"secret-content")
        records_bad_meta: list[tuple[int, bytes]] = []
        with (
            patch.object(artifact_routes, "bytearray", _make_recording_bytearray(records_bad_meta)),
            self.assertRaises(HTTPException) as ctx_bad_meta,
        ):
            asyncio.run(artifact_routes.parse_artifact_import_envelope(_StreamRequest((bad_meta,))))
        self.assertEqual(ctx_bad_meta.exception.status_code, 400)
        self.assertEqual(ctx_bad_meta.exception.detail, "Malformed artifact import metadata.")
        self.assertEqual(records_bad_meta, [(len(bad_meta), b"\x00" * len(bad_meta))])

        # 6) Valid empty-content artifact envelope succeeds and wipes header + metadata.
        empty_content_env = _artifact_envelope(meta_bytes, b"")
        records_empty_content: list[tuple[int, bytes]] = []
        with patch.object(
            artifact_routes, "bytearray", _make_recording_bytearray(records_empty_content)
        ):
            meta_out, content_out = asyncio.run(
                artifact_routes.parse_artifact_import_envelope(_StreamRequest((empty_content_env,)))
            )
        self.assertEqual(meta_out.display_name, "huge.bin")
        self.assertEqual(content_out, b"")
        self.assertEqual(
            records_empty_content,
            [(len(empty_content_env), b"\x00" * len(empty_content_env))],
        )

        # 7) Mid-stream asyncio.CancelledError propagates and wipes partial envelope bytes.
        partial_env = _artifact_envelope(
            meta_bytes, b"\xcd" * (request_validation._ZERO_WIPE_BLOCK_SIZE + 9)
        )

        class _CancellingArtifactRequest:
            async def stream(self):
                yield partial_env
                raise asyncio.CancelledError

        records_cancel: list[tuple[int, bytes]] = []
        with (
            patch.object(artifact_routes, "bytearray", _make_recording_bytearray(records_cancel)),
            self.assertRaises(asyncio.CancelledError),
        ):
            asyncio.run(
                artifact_routes.parse_artifact_import_envelope(_CancellingArtifactRequest())
            )
        self.assertEqual(records_cancel, [(len(partial_env), b"\x00" * len(partial_env))])


if __name__ == "__main__":
    unittest.main()
