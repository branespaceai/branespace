from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.agents.conversations import (
    ConversationCommandError,
    append_capability_result_message,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.integration.conversations.fixtures import (
    content_window,
    seed_sqlite_text,
    seeded_conversation,
)
from tests.support.conversations.events import (
    append_capability_trace_event,
    append_event,
)
from tests.support.conversations.fixtures import (
    CONVERSATION_PLUGIN_SOURCE_ROOT,
    message_text_blocks,
    write_stale_core_conversations_manifest,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class ConversationCapabilityResultMessageTests(unittest.TestCase):
    def _rejected_append(
        self,
        home,
        seed,
        trace_event_id,
        expected_error,
        *,
        text_blocks=("must not append",),
        source_root=CONVERSATION_PLUGIN_SOURCE_ROOT,
    ):
        with self.assertRaisesRegex(ConversationCommandError, expected_error) as raised:
            append_capability_result_message(
                storage_provider=sqlite_storage_provider(home),
                home=home,
                plugin_source_roots=(source_root,),
                conversation_id=seed.conversation_id,
                trace_event_id=trace_event_id,
                text_blocks=text_blocks,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        window = content_window(home, sqlite_storage_provider(home), seed.conversation_id)
        return window, raised

    def _assert_seed_only(self, window):
        self.assertEqual(window.returned_count, 1)
        self.assertEqual(message_text_blocks(window), ("seed",))

    def test_wrong_type_trace_event_appends_no_message(self) -> None:
        with seeded_conversation("seed") as (app_home, seed):
            event = append_event(app_home, event_type="kernel.unrelated", payload={"ok": True})

            window, _ = self._rejected_append(
                app_home, seed, event.id, "expected kernel.capability.invocation.traced"
            )

        self._assert_seed_only(window)

    def test_stale_source_contract_appends_no_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            seed = seed_sqlite_text(app_home, "seed")
            trace = append_capability_trace_event(app_home)
            stale_source_root = write_stale_core_conversations_manifest(root)

            window, _ = self._rejected_append(
                app_home,
                seed,
                trace.id,
                "core conversations source contract is unavailable",
                source_root=stale_source_root,
            )

        self._assert_seed_only(window)

    def test_invalid_text_blocks_append_no_message(self) -> None:
        with seeded_conversation("seed") as (app_home, seed):
            trace = append_capability_trace_event(app_home)

            window, _ = self._rejected_append(
                app_home, seed, trace.id, "message content is invalid", text_blocks=()
            )

        self._assert_seed_only(window)


if __name__ == "__main__":
    unittest.main()
