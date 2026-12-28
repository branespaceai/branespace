"""Queue prompt observations across admission, history and command writes."""

from unittest.mock import patch

from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.personal.storage import (
    PersonalExecutionStorage,
)


class QueuePromptDomainChecks:
    def observations(self):
        with (
            self.storage.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            result = {
                kind: session.observe_prompt_reads(dependency=kind)
                for kind in ("history", "catalog", "authorization")
            }
        self.assertTrue(all(value is not None for value in result.values()))
        return result

    def test_recovery_audits_readonly_then_rechecks_actual_changes_in_writer(self):
        execution = PersonalExecutionStorage(
            self.storage, expected_history=self.storage.expected_history
        )
        inputs = PendingInputs(self.home, execution=execution)
        with patch.object(
            inputs, "content_transaction", wraps=inputs.content_transaction
        ) as visits:
            inputs.recover()
        self.assertEqual(
            [call.kwargs for call in visits.call_args_list],
            [{"readonly": True, "wait_for_locks": True}],
        )
        record = self.record()
        with self.transaction() as (_, store, __):
            store.put(record, content=self.input_content)
        with patch.object(
            inputs, "content_transaction", wraps=inputs.content_transaction
        ) as visits:
            inputs.recover()
        self.assertEqual([call.kwargs["readonly"] for call in visits.call_args_list], [True, False])
        with inputs.transaction(readonly=True) as store:
            self.assertTrue(store.control(record.session_id)["paused"])
            self.assertEqual(store.get(record.input_id), record)

    def assert_preserved(self, action):
        before = self.observations()
        action()
        after = self.observations()
        self.assertEqual(after["catalog"], before["catalog"])
        self.assertEqual(after["authorization"], before["authorization"])
        self.assertNotEqual(after["history"], before["history"])
