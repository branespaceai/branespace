"""A signed window review feeds the ordinary Web Agent and its canonical conversation."""

import base64
import hmac
import json
import shutil
import unittest
from contextlib import ExitStack, contextmanager
from threading import Event, Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.server.features.extensions.plugin_views.composition import AppPluginViewEndpoint
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_web_turn,
)
from branespace.app.services.extensions.views.live_document import APP_DOCUMENT_OPERATION_EVENT
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionCommittedCleanupError
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointUnavailable,
    WorkspaceConversationUnavailable,
    WorkspaceReviewStorageUnavailable,
)
from tests.contract.extensions.catalogs.manifests.test_plugin_view_types_manifest import (
    BOARD_FIXTURE,
)
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profile
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as submission,
)
from tests.integration.extensions.plugin_views.test_plugin_view_catalog import _activate

WORKER = worker.WORKER_SOURCE.replace(
    "transcript = None",
    """instructions = context.seal_transient_blocks(({'type':'text','text':
        'Use app.describe first and app.propose to stage the requested change. '
        'Use validation feedback to correct a rejected preview. Leave Apply and Save to the person.'},))
    transcript = None""",
).replace(
    "context.invoke_bound_tool_model_inference(",
    "context.invoke_bound_instruction_tool_model_inference(instructions=instructions, ",
)


def reviewed_window(case, fixture, roles, app, registry):
    """Install the real manifest and accept exactly what the trusted presenter renders."""
    h = fixture.f.harness
    spec = json.loads((app / "plugin.json").read_text())
    apps = h.root

    provider = case.enterContext(select_core_storage(h.home)).conversation_storage()
    selectors = fixture.f.role_selectors()
    endpoint = AppFunctionToolWebEndpoint(
        app_home=h.home,
        plugin_source_roots=selectors["plugin_source_roots"],
        mounted_runtime=selectors["mounted_runtime"],
        remote_catalog=selectors["remote_catalog"],
        presenter_registry=registry,
        shell_origin=fixture.web_session.shell_origin,
        computer_process_gates=None,
        storage_provider=provider,
    )
    case.addCleanup(endpoint.close)
    catalog = AppPluginViewEndpoint(
        app_home=h.home, plugin_source_roots=(apps,), storage_provider=provider
    )
    (view,) = (
        v
        for v in catalog.list_view_types().view_types
        if v["declaring_plugin_id"] == spec["id"] and v["bridge_version"] == 6
    )
    coordinate = {
        k: view[k]
        for k in (
            "declaring_plugin_id",
            "plugin_version",
            "view_type_id",
            "declaration_digest",
            "manifest_digest",
            "activation_lifecycle_revision",
            "runtime_artifact_revision",
        )
    }
    surface = dict(
        presenter_session_id=fixture.web_session.presenter_session_id,
        shell_origin=fixture.web_session.shell_origin,
        authority_scope=f"app_home:{h.home}",
    )
    choice = {
        k: selectors[k]
        for k in (
            "preset_id",
            "expected_revision",
            "delegation_lifetime_seconds",
            "computer_allowance",
        )
    }
    document = dict(label=spec["name"], mount=str(uuid4()), epoch=1, coordinate=coordinate)

    ordinary = fixture.session_id
    opened = endpoint.open_workspace_conversation(document=document, **surface)
    case.assertEqual(opened, endpoint.open_workspace_conversation(document=document, **surface))
    fixture.session_id = opened["session_id"]
    case.assertNotEqual(ordinary, fixture.session_id)
    case.assertEqual(opened["title"], view["title"] + " · " + spec["name"])

    def action(name, *, session_id=fixture.session_id, **data):
        return endpoint.workspace_document(session_id=session_id, action=name, data=data, **surface)

    second = dict(document, mount=str(uuid4()))
    other = endpoint.open_workspace_conversation(document=second, **surface)["session_id"]
    case.assertNotIn(other, (ordinary, fixture.session_id))
    for session_id in (ordinary, other):
        with case.assertRaises(WorkspaceConversationUnavailable):
            action("review", session_id=session_id, document=document, **choice)
    with case.assertRaises(WorkspaceConversationUnavailable):
        action("review", document=second, **choice)
    with case.assertRaises(WorkspaceConversationUnavailable):
        action("retire", session_id=ordinary, document=second)
    next_document = dict(second, epoch=2, label="Next document")
    replacement = endpoint.open_workspace_conversation(document=next_document, **surface)[
        "session_id"
    ]
    case.assertNotEqual(other, replacement)
    # A delayed close from the old iframe must not retire its replacement.
    action("retire", session_id=other, document=second)
    action("retire", session_id=other, document=second)
    case.assertEqual(
        endpoint.open_workspace_conversation(document=next_document, **surface)["session_id"],
        replacement,
    )
    with case.assertRaises(WorkspaceConversationUnavailable):
        action("review", session_id=other, document=second, **choice)
    retired_review = action("review", session_id=replacement, document=next_document, **choice)
    action("retire", session_id=replacement, document=next_document)
    with case.assertRaises(WorkspaceConversationUnavailable):
        endpoint.open_workspace_conversation(document=next_document, **surface)

    packet = action("review", document=document, **choice)
    case.assertEqual(packet["review"]["recipients"], packet["review"]["new_recipients"])
    key = base64.urlsafe_b64decode(fixture.web_session.presenter_session_key + "=")

    def approval(review):
        return dict(
            review_id=review["review"]["review_id"],
            signature=hmac.digest(
                key,
                b"core.workspace.app_recipient_review.v1\0" + review["fingerprint"].encode(),
                "sha256",
            ).hex(),
        )

    signed = approval(packet)
    with case.assertRaises(FunctionToolWebEndpointUnavailable):
        action("accept", session_id=replacement, **approval(retired_review))
    with case.assertRaises(FunctionToolWebEndpointUnavailable):
        action("accept", review_id=signed["review_id"], signature="0" * 64)
    with case.assertRaises(WorkspaceConversationUnavailable):
        action("accept", session_id=ordinary, **signed)
    grant_id = action("accept", **signed)["grant"]
    from branespace.app.services.agents.sessions.context.app_history import is_protected

    with provider.session(readonly=True) as db, db.read_snapshot():
        case.assertFalse(is_protected(db, ordinary))
        case.assertFalse(is_protected(db, other))
        case.assertFalse(is_protected(db, replacement))
        case.assertTrue(is_protected(db, fixture.session_id))
    with case.assertRaises(FunctionToolWebEndpointUnavailable):
        action("accept", **signed)
    case.assertEqual(action("review", document=None, **choice), {"review": None})
    identity = (
        fixture.session_id,
        surface["presenter_session_id"],
        surface["authority_scope"],
        surface["shell_origin"],
    )
    return endpoint._documents.get(grant_id, identity), action


class WorkspaceAgentTurnTests(unittest.TestCase):
    def test_failed_storage_of_sharing_decision_stops_before_turn_submission(self):
        with (
            patch(
                "branespace.app.server.features.agents.agent_sessions.app_documents.record_review",
                side_effect=ConversationStorageError("storage unavailable"),
            ) as record,
            self.assertRaises(WorkspaceReviewStorageUnavailable),
        ):
            self.exercise()
        record.assert_called_once()

    def test_reviewed_document_reaches_model_as_tool_data_and_only_stages_a_preview(self):
        self.exercise()

    def test_rejected_model_call_after_a_preview_can_replan_and_finish(self):
        self.exercise(reject_after_preview=True)

    def test_unavailable_read_keeps_the_preview_and_requires_a_fresh_read_to_edit(self):
        calls = []

        def deliver(call):
            calls.append(call["operation"])
            if len(calls) == 1:
                return dict(
                    status="described", revision="r1", preview_id=None, payload='{"cards":[]}'
                )
            if call["operation"] == "propose":
                return dict(status="previewed", revision="r1", preview_id=call["id"])
            return {"status": "unavailable"}

        requests, _ = self.exercise(changes=("First", "Second"), deliver=deliver)
        self.assertEqual(calls, ["describe", "propose", "describe"])
        frames = requests[-1]["tool_exchange"]
        self.assertEqual(
            [
                json.loads(frame["canonical_json_content"])["status"]
                for frame in frames
                if frame["kind"] == "success"
            ],
            ["previewed", "invalid"],
        )
        (failure,) = (frame for frame in frames if frame["kind"] == "failure")
        self.assertEqual(failure["settlement"], "failed")
        self.assertEqual(failure["effect_certainty"], "no_effect")
        self.assertEqual(failure["diagnostic_code"], "presenter_unavailable")

    def test_refinements_finish_with_current_pages_and_each_confirmed_edit(self):
        previews = []
        page_markers = []

        def deliver(call):
            if call["operation"] == "describe":
                marker = f"private snapshot {len(previews)}"
                page_markers.append(marker)
                return dict(
                    status="described",
                    revision="one",
                    preview_id=previews[-1] if previews else None,
                    payload=json.dumps({"cards": [marker + "雪" * 94] * 24}),
                )
            self.assertEqual(call["replaces"], previews[-1] if previews else None)
            previews.append(call["id"])
            return dict(status="previewed", revision="one", preview_id=call["id"])

        requests, replies = self.exercise(
            changes=("Amber", "Blue"), deliver=deliver, context_limit=16_000
        )
        self.assertEqual(replies, ["described", "previewed", "described", "previewed"])
        self.assertEqual(len(requests), 5)
        self.assertIn(page_markers[0], json.dumps(requests[1]["tool_exchange"]))
        self.assertIn(page_markers[1], json.dumps(requests[3]["tool_exchange"]))
        final = requests[-1]["tool_exchange"]
        self.assertEqual(
            [
                json.loads(frame["arguments_canonical_json"])
                for frame in final
                if frame["kind"] == "proposal"
            ],
            [{"change": "Amber"}, {"change": "Blue"}],
        )
        self.assertEqual(
            [
                json.loads(frame["canonical_json_content"])
                for frame in final
                if frame["kind"] == "success"
            ],
            [{"status": "previewed"}, {"status": "previewed"}],
        )
        self.assertTrue(all(marker not in json.dumps(final) for marker in page_markers))

    def test_rejected_edit_keeps_current_pages_and_validation_feedback(self):
        pages = []

        def deliver(call):
            if call["operation"] == "describe":
                pages.append(f"private page {len(pages) + 1}")
                return dict(
                    status="described",
                    revision="one",
                    preview_id=None,
                    payload=json.dumps({"cards": [pages[-1]]}),
                )
            if json.loads(call["payload"])["change"] == "Invalid":
                return dict(status="invalid", reason="Choose an existing card.")
            return dict(status="previewed", revision="one", preview_id=call["id"])

        requests, replies = self.exercise(changes=("Invalid", "Blue"), deliver=deliver)
        self.assertEqual(replies, ["described", "invalid", "described", "previewed"])
        before_edit = json.dumps(requests[-2]["tool_exchange"])
        self.assertTrue(all(page in before_edit for page in pages))
        self.assertIn("Choose an existing card.", before_edit)
        final = json.dumps(requests[-1]["tool_exchange"])
        self.assertIn("Choose an existing card.", final)
        self.assertTrue(all(page not in final for page in pages))

    def test_preview_cleanup_failure_preserves_outcome_unknown_and_preview(self):
        observed = self._exercise_failure(mode="cleanup_after_preview")
        self.assertIs(observed["turn"].state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(observed["turn"].reason_code, "function_tool_run_outcome_unknown")
        self.assertEqual(
            observed["restarted_turn"].state, AgentSessionTurnState.OUTCOME_UNKNOWN.value
        )
        self.assertIs(observed["job"].state, JobState.RUNNING)
        self.assertIs(observed["run"].state, RunState.RUNNING)
        self.assertEqual(observed["app_calls"], ["describe", "propose"])
        self.assertEqual(
            observed["app_events"], ["dispatched", "described", "dispatched", "previewed"]
        )
        self.assertEqual(observed["grant_preview"], observed["preview_id"])
        self.assertFalse(observed["grant_closed"])
        self.assertIsNone(observed["grant_run"])

    def test_preview_journal_failure_after_preview_preserves_outcome_unknown_and_preview(self):
        observed = self._exercise_failure(mode="journal_error_after_preview")
        self.assertIs(observed["turn"].state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(observed["turn"].reason_code, "function_tool_run_outcome_unknown")
        self.assertEqual(
            observed["restarted_turn"].state, AgentSessionTurnState.OUTCOME_UNKNOWN.value
        )
        self.assertIs(observed["job"].state, JobState.RUNNING)
        self.assertIs(observed["run"].state, RunState.RUNNING)
        self.assertEqual(observed["app_calls"], ["describe", "propose"])
        self.assertEqual(observed["app_events"], ["dispatched", "described", "dispatched"])
        self.assertEqual(observed["grant_preview"], observed["preview_id"])
        self.assertFalse(observed["grant_closed"])
        self.assertIsNone(observed["grant_run"])

    def test_unknown_preview_stays_outcome_unknown_when_journal_fails(self):
        observed = self._exercise_failure(mode="unknown_preview_journal_error")
        self.assertIs(observed["turn"].state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(observed["turn"].reason_code, "function_tool_run_outcome_unknown")
        self.assertEqual(
            observed["restarted_turn"].state, AgentSessionTurnState.OUTCOME_UNKNOWN.value
        )
        self.assertIs(observed["job"].state, JobState.RUNNING)
        self.assertIs(observed["run"].state, RunState.RUNNING)
        self.assertEqual(observed["app_calls"], ["describe", "propose"])
        self.assertEqual(observed["app_events"], ["dispatched", "described", "dispatched"])
        self.assertIsNone(observed["grant_preview"])
        self.assertTrue(observed["grant_closed"])

    def test_pre_dispatch_journal_failure_still_reports_definite_failure(self):
        observed = self._exercise_failure(mode="pre_dispatch_never_ran")
        self.assertIs(observed["turn"].state, AgentSessionTurnState.FAILED)
        self.assertEqual(observed["turn"].reason_code, "function_tool_run_failed")
        self.assertEqual(observed["restarted_turn"].state, AgentSessionTurnState.FAILED.value)
        self.assertIs(observed["job"].state, JobState.FAILED)
        self.assertIs(observed["run"].state, RunState.FAILED)
        self.assertEqual(observed["app_calls"], ["describe"])
        self.assertEqual(observed["app_events"], ["dispatched", "described"])
        self.assertIsNone(observed["grant_preview"])
        self.assertFalse(observed["grant_closed"])

    def test_cleanup_failure_after_readonly_describe_reports_definite_failure(self):
        observed = self._exercise_failure(mode="cleanup_after_describe")
        self.assertIs(observed["turn"].state, AgentSessionTurnState.FAILED)
        self.assertEqual(observed["turn"].reason_code, "function_tool_run_failed")
        self.assertEqual(observed["restarted_turn"].state, AgentSessionTurnState.FAILED.value)
        self.assertIs(observed["job"].state, JobState.FAILED)
        self.assertIs(observed["run"].state, RunState.FAILED)
        self.assertEqual(observed["app_calls"], ["describe"])
        self.assertEqual(observed["app_events"], ["dispatched", "described"])
        self.assertIsNone(observed["preview_id"])
        self.assertIsNone(observed["grant_preview"])
        self.assertFalse(observed["grant_closed"])
        self.assertIsNone(observed["grant_run"])

    def test_cleanup_failure_after_proposal_dispatch_before_app_call_reports_definite_failure(self):
        observed = self._exercise_failure(mode="cleanup_after_propose_dispatched")
        self.assertIs(observed["turn"].state, AgentSessionTurnState.FAILED)
        self.assertEqual(observed["turn"].reason_code, "function_tool_run_failed")
        self.assertEqual(observed["restarted_turn"].state, AgentSessionTurnState.FAILED.value)
        self.assertIs(observed["job"].state, JobState.FAILED)
        self.assertIs(observed["run"].state, RunState.FAILED)
        self.assertEqual(observed["app_calls"], ["describe"])
        self.assertEqual(observed["app_events"], ["dispatched", "described", "dispatched"])
        self.assertIsNone(observed["preview_id"])
        self.assertIsNone(observed["grant_preview"])
        self.assertFalse(observed["grant_closed"])
        self.assertIsNone(observed["grant_run"])

    def _exercise_failure(self, *, mode):
        fixture = coordinator.FunctionToolWebCoordinatorTests()
        self.addCleanup(fixture.doCleanups)
        case = profile.FunctionToolProfilePreparationTests
        FunctionToolSubmissionTests = submission.FunctionToolSubmissionTests
        original_harness = case.harness
        install = case.install_native

        def install_before_mount(owner, harness):
            from tools.repository.repository_paths import REPOSITORY_ROOT

            for name in ("core.conversations", "core.artifacts"):
                if not (harness.root / name).exists():
                    shutil.copytree(REPOSITORY_ROOT / "plugins" / name, harness.root / name)
            spec = json.loads((BOARD_FIXTURE / "plugin.json").read_text())
            shutil.copytree(
                BOARD_FIXTURE,
                harness.root / BOARD_FIXTURE.name,
                ignore=shutil.ignore_patterns("node_modules", "ui", ".git", "scripts"),
            )
            self.assertTrue(_activate(harness.home, harness.root, plugin_id=spec["id"]).activated)
            return install(owner, harness)

        submit = FunctionToolSubmissionTests.submit_web
        roles_factory = FunctionToolSubmissionTests.web_roles
        attached = {}

        def web_roles(owner):
            roles, registry = roles_factory(owner)
            attached["registry"] = registry
            return roles, registry

        def prepare(owner, roles):
            grant, action = reviewed_window(self, owner, roles, BOARD_FIXTURE, attached["registry"])
            attached.update(grant=grant, action=action)
            return submit(owner, roles, text_blocks=("Inspect the board and preview a card.",))

        with ExitStack() as overrides:
            overrides.enter_context(
                patch.object(
                    case,
                    "harness",
                    lambda obj, **kw: original_harness(
                        obj, **(kw | {"profile": UNIFIED_FUNCTION_TOOLS_PROFILE, "native": True})
                    ),
                )
            )
            overrides.enter_context(patch.object(case, "install_native", install_before_mount))
            overrides.enter_context(
                patch.object(FunctionToolSubmissionTests, "web_roles", web_roles)
            )
            overrides.enter_context(
                patch.object(FunctionToolSubmissionTests, "submit_web", prepare)
            )
            overrides.enter_context(patch.object(worker, "WORKER_SOURCE", WORKER))
            fixture.setUp()

        grant, action = attached["grant"], attached["action"]
        first_app = 1 + len(
            fixture.f.prepared.profile.record.document.function_tool_bindings.bindings
        )
        fixture.h.set_response(
            [
                {
                    "schema_version": 2,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": f"tool_{first_app:04}",
                        "arguments_json": '{"page":"selection"}',
                    },
                },
                {
                    "schema_version": 2,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": f"tool_{first_app + 1:04}",
                        "arguments_json": '{"change":"Amber"}',
                    },
                },
                dict(worker.FINAL, schema_version=2),
            ]
        )

        orig_write = RunStorage.write
        op_write_count = {"n": 0}

        @contextmanager
        def failing_write(storage, operation, *, tool_inputs=None):
            if operation == "app_document_operation":
                op_write_count["n"] += 1
                # 1=describe dispatched, 2=describe described, 3=propose dispatched, 4=propose final
                if mode == "cleanup_after_describe" and op_write_count["n"] == 2:
                    with orig_write(storage, operation, tool_inputs=tool_inputs) as phase:
                        yield phase
                    raise TransactionCommittedCleanupError("Committed Run cleanup is unconfirmed.")
                if mode == "pre_dispatch_never_ran" and op_write_count["n"] == 3:
                    raise CoreStorageUnavailable("Simulated pre-dispatch journal outage.")
                if mode == "cleanup_after_propose_dispatched" and op_write_count["n"] == 3:
                    with orig_write(storage, operation, tool_inputs=tool_inputs) as phase:
                        yield phase
                    raise TransactionCommittedCleanupError("Committed Run cleanup is unconfirmed.")
                if mode == "cleanup_after_preview" and op_write_count["n"] == 4:
                    with orig_write(storage, operation, tool_inputs=tool_inputs) as phase:
                        yield phase
                    raise TransactionCommittedCleanupError("Committed Run cleanup is unconfirmed.")
                if (
                    mode in ("journal_error_after_preview", "unknown_preview_journal_error")
                    and op_write_count["n"] == 4
                ):
                    raise CoreStorageUnavailable("Simulated post-preview journal outage.")
            with orig_write(storage, operation, tool_inputs=tool_inputs) as phase:
                yield phase

        app_calls, preview_ids, stopped = [], [], Event()

        def pump():
            try:
                while not stopped.is_set():
                    call = action("poll", grant=grant.id)["call"]
                    if call is None:
                        continue
                    app_calls.append(call["operation"])
                    if call["operation"] == "describe":
                        response = dict(
                            status="described",
                            revision="one",
                            preview_id=None,
                            payload='{"cards":["private unsaved card"]}',
                        )
                    elif mode == "unknown_preview_journal_error":
                        action("close", grant=grant.id)
                        return
                    else:
                        preview_ids.append(call["id"])
                        response = dict(status="previewed", revision="one", preview_id=call["id"])
                    action("reply", grant=grant.id, call_id=call["id"], reply=response)
            except Exception:
                pass

        browser = Thread(target=pump, daemon=True)
        browser.start()
        try:
            with patch.object(RunStorage, "write", failing_write):
                turn = execute_function_tool_web_turn(
                    fixture.initialized.custody,
                    presenter_ready=lambda **_: None,
                    app_document=grant,
                )
            grant_preview = grant._preview
            grant_closed = grant._closed
            grant_run = grant._run
        finally:
            stopped.set()
            grant.close()
            browser.join(10)

        from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService

        with select_core_storage(fixture.h.home) as st:
            reopened_provider = st.conversation_storage()
            sessions = AgentSessionService(
                app_home=fixture.h.home,
                plugin_source_roots=(fixture.h.root,),
                storage_provider=reopened_provider,
            )
            try:
                restarted_turn = sessions.get_turn(
                    session_id=turn.conversation_id, turn_id=turn.turn_id
                )
            finally:
                sessions.close()
            with reopened_provider.session(readonly=True) as db, db.read_snapshot():
                job = db.runtime.get_job(turn.job_id)
                run = db.runtime.get_run(turn.run_id)
                app_events = [
                    event.payload["state"]
                    for event in db.events.list_events()
                    if event.event_type == APP_DOCUMENT_OPERATION_EVENT
                ]
        return {
            "turn": turn,
            "restarted_turn": restarted_turn,
            "job": job,
            "run": run,
            "app_calls": app_calls,
            "app_events": app_events,
            "preview_id": preview_ids[0] if preview_ids else None,
            "grant_preview": grant_preview,
            "grant_closed": grant_closed,
            "grant_run": grant_run,
        }

    def exercise(
        self,
        *,
        app=BOARD_FIXTURE,
        deliver=None,
        setup=None,
        reject_after_preview=False,
        changes=None,
        context_limit=65536,
        goal="Inspect the board and preview a card.",
    ):
        fixture = coordinator.FunctionToolWebCoordinatorTests()
        self.addCleanup(fixture.doCleanups)
        case = profile.FunctionToolProfilePreparationTests
        FunctionToolSubmissionTests = submission.FunctionToolSubmissionTests
        original_harness = case.harness
        install = case.install_native

        def install_before_mount(owner, harness):
            from tools.repository.repository_paths import REPOSITORY_ROOT

            for name in ("core.conversations", "core.artifacts"):
                if not (harness.root / name).exists():
                    shutil.copytree(REPOSITORY_ROOT / "plugins" / name, harness.root / name)
            spec = json.loads((app / "plugin.json").read_text())
            shutil.copytree(
                app,
                harness.root / app.name,
                ignore=shutil.ignore_patterns("node_modules", "ui", ".git", "scripts"),
            )
            self.assertTrue(_activate(harness.home, harness.root, plugin_id=spec["id"]).activated)
            return install(owner, harness)

        submit = FunctionToolSubmissionTests.submit_web
        roles_factory = FunctionToolSubmissionTests.web_roles
        attached = {}

        def web_roles(owner):
            roles, registry = roles_factory(owner)
            attached["registry"] = registry
            return roles, registry

        def prepare(owner, roles):
            grant, action = reviewed_window(self, owner, roles, app, attached["registry"])
            attached.update(grant=grant, action=action)
            return submit(owner, roles, text_blocks=(goal,))

        with ExitStack() as overrides:
            if setup:
                setup(overrides)
            overrides.enter_context(
                patch.object(
                    case,
                    "harness",
                    lambda obj, **kw: original_harness(
                        obj, **(kw | {"profile": UNIFIED_FUNCTION_TOOLS_PROFILE, "native": True})
                    ),
                )
            )
            overrides.enter_context(patch.object(case, "install_native", install_before_mount))
            overrides.enter_context(
                patch.object(FunctionToolSubmissionTests, "web_roles", web_roles)
            )
            overrides.enter_context(
                patch.object(FunctionToolSubmissionTests, "submit_web", prepare)
            )
            overrides.enter_context(patch.object(worker, "WORKER_SOURCE", WORKER))
            fixture.setUp(context_limit=context_limit)
        grant, action = attached["grant"], attached["action"]
        if deliver is None or changes is not None:
            first_app = 1 + len(
                fixture.f.prepared.profile.record.document.function_tool_bindings.bindings
            )

            def proposal(alias, arguments):
                return {
                    "schema_version": 2,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": f"tool_{alias:04}",
                        "arguments_json": json.dumps(arguments),
                    },
                }

            responses = []
            for change in changes or ("Amber",):
                responses.append(proposal(first_app, {"page": "selection"}))
                responses.append(proposal(first_app + 1, {"change": change}))
            if reject_after_preview:
                responses.append(
                    {
                        "schema_version": 2,
                        "response_kind": "malformed_proposal",
                        "malformed_reason": "proposal_mixed_output",
                    }
                )
            fixture.h.set_response([*responses, dict(worker.FINAL, schema_version=2)])
        replies = []
        errors = []
        stopped = Event()

        def pump():
            try:
                while not stopped.is_set():
                    call = action("poll", grant=grant.id)["call"]
                    if call is None:
                        continue
                    if deliver:
                        response = deliver(call)
                    elif call["operation"] == "describe":
                        response = dict(
                            status="described",
                            revision="one",
                            preview_id=None,
                            payload='{"cards":["private unsaved card"]}',
                        )
                    else:
                        response = dict(status="previewed", revision="one", preview_id=call["id"])
                    replies.append(response["status"])
                    action("reply", grant=grant.id, call_id=call["id"], reply=response)
            except Exception as exc:
                if not stopped.is_set():
                    errors.append(type(exc).__name__)

        browser = Thread(target=pump, daemon=True)
        browser.start()
        try:
            result = execute_function_tool_web_turn(
                fixture.initialized.custody, presenter_ready=lambda **_: None, app_document=grant
            )
        finally:
            stopped.set()
            grant.close()
            browser.join(10)
        self.assertFalse(errors, errors)
        self.assertIs(
            result.state,
            AgentSessionTurnState.COMPLETED,
            (
                str(result.state),
                result.reason_code if hasattr(result, "reason_code") else "",
                replies,
            ),
        )
        self.assertIn("described", replies)
        self.assertIn("previewed", replies)
        self.assertFalse(fixture.h.computer_calls.exists())
        if deliver is None:
            self.assertIn(
                "private unsaved card", json.dumps(fixture.h.requests()[1]["tool_exchange"])
            )
            self.assertNotIn("private unsaved card", repr(fixture.h.events.list_events()))
        return fixture.h.requests(), replies
