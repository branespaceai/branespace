"""Private captured tool results through the selected Core persistence and HTTP."""

import os
import sqlite3
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from threading import Event, Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.views.tool_results import ToolViewResultService
from branespace.app.services.feedback import LocalFeedbackCommands
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_BRANE_TYPE,
    PLUGIN_VIEW_RESULT_EVENT,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.substrate.feedback import FeedbackCommand, FeedbackReference
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.objects import ObjectId, StoredObject
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.extensions.plugin_views.selected_storage_fixture import SelectedViewFixture
from tests.integration.extensions.plugin_views.test_http_plugin_views import AUTHORIZATION
from tests.integration.extensions.plugin_views.tool_result_fixture import (
    PRESENTATION,
    ToolResultFixture,
)
from tests.integration.relevance.custody import test_selected_sources as sources
from tests.integration.substrate.persistence import test_conversation_storage as native


class SelectedToolResultContract(SelectedViewFixture):
    def create_result_conversation(self):
        with self.provider.session() as session, session.transaction() as scope:
            identity = sources.initialize_local_identity_in_session(session, scope=scope)
            conversation = sources.create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=PrincipalScope(identity.principal_id, identity.private_space_id),
                clock=sources.clock,
                authority_scope="tool-result-fixture",
                idempotency_key=str(uuid4()),
            )[0].conversation_id
        return conversation

    def test_empty_result_list_uses_the_selected_private_conversation(self):
        conversation = self.create_result_conversation()
        response = self.client.get(
            "/api/v1/plugin-view-results",
            params={"conversation_id": conversation},
            headers=AUTHORIZATION,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"schema_version": 1, "items": []})


class SQLiteToolResultTests(SelectedToolResultContract, unittest.TestCase):
    setUp = SelectedViewFixture.sqlite_setup
    reopen = native.SQLiteConversationStorageTests.reopen

    def test_result_polling_finishes_while_an_unrelated_writer_waits_to_commit(self):
        conversation = self.create_result_conversation()
        service = self.endpoint._tool_results
        original = service._require_current
        pending, committed, errors, threads = Event(), Event(), [], []

        def writer():
            try:
                with self.provider.session() as session:
                    session._connection.set_trace_callback(
                        lambda sql: pending.set() if sql == "COMMIT" else None
                    )
                    with session.transaction():
                        session.events.append(
                            event_type="test.concurrent_result_read",
                            source="test",
                            actor_id=None,
                            payload={},
                        )
                committed.set()
            except BaseException as error:
                errors.append(error)

        def hold_reader(session, scope=None):
            principal = original(session, scope)
            if not threads:
                thread = Thread(target=writer)
                threads.append(thread)
                thread.start()
                self.assertTrue(pending.wait(3))
                # Prove the native writer is pending, rather than merely
                # scheduled. This existing snapshot can still finish its reads.
                probe = sqlite3.connect(self.provider.path, timeout=0, autocommit=True)
                deadline = time.monotonic() + 2
                try:
                    while True:
                        try:
                            probe.execute("SELECT COUNT(*) FROM events").fetchone()
                        except sqlite3.OperationalError as error:
                            self.assertEqual(error.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                            break
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(0.005)
                finally:
                    probe.close()
            return principal

        try:
            with patch.object(service, "_require_current", hold_reader):
                response = self.client.get(
                    "/api/v1/plugin-view-results",
                    params={"conversation_id": conversation},
                    headers=AUTHORIZATION,
                )
        finally:
            for thread in threads:
                thread.join(6)
                self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(committed.is_set())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"schema_version": 1, "items": []})
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events_by_type(
                event_types=("test.concurrent_result_read",)
            )
            self.assertEqual(len(events), 1)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLToolResultTests(SelectedToolResultContract, unittest.TestCase):
    setUp = SelectedViewFixture.postgres_setup
    reopen = native.PostgreSQLConversationStorageTests.reopen


class CapturedToolResultContract(ToolResultFixture):
    def test_actual_worker_capture_reopen_http_display_and_feedback(self):
        turn = self.run_result()
        client, service = self.result_client()
        with patch(
            "branespace.app.services.extensions.views.tool_results.prepare_tool_services",
            side_effect=AssertionError("Historical read attempted live preparation"),
        ):
            response = client.get(
                "/api/v1/plugin-view-results",
                params={"conversation_id": turn.conversation_id},
                headers=AUTHORIZATION,
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            (offer,) = response.json()["items"]
            self.assertNotIn("rows", response.text)
            body = dict(
                conversation_id=turn.conversation_id,
                result_id=offer["result_id"],
                source_binding_digest=offer["source_binding_digest"],
                view={
                    key: offer["view"][key]
                    for key in (
                        "declaring_plugin_id",
                        "plugin_version",
                        "view_type_id",
                        "declaration_digest",
                        "manifest_digest",
                        "activation_lifecycle_revision",
                        "runtime_artifact_revision",
                    )
                },
            )
            response = client.post(
                "/api/v1/plugin-view-results/read", headers=AUTHORIZATION, json=body
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["data"], PRESENTATION)
        principal, captured, invocation = self.result_facts()
        self.assertEqual(invocation.settlement["settlement"], "succeeded")
        self.assertEqual(captured.payload["settlement_event_id"], invocation.settlement_event_id)
        command = FeedbackCommand(
            command_id=str(uuid4()),
            actor_id="local.node.operator",
            context=FeedbackReference(
                "ai.branespace.core.conversations/local",
                turn.conversation_id,
                offer["focus_version_id"],
            ),
            target=FeedbackReference(
                "kernel.plugin_view_results", offer["result_id"], offer["result_id"]
            ),
            kind="context_usefulness",
            direction=-1,
            strength=3,
            expected_revision=0,
        )
        feedback = LocalFeedbackCommands(self.home, storage_provider=self.reopen())
        receipt = feedback.record(command)
        self.assertEqual(receipt["assessment"]["revision"], 1)
        self.assertEqual(feedback.record(command), receipt)
        self.assertEqual(feedback.inspect(command), receipt)
        self.assertEqual(len(self.source.requests()), 2)

    def capture_arguments(self):
        principal, event, invocation = self.result_facts()
        return event, dict(
            principal_scope=principal,
            expected=invocation,
            view=to_json_compatible(event.payload["view"]),
            binding=SavedToolBinding(event.payload["binding"]),
            stored=StoredObject(
                ObjectId(event.payload["content_object_id"]), event.payload["content_size_bytes"]
            ),
        )

    def test_exact_duplicate_conflict_foreign_scope_and_atomic_rollback(self):
        self.run_result()
        event, values = self.capture_arguments()
        with self.reopen().session() as session, session.transaction() as scope:
            before = session.events.list_events()
            self.assertEqual(session.plugin_view_results.capture(scope=scope, **values), event)
            with self.assertRaises(ValueError):
                session.plugin_view_results.capture(
                    scope=scope,
                    **(
                        values
                        | {
                            "stored": replace(
                                values["stored"], size_bytes=values["stored"].size_bytes + 1
                            ),
                        }
                    ),
                )
            self.assertEqual(session.events.list_events(), before)
        with (
            self.reopen().session() as first,
            self.reopen().session() as other,
            first.transaction() as scope,
            self.assertRaises(TransactionScopeError),
        ):
            other.plugin_view_results.capture(scope=scope, **values)
        changed = values | {"view": values["view"] | {"view_type_id": "document.second.view.v1"}}
        with self.reopen().session() as session:
            with session.read_snapshot():
                before = session.events.list_events()
            with (
                self.assertRaisesRegex(RuntimeError, "graph write failed"),
                session.transaction() as scope,
                patch.object(
                    session.relations,
                    "create_relation",
                    side_effect=RuntimeError("graph write failed"),
                ),
            ):
                session.plugin_view_results.capture(scope=scope, **changed)
            with session.read_snapshot():
                self.assertEqual(session.events.list_events(), before)
        self.assertEqual(self.result_facts()[1], event)

    def test_foreign_owner_and_history_cannot_release_metadata_or_bytes(self):
        self.run_result()
        client, service = self.result_client()
        other = native.ConversationStorageContract.provision_scope(self)
        with self.reopen().session() as session, session.transaction() as scope:
            foreign = sources.create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=other,
                clock=sources.clock,
                authority_scope="foreign-result",
                idempotency_key=str(uuid4()),
            )[0].conversation_id
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.plugin_view_results.read(
                    principal_scope=other,
                    conversation_id=self.result_turn.conversation_id,
                ),
                (),
            )
        event, values = self.capture_arguments()
        with (
            self.reopen().session() as session,
            session.transaction() as scope,
            self.assertRaises(ResourceAuthorityError),
        ):
            session.plugin_view_results.capture(
                scope=scope, **(values | {"principal_scope": other})
            )
        with patch.object(
            LocalObjectStore, "get_bounded", side_effect=AssertionError("foreign bytes")
        ) as content:
            response = client.get(
                "/api/v1/plugin-view-results",
                params={"conversation_id": foreign},
                headers=AUTHORIZATION,
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["items"], [])
            with self.assertRaises(ValueError):
                service.read(
                    conversation_id=foreign,
                    result_id=event.payload["result_id"],
                    source_binding_digest=values["binding"].digest,
                    view={},
                )
            self.assertNotIn(foreign, response.text)
            service.list(conversation_id=self.result_turn.conversation_id)
            history = service._history
            with (
                patch.object(
                    service,
                    "_history",
                    replace(history, identity=replace(history.identity, store_id=str(uuid4()))),
                ),
                self.assertRaises((CoreStorageUnavailable, ConversationStorageError)),
            ):
                service.list(conversation_id=self.result_turn.conversation_id)
            content.assert_not_called()

    def test_result_selector_cannot_alias_another_capture(self):
        self.run_result()
        principal, event, _ = self.result_facts()
        alias = str(uuid4())
        with self.reopen().session() as session, session.transaction():
            session.branes.create_brane(
                brane_id=alias, brane_type=PLUGIN_VIEW_RESULT_BRANE_TYPE, source_event_id=event.id
            )
        with (
            self.reopen().session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(ValueError),
        ):
            session.plugin_view_results.read(
                principal_scope=principal,
                conversation_id=self.result_turn.conversation_id,
                result_id=alias,
            )

    def test_renderer_disable_and_forged_settlement_prevent_disclosure(self):
        self.run_result()
        _, service = self.result_client()
        (offer,) = service.list(conversation_id=self.result_turn.conversation_id)["items"]
        _, event, _ = self.result_facts()
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            service._require_current(session)
            for forged in (
                replace(event, actor_id="foreign.actor"),
                replace(event, payload=dict(event.payload) | {"settlement_event_id": str(uuid4())}),
                replace(event, payload=dict(event.payload) | {"turn_id": str(uuid4())}),
            ):
                with self.assertRaises(ValueError):
                    service._eligible(session, forged, service._views(session))
        disable_plugin(
            home=self.home,
            plugin_id=offer["view"]["declaring_plugin_id"],
            plugin_source_roots=(self.root,),
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        self.assertEqual(
            service.list(conversation_id=self.result_turn.conversation_id)["items"], []
        )
        self.assertEqual(len(self.source.requests()), 2)

    def test_renderer_disabled_during_object_read_prevents_content_release(self):
        turn = self.run_result()
        client, service = self.result_client()
        (offer,) = service.list(conversation_id=turn.conversation_id)["items"]
        body = dict(
            conversation_id=turn.conversation_id,
            result_id=offer["result_id"],
            source_binding_digest=offer["source_binding_digest"],
            view={
                key: offer["view"][key]
                for key in (
                    "declaring_plugin_id",
                    "plugin_version",
                    "view_type_id",
                    "declaration_digest",
                    "manifest_digest",
                    "activation_lifecycle_revision",
                    "runtime_artifact_revision",
                )
            },
        )
        original, disabled = LocalObjectStore.get_bounded, []

        def revoke_before_return(store, *args, **kwargs):
            raw = original(store, *args, **kwargs)
            disable_plugin(
                home=self.home,
                plugin_id=offer["view"]["declaring_plugin_id"],
                plugin_source_roots=(self.root,),
                command_origin="local.cli",
                storage_provider=self.reopen(),
            )
            disabled.append(True)
            return raw

        with patch.object(LocalObjectStore, "get_bounded", revoke_before_return):
            response = client.post(
                "/api/v1/plugin-view-results/read", headers=AUTHORIZATION, json=body
            )
        self.assertEqual(disabled, [True])
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("rows", response.text)
        self.assertEqual(service.list(conversation_id=turn.conversation_id)["items"], [])
        self.assertEqual(len(self.source.requests()), 2)

    def run_capture_failure(self, *, unknown):
        original = ToolViewResultService.capture
        injected = []

        def capture(service, **values):
            provider = service.storage_provider

            class FaultProvider:
                def runtime_session(self, **options):
                    return provider.runtime_session(**options)

                @contextmanager
                def session(self, **options):
                    with provider.session(**options) as session:
                        if unknown:
                            transaction = session.transaction

                            @contextmanager
                            def lose_acknowledgement():
                                with transaction() as scope:
                                    yield scope
                                injected.append("commit_ack")
                                raise TransactionCommitOutcomeUnknownError(
                                    "synthetic lost capture acknowledgement"
                                )

                            with patch.object(session, "transaction", lose_acknowledgement):
                                yield session
                        else:

                            def fail_graph(**values):
                                injected.append("graph_write")
                                raise RuntimeError("synthetic graph failure")

                            with patch.object(
                                session.relations,
                                "create_relation",
                                side_effect=fail_graph,
                            ):
                                yield session

            with patch.object(service, "storage_provider", FaultProvider()):
                return original(service, **values)

        with patch.object(ToolViewResultService, "capture", capture):
            self.run_result()
        self.assertEqual(injected, ["commit_ack" if unknown else "graph_write"])
        _, service = self.result_client()
        offers = service.list(conversation_id=self.result_turn.conversation_id)["items"]
        self.assertEqual(len(offers), 1 if unknown else 0)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            settlements = session.events.list_events_by_type(
                event_types=("kernel.agent_tool.invocation.settled",)
            )
            capture_events = session.events.list_events_by_type(
                event_types=(PLUGIN_VIEW_RESULT_EVENT,)
            )
            self.assertEqual(len(settlements), 1)
            self.assertEqual(settlements[0].payload["settlement"], "succeeded")
            self.assertEqual(len(capture_events), len(offers))
            self.assertEqual(
                len(session.runtime.read_moves_for_run(run_id=self.result_turn.run_id, limit=10)), 3
            )
        self.assertEqual(len(self.source.requests()), 2)
        return settlements

    def test_capture_rollback_preserves_tool_settlement_without_replay(self):
        self.run_capture_failure(unknown=False)

    def test_lost_capture_commit_acknowledgement_never_replays_the_tool(self):
        self.run_capture_failure(unknown=True)


class SQLiteCapturedToolResultTests(CapturedToolResultContract, unittest.TestCase):
    def setUp(self):
        self.setup_result(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCapturedToolResultTests(CapturedToolResultContract, unittest.TestCase):
    def setUp(self):
        self.setup_result(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen
