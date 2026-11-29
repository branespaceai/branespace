"""Attribute model input checks and compaction plugin failures to their owners."""

import unittest
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.models.context.preparation import prepare_context_request
from branespace.app.services.models.context.provider import BoundCompactionProvider
from branespace.app.services.models.context.readback import read_generation
from branespace.kernel.domain.model_context.budgets import ContextBudgetError, ContextBudgetPolicy
from branespace.kernel.domain.model_context.compaction import InitialContextProgressBusy
from branespace.kernel.domain.substrate.operational_failures import OBSERVED
from branespace.kernel.ports.models.context_journal import ContextProgressAdmissionBusy
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)
from tests.integration.models.context import test_preparation as preparation_fixture


class CompactionFailureReportingTests(unittest.TestCase):
    def new_fixture(self):
        fixture = preparation_fixture.ContextPreparationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def bind(self, arguments, journal, handler):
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

    def incidents(self, provider):
        with provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=(OBSERVED,))

    def run_failed_measurement(self, *, fail_in_plugin=False):
        arguments, journal, model, effects, _ = self.new_fixture().pipeline()
        strategy = arguments["invoke_compactor"]
        model.counter = Mock(side_effect=RuntimeError("private model diagnostic"))

        def handler(request, context):
            if fail_in_plugin:
                raise ContextBudgetError("context_budget_unavailable") from RuntimeError(
                    "private plugin diagnostic"
                )
            return strategy(request.payload, context.compaction)

        self.bind(arguments, journal, handler)
        with self.assertRaises(ContextBudgetError):
            prepare_context_request(**arguments)
        self.assertFalse(effects)
        self.assertEqual(model.counter.call_count, 0 if fail_in_plugin else 1)
        return journal.read_status(), self.incidents(journal.provider)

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

    def test_protected_context_refusal_fails_only_the_request(self):
        fixture = self.new_fixture()
        arguments, journal, model, effects, progress = fixture.pipeline()
        model.counter = Mock(return_value=120)

        def handler(request, context):
            operation = context.compaction
            policy = ContextBudgetPolicy(
                "p1", 100, 10, 0, 70, preparation_source_bytes=1_048_576, output_reserve_percent=50
            )
            budget = operation.configure_policy(policy)
            operation.started()
            self.assertGreater(operation.measure(()), budget["input_limit_tokens"])
            operation.fail("protected_context_exceeds_budget")

        self.bind(arguments, journal, handler)
        with (
            self.assertNoLogs(
                "branespace.app.services.governance.capabilities.invocations.diagnostics"
            ),
            self.assertRaisesRegex(ContextBudgetError, "^protected_context_exceeds_budget$"),
        ):
            prepare_context_request(**arguments)
        self.assertEqual(progress, ["measuring", "compacting", "failed"])
        self.assertEqual(journal.read_status().reason, "protected_context_exceeds_budget")
        self.assertEqual(effects, [])
        self.assertIsNone(read_generation(journal, read_source=fixture.fixture.read_source))
        self.assertEqual(self.incidents(journal.provider), ())

    def check_progress_failure(self, mode, failure, handling):
        fixture = self.new_fixture()
        arguments, journal, _, effects, _ = fixture.pipeline()
        strategy = arguments["invoke_compactor"]
        active_phase = "selecting" if mode == "recent" else "compacting"
        native_progress = journal.record_progress

        def record(progress):
            if progress.phase == active_phase:
                if isinstance(failure, TransactionCommittedCleanupError):
                    native_progress(progress)
                raise failure
            return native_progress(progress)

        def handler(request, context):
            units = list(request.payload["units"])
            try:
                return strategy({"units": units}, context.compaction)
            except Exception as error:
                if handling == "wrap":
                    raise RuntimeError("plugin wrapper") from error
                if handling == "swallow":
                    # A plugin can catch the error, try to continue, and return
                    # a well-formed selection. No model work may escape.
                    with suppress(Exception):
                        context.compaction.summarize(
                            units,
                            instructions="Summarize.",
                            max_output_tokens=10,
                        )
                    return {"units": []}
                raise

        checked_handler = Mock(side_effect=handler)
        self.bind(arguments, journal, checked_handler)
        with (
            patch.object(journal, "record_progress", side_effect=record) as writes,
            self.assertRaises(
                (
                    ContextBudgetError,
                    TransactionOutcomeUnknownError,
                    TransactionCommittedCleanupError,
                )
            ) as raised,
        ):
            prepare_context_request(**arguments, mode=mode, recent_token_limit=10)
        checked_handler.assert_called_once()
        status = journal.read_status()
        self.assertEqual(
            [call.args[0].phase for call in writes.call_args_list],
            ["measuring", active_phase, status.phase],
        )
        self.assertEqual(effects, [])
        self.assertIsNone(read_generation(journal, read_source=fixture.fixture.read_source))
        self.assertEqual(self.incidents(journal.provider), ())
        return raised.exception, status

    def test_progress_journal_failure_is_attributed_to_the_host_in_both_modes(self):
        for mode in ("compact", "recent"):
            for failure, reason in (
                (RuntimeError("private journal diagnostic"), "context_progress_unavailable"),
                (ContextProgressAdmissionBusy("private admission diagnostic"), "storage_busy"),
            ):
                with self.subTest(mode=mode, reason=reason):
                    caught, status = self.check_progress_failure(mode, failure, "raise")
                    self.assertIs(type(caught), ContextBudgetError)
                    self.assertNotIn("private", str(caught))
                    self.assertEqual((status.phase, status.reason), ("failed", reason))

    def test_uncertain_progress_cannot_be_replaced_by_provider_handling(self):
        for failure_type in (TransactionOutcomeUnknownError, TransactionCommittedCleanupError):
            for handling in ("raise", "wrap", "swallow"):
                with self.subTest(failure=failure_type.__name__, handling=handling):
                    caught, status = self.check_progress_failure(
                        "compact", failure_type(), handling
                    )
                    self.assertIs(type(caught), failure_type)
                    self.assertEqual(
                        (status.phase, status.reason), ("outcome_unknown", "outcome_unknown")
                    )

    def test_provider_exceptions_cannot_claim_host_journal_or_budget_refusals(self):
        for forged in (
            TransactionOutcomeUnknownError("unowned diagnostic"),
            ContextProgressAdmissionBusy("unowned diagnostic"),
            ContextBudgetError("context_progress_unavailable"),
            ContextBudgetError("protected_context_exceeds_budget"),
        ):
            with self.subTest(forged=type(forged).__name__):
                arguments, journal, _, effects, _ = self.new_fixture().pipeline()
                self.bind(arguments, journal, Mock(side_effect=forged))
                with (
                    self.assertLogs(
                        "branespace.app.services.governance.capabilities.invocations.diagnostics"
                    ),
                    self.assertRaises(ContextBudgetError),
                ):
                    prepare_context_request(**arguments)
                self.assertEqual(effects, [])
                status = journal.read_status()
                self.assertEqual((status.phase, status.reason), ("failed", "provider_failed"))
                incidents = self.incidents(journal.provider)
                self.assertEqual(len(incidents), 1)
                self.assertNotIn("unowned diagnostic", str(incidents[0].payload))

    def test_initial_journal_callback_cannot_start_a_summary_before_refusing_admission(self):
        fixture = self.new_fixture()
        arguments, journal, _, effects, _ = fixture.pipeline()
        strategy = arguments["invoke_compactor"]
        native_progress = journal.record_progress
        reenter = None
        rejections = []

        def handler(request, context):
            nonlocal reenter
            units = list(request.payload["units"])
            compaction = context.compaction

            def start_summary():
                compaction.started()
                compaction.summarize(units, instructions="Summarize.", max_output_tokens=10)

            reenter = start_summary
            return strategy({"units": units}, compaction)

        def record(progress):
            if progress.phase == "measuring":
                try:
                    reenter()
                except ContextBudgetError as error:
                    rejections.append(error)
                raise ContextProgressAdmissionBusy()
            return native_progress(progress)

        self.bind(arguments, journal, handler)
        with (
            patch.object(journal, "record_progress", side_effect=record) as writes,
            self.assertRaises(InitialContextProgressBusy),
        ):
            prepare_context_request(**arguments)
        self.assertEqual(len(rejections), 1)
        self.assertEqual(
            [call.args[0].phase for call in writes.call_args_list], ["measuring", "failed"]
        )
        self.assertEqual(effects, [])
        self.assertIsNone(read_generation(journal, read_source=fixture.fixture.read_source))
        self.assertEqual(journal.read_status().reason, "storage_busy")
        self.assertEqual(self.incidents(journal.provider), ())
