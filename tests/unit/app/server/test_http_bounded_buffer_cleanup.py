from __future__ import annotations

import asyncio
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


def _make_recording_bytearray(records: list[tuple[int, bytes]]):
    class _RecordingByteArray(bytearray):
        def clear(self) -> None:
            records.append((len(self), bytes(self)))
            super().clear()

    return _RecordingByteArray


class WipeBytearrayTests(unittest.TestCase):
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


class BoundedJsonRequestParserCleanupTests(unittest.TestCase):
    def assert_rejected(
        self, chunks, *, wiped, status=400, detail="Malformed JSON request body.", **options
    ) -> None:
        records: list[tuple[int, bytes]] = []
        with (
            patch.object(request_validation, "bytearray", _make_recording_bytearray(records)),
            self.assertRaises(HTTPException) as ctx,
        ):
            asyncio.run(
                request_validation.parse_bounded_json_body(_StreamRequest(chunks), **options)
            )
        self.assertEqual(ctx.exception.status_code, status)
        self.assertEqual(ctx.exception.detail, detail)
        self.assertEqual(ctx.exception.headers, options.get("headers"))
        self.assertEqual(records, [(wiped, bytes(wiped))])

    def test_empty_body_rejected_and_buffer_cleared(self) -> None:
        self.assert_rejected((), wiped=0, maximum_bytes=1024, headers={"Cache-Control": "no-store"})


class ArtifactImportParserCleanupTests(unittest.TestCase):
    def assert_rejected(self, chunks, *, wiped, status, detail) -> None:
        records: list[tuple[int, bytes]] = []
        with (
            patch.object(artifact_routes, "bytearray", _make_recording_bytearray(records)),
            self.assertRaises(HTTPException) as ctx,
        ):
            asyncio.run(artifact_routes.parse_artifact_import_envelope(_StreamRequest(chunks)))
        self.assertEqual(ctx.exception.status_code, status)
        self.assertEqual(ctx.exception.detail, detail)
        self.assertEqual(ctx.exception.headers, {"Cache-Control": "no-store"})
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][0], wiped)
        self.assertEqual(records[0][1], bytes(wiped))

    def test_empty_body_rejected_and_buffer_cleared(self) -> None:
        self.assert_rejected((), wiped=0, status=400, detail="Malformed artifact import body.")


if __name__ == "__main__":
    unittest.main()
