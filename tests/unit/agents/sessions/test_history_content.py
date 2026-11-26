"""One history walk derives text evidence once from each exact fresh body."""

from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.agents.conversations.messages import content
from branespace.kernel.domain.substrate.message_content import (
    MessageContentValidationError,
    message_content_bytes_from_text_blocks,
)


class HistoryContentTests(TestCase):
    def test_summary_preserves_unicode_separator_and_character_semantics(self):
        blocks = ("  hello 🧠", "é\nsecond")
        raw = message_content_bytes_from_text_blocks(blocks)
        text = "\n\n".join(blocks)
        encoded = text.encode("utf-8")
        expected = (
            blocks,
            (len(text), len(encoded), sha256(encoded).hexdigest()),
            sum(map(len, blocks)),
        )
        decoder = content.MessageContentDecode()
        with patch.object(content, "sha256", wraps=sha256) as hashed:
            self.assertEqual(decoder.summary(raw), expected)
            self.assertEqual(decoder.summary(bytes(bytearray(raw))), expected)
            self.assertEqual(hashed.call_count, 1)
        changed = message_content_bytes_from_text_blocks(("changed",))
        self.assertNotEqual(decoder.summary(changed), expected)
        with self.assertRaises(MessageContentValidationError):
            decoder.summary(b'{"blocks":[{"text":false}]}')

    def test_summaries_keep_the_walks_existing_entry_and_byte_bounds(self):
        decoder = content.MessageContentDecode()
        for index in range(65):
            raw = message_content_bytes_from_text_blocks((str(index),))
            decoder.summary(raw)
        self.assertEqual(len(decoder._summaries), 64)
        self.assertEqual(set(decoder._summaries), set(decoder._blocks))
        other = content.MessageContentDecode()
        self.assertEqual(other._summaries, {})
