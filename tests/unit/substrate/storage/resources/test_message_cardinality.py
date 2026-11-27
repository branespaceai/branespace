"""Closed message fact decoding never invents a missing count or runs a fallback."""

import unittest

from branespace.data_layer.common.transactions.query_parts.message_sources import (
    decode_message_source_facts,
    message_source_statement,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class MessageFactTests(unittest.TestCase):
    def test_missing_or_malformed_state_fails_closed(self):
        valid = dict(
            corpus_revision=0, source_event_sequence=0, eligible_count=0, projection_revision=0
        )
        for row in (
            None,
            {},
            {**valid, "eligible_count": -1},
            {**valid, "eligible_count": True},
            {**valid, "projection_revision": 2**63},
            {**valid, "corpus_revision": "1"},
        ):
            with self.subTest(row=row), self.assertRaises(CoreStorageUnavailable):
                decode_message_source_facts(row)
        self.assertEqual(decode_message_source_facts(valid).eligible_count, 0)

    def test_closed_dialects_read_one_state_row_and_bounded_canonical_head(self):
        for dialect in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            statement = message_source_statement(dialect)
            self.assertNotIn("COUNT", statement)
            self.assertNotIn("conversation_relevance_messages", statement)
            self.assertIn("WHERE s.singleton=1", statement)
            self.assertIn("ORDER BY corpus_revision DESC", statement)
        with self.assertRaises(ValueError):
            message_source_statement("caller sql")
