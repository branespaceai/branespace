"""Turn exceptions notify. Routine replies and index maintenance stay quiet."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.notifications.storage import notification_session
from branespace.kernel.domain.agents.sessions.session_turns import (
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    configured_service,
    create_and_submit,
)
from tests.support.substrate.home import sqlite_storage_provider


def notices(home):
    with notification_session(sqlite_storage_provider(home), readonly=True) as (service, _):
        return service.list_page().items


class AgentCompletionNotificationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.service, self.preset_id, self.preset_revision = configured_service(
            Path(directory.name)
        )
        self.addCleanup(self.service.close)
        self.home = self.service.app_home
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()

    def submit(self):
        return create_and_submit(
            self.service,
            preset_id=self.preset_id,
            preset_revision=self.preset_revision,
            suffix="notification",
        )

    def cancel(self, submitted):
        return self.service.cancel_turn(
            session_id=submitted.session_id,
            turn_id=submitted.turn_id,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="notification-cancel",
        )

    def test_requested_cancellation_is_not_a_notice_and_restart_preserves_unknown(self):
        submitted = self.submit()
        self.service.claim_next_turn(generation_id=new_worker_generation_id())
        self.assertEqual(self.cancel(submitted).turn.state, "cancellation_requested")
        self.assertEqual(notices(self.home), ())
        recovered = self.service.reconcile_interrupted_turns()
        self.assertEqual(recovered.outcome_unknown_turn_ids, (submitted.turn_id,))
        first = notices(self.home)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0].severity, "warning")
        self.assertIn("unknown", first[0].title)
        self.assertEqual(
            self.service.get_turn(session_id=submitted.session_id, turn_id=submitted.turn_id).state,
            "outcome_unknown",
        )
        self.assertEqual(self.service.reconcile_interrupted_turns().outcome_unknown_turn_ids, ())
        self.assertEqual(notices(self.home), first)


if __name__ == "__main__":
    unittest.main()
