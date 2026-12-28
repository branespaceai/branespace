"""Authority approval, receipt and invocation readback contracts."""

from unittest.mock import patch

from tests.integration.agents.function_tools.admission.test_invocation_history_reuse import (
    ScopedGrantReadbackContract,
)
from tests.integration.agents.function_tools.storage import test_journal as journal_fixture


class InvocationReadbackContract(
    ScopedGrantReadbackContract, journal_fixture.SelectedJournalFixture
):
    def reserved_record(self):
        self.arrange()
        self.reserve()
        return self.records()[0]

    def test_substituted_approval_reader_keeps_its_original_dispatch(self):
        expected = self.reserved_record()
        with self.run_storage.write("fixture_custom_approval") as phase:
            store = phase.session.tool_invocations
            with patch.object(
                store._approvals, "get_by_id", wraps=store._approvals.get_by_id
            ) as custom:
                self.assertEqual(store.get(expected.reservation.payload["invocation_id"]), expected)
            custom.assert_called_once_with(expected.reservation.approval.payload["approval_id"])
