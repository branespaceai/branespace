"""Real query owner admission, receipts and status over both selected Core engines."""

import asyncio
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.mount import mount_plugin_runtime
from branespace.app.services.relevance.persistence.query_reads import RelevanceQueryGrantReads
from branespace.app.services.relevance.query import settlement
from branespace.app.services.relevance.query.coordinator import (
    build_relevance_query_authority_scope_for_caller,
)
from branespace.app.services.relevance.query.preparation import ProductionRelevanceQueryService
from branespace.app.services.relevance.sources.routes import resolve_relevance_route
from branespace.data_layer.common.relevance.query import authority as query_authority
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
)
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind as Kind,
)
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationState as State,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.relevance.relevance_queries import RelevanceQueryRouteBusy
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.custody.test_selected_queries import SelectedQueryContract
from tests.integration.relevance.custody.test_selected_sources import SelectedSourcesContract
from tests.integration.substrate.operational.test_http_operational import (
    AUTHORIZATION,
    STATUS,
    _client,
)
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
from tests.unit.app.services.relevance.test_coordinator import _facts


class SelectedAdmissionContract:
    arrange = SelectedSourcesContract.arrange
    conversation = SelectedSourcesContract.conversation
    message = SelectedSourcesContract.message

    def test_fixed_query_commands_preserve_canonical_transitions_and_receipts(self):
        from tests.integration.relevance.commands.query_contract import assert_fixed_query_commands

        assert_fixed_query_commands(self)

    def test_fixed_query_commands_stream_valid_prefix_with_original_witness(self):
        from tests.integration.relevance.commands.query_contract import assert_streamed_query_prefix

        assert_streamed_query_prefix(self)

    def test_fixed_query_commands_validate_restored_history_exclusions(self):
        from tests.integration.relevance.commands.query_contract import (
            assert_restored_query_commands,
        )

        assert_restored_query_commands(self)

    @contextmanager
    def deferred_settlement(self):
        with patch.object(settlement, "_settlement_owner", settlement._deferred_settlement_owner):
            yield

    def test_deferred_settlement_preserves_same_store_availability_and_change_detection(self):
        self.arrange()
        owner = self.owner()
        with self.storage.session(readonly=True) as session:
            store_type = type(session.relevance_queries)
        capture, matches = (
            store_type.capture_availability_revision,
            store_type.availability_revision_matches,
        )
        captured, compared, observed, callbacks = [], [], [], []

        def capture_original(store):
            captured.append(store)
            return capture(store)

        def compare_original(store, revision):
            compared.append(store)
            value = matches(store, revision)
            observed.append(value)
            return value

        for changed in (False, True):
            operation = self.dispatch(owner, self.create(owner))
            history, principal = owner._storage_history, owner._storage_principal

            def availability(_changed=changed):
                callbacks.append(_changed)
                if _changed:
                    # A second connection can write because the callback precedes
                    # settlement's writer; this commit invalidates only recovery.
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        pool.submit(self.message, self.focus).result(timeout=5)
                    owner._storage_history = owner._storage_principal = object()
                return True

            with (
                self.deferred_settlement(),
                patch.object(
                    store_type,
                    "capture_availability_revision",
                    capture_original,
                ),
                patch.object(store_type, "availability_revision_matches", compare_original),
            ):
                try:
                    self.assertTrue(
                        settlement.settle_query_operation(
                            owner,
                            operation,
                            succeeded=True,
                            completion_proven=True,
                            failure_code="relevance.unused",
                            _retained_reporting_custody=True,
                            response=SimpleNamespace(
                                payload={
                                    "state": "ready",
                                    "coverage": "complete",
                                    "freshness": "current",
                                }
                            ),
                            availability_is_current=availability,
                        )
                    )
                finally:
                    owner._storage_history, owner._storage_principal = history, principal
            current = self.current(operation)
            self.assertIs(current.state, State.SUCCEEDED)
            self.assertIs(current.availability_proven, observed[-1])
            if changed:
                self.assertFalse(current.availability_proven)
        self.assertEqual(callbacks, [False, True])
        self.assertEqual(len(captured), 2)
        self.assertEqual(len(compared), 2)
        self.assertTrue(all(left is right for left, right in zip(captured, compared, strict=True)))

    def test_deferred_settlement_withholds_completion_after_false_cleanup_receipt(self):
        self.arrange()
        owner = self.owner()
        operation = self.dispatch(owner, self.create(owner))
        provider = owner._storage_provider

        @contextmanager
        def false_cleanup(*args, **kwargs):
            with provider.session(*args, **kwargs) as session:
                yield session
            session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with (
            self.deferred_settlement(),
            patch.object(
                owner,
                "_storage_provider",
                SimpleNamespace(session=false_cleanup),
            ),
        ):
            self.assertFalse(
                settlement.settle_query_operation(
                    owner,
                    operation,
                    succeeded=True,
                    completion_proven=True,
                    failure_code="relevance.unused",
                    _retained_reporting_custody=True,
                )
            )
        self.assertIs(self.current(operation).state, State.SUCCEEDED)

    def test_deferred_settlement_lost_commit_retains_local_receipt_without_replay(self):
        self.arrange()
        owner = self.owner()
        operation = self.dispatch(owner, self.create(owner))
        provider, committed = owner._storage_provider, []

        @contextmanager
        def lose_ack(*args, **kwargs):
            with provider.session(*args, **kwargs) as session:
                transaction = session.transaction

                @contextmanager
                def lost():
                    with transaction() as scope:
                        yield scope
                    committed.append(True)
                    raise TransactionCommitOutcomeUnknownError(
                        "synthetic settlement acknowledgement loss"
                    )

                with patch.object(session, "transaction", lost):
                    yield session

        with self.deferred_settlement():
            with patch.object(owner, "_storage_provider", SimpleNamespace(session=lose_ack)):
                owner._settle_query_operation(
                    operation,
                    succeeded=False,
                    failure_code="relevance.uncertain",
                )
            self.assertEqual(committed, [True])
            self.assertIs(self.current(operation).state, State.OUTCOME_UNKNOWN)
            self.assertEqual(owner._settlement_recovery.pending, 1)
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                before = session.events.list_events()
            with patch.object(settlement, "publish_query_settlement") as publish:
                owner._settlement_recovery.retry_pending()
            publish.assert_not_called()
        self.assertEqual(owner._settlement_recovery.pending, 0)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), before)

    def owner(self):
        authority = authority_declaration()
        self.source = source(authority=authority)
        mounted = mounted_runtime(
            app_home=self.home,
            storage_provider=self.storage,
            handler=lambda _request, _context: self.fail("custody recovery invoked a provider"),
            supports=(
                runtime_support(
                    authority_kind="core_local",
                    route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                    query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                ),
            ),
        )
        resolution = resolve_relevance_route(
            source=self.source,
            selected_authority=selected(authority, "local", None),
            mounted_runtime=mounted,
            provider_selection=selection(
                query_mode=RelevanceQueryMode.AUTHORITY_QUERY, data_egress_class="local_process"
            ),
        )
        self.route = resolution.sealed_route
        owner = ProductionRelevanceQueryService(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=mounted,
            storage_provider=self.storage,
            expected_history=getattr(self, "history", None),
            now_unix_ms=lambda: 1_791_369_600_000,
        )
        self.addCleanup(owner._settlement_recovery.stop)
        return owner

    def create(self, owner, *, kind=Kind.QUERY, conversation=None):
        return owner._create_operation(
            kind=kind,
            sealed_route=self.route,
            focus_digest="sha256:" + "c" * 64,
            focus_session_id=None if kind is Kind.READINESS else (conversation or self.focus),
        )

    def authority(self):
        return build_relevance_query_authority_scope_for_caller(
            caller_plugin_id="ai.branespace.shell.spatial",
            purpose_id="spatial.conversation.relevance.v1",
            sealed_route=self.route,
            query=_facts(self.source, operation=1).query,
            authority_binding_digest="sha256:" + "a" * 64,
            privacy_scope_digest="sha256:" + "b" * 64,
            tenant_scope_digest="sha256:" + "d" * 64,
            connection_binding_digest=None,
            corpus_id="fixture.records",
        )

    def dispatch(self, owner, operation):
        authority = self.authority()
        operation = owner._bind_operation_scope(operation, authority_scope=authority)
        self.assertTrue(
            owner._consume_operation_nonce(
                operation, nonce=operation.operation_nonce, authority_scope=authority
            )
        )
        return operation

    def current(self, operation):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.relevance_queries.get(operation.operation_id)

    @contextmanager
    def lose_first_acknowledgement(self):
        with self.storage.session(readonly=True) as session:
            session_type = type(session)
        transaction = session_type.transaction
        committed = []

        @contextmanager
        def lose_ack(storage):
            with transaction(storage) as scope:
                yield scope
            if not committed:
                committed.append(True)
                raise TransactionCommitOutcomeUnknownError("synthetic commit acknowledgement loss")

        with patch.object(session_type, "transaction", lose_ack):
            yield
        self.assertEqual(committed, [True])

    def test_owner_admission_dispatch_unknown_and_authenticated_status_use_selected_storage(self):
        self.arrange()
        self.message(self.focus)
        owner = self.owner()
        self.assertEqual(
            owner._read_completed_focus(
                focus_session_id=self.focus, focus_turn_id=None
            ).focus_session_id,
            self.focus,
        )
        operation = self.dispatch(owner, self.create(owner))
        owner._settle_query_operation(
            operation, succeeded=False, failure_code="relevance.invocation.deadline_exceeded"
        )
        self.assertIs(self.current(operation).state, State.OUTCOME_UNKNOWN)
        endpoint = AppOperationalEndpoint(
            app_home=self.home,
            storage_provider=self.storage,
            expected_history=getattr(self, "history", None),
        )
        with _client(endpoint) as client:
            response = client.get(STATUS, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        rows = response.json()["failures"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "outcome_unknown")
        owner._settle_query_operation(operation, succeeded=True, failure_code="relevance.late")
        self.assertIs(self.current(operation).state, State.OUTCOME_UNKNOWN)

    def test_nonce_is_one_use_under_competing_connections_and_new_route_is_busy(self):
        self.arrange()
        owner = self.owner()
        operation = owner._bind_operation_scope(
            self.create(owner), authority_scope=self.authority()
        )
        with self.assertRaises(RelevanceQueryRouteBusy):
            self.create(owner)

        def consume(_):
            return owner._consume_operation_nonce(
                operation, nonce=operation.operation_nonce, authority_scope=self.authority()
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(consume, range(2))), [False, True])
        self.assertIs(self.current(operation).state, State.IN_FLIGHT)
        owner._settle_query_operation(
            operation, succeeded=True, failure_code="relevance.unused", completion_proven=True
        )
        self.assertIs(self.current(operation).state, State.SUCCEEDED)
        self.assertNotEqual(self.create(owner).operation_id, operation.operation_id)

    def test_startup_reconciles_only_old_prepared_and_inflight_without_provider_replay(self):
        self.arrange()
        old = self.owner()
        pending = self.create(old)
        dispatched = self.dispatch(old, self.create(old, kind=Kind.READINESS))
        fresh = self.owner()
        with self.assertRaises(OperationalStatusUnavailable):
            fresh.require_reporting_complete()
        fresh._recover_prior_runtime_once()
        fresh.require_reporting_complete()
        self.assertIs(self.current(pending).state, State.FAILED)
        self.assertIs(self.current(dispatched).state, State.OUTCOME_UNKNOWN)
        current = self.create(fresh)
        fresh._recover_prior_runtime_once()
        self.assertIs(self.current(current).state, State.PREPARED)

    def test_foreign_focus_is_denied_without_creating_an_operation(self):
        self.arrange()
        owner = self.owner()
        foreign = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        with self.assertRaises((CoreStorageUnavailable, ConversationStorageError)):
            self.create(owner, conversation=self.conversation(foreign))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertFalse(
                any(
                    event.source == "kernel.relevance.query"
                    for event in session.events.list_events()
                )
            )

    def test_failed_operational_publication_rolls_back_terminal_and_can_settle_exact_receipt(self):
        self.arrange()
        owner = self.owner()
        operation = self.dispatch(owner, self.create(owner))
        original = settlement.publish_query_settlement

        def fail_after(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("synthetic publication failure")

        with patch.object(settlement, "publish_query_settlement", fail_after):
            self.assertFalse(
                settlement.settle_query_operation(
                    owner,
                    operation,
                    succeeded=False,
                    failure_code="relevance.uncertain",
                    _retained_reporting_custody=True,
                )
            )
        self.assertIs(self.current(operation).state, State.IN_FLIGHT)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.operational_failures.list_active(), ())
        self.assertTrue(
            settlement.settle_query_operation(
                owner, operation, succeeded=False, failure_code="relevance.uncertain"
            )
        )
        self.assertIs(self.current(operation).state, State.OUTCOME_UNKNOWN)

    def test_forged_operation_cannot_settle_existing_receipt(self):
        self.arrange()
        owner = self.owner()
        operation = self.dispatch(owner, self.create(owner))
        self.assertFalse(
            settlement.settle_query_operation(
                owner,
                replace(operation, focus_session_id=str(uuid4())),
                succeeded=True,
                completion_proven=True,
                failure_code="relevance.unused",
            )
        )
        self.assertIs(self.current(operation).state, State.IN_FLIGHT)

    def test_mixed_private_metadata_cannot_bind_or_consume_a_foreign_durable_receipt(self):
        self.arrange()
        owner = self.owner()
        foreign = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        conversation = self.conversation(foreign)
        with self.storage.session() as session, session.transaction():
            operation = session.relevance_queries.create(
                **SelectedQueryContract.fields(
                    self,
                    focus_session_id=conversation,
                )
            )
        mixed = replace(operation, focus_session_id=self.focus)
        with self.assertRaises((ValueError, CoreStorageUnavailable, ConversationStorageError)):
            owner._bind_operation_scope(mixed, authority_scope=self.authority())
        self.assertIsNone(self.current(operation).authority_scope_digest)
        with self.storage.session() as session, session.transaction():
            bound = session.relevance_queries.bind_authority_scope(
                operation_id=operation.operation_id,
                operation_nonce=operation.operation_nonce,
                authority_scope_digest=self.authority().digest,
                now="2026-10-07T12:00:01.000Z",
            )
        self.assertFalse(
            owner._consume_operation_nonce(
                replace(bound, focus_session_id=self.focus),
                nonce=bound.operation_nonce,
                authority_scope=self.authority(),
            )
        )
        self.assertEqual(self.current(operation), bound)

    def test_foreign_pending_query_blocks_reconciliation_without_partial_settlement(self):
        self.arrange()
        pending = self.create(self.owner())
        foreign = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        conversation = self.conversation(foreign)
        with self.storage.session() as session, session.transaction():
            operation = session.relevance_queries.create(
                **SelectedQueryContract.fields(self, focus_session_id=conversation)
            )
        fresh = self.owner()
        with self.assertRaises((CoreStorageUnavailable, ConversationStorageError)):
            fresh._recover_prior_runtime_once()
        with self.assertRaises(OperationalStatusUnavailable):
            fresh.require_reporting_complete()
        self.assertIs(self.current(operation).state, State.PREPARED)
        self.assertIs(self.current(pending).state, State.PREPARED)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.operational_failures.list_active(), ())

    def test_selected_canonical_grant_and_revocation_control_owner_currentness(self):
        self.arrange()
        owner = self.owner()
        authority = self.authority()
        key = dict(
            caller_plugin_id="ai.branespace.shell.spatial",
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=authority.digest,
        )
        self.assertIsNone(owner._matching_active_grant(authority))
        with self.storage.session() as session:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            record = service.grant(
                **key, authority_scope=authority.payload, actor_id="local.node.operator"
            )
        grant = record.to_grant()
        self.assertEqual(owner._matching_active_grant(authority), grant)
        self.assertTrue(owner._grant_is_current(grant, expected=grant))
        with self.storage.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke(**key, actor_id="local.node.operator")
        self.assertIsNone(owner._matching_active_grant(authority))
        self.assertFalse(owner._grant_is_current(grant, expected=grant))

    def _query_grant_reads(self):
        self.arrange()
        owner = self.owner()
        authority = self.authority()
        key = dict(
            caller_plugin_id="ai.branespace.shell.spatial",
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=authority.digest,
        )
        with self.storage.session() as session:
            record = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant(**key, authority_scope=authority.payload, actor_id="local.node.operator")
        return owner, authority, record.to_grant(), key

    def test_query_read_scope_reuses_native_transport_with_fresh_grant_observations(self):
        owner, authority, grant, key = self._query_grant_reads()
        reads = RelevanceQueryGrantReads(owner)
        sessions, native = [], []
        phase = query_authority.closed_read_phase

        @contextmanager
        def observed(*args, **kwargs):
            with phase(*args, **kwargs) as storage:
                sessions.append(storage._session)
                native.append(storage._session._connection.native_for_validation())
                yield storage

        with (
            patch.object(query_authority, "closed_read_phase", observed),
            reads.scope(),
        ):
            first = reads.revision(grant)
            self.assertIsInstance(first, int)
            for _ in range(5):
                self.assertEqual(reads.revision(grant), first)
            self.assertEqual(len({id(session) for session in sessions}), 6)
            self.assertEqual(len({id(connection) for connection in native}), 1)
            with self.storage.session() as writer:
                service = ScopedPermissionGrantService(
                    grants=writer.scoped_permissions,
                    events=writer.events,
                    transactions=writer.transactions,
                )
                service.revoke(**key, actor_id="local.node.operator")
                self.assertIsNone(reads.revision(grant))
                service.grant(
                    **key, authority_scope=authority.payload, actor_id="local.node.operator"
                )
                self.assertGreater(reads.revision(grant), first)
                self.assertFalse(
                    owner._grant_is_current(
                        grant, expected=grant, expected_revision=first, reads=reads
                    )
                )
            self.assertEqual(len(sessions), 9)
        self.assertGreater(reads.revision(grant), first)
        with self.assertRaises(CoreStorageUnavailable), reads.scope():
            self.fail("a worker scope cannot reopen")

    def test_failed_query_grant_observation_poisoned_until_worker_scope_closes(self):
        owner, _, grant, _ = self._query_grant_reads()
        reads = RelevanceQueryGrantReads(owner)
        with reads.scope():
            first = reads.revision(grant)

            with (
                patch.object(
                    query_authority,
                    "_read_admitted_parts",
                    side_effect=CoreStorageUnavailable("fixture observation failed"),
                ) as failed,
                self.assertRaises(CoreStorageUnavailable),
            ):
                reads.revision(grant)
            failed.assert_called_once()
            with self.assertRaises(CoreStorageUnavailable):
                reads.revision(grant)
        # A later explicit recovery observation opens its own session.
        self.assertEqual(reads.revision(grant), first)

    def test_query_read_scope_rejects_foreign_thread_without_closing_owner(self):
        owner, _, grant, _ = self._query_grant_reads()
        reads = RelevanceQueryGrantReads(owner)
        with reads.scope(), ThreadPoolExecutor(max_workers=1) as pool:
            first = reads.revision(grant)
            future = pool.submit(reads.revision, grant)
            with self.assertRaises(CoreStorageUnavailable):
                future.result(timeout=2)
            self.assertEqual(reads.revision(grant), first)

    def test_query_read_scope_still_checks_pinned_history_on_each_observation(self):
        owner, _, grant, _ = self._query_grant_reads()
        reads = RelevanceQueryGrantReads(owner)
        with reads.scope():
            self.assertIsInstance(reads.revision(grant), int)

            with (
                patch.object(
                    query_authority,
                    "require_observation",
                    side_effect=CoreStorageUnavailable("fixture history changed"),
                ) as changed,
                self.assertRaises(CoreStorageUnavailable),
            ):
                reads.revision(grant)
            changed.assert_called_once()
            self.assertEqual(changed.call_args.kwargs["history"], owner._storage_history)

    def test_lost_create_acknowledgement_keeps_exact_failed_receipt_without_dispatch(self):
        self.arrange()
        owner = self.owner()
        with (
            self.lose_first_acknowledgement(),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self.create(owner)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            facts = [
                e for e in session.events.list_events() if e.source == "kernel.relevance.query"
            ]
            created = session.relevance_queries.get(facts[0].payload["record"]["operation_id"])
        self.assertIs(created.state, State.FAILED)
        self.assertIsNone(created.nonce_consumed_at)
        self.assertEqual(owner._settlement_recovery.pending, 0)

    def test_lost_settlement_acknowledgement_releases_custody_without_duplicate_status(self):
        self.arrange()
        owner = self.owner()
        operation = self.dispatch(owner, self.create(owner))
        with self.lose_first_acknowledgement():
            owner._settle_query_operation(
                operation, succeeded=False, failure_code="relevance.uncertain"
            )
        self.assertIs(self.current(operation).state, State.OUTCOME_UNKNOWN)
        self.assertEqual(owner._settlement_recovery.pending, 1)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            before = session.events.list_events()
        with patch.object(settlement, "publish_query_settlement") as publish:
            owner._settlement_recovery.retry_pending()
        publish.assert_not_called()
        self.assertEqual(owner._settlement_recovery.pending, 0)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), before)

    def test_actual_runtime_publication_binds_the_owner_and_rejects_an_override(self):
        self.arrange()
        loaded = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(), storage_provider=self.storage
        )
        mounted = mount_plugin_runtime(home=self.home, source_roots=(), loading_result=loaded)
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        values = dict(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=mounted,
        )
        owner = ProductionRelevanceQueryService(**values)
        self.addCleanup(owner._settlement_recovery.stop)
        self.assertIs(owner._storage_provider, loaded._publication_metadata.storage_provider)
        self.assertEqual(owner._storage_history, loaded._publication_metadata.history)
        with self.assertRaises(CoreStorageUnavailable):
            ProductionRelevanceQueryService(
                **values, storage_provider=SimpleNamespace(session=self.storage.session)
            )

    def test_empty_catalog_inspection_returns_no_routes(self):
        self.arrange()
        owner = self.owner()
        inspected = owner.inspect_authorization(
            focus_session_id=self.focus,
            focus_turn_id=None,
            caller_coordinate="trusted-http-session",
        )
        self.assertEqual(inspected.routes, ())


class SQLiteSelectedAdmissionTests(SelectedAdmissionContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.storage = selected.conversation_storage()

    def test_unpublished_runtime_cannot_construct_a_query_owner(self):
        self.storage = None
        with self.assertRaises(CoreStorageUnavailable):
            self.owner()


class PostgreSQLSelectedAdmissionTests(SelectedAdmissionContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
