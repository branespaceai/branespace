from __future__ import annotations

import copy
import json
import pickle
import socket
import time
import unittest
from dataclasses import FrozenInstanceError, replace
from uuid import uuid4

from branespace.app.runtime.computer_supervisor_wire import (
    _COMPUTER_SUPERVISOR_CONTROL_MAX_FRAME_BYTES,
    _COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
    _COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES,
    _COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS,
    _COMPUTER_SUPERVISOR_HANDSHAKE_FRAME_KIND,
    _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES,
    _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
    _COMPUTER_SUPERVISOR_LENGTH_PREFIX_BYTES,
    _COMPUTER_SUPERVISOR_WIRE_FAILURE,
    _ComputerSupervisorHandshakeIdentity,
    _ComputerSupervisorWireError,
    _decode_canonical_object,
    _handshake_body,
    _receive_computer_supervisor_handshake,
    _receive_envelope,
    _receive_frame_bytes,
    _require_expected_computer_supervisor_handshake,
    _send_computer_supervisor_handshake,
    _send_envelope,
    _send_exact,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

_DIGEST_A = "sha256:" + ("a" * 64)
_DIGEST_B = "sha256:" + ("b" * 64)
_DIGEST_C = "sha256:" + ("c" * 64)
_DIGEST_D = "sha256:" + ("d" * 64)
_DIGEST_E = "sha256:" + ("e" * 64)


def _identity() -> _ComputerSupervisorHandshakeIdentity:
    return _ComputerSupervisorHandshakeIdentity(
        provider_id="computer.local.macos",
        provider_plugin_id="ai.branespace.computer.local_macos",
        capability_name="computer.execute",
        activated_manifest_digest=_DIGEST_A,
        runtime_artifact_revision=_DIGEST_B,
        contract_steward_plugin_id="ai.branespace.core.computer_resources",
        contract_id="computer.execute.trusted_host.posix_argv.v1",
        contract_digest=_DIGEST_C,
        resource_descriptor_revision=_DIGEST_D,
        binding_digest=_DIGEST_E,
        launch_nonce=str(uuid4()),
        worker_generation_id=str(uuid4()),
    )


def _deadline(*, seconds: float = 1.0) -> int:
    return time.monotonic_ns() + int(seconds * 1_000_000_000)


def _canonical_handshake_frame(
    identity: _ComputerSupervisorHandshakeIdentity | None = None,
) -> bytes:
    exact_identity = _identity() if identity is None else identity
    return canonical_json_bytes(
        {
            "body": _handshake_body(exact_identity),
            "kind": _COMPUTER_SUPERVISOR_HANDSHAKE_FRAME_KIND,
        }
    )


def _framed(value: bytes) -> bytes:
    return len(value).to_bytes(_COMPUTER_SUPERVISOR_LENGTH_PREFIX_BYTES, "big") + value


def _send_raw_then_receive_handshake(value: bytes) -> _ComputerSupervisorHandshakeIdentity:
    sender, receiver = socket.socketpair()
    try:
        sender.sendall(_framed(value))
        return _receive_computer_supervisor_handshake(
            receiver,
            deadline_monotonic_ns=_deadline(),
        )
    finally:
        sender.close()
        receiver.close()


class ComputerSupervisorWireHandshakeTests(unittest.TestCase):
    def test_handshake_uses_fixed_big_endian_prefix_and_canonical_json(self) -> None:
        sender, receiver = socket.socketpair()
        identity = _identity()
        expected = _canonical_handshake_frame(identity)
        try:
            _send_computer_supervisor_handshake(
                sender,
                identity,
                deadline_monotonic_ns=_deadline(),
            )
            prefix = receiver.recv(_COMPUTER_SUPERVISOR_LENGTH_PREFIX_BYTES)
            self.assertEqual(prefix, len(expected).to_bytes(4, "big"))
            self.assertEqual(receiver.recv(len(expected)), expected)
            self.assertEqual(
                json.loads(expected),
                {
                    "body": _handshake_body(identity),
                    "kind": "handshake",
                },
            )
        finally:
            sender.close()
            receiver.close()

    def test_handshake_round_trip_restores_both_socket_timeouts(self) -> None:
        sender, receiver = socket.socketpair()
        identity = _identity()
        sender.settimeout(3.25)
        receiver.settimeout(4.5)
        try:
            _send_computer_supervisor_handshake(
                sender,
                identity,
                deadline_monotonic_ns=_deadline(),
            )
            actual = _receive_computer_supervisor_handshake(
                receiver,
                deadline_monotonic_ns=_deadline(),
            )
            self.assertEqual(actual, identity)
            self.assertEqual(sender.gettimeout(), 3.25)
            self.assertEqual(receiver.gettimeout(), 4.5)
        finally:
            sender.close()
            receiver.close()

    def test_handshake_rejects_unknown_missing_and_drifted_fields(self) -> None:
        valid_body = _handshake_body(_identity())
        cases: dict[str, dict[str, object]] = {
            "unknown": {**valid_body, "unexpected": "value"},
            "missing": {key: value for key, value in valid_body.items() if key != "binding_digest"},
            "protocol": {**valid_body, "supervisor_protocol": "branespace.private.other"},
            "capability": {**valid_body, "capability_name": "model.infer"},
            "digest": {**valid_body, "binding_digest": "not-a-digest"},
            "uuid": {**valid_body, "worker_generation_id": str(uuid4()).upper()},
            "nonce": {**valid_body, "launch_nonce": str(uuid4()).upper()},
        }
        for label, body in cases.items():
            with self.subTest(label=label):
                frame = canonical_json_bytes({"body": body, "kind": "handshake"})
                with self.assertRaises(_ComputerSupervisorWireError):
                    _send_raw_then_receive_handshake(frame)

    def test_handshake_rejects_unknown_envelope_members_and_wrong_kind(self) -> None:
        body = _handshake_body(_identity())
        frames = (
            canonical_json_bytes({"body": body, "kind": "handshake", "extra": None}),
            canonical_json_bytes({"body": body, "kind": "execution_request"}),
            canonical_json_bytes({"kind": "handshake"}),
        )
        for frame in frames:
            with self.subTest(frame=frame[:40]), self.assertRaises(_ComputerSupervisorWireError):
                _send_raw_then_receive_handshake(frame)

    def test_exact_handshake_comparison_reports_only_fixed_failure(self) -> None:
        actual = _identity()
        _require_expected_computer_supervisor_handshake(actual, actual)
        expected = replace(actual, binding_digest=_DIGEST_A)
        with self.assertRaises(_ComputerSupervisorWireError) as raised:
            _require_expected_computer_supervisor_handshake(actual, expected)
        self.assertEqual(str(raised.exception), _COMPUTER_SUPERVISOR_WIRE_FAILURE)
        self.assertNotIn(actual.binding_digest, str(raised.exception))

    def test_identity_is_immutable_redacted_noncopyable_and_nonpickleable(self) -> None:
        identity = _identity()
        self.assertEqual(repr(identity), "<private computer supervisor handshake identity>")
        self.assertNotIn(identity.provider_id, repr(identity))
        with self.assertRaises(FrozenInstanceError):
            identity.provider_id = "changed"  # type: ignore[misc]
        for operation in (
            lambda: copy.copy(identity),
            lambda: copy.deepcopy(identity),
            lambda: pickle.dumps(identity),
        ):
            with self.subTest(operation=operation), self.assertRaises(TypeError):
                operation()

    def test_identity_validation_never_echoes_rejected_content(self) -> None:
        private_value = "private-identifier-that-must-not-echo"
        with self.assertRaises(_ComputerSupervisorWireError) as raised:
            replace(_identity(), provider_id=private_value)
        self.assertEqual(str(raised.exception), _COMPUTER_SUPERVISOR_WIRE_FAILURE)
        self.assertNotIn(private_value, str(raised.exception))
        self.assertIsNone(raised.exception.__cause__)

    def test_sender_and_comparator_revalidate_tampered_identity_slots(self) -> None:
        identity = _identity()
        object.__setattr__(identity, "binding_digest", "tampered")
        sender, receiver = socket.socketpair()
        try:
            with self.assertRaises(_ComputerSupervisorWireError):
                _send_computer_supervisor_handshake(
                    sender,
                    identity,
                    deadline_monotonic_ns=_deadline(),
                )
            with self.assertRaises(_ComputerSupervisorWireError):
                _require_expected_computer_supervisor_handshake(identity, _identity())
            receiver.setblocking(False)
            with self.assertRaises(BlockingIOError):
                receiver.recv(1)
        finally:
            sender.close()
            receiver.close()


class ComputerSupervisorWireCanonicalDecoderTests(unittest.TestCase):
    def test_decoder_rejects_duplicate_nonfinite_float_and_out_of_range_numbers(self) -> None:
        cases = (
            b'{"body":{},"kind":"handshake","kind":"handshake"}',
            b'{"body":{"value":NaN},"kind":"handshake"}',
            b'{"body":{"value":Infinity},"kind":"handshake"}',
            b'{"body":{"value":1.0},"kind":"handshake"}',
            b'{"body":{"value":9223372036854775808},"kind":"handshake"}',
        )
        for value in cases:
            with self.subTest(value=value):
                with self.assertRaises(_ComputerSupervisorWireError) as raised:
                    _decode_canonical_object(value)
                self.assertEqual(str(raised.exception), _COMPUTER_SUPERVISOR_WIRE_FAILURE)
                self.assertIsNone(raised.exception.__cause__)
                self.assertIsNone(raised.exception.__context__)

    def test_decoder_requires_strict_utf8_and_exact_canonical_reencoding(self) -> None:
        canonical = _canonical_handshake_frame()
        noncanonical_order = (
            b'{"kind":"handshake","body":'
            + canonical.split(b'"body":', maxsplit=1)[1].rsplit(b',"kind":', maxsplit=1)[0]
            + b"}"
        )
        cases = (
            b'\xff{"body":{},"kind":"handshake"}',
            b" " + canonical,
            canonical + b"\n",
            noncanonical_order,
        )
        for value in cases:
            with self.subTest(value=value[:50]), self.assertRaises(_ComputerSupervisorWireError):
                _decode_canonical_object(value)

    def test_decoder_rejects_non_objects_and_noncanonical_negative_zero(self) -> None:
        for value in (b"[]", b"null", b'{"value":-0}'):
            with self.subTest(value=value), self.assertRaises(_ComputerSupervisorWireError):
                _decode_canonical_object(value)


class ComputerSupervisorWireFramingTests(unittest.TestCase):
    def test_parent_local_cancellation_wakes_blocked_receive_and_send_quickly(self) -> None:
        sender, receiver = socket.socketpair()
        cancel_at = time.monotonic() + 0.05
        started = time.monotonic()
        try:
            with self.assertRaises(_ComputerSupervisorWireError):
                _receive_envelope(
                    receiver,
                    expected_kind="execution_response",
                    maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES,
                    deadline_monotonic_ns=_deadline(seconds=1),
                    cancellation_requested=lambda: time.monotonic() >= cancel_at,
                )
            self.assertLess(time.monotonic() - started, 0.5)
        finally:
            sender.close()
            receiver.close()

        sender, receiver = socket.socketpair()
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4_096)
        cancel_at = time.monotonic() + 0.05
        started = time.monotonic()
        try:
            with self.assertRaises(_ComputerSupervisorWireError):
                _send_exact(
                    sender,
                    b"x" * 1_000_000,
                    deadline_monotonic_ns=_deadline(seconds=1),
                    cancellation_requested=lambda: time.monotonic() >= cancel_at,
                )
            self.assertLess(time.monotonic() - started, 0.5)
        finally:
            sender.close()
            receiver.close()

    def test_receive_rejects_eof_truncation_zero_and_oversize(self) -> None:
        maximum = _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES

        sender, receiver = socket.socketpair()
        sender.close()
        try:
            with self.assertRaises(_ComputerSupervisorWireError):
                _receive_frame_bytes(
                    receiver,
                    maximum_frame_bytes=maximum,
                    deadline_monotonic_ns=_deadline(),
                )
        finally:
            receiver.close()

        for label, payload in (
            ("truncated prefix", b"\x00\x00"),
            ("zero", (0).to_bytes(4, "big")),
            ("oversize", (maximum + 1).to_bytes(4, "big")),
            ("truncated body", (10).to_bytes(4, "big") + b"short"),
        ):
            with self.subTest(label=label):
                sender, receiver = socket.socketpair()
                try:
                    sender.sendall(payload)
                    sender.shutdown(socket.SHUT_WR)
                    with self.assertRaises(_ComputerSupervisorWireError):
                        _receive_frame_bytes(
                            receiver,
                            maximum_frame_bytes=maximum,
                            deadline_monotonic_ns=_deadline(),
                        )
                finally:
                    sender.close()
                    receiver.close()

    def test_receive_enforces_short_absolute_deadline_and_restores_timeout(self) -> None:
        sender, receiver = socket.socketpair()
        receiver.settimeout(7.0)
        started = time.monotonic()
        try:
            with self.assertRaises(_ComputerSupervisorWireError):
                _receive_computer_supervisor_handshake(
                    receiver,
                    deadline_monotonic_ns=_deadline(seconds=0.02),
                )
            self.assertLess(time.monotonic() - started, 0.5)
            self.assertEqual(receiver.gettimeout(), 7.0)
        finally:
            sender.close()
            receiver.close()

    def test_expired_and_excessively_distant_deadlines_fail_before_io(self) -> None:
        sender, receiver = socket.socketpair()
        try:
            deadlines = (
                time.monotonic_ns() - 1,
                time.monotonic_ns() + _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS + 1_000_000,
            )
            for deadline in deadlines:
                with (
                    self.subTest(deadline=deadline),
                    self.assertRaises(_ComputerSupervisorWireError),
                ):
                    _receive_computer_supervisor_handshake(
                        receiver,
                        deadline_monotonic_ns=deadline,
                    )
            sender.setblocking(False)
            with self.assertRaises(BlockingIOError):
                sender.recv(1)
        finally:
            sender.close()
            receiver.close()

    def test_generic_transport_cannot_widen_its_absolute_wait_ceiling(self) -> None:
        sender, receiver = socket.socketpair()
        try:
            with self.assertRaises(_ComputerSupervisorWireError):
                _receive_frame_bytes(
                    receiver,
                    maximum_frame_bytes=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES,
                    deadline_monotonic_ns=_deadline(),
                    maximum_wait_ns=_COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS + 1,
                )
        finally:
            sender.close()
            receiver.close()

    def test_send_rejects_oversize_before_writing_any_bytes(self) -> None:
        sender, receiver = socket.socketpair()
        try:
            with self.assertRaises(_ComputerSupervisorWireError):
                _send_envelope(
                    sender,
                    kind="handshake",
                    body={"value": "x" * _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES},
                    maximum_frame_bytes=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES,
                    deadline_monotonic_ns=_deadline(),
                )
            receiver.setblocking(False)
            with self.assertRaises(BlockingIOError):
                receiver.recv(1)
        finally:
            sender.close()
            receiver.close()

    def test_frame_classes_have_distinct_conservative_fixed_ceilings(self) -> None:
        self.assertLess(
            _COMPUTER_SUPERVISOR_CONTROL_MAX_FRAME_BYTES,
            _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES,
        )
        self.assertLess(
            _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES,
            _COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
        )
        self.assertLess(
            _COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
            _COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES,
        )
        self.assertGreaterEqual(
            _COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES,
            2 * 1_048_576,
        )
        self.assertLess(_COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES, 2**32)

    def test_generic_envelope_is_closed_and_requires_an_exact_dict_body(self) -> None:
        sender, receiver = socket.socketpair()
        try:
            with self.assertRaises(_ComputerSupervisorWireError):
                _send_envelope(
                    sender,
                    kind="handshake",
                    body=object(),  # type: ignore[arg-type]
                    maximum_frame_bytes=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES,
                    deadline_monotonic_ns=_deadline(),
                )
            frame = canonical_json_bytes({"body": [], "kind": "handshake"})
            sender.sendall(_framed(frame))
            with self.assertRaises(_ComputerSupervisorWireError):
                _receive_envelope(
                    receiver,
                    expected_kind="handshake",
                    maximum_frame_bytes=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_FRAME_BYTES,
                    deadline_monotonic_ns=_deadline(),
                )
        finally:
            sender.close()
            receiver.close()


if __name__ == "__main__":
    unittest.main()
