"""Routine approval absence is remembered; review disclosure reads fresh."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpOperationApprovalQueryState as State,
)
from tests.integration.agents.runs.sequential.computer import (
    test_web_operation_approval as fixtures,
)


class PresenterReadAdmissionTests(TestCase):
    def setUp(self):
        self.fixture = fixtures.SequentialWebComputerOperationApprovalTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.presenter = self.fixture._presenter()
        self.addCleanup(self.presenter.close)

    def test_absence_uses_only_preliminary_resolution(self):
        with patch.object(
            type(self.fixture.registry),
            "resolve_active_successor",
            wraps=self.fixture.registry.resolve_active_successor,
        ) as resolve:
            result = self.presenter.get_computer_operation_approval(
                presenter_session_id=self.fixture.session.presenter_session_id
            )
        self.assertIs(result.state, State.NONE)
        self.assertEqual([call.kwargs["preliminary"] for call in resolve.call_args_list], [True])

    def test_remembered_binding_cannot_release_a_review_after_revocation_or_read_failure(self):
        binding = self.presenter._current_session()
        # An unreadable packet makes accidental disclosure fail independently
        # of the asserted fresh binding admission.
        self.presenter._pending = SimpleNamespace(packet=object())
        for failure, state in (
            (None, State.UNAVAILABLE),
            (RuntimeError("storage unavailable"), State.OUTCOME_UNKNOWN),
        ):
            with (
                self.subTest(state=state),
                patch.object(
                    type(self.fixture.registry),
                    "resolve_active_successor",
                    side_effect=[binding, failure],
                ) as resolve,
            ):
                result = self.presenter.get_computer_operation_approval(
                    presenter_session_id=self.fixture.session.presenter_session_id
                )
            self.assertIs(result.state, state)
            self.assertIsNone(result.packet)
            self.assertEqual(
                [call.kwargs["preliminary"] for call in resolve.call_args_list], [True, False]
            )

    def test_review_changed_during_binding_read_does_not_disclose_either_packet(self):
        binding = self.presenter._current_session()
        self.presenter._pending = SimpleNamespace(packet=object())
        replacement = SimpleNamespace(packet=object())

        def replace_pending():
            if not self.presenter._condition.acquire(blocking=False):
                return False
            try:
                self.presenter._pending = replacement
                return True
            finally:
                self.presenter._condition.release()

        with ThreadPoolExecutor(max_workers=1) as pool:

            def resolve(**options):
                if not options["preliminary"]:
                    self.assertTrue(pool.submit(replace_pending).result(timeout=2))
                return binding

            with patch.object(
                type(self.fixture.registry), "resolve_active_successor", side_effect=resolve
            ):
                result = self.presenter.get_computer_operation_approval(
                    presenter_session_id=binding.presenter_session_id
                )
        self.assertIs(result.state, State.NONE)
        self.assertIsNone(result.packet)
