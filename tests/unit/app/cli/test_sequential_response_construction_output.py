from __future__ import annotations

import copy
import io
import pickle
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from branespace.app.cli.sequential.sequential_response_construction_output import (
    LocalCliSequentialResponseConstructionOutput,
    LocalCliSequentialResponseConstructionOutputReceipt,
)
from branespace.app.cli.sequential.sequential_response_construction_output import (
    LocalCliSequentialResponseConstructionOutputState as OutputState,
)

_USE_DEFAULT_WRITE = object()


class _RecordingBinaryStream(io.BytesIO):
    def __init__(self) -> None:
        super().__init__()
        self.write_calls = 0
        self.flush_calls = 0
        self.write_result: object = _USE_DEFAULT_WRITE
        self.write_error: BaseException | None = None
        self.flush_error: BaseException | None = None
        self.eligible = True

    def writable(self) -> bool:
        return self.eligible and super().writable()

    def write(self, data: bytes) -> int | object:
        self.write_calls += 1
        if self.write_error is not None:
            raise self.write_error
        if self.write_result is _USE_DEFAULT_WRITE:
            return super().write(data)
        if type(self.write_result) is int and 0 <= self.write_result <= len(data):
            super().write(data[: self.write_result])
        return self.write_result

    def flush(self) -> None:
        self.flush_calls += 1
        if self.flush_error is not None:
            raise self.flush_error
        super().flush()


def _recording_output():
    stream = _RecordingBinaryStream()
    return stream, LocalCliSequentialResponseConstructionOutput(stream)


class _SecretBaseException(BaseException):
    pass


class _PreflightExceptionBinaryStream(_RecordingBinaryStream):
    def writable(self) -> bool:
        raise _SecretBaseException("candidate-secret-from-preflight")


class LocalCliSequentialResponseConstructionOutputTests(unittest.TestCase):
    def test_explicit_short_write_flushes_once_and_is_known_failure(self) -> None:
        stream = _RecordingBinaryStream()
        stream.write_result = 2
        output = LocalCliSequentialResponseConstructionOutput(stream)

        receipt = output.handoff(b"{}")

        self.assertIs(receipt.state, OutputState.SHORT_WRITE)
        self.assertEqual(stream.getvalue(), b"{}")
        self.assertEqual(stream.write_calls, 1)
        self.assertEqual(stream.flush_calls, 1)
        with self.assertRaises(RuntimeError):
            output.handoff(b"{}")

    def test_flush_base_exception_is_unknown_without_a_second_write(self) -> None:
        stream = _RecordingBinaryStream()
        stream.flush_error = _SecretBaseException("candidate-secret-from-flush")
        self._assert_unknown_handoff(stream, expected_flushes=1)

    def _assert_unknown_handoff(self, stream, *, expected_flushes: int) -> None:
        output = LocalCliSequentialResponseConstructionOutput(stream)

        receipt = output.handoff(b'{"private":"candidate-secret"}')

        self.assertIs(receipt.state, OutputState.OUTCOME_UNKNOWN)
        self.assertEqual(stream.write_calls, 1)
        self.assertEqual(stream.flush_calls, expected_flushes)
        self.assertNotIn("candidate-secret", repr(receipt))
        with self.assertRaises(RuntimeError):
            output.handoff(b"{}")

    def test_preflight_exception_is_not_attached_to_the_owned_error(self) -> None:
        with self.assertRaisesRegex(TypeError, "stream is ineligible") as raised:
            LocalCliSequentialResponseConstructionOutput(_PreflightExceptionBinaryStream())

        self.assertIsNone(raised.exception.__context__)
        self.assertIsNone(raised.exception.__cause__)
        self.assertNotIn("candidate-secret", str(raised.exception))
        self.assertNotIn("candidate-secret", repr(raised.exception))

    def test_concurrent_handoffs_share_one_locked_claim(self) -> None:
        stream, output = _recording_output()
        ready = threading.Barrier(2)

        def handoff() -> object:
            ready.wait()
            try:
                return output.handoff(b"{}")
            except RuntimeError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = tuple(pool.map(lambda _: handoff(), range(2)))

        self.assertEqual(
            sum(
                type(value) is LocalCliSequentialResponseConstructionOutputReceipt
                for value in outcomes
            ),
            1,
        )
        self.assertEqual(sum(type(value) is RuntimeError for value in outcomes), 1)
        receipt = next(
            value
            for value in outcomes
            if type(value) is LocalCliSequentialResponseConstructionOutputReceipt
        )
        self.assertIs(receipt.state, OutputState.SUCCEEDED)
        self.assertEqual(stream.write_calls, 1)
        self.assertEqual(stream.flush_calls, 1)

    def test_output_object_is_redacted_and_cannot_be_copied_or_pickled(self) -> None:
        output = LocalCliSequentialResponseConstructionOutput(_RecordingBinaryStream())

        self.assertEqual(repr(output), "<LocalCliSequentialResponseConstructionOutput>")
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.subTest(operation=operation.__name__):
                with self.assertRaisesRegex(TypeError, "process-local") as raised:
                    operation(output)
                self.assertNotIn("candidate-secret", repr(raised.exception))

        receipt = output.handoff(b"{}")
        self.assertIs(receipt.state, OutputState.SUCCEEDED)


if __name__ == "__main__":
    unittest.main()
