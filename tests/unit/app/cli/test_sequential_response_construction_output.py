from __future__ import annotations

import copy
import io
import pickle
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from branespace.app.cli.sequential import sequential_response_construction_output as output_module
from branespace.app.cli.sequential.sequential_response_construction_output import (
    LocalCliSequentialResponseConstructionOutput,
    LocalCliSequentialResponseConstructionOutputReceipt,
    LocalCliSequentialResponseConstructionOutputState,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_COMMAND_RESULT_BYTES,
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


class _SecretBaseException(BaseException):
    pass


class _PreflightExceptionBinaryStream(_RecordingBinaryStream):
    def writable(self) -> bool:
        raise _SecretBaseException("candidate-secret-from-preflight")


class LocalCliSequentialResponseConstructionOutputTests(unittest.TestCase):
    def test_full_write_and_flush_succeeds_exactly_once(self) -> None:
        stream = _RecordingBinaryStream()
        output = LocalCliSequentialResponseConstructionOutput(stream)

        receipt = output.handoff(b'{"schema_id":"agent.run.sequential.command_result.v2"}')

        self.assertIs(
            receipt.state,
            LocalCliSequentialResponseConstructionOutputState.SUCCEEDED,
        )
        self.assertEqual(
            stream.getvalue(),
            b'{"schema_id":"agent.run.sequential.command_result.v2"}\n',
        )
        self.assertEqual(stream.write_calls, 1)
        self.assertEqual(stream.flush_calls, 1)
        with self.assertRaisesRegex(RuntimeError, "handoff is consumed"):
            output.handoff(b"{}")
        self.assertEqual(stream.write_calls, 1)
        self.assertEqual(stream.flush_calls, 1)

    def test_explicit_short_write_flushes_once_and_is_known_failure(self) -> None:
        stream = _RecordingBinaryStream()
        stream.write_result = 2
        output = LocalCliSequentialResponseConstructionOutput(stream)

        receipt = output.handoff(b"{}")

        self.assertIs(
            receipt.state,
            LocalCliSequentialResponseConstructionOutputState.SHORT_WRITE,
        )
        self.assertEqual(stream.getvalue(), b"{}")
        self.assertEqual(stream.write_calls, 1)
        self.assertEqual(stream.flush_calls, 1)
        with self.assertRaises(RuntimeError):
            output.handoff(b"{}")

    def test_write_base_exception_is_unknown_without_a_flush_or_retry(self) -> None:
        stream = _RecordingBinaryStream()
        stream.write_error = _SecretBaseException("candidate-secret-from-write")
        output = LocalCliSequentialResponseConstructionOutput(stream)

        receipt = output.handoff(b'{"private":"candidate-secret"}')

        self.assertIs(
            receipt.state,
            LocalCliSequentialResponseConstructionOutputState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(stream.write_calls, 1)
        self.assertEqual(stream.flush_calls, 0)
        self.assertNotIn("candidate-secret", repr(receipt))
        with self.assertRaises(RuntimeError):
            output.handoff(b"{}")

    def test_flush_base_exception_is_unknown_without_a_second_write(self) -> None:
        stream = _RecordingBinaryStream()
        stream.flush_error = _SecretBaseException("candidate-secret-from-flush")
        output = LocalCliSequentialResponseConstructionOutput(stream)

        receipt = output.handoff(b'{"private":"candidate-secret"}')

        self.assertIs(
            receipt.state,
            LocalCliSequentialResponseConstructionOutputState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(stream.write_calls, 1)
        self.assertEqual(stream.flush_calls, 1)
        self.assertNotIn("candidate-secret", repr(receipt))
        with self.assertRaises(RuntimeError):
            output.handoff(b"{}")

    def test_receipt_failure_after_write_and_flush_is_unknown_without_retry(self) -> None:
        stream = _RecordingBinaryStream()
        output = LocalCliSequentialResponseConstructionOutput(stream)

        with patch.object(
            output_module,
            "_receipt",
            side_effect=_SecretBaseException("candidate-secret-from-receipt"),
        ):
            receipt = output.handoff(b'{"private":"candidate-secret"}')

        self.assertIs(
            receipt.state,
            LocalCliSequentialResponseConstructionOutputState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(stream.write_calls, 1)
        self.assertEqual(stream.flush_calls, 1)
        self.assertEqual(stream.getvalue(), b'{"private":"candidate-secret"}\n')
        with self.assertRaises(RuntimeError):
            output.handoff(b"{}")

    def test_invalid_receipt_after_write_and_flush_is_unknown(self) -> None:
        stream = _RecordingBinaryStream()
        output = LocalCliSequentialResponseConstructionOutput(stream)

        with patch.object(output_module, "_receipt", return_value=object()):
            receipt = output.handoff(b"{}")

        self.assertIs(
            receipt.state,
            LocalCliSequentialResponseConstructionOutputState.OUTCOME_UNKNOWN,
        )
        self.assertEqual((stream.write_calls, stream.flush_calls), (1, 1))

    def test_indeterminate_write_count_is_unknown_after_one_flush(self) -> None:
        for write_result in (None, True, -1, 4, object()):
            with self.subTest(write_result_type=type(write_result).__name__):
                stream = _RecordingBinaryStream()
                stream.write_result = write_result
                output = LocalCliSequentialResponseConstructionOutput(stream)

                receipt = output.handoff(b"{}")

                self.assertIs(
                    receipt.state,
                    LocalCliSequentialResponseConstructionOutputState.OUTCOME_UNKNOWN,
                )
                self.assertEqual(stream.write_calls, 1)
                self.assertEqual(stream.flush_calls, 1)

    def test_invalid_payloads_do_not_consume_the_handoff(self) -> None:
        stream = _RecordingBinaryStream()
        output = LocalCliSequentialResponseConstructionOutput(stream)
        invalid_values = (
            bytearray(b"{}"),
            b'{"private":"candidate-secret"}\n',
            b"x" * (AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_COMMAND_RESULT_BYTES + 1),
        )

        for invalid in invalid_values:
            with self.subTest(invalid_type=type(invalid).__name__):
                with self.assertRaises((TypeError, ValueError)) as raised:
                    output.handoff(invalid)  # type: ignore[arg-type]
                self.assertNotIn("candidate-secret", str(raised.exception))
                self.assertEqual(stream.write_calls, 0)
                self.assertEqual(stream.flush_calls, 0)

        receipt = output.handoff(b"{}")
        self.assertIs(
            receipt.state,
            LocalCliSequentialResponseConstructionOutputState.SUCCEEDED,
        )

    def test_exact_maximum_input_is_accepted_before_the_single_lf(self) -> None:
        stream = _RecordingBinaryStream()
        output = LocalCliSequentialResponseConstructionOutput(stream)
        maximum = b"x" * AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_COMMAND_RESULT_BYTES

        receipt = output.handoff(maximum)

        self.assertIs(
            receipt.state,
            LocalCliSequentialResponseConstructionOutputState.SUCCEEDED,
        )
        self.assertEqual(
            len(stream.getvalue()),
            AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_COMMAND_RESULT_BYTES + 1,
        )
        self.assertTrue(stream.getvalue().endswith(b"\n"))
        self.assertEqual(stream.write_calls, 1)
        self.assertEqual(stream.flush_calls, 1)

    def test_ineligible_stream_is_rejected_before_handoff_claim(self) -> None:
        with self.assertRaisesRegex(TypeError, "stream is ineligible"):
            LocalCliSequentialResponseConstructionOutput(io.StringIO())
        with self.assertRaisesRegex(TypeError, "stream is ineligible"):
            LocalCliSequentialResponseConstructionOutput(object())

        stream = _RecordingBinaryStream()
        output = LocalCliSequentialResponseConstructionOutput(stream)
        stream.eligible = False
        with self.assertRaisesRegex(TypeError, "stream is ineligible"):
            output.handoff(b"candidate-secret")
        self.assertEqual(stream.write_calls, 0)
        self.assertEqual(stream.flush_calls, 0)

        stream.eligible = True
        receipt = output.handoff(b"{}")
        self.assertIs(
            receipt.state,
            LocalCliSequentialResponseConstructionOutputState.SUCCEEDED,
        )

    def test_preflight_exception_is_not_attached_to_the_owned_error(self) -> None:
        with self.assertRaisesRegex(TypeError, "stream is ineligible") as raised:
            LocalCliSequentialResponseConstructionOutput(_PreflightExceptionBinaryStream())

        self.assertIsNone(raised.exception.__context__)
        self.assertIsNone(raised.exception.__cause__)
        self.assertNotIn("candidate-secret", str(raised.exception))
        self.assertNotIn("candidate-secret", repr(raised.exception))

    def test_concurrent_handoffs_share_one_locked_claim(self) -> None:
        stream = _RecordingBinaryStream()
        output = LocalCliSequentialResponseConstructionOutput(stream)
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
        self.assertIs(
            receipt.state,
            LocalCliSequentialResponseConstructionOutputState.SUCCEEDED,
        )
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
        self.assertIs(
            receipt.state,
            LocalCliSequentialResponseConstructionOutputState.SUCCEEDED,
        )


if __name__ == "__main__":
    unittest.main()
