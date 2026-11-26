"""One selected reporting transaction, independent of the uncertain Run effect."""

import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.operational_failures import commands, uncertainty
from tests.unit.agents.function_tools import test_run_storage as fixture


class ToolUncertaintyPhaseTests(unittest.TestCase):
    setUp = fixture.RunStorageTests.setUp

    def report(self, **changes):
        return uncertainty.report_unknown_tool(
            **(
                dict(
                    home=None,
                    invocation_id="invocation",
                    storage_provider=self.provider,
                    expected_history=self.history,
                )
                | changes
            )
        )

    def test_report_owns_one_phase_without_nested_session_or_transaction(self):
        opened, saved = [], []
        service_for_session = commands.service_for_session
        phase_session = type(self.provider).phase_session

        @contextmanager
        def counted(provider, **kwargs):
            opened.append(kwargs)
            with phase_session(provider, **kwargs) as owner:
                yield owner

        def services(session, **kwargs):
            _, transactions, _ = service_for_session(session, **kwargs)

            def observe(_observation, *, scope):
                transactions.require_active(scope)
                saved.append(
                    session.events.append(
                        event_type="test.reported",
                        actor_id=None,
                        source="test",
                        payload={},
                    )
                )
                return "reported"

            return SimpleNamespace(observe_failure=observe), transactions, None

        with (
            patch.object(type(self.provider), "phase_session", counted),
            patch.object(type(self.provider), "session", side_effect=AssertionError("raw session")),
            patch.object(
                commands._OperationalTransactions,
                "transaction",
                side_effect=AssertionError("nested transaction"),
            ),
            patch.object(commands, "service_for_session", side_effect=services),
            patch.object(uncertainty, "_record", return_value=object()),
            patch.object(uncertainty, "_observation", return_value=object()),
            patch.object(commands, "mark_reporting_unavailable") as unavailable,
        ):
            self.assertEqual(self.report(), "reported")
            unavailable.assert_not_called()
        self.assertEqual(opened, [{"expected_history": self.history}])
        self.assertEqual(self.native.state().active, 0)
        with self.storage.read("read_report") as read:
            self.assertIsNotNone(read.session.events.get_event(saved[0].id))

    def test_failed_report_rolls_back_partial_write_before_marking_unavailable(self):
        saved = []
        service_for_session = commands.service_for_session

        def services(session, **kwargs):
            _, transactions, _ = service_for_session(session, **kwargs)

            def observe(_observation, *, scope):
                transactions.require_active(scope)
                saved.append(
                    session.events.append(
                        event_type="test.partial_report",
                        actor_id=None,
                        source="test",
                        payload={},
                    )
                )
                raise LookupError("report failed")

            return SimpleNamespace(observe_failure=observe), transactions, None

        def unavailable(_home):
            self.assertEqual(self.native.state().active, 0)
            with self.storage.read("read_failed_report") as read:
                self.assertIsNone(read.session.events.get_event(saved[0].id))

        with (
            patch.object(commands, "service_for_session", side_effect=services),
            patch.object(uncertainty, "_record", return_value=object()),
            patch.object(uncertainty, "_observation", return_value=object()),
            patch.object(commands, "mark_reporting_unavailable", side_effect=unavailable) as mark,
        ):
            self.assertIsNone(self.report())
            mark.assert_called_once_with(None)

    def test_missing_or_foreign_history_cannot_construct_the_report_service(self):
        foreign = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with (
            patch.object(commands, "service_for_session") as construct,
            patch.object(commands, "mark_reporting_unavailable") as unavailable,
        ):
            for history in (None, foreign):
                self.assertIsNone(self.report(expected_history=history))
            construct.assert_not_called()
            self.assertEqual(unavailable.call_count, 2)
        self.assertEqual(self.native.state().active, 0)

    def test_failed_cleanup_withholds_the_report_receipt(self):
        phase_session = type(self.provider).phase_session

        @contextmanager
        def lost(provider, **kwargs):
            with phase_session(provider, **kwargs) as owner:
                yield owner
            raise OSError("lost cleanup acknowledgement")

        with (
            patch.object(type(self.provider), "phase_session", lost),
            patch.object(
                commands.OperationalFailureService, "observe_failure", return_value="report"
            ),
            patch.object(uncertainty, "_record", return_value=object()),
            patch.object(uncertainty, "_observation", return_value=object()),
            patch.object(commands, "mark_reporting_unavailable") as unavailable,
        ):
            self.assertIsNone(self.report())
            unavailable.assert_called_once_with(None)
        self.assertEqual(self.native.state().active, 0)
