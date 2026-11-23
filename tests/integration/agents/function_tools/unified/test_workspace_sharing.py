"""Conversation sharing survives a restart, while a closed window never regains authority."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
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

        first, separate = create(), create()
        local = Recipient("Local model", digest("local"))
        hosted = Recipient("Hosted model", digest("hosted"))
        changed_account = Recipient(hosted.label, digest("another account"))
        with (
            select_core_storage(home) as storage,
            storage.conversation_storage().session() as session,
        ):
            require_shared(
                session, first, lambda: self.fail("Untouched chat looked up app recipients")
            )
            with session.transaction() as writer:
                record_review(session, writer, first, (local,), attach=True)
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
                record_review(session, writer, first, (local, hosted), attach=False)
            with session.transaction() as writer:
                record_review(session, writer, first, (hosted,), attach=False)
            require_shared(session, first, lambda: (hosted,))
            with self.assertRaises(AppHistoryReviewRequired):
                require_shared(session, first, lambda: (changed_account,))

    def grant(self):
        schema = AgentToolArgumentsSchema(
            {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
        )
        tools = tuple(
            AppDocumentTool(
                operation,
                "example." + operation,
                digest(operation),
                "Work with an open draft.",
                schema,
                schema,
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

    def test_preview_requires_fresh_read_and_enabled_contracts(self):
        grant, run = self.grant()
        self.assertEqual(grant.invoke(run, "propose", {})["status"], "invalid")
        grant._revalidate = lambda: ()
        with self.assertRaises(AppDocumentUnavailable):
            grant.invoke(run, "describe", {})
