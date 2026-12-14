"""Selected private message disclosure through an actual registered query handler."""

import asyncio
import tempfile
import threading
import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.mount import mount_plugin_runtime
from branespace.app.services.governance.connection_context import RuntimeConnectionResolutionError
from branespace.app.services.relevance.persistence.query_reads import RelevanceQueryGrantReads
from branespace.app.services.relevance.query.coordinator import (
    RelevanceCoordinationContext,
    _build_relevance_request,
)
from branespace.app.services.relevance.query.invocations import (
    RelevanceProviderInvocationLane,
    RelevanceQueryInvocationState,
    invoke_relevance_query,
)
from branespace.app.services.relevance.query.preparation import ProductionRelevanceQueryService
from branespace.app.services.relevance.sources.catalog import _DiscoveredRoute
from branespace.app.services.relevance.sources.query_access import RelevanceQuerySourceAccess
from branespace.app.services.relevance.sources.routes import resolve_relevance_route
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
)
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from branespace.kernel.domain.relevance.query_operations import RelevanceQueryOperationKind
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
    RelevanceQueryRequest,
    RelevanceQueryResponse,
    validate_relevance_query_response_for_request,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.relevance._query_v1_test_support import _claim
from tests.integration.relevance.custody.test_selected_sources import SelectedSourcesContract
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.unit.app.services.relevance._route_fixtures import (
    authority_declaration,
    mounted_runtime,
    runtime_support,
    selected,
    selection,
    source,
)
from tests.unit.app.services.relevance.invocation_fixtures import _response_for
from tests.unit.app.services.relevance.test_coordinator import _facts


class SelectedDisclosureContract:
    arrange = SelectedSourcesContract.arrange
    conversation = SelectedSourcesContract.conversation
    message = SelectedSourcesContract.message
    mutate = SelectedSourcesContract.mutate

    def prepare(self):
        self.arrange()
        self.anchor, _ = self.message(self.focus, text="Synthetic private focus")
        self.other = self.conversation()
        self.target, _ = self.message(self.other, text="Synthetic owned candidate")
        authority = authority_declaration()
        original = source(authority=authority)
        self.source = replace(
            original,
            source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
            semantic_facets=(
                replace(
                    original.semantic_facets[0],
                    facet_id="message.text",
                    stable_brane_type="core.message",
                    version_brane_type="core.message",
                    has_version_relation_type=None,
                    material_selector="/text",
                    presentable_source_relation_type="core.conversation.has_message",
                ),
            ),
        )
        self.pages, self.contexts = [], []
        self.after_read = lambda: None

        def handler(envelope, context):
            request = RelevanceQueryRequest.from_payload(to_json_compatible(envelope.payload))
            self.contexts.append(context)
            self.pages.append(context.read_focus_page(include_text=True))
            self.after_read()
            return to_json_compatible(self.response(request).payload)

        fixture = mounted_runtime(
            app_home=self.home,
            handler=handler,
            supports=(
                runtime_support(
                    authority_kind="core_local",
                    route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                    query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                ),
            ),
        )
        # The handler/route is a registered fixture. The selected publication
        # metadata comes from the actual loader and database snapshot.
        actual = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(), storage_provider=self.storage
        )
        loading = replace(
            fixture.loading_result, _publication_metadata=actual._publication_metadata
        )
        self.mounted = mount_plugin_runtime(home=self.home, source_roots=(), loading_result=loading)
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.addCleanup(lambda: asyncio.run(fixture.stop()))
        self.route = resolve_relevance_route(
            source=self.source,
            selected_authority=selected(authority, "local", None),
            mounted_runtime=self.mounted,
            provider_selection=selection(
                query_mode=RelevanceQueryMode.AUTHORITY_QUERY, data_egress_class="local_process"
            ),
        ).sealed_route
        self.owner = ProductionRelevanceQueryService(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=self.mounted,
            now_unix_ms=lambda: 1_791_369_600_000,
        )
        self.addCleanup(self.owner._settlement_recovery.stop)
        self.focus_value = self.owner._read_completed_focus(
            focus_session_id=self.focus, focus_turn_id=None
        )
        self.operation = self.owner._create_operation(
            kind=RelevanceQueryOperationKind.QUERY,
            sealed_route=self.route,
            focus_digest=self.focus_value.focus_digest,
            focus_session_id=self.focus,
        )
        facts = replace(
            _facts(self.source, operation=1),
            query=self.focus_value.authority_query,
            connection_binding_digest=None,
            operation_id=self.operation.operation_id,
            operation_nonce=self.operation.operation_nonce,
            deadline_unix_ms=1_791_369_615_000,
        )
        self.request = _build_relevance_request(
            context=RelevanceCoordinationContext(
                caller_plugin_id="ai.branespace.shell.spatial",
                purpose_id="spatial.conversation.relevance.v1",
                focus=self.focus_value.context_focus,
            ),
            sealed_route=self.route,
            facts=facts,
            max_results=4,
        )
        self.operation = self.owner._bind_operation_scope(
            self.operation, authority_scope=self.request.authority_scope
        )
        self.key = dict(
            caller_plugin_id="ai.branespace.shell.spatial",
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=self.request.authority_scope.digest,
        )
        with self.storage.session() as session:
            self.grant = (
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session.transactions,
                )
                .grant(
                    **self.key,
                    authority_scope=self.request.authority_scope.payload,
                    actor_id="local.node.operator",
                )
                .to_grant()
            )

    def response(self, request):
        value = _response_for(request)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            message = session.relevance_messages.get(self.target)
            anchor = session.relevance_messages.get(self.anchor)
        claim = _claim()
        claim.update(
            target=message.reference,
            presentable_parent=message.reference,
            source_lineage=[],
            context_match=anchor.reference,
            facet={
                key: request.payload["target_classes"][0][key]
                for key in ("source_plugin_id", "facet_id", "facet_declaration_digest")
            },
        )
        trace = value["provider_trace"]
        claim["basis"].update(
            {
                name: trace[name]
                for name in (
                    "provider_id",
                    "algorithm_digest",
                    "corpus_id",
                    "index_generation",
                    "ranking_space_digest",
                )
            }
        )
        claim["score"].update(
            ranking_space_id=trace["ranking_space_id"],
            ranking_space_digest=trace["ranking_space_digest"],
        )
        value["claims"] = [claim]
        response = RelevanceQueryResponse.from_payload(value)
        validate_relevance_query_response_for_request(request, response)
        return response

    def current(self, response=None):
        return self.owner._core_local_claims_are_current(
            _DiscoveredRoute(source=self.source),
            request=self.request,
            response=response or self.response(self.request),
        )

    def invoke(self, *, read_scope_wrapper=nullcontext, now_unix_ms=None):
        reads = RelevanceQueryGrantReads(self.owner)
        revision = reads.revision(self.grant)

        @contextmanager
        def read_scope():
            with reads.scope(), read_scope_wrapper():
                yield

        return invoke_relevance_query(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=self.mounted,
            sealed_route=self.route,
            request=self.request,
            consume_operation_nonce=lambda nonce: self.owner._consume_operation_nonce(
                self.operation, nonce=nonce, authority_scope=self.request.authority_scope
            ),
            revalidate_grant=lambda *_: self.owner._grant_is_current(
                self.grant, expected=self.grant, expected_revision=revision, reads=reads
            ),
            revalidate_currentness=lambda *_: (
                self.focus_value
                == self.owner._read_completed_focus(focus_session_id=self.focus, focus_turn_id=None)
            ),
            revalidate_response=lambda _request, response, _route: self.current(response),
            invocation_lane=RelevanceProviderInvocationLane(),
            now_unix_ms=now_unix_ms or (lambda: 1_791_369_600_000),
            invocation_read_scope=read_scope,
        )

    def test_read_scope_is_owned_by_worker_after_caller_timeout(self):
        self.prepare()
        entered, release, closed = threading.Event(), threading.Event(), threading.Event()
        threads = []

        @contextmanager
        def track_scope():
            threads.append(threading.get_ident())
            try:
                yield
            finally:
                threads.append(threading.get_ident())
                closed.set()

        def hold():
            self.assertFalse(closed.is_set())
            entered.set()
            if not release.wait(3):
                raise AssertionError("fixture did not release provider")
            self.assertFalse(closed.is_set())

        self.after_read = hold
        try:
            result = self.invoke(
                read_scope_wrapper=track_scope,
                now_unix_ms=lambda: self.request.payload["deadline_unix_ms"] - 40,
            )
            self.assertTrue(entered.wait(2))
            self.assertIs(result.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
            self.assertFalse(closed.is_set())
        finally:
            release.set()
            self.assertTrue(closed.wait(3))
        self.assertEqual(len(threads), 2)
        self.assertEqual(threads[0], threads[1])
        self.assertNotEqual(threads[0], threading.get_ident())

    def test_read_scope_closes_after_provider_failure(self):
        self.prepare()
        closed = []

        @contextmanager
        def track_scope():
            try:
                yield
            finally:
                closed.append(True)

        def fail():
            raise RuntimeError("fixture provider failed")

        self.after_read = fail
        result = self.invoke(read_scope_wrapper=track_scope)
        self.assertIs(result.state, RelevanceQueryInvocationState.PROVIDER_FAILED)
        self.assertEqual(closed, [True])

    def revoke(self):
        with self.storage.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke(**self.key, actor_id="local.node.operator")

    def test_registered_provider_reads_selected_focus_and_owned_claim_is_released(self):
        self.prepare()
        with self.no_core_fallback():
            result = self.invoke()
        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED, result.reason)
        self.assertEqual(self.pages[0]["items"][0]["text"], "Synthetic private focus")
        self.assertEqual(result.response.claims[0]["target"]["brane_id"], self.target)
        with self.assertRaises(RuntimeConnectionResolutionError):
            self.contexts[0].read_focus_page(include_text=True)

    def test_foreign_message_claim_is_rejected_by_the_application_owner(self):
        self.prepare()
        foreign = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        self.target, _ = self.message(self.conversation(foreign))
        self.assertFalse(self.current())
        result = self.invoke()
        self.assertIs(result.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertIsNone(result.response)
        self.assertEqual(len(self.pages), 1)

    def test_candidate_archived_during_the_handler_is_not_released(self):
        self.prepare()
        self.after_read = lambda: self.mutate(self.other, "archive")
        result = self.invoke()
        self.assertIs(result.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertIsNone(result.response)
        self.assertEqual(len(self.pages), 1)

    def test_revocation_before_handler_does_not_consume_nonce_or_disclose_a_page(self):
        self.prepare()
        self.revoke()
        result = self.invoke()
        self.assertIs(result.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertEqual(self.pages, [])
        self.assertEqual(self.contexts, [])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.relevance_queries.get(self.operation.operation_id).nonce_consumed_at
            )

    def test_revocation_during_object_read_discards_the_unreturned_page(self):
        from branespace.app.services.agents.conversations.messages.content import (
            MessageContentReader,
        )

        self.prepare()
        storage = RelevanceQuerySourceAccess._storage
        revoked = []

        @contextmanager
        def revoke_after_read(access):
            with storage(access) as owner:
                yield owner
            # Revoke after the selected snapshot closes, before the page is returned.
            self.revoke()
            revoked.append(content_read.call_count)

        with (
            patch.object(
                MessageContentReader,
                "get_bounded",
                autospec=True,
                side_effect=MessageContentReader.get_bounded,
            ) as content_read,
            patch.object(RelevanceQuerySourceAccess, "_storage", revoke_after_read),
        ):
            result = self.invoke()
        self.assertEqual(revoked, [1])
        self.assertIsNot(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertIsNone(result.response)
        self.assertEqual(self.pages, [])

    def test_matching_a_foreign_anchor_or_the_focus_itself_is_rejected(self):
        self.prepare()
        target = self.target
        self.target = self.anchor
        self.assertFalse(self.current())
        self.target = target
        self.anchor, _ = self.message(self.conversation())
        self.assertFalse(self.current())

    def test_departed_runtime_publication_cannot_construct_a_new_source_reader(self):
        self.prepare()
        loaded = self.mounted.loading_result
        publication = loaded._publication_metadata
        history_id = str(uuid4())
        stale = replace(
            publication.history,
            history_id=history_id,
            identity=replace(publication.history.identity, history_id=history_id),
        )
        object.__setattr__(loaded, "_publication_metadata", replace(publication, history=stale))
        self.addCleanup(object.__setattr__, loaded, "_publication_metadata", publication)
        result = self.invoke()
        self.assertIs(result.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertEqual(self.pages, [])
        self.assertEqual(self.contexts, [])

    def test_source_reader_rejects_provider_override_of_runtime_publication(self):
        self.prepare()
        with self.assertRaises(CoreStorageUnavailable):
            RelevanceQuerySourceAccess(
                app_home=self.home.resolve(),
                mounted_runtime=self.mounted,
                focus=self.request.payload["focus"],
                query=self.request.payload["query"],
                require_authority=lambda: True,
                target_authority_id=self.request.payload["route"]["authority_id"],
                storage_provider=SimpleNamespace(session=self.storage.session),
            )

    def test_publication_without_history_cannot_adopt_the_current_database(self):
        self.prepare()
        loaded = self.mounted.loading_result
        publication = loaded._publication_metadata
        object.__setattr__(loaded, "_publication_metadata", replace(publication, history=None))
        self.addCleanup(object.__setattr__, loaded, "_publication_metadata", publication)
        result = self.invoke()
        self.assertIs(result.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertEqual(self.contexts, [])
        with self.assertRaises(CoreStorageUnavailable):
            ProductionRelevanceQueryService(
                app_home=self.home,
                plugin_source_roots=(),
                mounted_runtime=self.mounted,
            )


class SQLiteSelectedDisclosureTests(SelectedDisclosureContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()

    def no_core_fallback(self):
        return nullcontext()


class PostgreSQLSelectedDisclosureTests(SelectedDisclosureContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)

    def no_core_fallback(self):
        return patch("sqlite3.connect", side_effect=AssertionError("native source opened SQLite"))
