"""Content-free session change hints cover the Shell projections they wake."""

import unittest


class SessionObservationHeadsTests(unittest.TestCase):
    def test_corpus_revision_includes_queue_receipt_and_tool_result_heads(self):
        from unittest.mock import Mock

        from branespace.app.services.agents.sessions.projections.corpus_revision import (
            agent_session_corpus_revision_details,
        )
        from branespace.kernel.domain.agents.sessions.pending_inputs import INPUT_EVENT
        from branespace.kernel.domain.extensions.plugin_views import PLUGIN_VIEW_RESULT_EVENT
        from branespace.kernel.domain.tools.agent.execution.operations import (
            TOOL_INVOCATION_DISPATCH_EVENT,
            TOOL_INVOCATION_RESERVED_EVENT,
            TOOL_INVOCATION_SETTLED_EVENT,
            TOOL_PROPOSAL_REJECTED_EVENT,
        )

        participant = Mock()
        participant.corpus_revision_watermarks.return_value = (17, 17)
        self.assertEqual(agent_session_corpus_revision_details(participant), (17, 17))
        participant.corpus_revision_watermarks.assert_called_once()
        kinds = participant.corpus_revision_watermarks.call_args.kwargs["event_types"]
        for kind in (
            INPUT_EVENT,
            PLUGIN_VIEW_RESULT_EVENT,
            TOOL_INVOCATION_DISPATCH_EVENT,
            TOOL_INVOCATION_RESERVED_EVENT,
            TOOL_INVOCATION_SETTLED_EVENT,
            TOOL_PROPOSAL_REJECTED_EVENT,
        ):
            self.assertIn(kind, kinds)
