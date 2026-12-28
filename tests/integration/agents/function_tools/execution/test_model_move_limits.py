"""Exact contextual input and bounded lifetime through the mounted model fixture."""

from __future__ import annotations

import base64
import hashlib
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.extensions.runtime import MoveState
from tests.integration.agents.function_tools.execution import test_model_moves as fixture


def _text_artifact(content, display_name):
    return dict(
        type="artifact",
        artifact_id=str(uuid4()),
        artifact_version_id=str(uuid4()),
        content_object_id=hashlib.sha256(content).hexdigest(),
        display_name=display_name,
        media_type="text/plain",
        size_bytes=len(content),
        encoding="base64",
        data=base64.b64encode(content).decode(),
    )


class FunctionToolModelMoveLimitTests(unittest.TestCase):
    def harness(self, **values):
        harness = fixture.FunctionToolModelMoveTests()
        harness.addCleanup = self.addCleanup
        harness.setUp(**values)
        return harness

    def test_uncertain_membrane_return_cannot_be_recorded_as_known_failure(self):
        from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
            SequentialMoveOutcomeUnknown,
        )
        from branespace.app.services.agents.tools.execution import (
            model as function_tool_model_execution,
        )

        harness = self.harness()
        invoke = function_tool_model_execution._invoke_provider_handler_membrane

        def lost_return(**values):
            invoke(**values)
            raise RuntimeError("lost private response")

        with (
            patch.object(
                function_tool_model_execution,
                "_invoke_provider_handler_membrane",
                side_effect=lost_return,
            ),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            harness.invoke()
        self.assertEqual(len(harness.requests()), 1)
        self.assertIs(harness.store.list_moves_for_run(harness.run.id)[0].state, MoveState.RUNNING)


class OptionalAttachmentModelMoveTests(unittest.TestCase):
    pass
