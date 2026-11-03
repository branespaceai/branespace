"""Tool uncertainty reporting shares the explicit native callback and its rollback."""

import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.operational_failures import commands, uncertainty
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.unit.agents.function_tools import test_run_storage as fixture


class ToolUncertaintyPhaseTests(unittest.TestCase):
    setUp = fixture.RunStorageTests.setUp

    def report(self, phase, **changes):
        return uncertainty.report_unknown_tool(
            **(
                dict(
                    home=None,
                    invocation_id="invocation",
                    storage=phase.session,
                    expected_history=self.history,
                    phase=phase,
                )
                | changes
            )
        )

    def test_supplied_phase_commits_report_on_its_exact_scope_without_nested_transaction(self):
        saved = []
        with self.storage.write("tool_unknown_report") as phase:
            service, transactions, _ = commands.service_for_session(
                phase.session, expected_history=self.history
            )

            def observe(_observation, *, scope):
                self.assertIs(scope, phase.scope)
                saved.append(
                    phase.session.events.append(
                        event_type="test.reported", actor_id=None, source="test", payload={}
                    )
                )
                return "reported"

            with (
                patch.object(
                    commands,
                    "service_for_session",
                    return_value=(SimpleNamespace(observe_failure=observe), transactions, None),
                ),
                patch.object(
                    type(transactions),
                    "transaction",
                    side_effect=AssertionError("nested transaction"),
                ),
                patch.object(uncertainty, "_record", return_value=object()),
                patch.object(uncertainty, "_observation", return_value=object()),
            ):
                self.assertEqual(self.report(phase), "reported")
        self.assertEqual(self.native.state().active, 0)
        with self.storage.read("read_report") as read:
            self.assertIsNotNone(read.session.events.get_event(saved[0].id))

    def test_failed_report_escapes_owner_rolls_back_partial_write_and_preserves_error(self):
        saved = []
        failure = LookupError("report failed")
        with patch.object(commands, "mark_reporting_unavailable") as unavailable:
            with (
                self.assertRaises(LookupError) as caught,
                self.storage.write("tool_unknown_report") as phase,
            ):
                _, transactions, _ = commands.service_for_session(
                    phase.session, expected_history=self.history
                )

                def observe(_observation, *, scope):
                    self.assertIs(scope, phase.scope)
                    saved.append(
                        phase.session.events.append(
                            event_type="test.partial_report",
                            actor_id=None,
                            source="test",
                            payload={},
                        )
                    )
                    raise failure

                with (
                    patch.object(
                        commands,
                        "service_for_session",
                        return_value=(SimpleNamespace(observe_failure=observe), transactions, None),
                    ),
                    patch.object(uncertainty, "_record", return_value=object()),
                    patch.object(uncertainty, "_observation", return_value=object()),
                ):
                    self.report(phase)
            self.assertIs(caught.exception, failure)
            unavailable.assert_not_called()
        phase.require_rolled_back()
        self.assertEqual(self.native.state().active, 0)
        with self.storage.read("read_failed_report") as read:
            self.assertIsNone(read.session.events.get_event(saved[0].id))

    def test_foreign_inactive_or_readonly_phase_fails_before_service_construction(self):
        with patch.object(commands, "service_for_session") as construct:
            with self.storage.write("owner") as phase:
                session = phase.session
                with self.assertRaises(ValueError):
                    self.report(phase, storage=object())
                with self.assertRaises(ValueError):
                    self.report(phase, expected_history=object())
            with self.assertRaises(TransactionScopeError):
                uncertainty.report_unknown_tool(
                    home=None,
                    invocation_id="invocation",
                    storage=session,
                    expected_history=self.history,
                    phase=phase,
                )
            with self.storage.read("readonly") as read, self.assertRaises(ValueError):
                self.report(read)
            construct.assert_not_called()

    def test_legacy_session_caller_keeps_its_owned_transaction_and_failure_marker(self):
        entered = []
        scope = object()

        @contextmanager
        def transaction():
            entered.append(scope)
            yield scope

        service = SimpleNamespace(observe_failure=Mock(return_value="reported"))
        storage = SimpleNamespace(tool_invocations=object())
        with (
            patch.object(
                commands,
                "service_for_session",
                return_value=(service, SimpleNamespace(transaction=transaction), None),
            ),
            patch.object(uncertainty, "_record", return_value=object()),
            patch.object(uncertainty, "_observation", return_value=object()),
            patch.object(commands, "mark_reporting_unavailable") as unavailable,
        ):
            arguments = dict(
                home=None,
                invocation_id="invocation",
                storage=storage,
                expected_history=self.history,
            )
            self.assertEqual(uncertainty.report_unknown_tool(**arguments), "reported")
            self.assertEqual(entered, [scope])
            self.assertIs(service.observe_failure.call_args.kwargs["scope"], scope)
            service.observe_failure.side_effect = LookupError("report failed")
            self.assertIsNone(uncertainty.report_unknown_tool(**arguments))
            unavailable.assert_called_once_with(None)
