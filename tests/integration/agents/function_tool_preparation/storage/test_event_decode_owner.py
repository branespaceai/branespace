"""Fresh event rows retain only pure decoding within one explicit prompt."""

import unittest
from contextlib import closing, contextmanager
from unittest.mock import patch

from branespace.data_layer.common.transactions.canonical_commands import event_commands
from tests.integration.substrate.events import test_postgresql_event_decoding as event_fixture


class PromptEventMaterializerParityTests(unittest.TestCase):
    readers = staticmethod(event_fixture.EventMaterializerParityTests.readers)
    decoder_calls = event_fixture.EventMaterializerParityTests.decoder_calls

    @contextmanager
    def decoding_phase(self):
        with (
            closing(event_commands.StoredEventDecodeMemo()) as owner,
            event_commands.bind_stored_event_decoding(owner),
        ):
            yield owner

    def read_in_phase(self, record, memo=None):
        with closing(event_commands.begin_stored_event_decoding()):
            if memo is None:
                return event_commands.read_stored_event(record)
            with event_commands.bind_stored_event_decoding(memo):
                return event_commands.read_stored_event(record)

    def test_discard_during_decode_cannot_repopulate_prompt_memo(self):
        record = event_fixture.row('{"value":"original"}')
        for close in (False, True):
            with self.subTest(close=close):
                memo = event_commands.StoredEventDecodeMemo()
                self.addCleanup(memo.close)
                original = event_commands._decode_stored_event

                def decode(columns, classify, *, memo=memo, close=close, original=original):
                    value = original(columns, classify)
                    (memo.close if close else memo.clear)()
                    return value

                with patch.object(event_commands, "_decode_stored_event", decode):
                    self.read_in_phase(record, memo)
                self.assertFalse(memo._rows._entries)
                self.assertFalse(memo._keys)
