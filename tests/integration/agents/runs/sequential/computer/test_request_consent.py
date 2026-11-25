"""An explicit Web decision covers repeat commands only within its live request."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Timer

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.request_consent import (
    REQUEST_TARGET,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue as Decision,
)
from branespace.kernel.domain.computer.resources.computer_resources import ComputerExecutionRequest

from . import test_web_operation_approval as web
from .web_operation_fixtures import _id, _request, _TimestampSequence


class RequestCommandConsentTests(unittest.TestCase):
    def setUp(self):
        self.web = web.SequentialWebComputerOperationApprovalTests()
        self.addCleanup(self.web.doCleanups)
        self.web.setUp()
        self.addCleanup(self.web.tearDown)
        self.presenter = self.web._presenter(
            timestamps=_TimestampSequence(
                "2026-07-26T12:01:00Z",
                "2026-07-26T12:03:00Z",
            )
        )
        self.request = self.command()

    def command(self, **changes):
        return ComputerExecutionRequest.from_payload(
            {
                "schema_version": 1,
                "executable": "/usr/bin/env",
                "arguments": ["/bin/ls", "-1Abp", "/Users/example/Desktop"],
                "cwd": "/tmp",
            }
            | changes,
            contract_id=_request().contract_id,
        )

    def propose(self, ordinal, request):
        time = "2026-07-26T12:01:00Z" if ordinal == 1 else "2026-07-26T12:03:00Z"
        with ThreadPoolExecutor(max_workers=1) as executor:
            # The ceremony has exact owner-thread affinity. Bound a missing or unexpected review.
            timeout = Timer(6, self.presenter.close)
            timeout.start()
            try:
                future = executor.submit(self.review) if self.review else None
                result = self.web._ceremony(
                    self.presenter,
                    approval_id=_id(199 + ordinal),
                    timestamps=_TimestampSequence(time),
                ).approve_operation(
                    delegation=self.web.delegation,
                    preparation=self.web._preparation(_id(105 + ordinal)),
                    request=request,
                    callback_ordinal=ordinal,
                    predicate_ordinal=1,
                )
                if future:
                    future.result()
                return result
            finally:
                timeout.cancel()

    def decide(self, *, remember=False, tamper=False):
        packet = self.web._wait_for_packet(self.presenter)
        once = self.web._command(packet, Decision.APPROVE)
        if tamper:
            bad = replace(
                once, presenter_proof=replace(once.presenter_proof, target_kind=REQUEST_TARGET)
            )
            self.assertEqual(
                self.presenter.decide_computer_operation_approval(bad).state.value, "unavailable"
            )
        command = self.web._command(
            packet,
            Decision.APPROVE,
            proof_changes={"target_kind": REQUEST_TARGET} if remember else {},
        )
        self.assertEqual(
            self.presenter.decide_computer_operation_approval(command).state.value, "approved"
        )

    def begin(self):
        self.review = lambda: self.decide(remember=True)
        first = self.propose(1, self.request)
        self.web._consume_and_release(first, self.request)
        self.web.utc.set("2026-07-26T12:03:00Z")

    def test_exact_repeat_has_its_own_approval_linked_to_signed_choice(self):
        self.begin()
        self.review = None
        second = self.propose(2, self.request)
        self.assertEqual(self.web._read_approval(second.approval_id).state.value, "approved")
        with self.web.run_storage.read("fixture.command.consent") as phase:
            events = phase.session.events.list_events_by_type(
                event_types=("kernel.sequential_computer.request_approval",)
            )
        self.assertEqual([e.payload["decision"] for e in events], ["remember", "reuse"])
        self.assertEqual(events[1].payload["source_event_id"], events[0].id)
        self.assertNotIn("Desktop", repr(events))

    def _expect_new_review(self, **changes):
        self.begin()
        self.review = self.decide
        self.propose(2, self.command(**changes))

    def test_changed_argument_requires_review(self):
        self._expect_new_review(arguments=["/bin/ls", "-1Abp", "/Users/example/Documents"])

    def test_changed_working_directory_requires_review(self):
        self._expect_new_review(cwd="/var/tmp")

    def test_changed_executable_requires_review(self):
        self._expect_new_review(executable="/bin/ls")

    def test_new_owner_cannot_restore_old_choice_from_history(self):
        self.begin()
        self.presenter.close()
        self.presenter = self.web._presenter(timestamps=_TimestampSequence("2026-07-26T12:03:00Z"))
        self.review = self.decide
        self.propose(2, self.request)

    def test_once_signature_cannot_be_widened(self):
        self.review = lambda: self.decide(tamper=True)
        first = self.propose(1, self.request)
        self.web._consume_and_release(first, self.request)
        self.web.utc.set("2026-07-26T12:03:00Z")
        self.review = self.decide
        self.propose(2, self.request)
