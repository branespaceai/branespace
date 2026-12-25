"""An explicit Web decision covers repeat commands only within its live request."""

import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event, Timer, current_thread
from unittest.mock import patch

from branespace.app.runtime.plugins import snapshot_imports
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.folder_listing import (
    guarded_listing_request,
    reviewed_listing_folder,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.request_consent import (
    FOLDER_TARGET,
    REQUEST_TARGET,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue as Decision,
)
from branespace.kernel.domain.computer.resources.computer_resources import ComputerExecutionRequest

from . import test_web_operation_approval as web
from .web_operation_fixtures import _id, _operation_computer_plan, _request, _TimestampSequence


class RequestCommandConsentTests(unittest.TestCase):
    def setUp(self):
        self.web = web.SequentialWebComputerOperationApprovalTests()
        self.addCleanup(self.web.doCleanups)
        self.web.setUp()
        self.addCleanup(self.web.tearDown)
        self.request = self.command()
        self.presenter = self.web._presenter(
            computer_plan=_operation_computer_plan(self.request),
            timestamps=_TimestampSequence(
                "2026-07-26T12:01:00Z",
                "2026-07-26T12:03:00Z",
            ),
        )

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

    def refresh_presenter(self):
        root = self.web.context.session
        self.web.session = self.web.registry.reissue_from_active_session(
            presenter_session_id=self.web.session.presenter_session_id,
            shell_origin=root.shell_origin,
            actor_id=root.actor_id,
            authority_scope=root.authority_scope,
            host_generation_id=root.host_generation_id,
        )

    def decide(self, *, remember=False, tamper=False, folder=False):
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
            proof_changes={"target_kind": FOLDER_TARGET if folder else REQUEST_TARGET}
            if remember or folder
            else {},
        )
        self.assertEqual(
            self.presenter.decide_computer_operation_approval(command).state.value, "approved"
        )
        return command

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

    def test_folder_choice_covers_nested_listings_and_checks_exact_source_for_reads(self):
        self.check_folder_choice(refresh=False)

    def test_folder_choice_signed_after_refresh_applies_only_to_that_successor(self):
        self.check_folder_choice(refresh=True)

    def test_missing_folder_consent_does_not_resolve_presenter(self):
        source = "sha256:" + "a" * 64
        self.presenter.bind_folder_source(source)
        with patch.object(type(self.web.registry), "resolve_active_successor") as resolve:
            self.assertIsNone(self.presenter.folder_read_consent("/tmp/file", source))
            self.presenter.close()
            self.assertIsNone(self.presenter.folder_read_consent("/tmp/file", source))
            resolve.assert_not_called()

    def check_folder_choice(self, *, refresh):
        source = "sha256:" + "a" * 64
        self.presenter.bind_folder_source(source)

        def listing(path):
            payload = guarded_listing_request(
                {"executable": "/usr/bin/env", "arguments": ["/bin/ls", "-1A", path]}
            )
            return self.command(arguments=payload["arguments"])

        root = "/Users/example/Desktop"
        if refresh:
            self.refresh_presenter()
            child = self.web.registry.issue_tool_operation_session(
                parent=self.presenter._current_session(),
                job_id=self.presenter.job_id,
                expires_at=self.web.delegation.scope.expires_at,
            )
        self.review = lambda: self.decide(folder=True)
        first = self.propose(1, listing(root))
        self.web._consume_and_release(first, listing(root))
        self.web.utc.set("2026-07-26T12:03:00Z")
        self.review = None
        self.propose(2, listing(root + "/images"))
        self.assertIsNone(self.presenter.folder_read_consent(root, source))
        self.assertIsNone(self.presenter.folder_read_consent(root + "-elsewhere/p.png", source))
        self.assertIsNone(self.presenter.folder_read_consent(root + "/../p.png", source))
        path = root + "/images/p.png"
        self.assertIsNone(self.presenter.folder_read_consent(path, "sha256:" + "b" * 64))
        consent = self.presenter.folder_read_consent(path, source)
        self.assertIsNotNone(consent)
        self.assertEqual(
            consent.event.payload["presenter_session_id"], self.web.session.presenter_session_id
        )
        identity = self.presenter._identity
        read = dict(
            consent=consent,
            source=source,
            run_id=identity.run_id,
            job_id=identity.job_id,
            worker_generation=identity.worker_generation_id,
        )
        with (
            self.web.run_storage.write("artifact_approval_prepare") as phase,
            patch.object(
                type(self.web.registry),
                "resolve_active_successor",
                wraps=self.web.registry.resolve_active_successor,
            ) as resolve,
        ):
            self.presenter.require_folder_read(phase.session, path, **read)
            self.assertIs(resolve.call_args.kwargs["storage_session"], phase.session)
        if refresh:

            def active_child():
                return self.web.registry.resolve_tool_operation_session(
                    job_id=self.presenter.job_id, presenter_session_id=child.presenter_session_id
                )

            self.assertIsNotNone(active_child())
            self.refresh_presenter()
            self.assertIsNone(active_child())
            self.assertIsNone(self.presenter.folder_read_consent(path, source))
            with (
                self.web.run_storage.write("artifact_approval_prepare") as phase,
                self.assertRaisesRegex(ValueError, "Folder authorization changed"),
            ):
                self.presenter.require_folder_read(phase.session, path, **read)
        self.presenter.close()
        self.assertIsNone(self.presenter.folder_read_consent(root + "/file", source))

    def test_folder_read_and_replayed_decision_can_both_finish(self):
        source = "sha256:" + "a" * 64
        root = "/Users/example/Desktop"
        path = root + "/images/p.png"
        self.presenter.bind_folder_source(source)
        request = self.command(
            arguments=guarded_listing_request(
                {"executable": "/usr/bin/env", "arguments": ["/bin/ls", "-1A", root]}
            )["arguments"]
        )
        commands = []
        self.review = lambda: commands.append(self.decide(folder=True))
        self.web._consume_and_release(self.propose(1, request), request)
        consent = self.presenter.folder_read_consent(path, source)
        self.assertIsNotNone(consent)

        writer = current_thread()
        waiting = Event()
        original = snapshot_imports._PLUGIN_RUNTIME_IMPORT_LOCK

        class ObservedGate:
            def __enter__(self):
                if current_thread() is not writer:
                    waiting.set()
                original.acquire()

            def __exit__(self, *_args):
                original.release()

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(snapshot_imports, "_PLUGIN_RUNTIME_IMPORT_LOCK", ObservedGate()),
        ):
            with self.web.run_storage.write("artifact_approval_prepare") as phase:
                replay = pool.submit(self.presenter.decide_computer_operation_approval, commands[0])
                self.assertTrue(waiting.wait(3))
                # A failed ordering check must still release the writer and finish the replay.
                self.assertTrue(self.presenter._condition.acquire(blocking=False))
                try:
                    identity = self.presenter._identity
                    self.presenter.require_folder_read(
                        phase.session,
                        path,
                        consent=consent,
                        source=source,
                        run_id=identity.run_id,
                        job_id=identity.job_id,
                        worker_generation=identity.worker_generation_id,
                    )
                finally:
                    self.presenter._condition.release()
            self.assertEqual(replay.result(timeout=3).state.value, "already_decided")

    def test_directory_walk_rejects_symlinks_and_arbitrary_commands_do_not_qualify(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "inside").mkdir()
            (root / "inside" / "visible.txt").write_text("private file contents")
            (root / "link").symlink_to(root / "inside", target_is_directory=True)

            def run(path):
                request = guarded_listing_request(
                    {"executable": "/usr/bin/env", "arguments": ["/bin/ls", "-1A", str(path)]}
                )
                self.assertEqual(reviewed_listing_folder(request), str(path))
                return subprocess.run(
                    [request["executable"], *request["arguments"]],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )

            result = run(root / "inside")
            self.assertEqual((result.returncode, result.stdout), (0, "visible.txt\n"))
            long_listing = guarded_listing_request(
                {
                    "executable": "/usr/bin/env",
                    "arguments": ["/bin/ls", "-lah", "--", str(root / "inside") + "/"],
                }
            )
            self.assertEqual(reviewed_listing_folder(long_listing), str(root / "inside"))
            linked = run(root / "link")
            self.assertNotEqual(linked.returncode, 0)
            self.assertEqual(linked.stdout, "")
            for arguments in (
                ["/bin/cat", str(root / "inside" / "visible.txt")],
                ["/bin/ls", "-L", str(root)],
                ["/bin/ls", str(root) + "/../"],
                ["/bin/ls", "-1A", "/"],
                ["/bin/ls", str(root), str(root)],
            ):
                raw = {"executable": "/usr/bin/env", "arguments": arguments}
                self.assertIs(guarded_listing_request(raw), raw)
                self.assertIsNone(reviewed_listing_folder(raw))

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
