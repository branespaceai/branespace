"""A summary inspection owns only fallback runtimes through its final consumer."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.models.context import summary
from branespace.kernel.domain.model_context.budgets import ContextBudgetError


class SummaryRuntimeLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.model = object.__new__(summary.BoundSummaryModel)
        self.model.home, self.model.roots, self.model.child = object(), (), object()
        self.model._outer = Mock()
        self.runtime = self.model.runtime = SimpleNamespace(close=Mock())
        self.ready = summary._CurrentInferenceChildState.READY

    def test_fallback_runtime_survives_exact_grant_check_then_closes_once(self):
        def inspect(**values):
            values["_own_runtime"](self.runtime)
            return SimpleNamespace(state=self.ready, runtime=self.runtime)

        def grant(**_values):
            self.runtime.close.assert_not_called()
            return self.ready

        with (
            patch.object(summary, "_inspect_current_inference_child", inspect),
            patch.object(summary, "_exact_grant_state", grant),
        ):
            self.assertTrue(self.model.require_current())
        self.runtime.close.assert_called_once_with()

    def test_injected_publication_is_borrowed_and_not_closed(self):
        with (
            patch.object(
                summary,
                "_inspect_current_inference_child",
                return_value=SimpleNamespace(state=self.ready, runtime=self.runtime),
            ),
            patch.object(summary, "_exact_grant_state", return_value=self.ready),
        ):
            self.assertTrue(self.model.require_current())
        self.runtime.close.assert_not_called()

    def test_denied_fallback_closes_and_preserves_authority_failure(self):
        def inspect(**values):
            values["_own_runtime"](self.runtime)
            return SimpleNamespace(state=self.ready, runtime=self.runtime)

        with (
            patch.object(summary, "_inspect_current_inference_child", inspect),
            patch.object(summary, "_exact_grant_state", return_value=None),
            self.assertRaises(ContextBudgetError),
        ):
            self.model.require_current()
        self.runtime.close.assert_called_once_with()
