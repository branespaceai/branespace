"""Conversation sharing survives a restart, while a closed window never regains authority."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.sessions.context.app_conversation import (
    AppConversationOwner,
    WorkspaceConversationMismatch,
    _title,
)
from branespace.app.services.agents.sessions.context.app_history import (
    AppHistoryReviewRequired,
    Recipient,
    digest,
    missing_recipients,
    record_review,
    require_shared,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.extensions.views.agent_tools import AppDocumentTool
from branespace.app.services.extensions.views.live_document import (
    AppDocumentUnavailable,
    AppPreviewOutcomeUnknown,
    LiveDocumentGrant,
)
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT


class WorkspaceSharingTests(TestCase):
    def test_app_and_document_names_fit_storage_and_web_shell_titles(self):
        for app, label in (
            ("Studio", "🪑" * 25 + "A" * 40),
            ("🪑" * 70, "Ř" * 70),
            ("A" * 160, "Plan"),
        ):
            with self.subTest(app=app, label=label):
                title = _title(app, label)
                self.assertLessEqual(len(title.encode("utf-16-le")) // 2, 80)
                self.assertLessEqual(len(title.encode()), 160)
                first, second = title.split(" · ")
                self.assertTrue(first and second)
                self.assertTrue(app.startswith(first.removesuffix("…")))
                self.assertTrue(label.startswith(second.removesuffix("…")))

    def test_only_new_destinations_need_review_after_restart(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        home = initialized_home(root)
        service = AgentSessionService(
            app_home=home, plugin_source_roots=(REPOSITORY_ROOT / "plugins",)
        )
        self.addCleanup(service.close)

        def create():
            return service.create_session(
                command_origin="local.cli",
                authority_scope=f"app_home:{home}",
                idempotency_key=str(uuid4()),
            ).session.session_id

        separate = create()
        document = {"mount": str(uuid4()), "epoch": 1, "label": "Untitled scene"}
        surface = dict(
            authority_scope=f"app_home:{home}",
            shell_origin="local",
            presenter_session_id="presenter",
        )
        owner = AppConversationOwner.for_document(surface, document)
        local = Recipient("Local model", digest("local"))
        hosted = Recipient("Hosted model", digest("hosted"))
        changed_account = Recipient(hosted.label, digest("another account"))
        with (
            select_core_storage(home) as storage,
            storage.conversation_storage().session() as session,
        ):
            with session.transaction() as writer:
                opened = owner.open(
                    session,
                    writer,
                    authority_scope=surface["authority_scope"],
                    app="Shumbark Studio 3D",
                    label=document["label"],
                )
            self.assertEqual(opened["title"], "Shumbark Studio 3D · Untitled scene")
            first = opened["session_id"]
            with self.assertRaises(WorkspaceConversationMismatch), session.transaction() as writer:
                record_review(session, writer, separate, (local,), owner=owner)
            require_shared(
                session, first, lambda: self.fail("Untouched chat looked up app recipients")
            )
            with session.transaction() as writer:
                record_review(session, writer, first, (local,), owner=owner)
        with (
            select_core_storage(home) as storage,
            storage.conversation_storage().session() as session,
        ):
            require_shared(session, first, lambda: (local,))
            require_shared(session, separate, lambda: self.fail("Consent leaked between chats"))
            with self.assertRaises(AppHistoryReviewRequired):
                require_shared(session, first, lambda: (local, hosted))
            self.assertEqual(missing_recipients(session, first, (local, hosted)), (hosted,))
            with session.transaction() as writer:
                record_review(session, writer, first, (local, hosted))
            with session.transaction() as writer:
                record_review(session, writer, first, (hosted,))
            require_shared(session, first, lambda: (hosted,))
            with self.assertRaises(AppHistoryReviewRequired):
                require_shared(session, first, lambda: (changed_account,))

    def grant(self):
        schema = AgentToolArgumentsSchema(
            {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
        )
        preview_result = AgentToolArgumentsSchema(
            {
                "type": "object",
                "properties": {"status": {"type": "string", "enum": ["previewed"]}},
                "required": ["status"],
                "additionalProperties": False,
            }
        )
        tools = tuple(
            AppDocumentTool(
                operation,
                "example." + operation,
                digest(operation),
                "Work with an open draft.",
                schema,
                schema if operation == "describe" else preview_result,
            )
            for operation in ("describe", "propose")
        )
        grant = LiveDocumentGrant(review={}, tools=tools, revalidate=lambda: tools)
        self.addCleanup(grant.close)
        run = str(uuid4())
        grant.claim(run)
        return grant, run

    def test_lost_preview_acknowledgement_remains_unknown(self):
        grant, run = self.grant()
        with ThreadPoolExecutor(max_workers=1) as worker:
            future = worker.submit(grant.invoke, run, "describe", {})
            call = grant.poll()
            grant.reply(
                call["id"], dict(status="described", revision="r1", preview_id=None, payload="{}")
            )
            self.assertEqual(future.result(timeout=2)["status"], "described")
            future = worker.submit(grant.invoke, run, "propose", {})
            call = grant.poll()
            self.assertEqual(call["revision"], "r1")
            grant.close()
            with self.assertRaises(AppPreviewOutcomeUnknown):
                future.result(timeout=2)
            with self.assertRaises(AppDocumentUnavailable):
                grant.reply(
                    call["id"], dict(status="previewed", revision="r1", preview_id=call["id"])
                )
            with self.assertRaises(AppDocumentUnavailable):
                grant.invoke(run, "propose", {})

    def test_late_read_reply_does_not_settle_the_next_call_or_break_the_grant(self):
        grant, run = self.grant()
        deadline = Event()
        condition = grant._condition
        wait = condition.wait_for

        def wait_until_deadline(predicate, timeout):
            return wait(lambda: deadline.is_set() or predicate(), timeout)

        with ThreadPoolExecutor(max_workers=1) as worker:
            with patch.object(condition, "wait_for", wait_until_deadline):
                read = worker.submit(grant.invoke, run, "describe", {})
                late = grant.poll()["id"]
                with condition:
                    deadline.set()
                    condition.notify_all()
                self.assertEqual(read.result(timeout=2), {"status": "unavailable"})
            read = worker.submit(grant.invoke, run, "describe", {})
            current = grant.poll()["id"]
            grant.reply(
                late, dict(status="described", revision="old", preview_id=None, payload="{}")
            )
            self.assertFalse(read.done())
            with self.assertRaises(AppDocumentUnavailable):
                grant.reply(late, {})
            grant.reply(
                current, dict(status="described", revision="new", preview_id=None, payload="{}")
            )
            self.assertEqual(read.result(timeout=2)["status"], "described")
            proposal = worker.submit(grant.invoke, run, "propose", {})
            call = grant.poll()
            self.assertEqual(call["revision"], "new")
            grant.reply(call["id"], dict(status="previewed", revision="new", preview_id=call["id"]))
            self.assertEqual(proposal.result(timeout=2)["status"], "previewed")

    def test_followup_reads_and_replaces_the_same_windows_staged_preview(self):
        grant, first_run = self.grant()
        preview = None
        with ThreadPoolExecutor(max_workers=1) as worker:
            for run in (first_run, str(uuid4())):
                if run != first_run:
                    grant.claim(run)
                read = worker.submit(grant.invoke, run, "describe", {})
                call = grant.poll()
                grant.reply(
                    call["id"],
                    dict(status="described", revision="scene", preview_id=preview, payload="{}"),
                )
                self.assertEqual(read.result(timeout=2)["status"], "described")
                propose = worker.submit(grant.invoke, run, "propose", {})
                call = grant.poll()
                self.assertEqual(call["replaces"], preview)
                preview = call["id"]
                grant.reply(preview, dict(status="previewed", revision="scene", preview_id=preview))
                self.assertEqual(propose.result(timeout=2)["status"], "previewed")
                grant.release(run)

    def test_preview_requires_fresh_read_and_enabled_contracts(self):
        grant, run = self.grant()
        self.assertEqual(grant.invoke(run, "propose", {})["status"], "invalid")
        grant._revalidate = lambda: ()
        with self.assertRaises(AppDocumentUnavailable):
            grant.invoke(run, "describe", {})
