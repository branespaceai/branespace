from __future__ import annotations

import unittest
from types import MappingProxyType

from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    MessageContentValidationError,
    encode_message_content_payload,
    message_content_bytes_from_text,
    message_content_bytes_from_text_blocks,
    message_content_payload_from_bytes,
    message_content_payload_from_text,
    message_content_payload_from_text_blocks,
    validate_message_content_payload,
)


class MessageContentEnvelopeTests(unittest.TestCase):
    def test_text_payload_from_text_builds_closed_v1_envelope(self) -> None:
        payload = message_content_payload_from_text("Hello")

        self.assertEqual(MESSAGE_CONTENT_SCHEMA_ID, "core.message.content.v1")
        self.assertEqual(
            payload,
            {
                "schema_id": "core.message.content.v1",
                "blocks": [
                    {
                        "type": "text",
                        "text": "Hello",
                    },
                ],
            },
        )
        self.assertIsInstance(payload, MappingProxyType)

    def test_encode_message_content_payload_uses_canonical_utf8_json(self) -> None:
        payload = {
            "schema_id": "core.message.content.v1",
            "blocks": [
                {
                    "type": "text",
                    "text": "Hello",
                },
            ],
        }

        encoded = encode_message_content_payload(payload)

        self.assertEqual(
            encoded,
            b'{"blocks":[{"text":"Hello","type":"text"}],"schema_id":"core.message.content.v1"}',
        )

    def test_message_content_bytes_from_text_preserves_padding(self) -> None:
        encoded = message_content_bytes_from_text("  Hello \n")

        self.assertEqual(
            encoded,
            b'{"blocks":[{"text":"  Hello \\n","type":"text"}],"schema_id":"core.message.content.v1"}',
        )

    def test_message_content_payload_from_text_blocks_preserves_block_order(self) -> None:
        payload = message_content_payload_from_text_blocks(("first", "second"))

        self.assertEqual(payload["schema_id"], "core.message.content.v1")
        self.assertEqual(
            payload["blocks"],
            (
                {"type": "text", "text": "first"},
                {"type": "text", "text": "second"},
            ),
        )

    def test_message_content_bytes_from_text_blocks_preserves_block_order(self) -> None:
        content = message_content_bytes_from_text_blocks(("first", "second"))

        payload = message_content_payload_from_bytes(content)

        self.assertEqual(payload["schema_id"], "core.message.content.v1")
        self.assertEqual(
            payload["blocks"],
            (
                {"type": "text", "text": "first"},
                {"type": "text", "text": "second"},
            ),
        )
        self.assertEqual(
            content,
            (
                b'{"blocks":[{"text":"first","type":"text"},'
                b'{"text":"second","type":"text"}],"schema_id":"core.message.content.v1"}'
            ),
        )

    def test_message_content_bytes_from_text_blocks_rejects_empty_blocks(self) -> None:
        with self.assertRaises(MessageContentValidationError):
            message_content_bytes_from_text_blocks(("valid", ""))

    def test_message_content_payload_from_text_blocks_rejects_non_array_text_blocks(
        self,
    ) -> None:
        invalid_blocks = ("text", b"text", bytearray(b"text"))

        for text_blocks in invalid_blocks:
            with (
                self.subTest(text_blocks=text_blocks),
                self.assertRaisesRegex(
                    MessageContentValidationError,
                    "text blocks must be a non-empty array.",
                ),
            ):
                message_content_payload_from_text_blocks(text_blocks)

    def test_validate_accepts_multiple_ordered_text_blocks(self) -> None:
        payload = validate_message_content_payload(
            {
                "schema_id": "core.message.content.v1",
                "blocks": [
                    {"type": "text", "text": "first"},
                    {"type": "text", "text": "second"},
                ],
            }
        )

        self.assertEqual(
            [block["text"] for block in payload["blocks"]],
            ["first", "second"],
        )

    def test_validate_rejects_unsupported_top_level_fields(self) -> None:
        with self.assertRaisesRegex(
            MessageContentValidationError,
            "message content fields are invalid.",
        ):
            validate_message_content_payload(
                {
                    "schema_id": "core.message.content.v1",
                    "blocks": [{"type": "text", "text": "Hello"}],
                    "metadata": {},
                }
            )

    def test_validate_rejects_missing_or_unsupported_schema_id(self) -> None:
        invalid_payloads = (
            {"blocks": [{"type": "text", "text": "Hello"}]},
            {
                "schema_id": "core.message.content.v2",
                "blocks": [{"type": "text", "text": "Hello"}],
            },
            {
                "schema_id": " core.message.content.v1",
                "blocks": [{"type": "text", "text": "Hello"}],
            },
        )

        for payload in invalid_payloads:
            with (
                self.subTest(payload=payload),
                self.assertRaisesRegex(
                    MessageContentValidationError,
                    "schema_id is unsupported.",
                ),
            ):
                validate_message_content_payload(payload)

    def test_validate_rejects_empty_or_non_array_blocks(self) -> None:
        invalid_blocks = ([], "text", None, {"type": "text", "text": "Hello"})

        for blocks in invalid_blocks:
            with (
                self.subTest(blocks=blocks),
                self.assertRaisesRegex(
                    MessageContentValidationError,
                    "blocks must be a non-empty array.",
                ),
            ):
                validate_message_content_payload(
                    {
                        "schema_id": "core.message.content.v1",
                        "blocks": blocks,
                    }
                )

    def test_validate_rejects_non_text_blocks_and_extra_block_fields(self) -> None:
        invalid_blocks = (
            {"type": "image", "text": "not yet"},
            {"type": "text", "text": "Hello", "mime_type": "text/plain"},
            {"type": "text", "text": 123},
            {"type": "text"},
        )

        for block in invalid_blocks:
            with self.subTest(block=block), self.assertRaises(MessageContentValidationError):
                validate_message_content_payload(
                    {
                        "schema_id": "core.message.content.v1",
                        "blocks": [block],
                    }
                )

    def test_validate_rejects_empty_text_but_allows_whitespace_only_text(self) -> None:
        with self.assertRaisesRegex(
            MessageContentValidationError,
            "block text must be non-empty.",
        ):
            validate_message_content_payload(
                {
                    "schema_id": "core.message.content.v1",
                    "blocks": [{"type": "text", "text": ""}],
                }
            )

        payload = validate_message_content_payload(
            {
                "schema_id": "core.message.content.v1",
                "blocks": [{"type": "text", "text": " \n\t "}],
            }
        )

        self.assertEqual(payload["blocks"][0]["text"], " \n\t ")

    def test_message_content_payload_from_bytes_decodes_valid_canonical_bytes(self) -> None:
        payload = message_content_payload_from_bytes(
            b'{"blocks":[{"text":"Hello","type":"text"}],"schema_id":"core.message.content.v1"}'
        )

        self.assertEqual(payload["schema_id"], "core.message.content.v1")
        self.assertEqual(payload["blocks"][0]["text"], "Hello")
        self.assertIsInstance(payload, MappingProxyType)

    def test_message_content_payload_from_bytes_rejects_invalid_json_without_echoing_bytes(
        self,
    ) -> None:
        invalid_bytes = b'{"schema_id":"core.message.content.v1","blocks":['

        with self.assertRaisesRegex(
            MessageContentValidationError,
            "message content bytes are invalid.",
        ) as raised:
            message_content_payload_from_bytes(invalid_bytes)

        self.assertNotIn("schema_id", str(raised.exception))
        self.assertNotIn("blocks", str(raised.exception))

    def test_message_content_payload_from_bytes_rejects_non_utf8_without_echoing_bytes(
        self,
    ) -> None:
        with self.assertRaisesRegex(
            MessageContentValidationError,
            "message content bytes are invalid.",
        ):
            message_content_payload_from_bytes(b"\xff\xfe")

    def test_message_content_payload_from_bytes_contains_oversized_integer(self) -> None:
        content = ('{"n":' + ("9" * 5_000) + "}").encode()

        with self.assertRaisesRegex(
            MessageContentValidationError,
            "message content bytes are invalid.",
        ):
            message_content_payload_from_bytes(content)

    def test_message_content_payload_from_bytes_rejects_duplicate_members(self) -> None:
        content = (
            b'{"schema_id":"unsupported","schema_id":"core.message.content.v1",'
            b'"blocks":[{"type":"text","text":"hidden"}]}'
        )

        with self.assertRaisesRegex(
            MessageContentValidationError,
            "message content bytes are invalid.",
        ):
            message_content_payload_from_bytes(content)

    def test_validation_errors_do_not_echo_text_content(self) -> None:
        sensitive_text = "do not echo this message"

        try:
            validate_message_content_payload(
                {
                    "schema_id": "core.message.content.v1",
                    "blocks": [{"type": "text", "text": sensitive_text, "extra": True}],
                }
            )
        except MessageContentValidationError as exc:
            self.assertNotIn(sensitive_text, str(exc))
        else:
            self.fail("expected validation error")


if __name__ == "__main__":
    unittest.main()
