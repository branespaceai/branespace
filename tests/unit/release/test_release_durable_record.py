from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from tools.release_foundation.durable_record import publish_durable_record
from tools.release_foundation.errors import ReleaseValidationError


class DurableReleaseRecordTests(unittest.TestCase):
    def test_publishes_one_private_record_without_leaving_pending_material(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary).resolve() / "record.json"

            found, contents = publish_durable_record(
                destination,
                create_bytes=lambda: b'{"valid":true}',
                validate_bytes=_validate,
            )

            self.assertEqual(found, destination)
            self.assertEqual(contents, b'{"valid":true}')
            self.assertEqual(destination.read_bytes(), contents)
            self.assertFalse(_pending(destination).exists())

    def test_resumes_a_valid_pending_record_without_regenerating(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary).resolve() / "record.json"
            pending = _private_file(_pending(destination), b'{"valid":true}')
            create = Mock(side_effect=AssertionError("must not regenerate"))

            _found, contents = publish_durable_record(
                destination,
                create_bytes=create,
                validate_bytes=_validate,
            )

            self.assertEqual(contents, b'{"valid":true}')
            self.assertFalse(pending.exists())
            create.assert_not_called()

    def test_recognizes_an_idempotent_valid_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            destination = _private_file(
                Path(temporary).resolve() / "record.json",
                b'{"valid":true}',
            )
            create = Mock(side_effect=AssertionError("must not regenerate"))

            _found, contents = publish_durable_record(
                destination,
                create_bytes=create,
                validate_bytes=_validate,
            )

            self.assertEqual(contents, b'{"valid":true}')
            create.assert_not_called()

    def test_recovers_a_crash_after_link_before_pending_unlink(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary).resolve() / "record.json"
            pending = _private_file(_pending(destination), b'{"valid":true}')
            os.link(pending, destination)
            self.assertEqual(destination.stat().st_nlink, 2)

            publish_durable_record(
                destination,
                create_bytes=lambda: b"unused",
                validate_bytes=_validate,
            )

            self.assertFalse(pending.exists())
            self.assertEqual(destination.stat().st_nlink, 1)
            self.assertEqual(destination.read_bytes(), b'{"valid":true}')

    def test_preserves_invalid_foreign_output_and_pending_records(self) -> None:
        for pending_only in (False, True):
            with (
                self.subTest(pending_only=pending_only),
                tempfile.TemporaryDirectory() as temporary,
            ):
                destination = Path(temporary).resolve() / "record.json"
                foreign = _pending(destination) if pending_only else destination
                _private_file(foreign, b"foreign")

                with self.assertRaisesRegex(ReleaseValidationError, "invalid record"):
                    publish_durable_record(
                        destination,
                        create_bytes=lambda: b'{"valid":true}',
                        validate_bytes=_validate,
                    )

                self.assertEqual(foreign.read_bytes(), b"foreign")


def _pending(destination: Path) -> Path:
    return destination.with_name(f".{destination.name}.pending")


def _private_file(path: Path, contents: bytes) -> Path:
    path.write_bytes(contents)
    path.chmod(0o600)
    return path


def _validate(contents: bytes) -> None:
    if contents != b'{"valid":true}':
        raise ReleaseValidationError("invalid record")


if __name__ == "__main__":
    unittest.main()
