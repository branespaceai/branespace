"""Attribute model input checks and compaction plugin failures to their owners."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from branespace.app.services.models.context.preparation import prepare_context_request
from branespace.app.services.models.context.provider import BoundCompactionProvider
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.substrate.operational_failures import OBSERVED
from tests.integration.models.context import test_preparation as preparation_fixture


class CompactionFailureReportingTests(unittest.TestCase):
    def run_failed_measurement(self, *, fail_in_plugin=False):
        fixture = preparation_fixture.ContextPreparationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        arguments, journal, model, effects, _ = fixture.pipeline()
        strategy = arguments["invoke_compactor"]
        model.counter = Mock(side_effect=RuntimeError("private model diagnostic"))

        def handler(request, context):
            if fail_in_plugin:
                raise ContextBudgetError("context_budget_unavailable") from RuntimeError(
                    "private plugin diagnostic"
                )
            return strategy(request.payload, context.compaction)

        provider = journal.provider
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (_, history):
            publication = SimpleNamespace(history=history)
        bound = SimpleNamespace(
            home=provider.path.parent,
            caller="fixture.agent",
            origin="local.http",
            provider_id="fixture.compactor.default",
            plugin_id="fixture.compactor",
            handler=SimpleNamespace(handler=handler, accepts_context=True),
            roots=(),
            storage=provider,
            vault=None,
            require_current=arguments["require_current"],
            _current_publication=lambda: publication,
        )
        arguments["invoke_compactor"] = lambda payload, op: BoundCompactionProvider.invoke(
            bound, payload, op
        )
        with self.assertRaises(ContextBudgetError):
            prepare_context_request(**arguments)
        self.assertFalse(effects)
        self.assertEqual(model.counter.call_count, 0 if fail_in_plugin else 1)
        with provider.session(readonly=True) as session, session.read_snapshot():
            incidents = session.events.list_events_by_type(event_types=(OBSERVED,))
        return journal.read_status(), incidents

    def test_model_input_measurement_failure_is_recorded_on_the_turn(self):
        with self.assertNoLogs(
            "branespace.app.services.governance.capabilities.invocations.diagnostics"
        ):
            status, incidents = self.run_failed_measurement()
        self.assertEqual((status.phase, status.reason), ("failed", "context_budget_unavailable"))
        self.assertEqual(incidents, ())

    def test_compaction_plugin_failure_still_creates_an_operational_incident(self):
        with self.assertLogs(
            "branespace.app.services.governance.capabilities.invocations.diagnostics"
        ) as log:
            status, incidents = self.run_failed_measurement(fail_in_plugin=True)
        self.assertEqual((status.phase, status.reason), ("failed", "provider_failed"))
        self.assertEqual(len(incidents), 1)
        self.assertNotIn("private plugin diagnostic", str(incidents[0].payload))
        self.assertNotIn("private plugin diagnostic", str(log.output))
