"""Application Job admission against real selected databases and canonical grants."""

import asyncio
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.mount import mount_plugin_runtime
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.relevance.maintenance.contracts import (
    PreparedRelevanceHostProjection,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionPermissionUnavailable,
    RelevanceReindexConflict,
)
from branespace.app.services.relevance.maintenance.custody import (
    RelevanceHostProjectionJobCustody,
)
from branespace.app.services.relevance.runtime.production import (
    create_production_relevance_composition,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    derive_relevance_host_projection_maintenance_route_digest,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.custody.test_selected_projection_coordination import (
    SelectedProjectionContract,
)
from tests.integration.relevance.maintenance._fixtures import NOW, metadata
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.unit.relevance.test_host_projection_maintenance_authority import _scope


class UnselectedSessions:
    def existing(self):
        raise AssertionError("maintenance opened an unselected Core database")

    readonly = existing


class SelectedJobCustodyContract:
    def test_fixed_commands_keep_exact_cas_events_and_failure_boundaries(self):
        from tests.integration.relevance.commands.projection_contract import (
            assert_fixed_projection_commands,
        )

        assert_fixed_projection_commands(self)

    create = SelectedProjectionContract.create
    runtime_service = SelectedProjectionContract.runtime_service
    fences = SelectedProjectionContract.fences
    begin = SelectedProjectionContract.begin

    def prepare(self):
        with self.storage.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.authority = _scope()

    def owner(self, **overrides):
        return RelevanceHostProjectionJobCustody(
            self.home,
            **{**self.binding, **overrides},
        )

    def route(self, generation=1):
        """Trusted planner output; these custody tests never invoke a provider."""
        authority = self.authority
        identity = {
            field: getattr(authority, field)
            for field in (
                "operation_route_digest",
                "source_authority_id",
                "source_corpus_id",
                "privacy_scope_digest",
                "tenant_scope_digest",
                "source_plugin_id",
                "facet_set",
                "provider_id",
                "provider_plugin_id",
                "provider_runtime_artifact_digest",
            )
        }
        identity["maintenance_authority_scope_digest"] = authority.digest
        route_digest = derive_relevance_host_projection_maintenance_route_digest(**identity)
        return PreparedRelevanceHostProjection(
            source=SimpleNamespace(source_plugin_id=authority.source_plugin_id),
            activated_records=(),
            selected_authority=None,
            sealed_route=SimpleNamespace(
                operation_route_digest=authority.operation_route_digest,
                provider=SimpleNamespace(
                    provider_id=authority.provider_id,
                    provider_plugin_id=authority.provider_plugin_id,
                    provider_runtime_artifact_digest=authority.provider_runtime_artifact_digest,
                ),
            ),
            source_coordinate=SimpleNamespace(
                **identity,
                corpus_revision=1,
                maintenance_route_digest=lambda _: route_digest,
            ),
            maintenance_authority_scope=authority,
            embedding_preplan=None,  # Custody-only fixture; no planner execution.
            provider_plan=SimpleNamespace(
                ranking_descriptor=metadata(generation).ranking_descriptor,
                embedding_target_digest=authority.embedding_target_digest,
                embedding_binding_digest=authority.embedding_binding_digest,
            ),
            worker=None,
        )

    def create_job(self, owner, generation=1, **overrides):
        return owner.create_job(route=self.route(generation), promoted=None, now=NOW, **overrides)

    def facts(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events()

    def current(self, job_id):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.relevance_projections.get(job_id), session.runtime.get_job(job_id)

    def permission(self, *, active=True):
        grant = self.authority.grant
        with self.storage.session() as session:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            values = dict(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
                actor_id="test.operator",
            )
            if active:
                return service.grant(**values, authority_scope=self.authority.payload)
            return service.revoke(**values)

    def queued(self):
        with self.storage.session() as session:
            return self.create(
                session,
                target=1,
                source_plugin_id=self.authority.source_plugin_id,
                provider_id=self.authority.provider_id,
                provider_plugin_id=self.authority.provider_plugin_id,
                maintenance_authority_scope_digest=self.authority.digest,
            )

    def test_application_acquires_and_invalidates_in_the_selected_database(self):
        self.prepare()
        self.permission()
        record = self.queued()
        owner = self.owner()
        acquired = owner.acquire_job(record=record, authority_scope=self.authority, now=NOW)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.get_job(record.job_id).state, JobState.RUNNING)
            self.assertEqual(session.relevance_projections.get(record.job_id), acquired)
        self.permission(active=False)
        invalidated = owner.invalidate_if_maintenance_unauthorized(record=acquired, now=NOW)
        self.assertEqual(invalidated.lifecycle_state, Lifecycle.INVALIDATED)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.get_job(record.job_id).state, JobState.FAILED)
            self.assertEqual(session.relevance_projections.get(record.job_id), invalidated)

    def test_application_creates_one_job_and_coordination_then_rejects_a_stale_generation(self):
        self.prepare()
        self.permission()
        owner = self.owner()
        record = self.create_job(owner)
        retained, job = self.current(record.job_id)
        self.assertEqual(retained, record)
        self.assertEqual(job.state, JobState.QUEUED)
        created = [event for event in self.facts() if event.event_type == "kernel.job.created"]
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].payload["job_id"], job.id)
        before = self.facts()
        with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
            self.create_job(owner)
        self.assertEqual(self.facts(), before)

    def test_missing_or_changed_authority_creates_nothing(self):
        self.prepare()
        owner = self.owner()
        before = self.facts()
        with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
            self.create_job(owner)
        self.assertEqual(self.facts(), before)
        self.permission()
        record = self.create_job(owner)
        before = self.facts()
        with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
            owner.acquire_job(
                record=record,
                authority_scope=replace(self.authority, source_corpus_id="other.corpus"),
                now=NOW,
            )
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.current(record.job_id)[1].state, JobState.QUEUED)

    def test_projection_without_canonical_grant_cannot_start_work(self):
        self.prepare()
        grant = self.authority.grant
        with self.storage.session() as session, session.transaction():
            session.scoped_permissions.grant(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope=self.authority.payload,
                authority_scope_digest=grant.authority_scope_digest,
                granted_by="test.projection-only",
            )
        owner = self.owner()
        before = self.facts()
        with self.assertRaises(RelevanceHostProjectionPermissionUnavailable):
            self.create_job(owner)
        self.assertEqual(self.facts(), before)

    def test_actual_revoke_after_inspection_prevents_acquisition(self):
        self.prepare()
        self.permission()
        owner = self.owner()
        record = self.create_job(owner)
        self.permission(active=False)
        before = self.facts()
        with self.assertRaises(RelevanceHostProjectionPermissionUnavailable):
            owner.acquire_job(record=record, authority_scope=self.authority, now=NOW)
        self.assertEqual(self.facts(), before)
        retained, job = self.current(record.job_id)
        self.assertEqual(retained, record)
        self.assertEqual(job.state, JobState.QUEUED)
        self.permission()
        self.assertIsNone(owner.invalidate_if_maintenance_unauthorized(record=record, now=NOW))

    def test_revoked_custody_can_reacquire_only_an_already_open_operation(self):
        self.prepare()
        self.permission()
        owner = self.owner()
        record = self.create_job(owner)
        with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
            owner.acquire_job(record=record, authority_scope=None, now=NOW)
        acquired = owner.acquire_job(record=record, authority_scope=self.authority, now=NOW)
        with self.storage.session() as session:
            opened = self.begin(session, acquired)
        self.permission(active=False)
        recovered = owner.acquire_job(record=opened, authority_scope=None, now=NOW)
        self.assertEqual(recovered.inflight_operation, opened.inflight_operation)
        self.assertEqual(recovered.acquisition_generation, opened.acquisition_generation + 1)
        with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
            owner.invalidate_if_maintenance_unauthorized(record=recovered, now=NOW)

    def test_concurrent_application_acquisition_has_one_winner(self):
        self.prepare()
        self.permission()
        owner = self.owner()
        record = self.create_job(owner)
        barrier = Barrier(2)

        def acquire():
            barrier.wait(timeout=5)
            try:
                return owner.acquire_job(record=record, authority_scope=self.authority, now=NOW)
            except RelevanceHostProjectionMaintenanceUnavailable, TransactionAdmissionBusy:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: acquire(), range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(self.current(record.job_id)[0].acquisition_generation, 1)
        self.assertEqual(
            len([e for e in self.facts() if e.event_type == "kernel.job.state_changed"]), 1
        )

    def test_creation_failure_rolls_back_the_canonical_job(self):
        self.prepare()
        self.permission()
        owner = self.owner()
        before = self.facts()
        with self.storage.session() as session:
            adapter = type(session.relevance_projections)
        create = adapter.create

        def fail_after_create(store, **values):
            create(store, **values)
            raise RuntimeError("synthetic coordination response failure")

        with patch.object(adapter, "create", fail_after_create), self.assertRaises(RuntimeError):
            self.create_job(owner)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.create_job(owner).authorization.target_generation.generation, 1)

    def test_failed_acquisition_rolls_back_running_event_and_acquisition_together(self):
        self.prepare()
        self.permission()
        owner = self.owner()
        record = self.create_job(owner)
        before = self.facts()
        with self.storage.session() as session:
            adapter = type(session.relevance_projections)
        acquire = adapter.acquire

        def fail_after_acquire(store, **values):
            acquire(store, **values)
            raise RuntimeError("synthetic acquisition response failure")

        with patch.object(adapter, "acquire", fail_after_acquire), self.assertRaises(RuntimeError):
            owner.acquire_job(record=record, authority_scope=self.authority, now=NOW)
        self.assertEqual(self.facts(), before)
        retained, job = self.current(record.job_id)
        self.assertEqual(retained, record)
        self.assertEqual(job.state, JobState.QUEUED)

    def test_confirmed_reindex_cannot_replace_a_changed_predecessor(self):
        self.prepare()
        self.permission()
        owner = self.owner()
        self.create_job(owner)
        before = self.facts()
        with self.assertRaises(RelevanceReindexConflict):
            self.create_job(owner, 2, operator_requested=True, expected_previous_job_id=None)
        self.assertEqual(self.facts(), before)

    def test_terminal_job_state_changes_are_atomic_and_idempotent(self):
        self.prepare()
        self.permission()
        owner = self.owner()
        record = self.create_job(owner)
        with self.storage.session() as session, session.transaction():
            session.relevance_projections.invalidate(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_lifecycle_state=record.lifecycle_state,
                expected_acquisition_generation=record.acquisition_generation,
                expected_checkpoint_revision=record.checkpoint.revision,
                expected_target_revision=record.checkpoint.target_revision,
                now=NOW,
            )
        before = self.facts()
        transition = RuntimeService.transition_job_in_current_transaction

        def fail_terminal(service, **values):
            result = transition(service, **values)
            if values["state"] is JobState.FAILED:
                raise RuntimeError("synthetic terminal response failure")
            return result

        with (
            patch.object(RuntimeService, "transition_job_in_current_transaction", fail_terminal),
            self.assertRaises(RuntimeError),
        ):
            owner.terminalize_job(record.job_id, JobState.FAILED)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.current(record.job_id)[1].state, JobState.QUEUED)
        owner.terminalize_job(record.job_id, JobState.FAILED)
        before = self.facts()
        owner.terminalize_job(record.job_id, JobState.FAILED)
        self.assertEqual(self.facts(), before)

    def test_foreign_coordination_participant_creates_nothing(self):
        self.prepare()
        self.permission()
        owner = self.owner(storage_provider=self.storage)
        before = self.facts()
        provider_session = type(self.storage).session
        with self.storage.session() as foreign:

            @contextmanager
            def mixed(provider, *, readonly=False):
                with provider_session(provider, readonly=readonly) as session:
                    session.relevance_projections = foreign.relevance_projections
                    yield session

            with (
                patch.object(type(self.storage), "session", mixed),
                self.assertRaises(TransactionScopeError),
            ):
                self.create_job(owner)
        self.assertEqual(self.facts(), before)

    def test_production_composition_uses_its_published_storage_and_rejects_override(self):
        self.prepare()
        self.permission()
        loaded = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(), storage_provider=self.storage
        )
        mounted = mount_plugin_runtime(home=self.home, source_roots=(), loading_result=loaded)
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        composition = create_production_relevance_composition(
            app_home=self.home, plugin_source_roots=(), mounted_runtime=mounted
        )
        self.addCleanup(composition.query_service._settlement_recovery.stop)
        record = self.create_job(composition.maintenance_runtime.service._job_custody)
        self.assertEqual(self.current(record.job_id)[0], record)
        with self.assertRaises(CoreStorageUnavailable):
            self.owner(
                storage_provider=SimpleNamespace(session=self.storage.session),
                mounted_runtime=mounted,
            )


class SQLiteSelectedJobCustodyTests(SelectedJobCustodyContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()
        self.binding = {"storage_provider": self.storage}


class PostgreSQLSelectedJobCustodyTests(SelectedJobCustodyContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.binding = {"storage_provider": self.storage, "expected_history": self.history}

    def test_managed_namespace_without_a_local_principal_cannot_admit_personal_index_jobs(self):
        with self.assertRaises(CoreStorageUnavailable):
            self.owner()

    def test_enrollment_invalidates_the_retained_owner_before_any_job_transition(self):
        self.prepare()
        self.permission()
        owner = self.owner()
        record = self.create_job(owner)
        self.storage = self.provider(self.enroll())
        before = self.facts()
        for action in (
            lambda: owner.acquire_job(record=record, authority_scope=self.authority, now=NOW),
            lambda: owner.transition_job(record.job_id, JobState.RUNNING),
            lambda: owner.terminalize_job(record.job_id, JobState.FAILED),
            lambda: owner.invalidate_if_maintenance_unauthorized(record=record, now=NOW),
            lambda: self.create_job(owner, 2),
        ):
            with self.assertRaises(CoreStorageUnavailable):
                action()
        self.assertEqual(self.facts(), before)

    def test_lost_acquisition_commit_ack_preserves_one_running_job_without_retry(self):
        self.prepare()
        self.permission()
        owner = self.owner()
        record = self.create_job(owner)
        provider_session = type(self.storage).session
        attempts = []

        @contextmanager
        def lose_ack(provider, *, readonly=False):
            with provider_session(provider, readonly=readonly) as session:
                execute = session._connection.execute

                def commit_then_fail(statement, *args, **kwargs):
                    result = execute(statement, *args, **kwargs)
                    if statement == "COMMIT":
                        attempts.append(True)
                        raise OSError("synthetic commit acknowledgement lost")
                    return result

                with patch.object(session._connection, "execute", commit_then_fail):
                    yield session

        with (
            patch.object(type(self.storage), "session", lose_ack),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            owner.acquire_job(record=record, authority_scope=self.authority, now=NOW)
        self.assertEqual(attempts, [True])
        retained, job = self.current(record.job_id)
        self.assertEqual(retained.acquisition_generation, 1)
        self.assertEqual(job.state, JobState.RUNNING)
        with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
            owner.acquire_job(record=record, authority_scope=self.authority, now=NOW)
        self.assertEqual(self.current(record.job_id), (retained, job))
