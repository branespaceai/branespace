from __future__ import annotations

import unittest
from unittest.mock import patch

from branespace.app.services.computer_executions.approvals import presenter
from branespace.app.services.computer_executions.approvals.presenter import (
    LocalComputerExecutionPresenterState,
    approve_supervised_computer_execution_from_local_controlling_terminal,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.support.computer.surfaces.presenter import (
    APP_HOME,
    _fixture,
    _verified,
)
from tests.support.computer.surfaces.terminals import _FakeTerminal, _open_fake_terminal


class ComputerExecutionPresenterCanonicalPacketTests(unittest.TestCase):
    def test_decoder_accepts_only_exact_canonical_bounded_object(self) -> None:
        packet_bytes, packet, _, _ = _fixture()
        self.assertEqual(
            presenter._decode_exact_canonical_packet(packet_bytes),
            packet.to_transport_payload(),
        )
        decoded = packet_bytes.decode("utf-8")
        malformed = (
            b"",
            b" " + packet_bytes,
            packet_bytes + b"\n",
            decoded.replace(":", ": ", 1).encode("utf-8"),
            b"\xef\xbb\xbf" + packet_bytes,
            b"\xff",
            b"[]",
            b'{"value":1.0}',
            b'{"value":NaN}',
            b'{"value":Infinity}',
            b'{"value":9223372036854775808}',
            b'{"value":-9223372036854775809}',
            b'{"value":1,"value":1}',
            b"{" + (b'"x":"' + b"a" * 131_073 + b'"}'),
        )
        for value in malformed:
            with self.subTest(value=value[:40]):
                self.assertIsNone(presenter._decode_exact_canonical_packet(value))

    def test_decoder_uses_signed_64_bit_integer_language(self) -> None:
        for value in (-(1 << 63), (1 << 63) - 1):
            with self.subTest(value=value):
                encoded = canonical_json_bytes({"value": value})
                self.assertEqual(
                    presenter._decode_exact_canonical_packet(encoded),
                    {"value": value},
                )

    def test_noncanonical_or_structurally_invalid_packet_never_reads_durability(
        self,
    ) -> None:
        packet_bytes, _, _, _ = _fixture()
        cases = (
            b" " + packet_bytes,
            canonical_json_bytes({"not": "a challenge packet"}),
        )
        for value in cases:
            terminal = _FakeTerminal(packet_bytes=value)
            with (
                self.subTest(value=value[:40]),
                patch.object(
                    presenter,
                    "open_local_computer_execution_controlling_terminal",
                    side_effect=_open_fake_terminal(terminal),
                ),
                patch.object(presenter, "read_durable_challenge") as durable_read,
            ):
                state = approve_supervised_computer_execution_from_local_controlling_terminal(
                    storage_provider=SQLiteConversationStorageProvider(database_path(APP_HOME)),
                    app_home=APP_HOME,
                )
            self.assertIs(
                state,
                LocalComputerExecutionPresenterState.APPROVAL_DENIED,
            )
            durable_read.assert_not_called()
            self.assertTrue(terminal.closed)


class ComputerExecutionPresenterRendererTests(unittest.TestCase):
    def test_warning_fields_instruction_and_phrase_are_exact_bytes(self) -> None:
        verified = _verified()
        display, phrase = presenter._render_presenter_display(verified)

        fingerprint = verified.fingerprint.encode("ascii")
        expected = (
            b"WARNING: This command will run with your current user account on this "
            b"trusted host. It can read, change, or delete files and use the network. "
            b"Branespace does not isolate it or guarantee that child processes or side "
            b"effects stop. Review every field before approving.\n"
            b'executable = "/bin/printf"\n'
            b'cwd = "/tmp"\n'
            b'argument[0] = "hello"\n'
            b'argument[1] = "world"\n'
            b'approval_phrase = "execute ' + fingerprint + b'"\n'
        )
        self.assertEqual(display, expected)
        self.assertEqual(phrase, b"execute " + fingerprint)
        self.assertTrue(display.isascii())

    def test_ascii_renderer_uses_no_normalization_or_short_escapes(self) -> None:
        cases = {
            "printable ~": b'"printable ~"',
            '"\\': b'"\\"\\\\"',
            "\n\t": b'"\\u000A\\u0009"',
            "\u00e9": b'"\\u00E9"',
            "\U0001f600": b'"\\uD83D\\uDE00"',
            "e\u0301": b'"e\\u0301"',
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(presenter._quote_display_value(value), expected)

        self.assertNotEqual(
            presenter._quote_display_value("\u00e9"),
            presenter._quote_display_value("e\u0301"),
        )
        for value in ("\ud800", "\udfff"):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                presenter._quote_display_value(value)

    def test_plan_fields_are_separate_and_never_rendered_as_one_shell_command(
        self,
    ) -> None:
        verified = _verified(
            request_payload={
                "schema_version": 1,
                "executable": '/tmp/tool"\\\u00e9',
                "arguments": ["first value", "\U0001f600", "e\u0301"],
                "cwd": "/tmp",
            }
        )

        display, _ = presenter._render_presenter_display(verified)

        self.assertIn(b'executable = "/tmp/tool\\"\\\\\\u00E9"\n', display)
        self.assertIn(b'argument[0] = "first value"\n', display)
        self.assertIn(b'argument[1] = "\\uD83D\\uDE00"\n', display)
        self.assertIn(b'argument[2] = "e\\u0301"\n', display)
        self.assertNotIn(b"/tmp/tool first value", display)
        self.assertTrue(display.isascii())


if __name__ == "__main__":
    unittest.main()
