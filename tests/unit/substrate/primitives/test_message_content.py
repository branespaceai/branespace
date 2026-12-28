from __future__ import annotations

import unittest

from branespace.kernel.domain.substrate.message_content import (
    MessageContentValidationError,
    message_content_bytes_from_text_blocks,
    message_content_payload_from_text_blocks,
)


class MessageContentEnvelopeTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
