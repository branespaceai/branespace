from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.maintenance.custody import (
    RelevanceHostProjectionJobCustody,
)
from branespace.app.services.relevance.maintenance.materialization import (
    _materialize_change,
)
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionMaintenanceService,
    RelevanceHostProjectionMaintenanceState,
)
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionFacetDeclaration,
    RelevanceHostProjectionFacetSet,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionLifecycleState,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.maintenance._fixtures import NOW, metadata
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.relevance.test_host_projection_maintenance_authority import _scope


class _AuthorizationOnlyService(RelevanceHostProjectionMaintenanceService):
    def __init__(self, home: Path) -> None:
        self._app_home = home
        self._database_sessions = SQLiteDatabaseSessionFactory(database_path(home))
        self._job_custody = RelevanceHostProjectionJobCustody(
            home,
            storage_provider=sqlite_storage_provider(home),
        )
        self._storage = self._job_custody._storage
        self._clock = lambda: datetime(2026, 9, 4, 12, tzinfo=UTC)
        self._planner = SimpleNamespace(
            prepare_for_record=lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AssertionError("revoked work must not be planned")
            )
        )


class HostProjectionMaintenanceAuthorizationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.home = Path(self.temporary_directory.name)
        initialize_selected_core(self.home)
        self.database_sessions = SQLiteDatabaseSessionFactory(database_path(self.home))
        self.scope = _scope()

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_authorized_acquire_and_revoked_invalidation_are_atomic(self) -> None:
        first = self._create(generation=1)
        self._grant()
        acquired = RelevanceHostProjectionJobCustody(
            self.home,
            storage_provider=sqlite_storage_provider(self.home),
        ).acquire_job(
            record=first,
            authority_scope=self.scope,
            now=NOW,
        )
        self.assertEqual(acquired.acquisition_generation, 1)
        self.assertIs(self._job(first.job_id).state, JobState.RUNNING)

        self._revoke()
        invalidated = RelevanceHostProjectionJobCustody(
            self.home,
            storage_provider=sqlite_storage_provider(self.home),
        ).invalidate_if_maintenance_unauthorized(record=acquired, now=NOW)
        assert invalidated is not None
        self.assertIs(
            invalidated.lifecycle_state,
            RelevanceHostProjectionLifecycleState.INVALIDATED,
        )
        self.assertEqual(invalidated.acquisition_generation, 1)
        self.assertIs(self._job(first.job_id).state, JobState.FAILED)

    def test_concurrent_regrant_prevents_stale_revocation_invalidation(self) -> None:
        record = self._create(generation=1)
        self._grant()
        result = RelevanceHostProjectionJobCustody(
            self.home,
            storage_provider=sqlite_storage_provider(self.home),
        ).invalidate_if_maintenance_unauthorized(record=record, now=NOW)
        self.assertIsNone(result)
        self.assertIs(
            self._record(record.job_id).lifecycle_state,
            RelevanceHostProjectionLifecycleState.ACTIVE,
        )
        self.assertIs(self._job(record.job_id).state, JobState.QUEUED)

    def test_inconsistent_revoked_grant_mutates_nothing_and_stops_cycle(self) -> None:
        record = self._create(generation=1)
        self._grant()
        self._revoke()
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(
                """
                UPDATE scoped_permission_grants
                SET authority_scope_json = '{}'
                WHERE authority_scope_digest = ?
                """,
                (self.scope.digest,),
            )
        before = self._record(record.job_id)
        attempt = _AuthorizationOnlyService(self.home).run_once()
        self.assertIs(attempt.state, RelevanceHostProjectionMaintenanceState.RETRY)
        self.assertFalse(attempt.more_work)
        self.assertEqual(self._record(record.job_id), before)
        self.assertIs(self._job(record.job_id).state, JobState.QUEUED)

    def test_revoked_job_is_failed_without_starving_next_authorized_source(self) -> None:
        revoked = self._create(generation=1)
        second_scope = replace(
            self.scope,
            source_plugin_id="ai.example.crm.second",
            facet_set=RelevanceHostProjectionFacetSet.from_declarations(
                source_plugin_id="ai.example.crm.second",
                declarations=(
                    RelevanceHostProjectionFacetDeclaration(
                        "crm.second.summary",
                        "sha256:" + ("6" * 64),
                    ),
                ),
            ),
        )
        available = self._create(generation=1, authority_scope=second_scope)
        self._grant()
        self._grant(second_scope)
        self._revoke()

        attempt = _AuthorizationOnlyService(self.home).run_once()

        self.assertIs(attempt.state, RelevanceHostProjectionMaintenanceState.INVALIDATED)
        self.assertTrue(attempt.more_work)
        self.assertEqual(attempt.job_id, revoked.job_id)
        self.assertIs(self._job(revoked.job_id).state, JobState.FAILED)
        self.assertEqual(self._recoverable().job_id, available.job_id)
        self.assertIs(self._job(available.job_id).state, JobState.QUEUED)

    def test_reconcile_without_active_grants_never_opens_catalogs(self) -> None:
        service = object.__new__(RelevanceHostProjectionMaintenanceService)
        service._active_authority_scopes = lambda: ()
        service._planner = SimpleNamespace(
            source_catalogs=lambda: (_ for _ in ()).throw(
                AssertionError("empty authority must stop before catalogs")
            )
        )
        result = service.reconcile()
        self.assertEqual((result.created, result.coalesced, result.unavailable), (0, 0, 0))

    def test_revoked_boundary_stops_before_canonical_source_read(self) -> None:
        prepared = MagicMock()
        prepared.source.source_plugin_id = "ai.example.crm"
        activated = MagicMock()
        activated.declaration.record_type_id = "crm.contact"
        activated.declaration_digest = "sha256:" + ("7" * 64)
        activated.declaration.created_event_type = "crm.contact.created"
        activated.declaration.replaced_event_type = "crm.contact.replaced"
        activated.declaration.tombstoned_event_type = "crm.contact.tombstoned"
        prepared.activated_records = (activated,)
        change = MagicMock()
        change.event.event_type = "crm.contact.created"
        payload = {
            "declaring_plugin_id": "ai.example.crm",
            "record_type_id": "crm.contact",
            "declaration_digest": activated.declaration_digest,
            "record_id": "contact-1",
        }

        def deny() -> None:
            raise RelevanceHostProjectionMaintenanceUnavailable("maintenance permission revoked")

        with (
            patch(
                "branespace.app.services.relevance.maintenance.materialization._event_payload",
                return_value=payload,
            ),
            patch(
                "branespace.app.services.relevance.maintenance.materialization."
                "read_domain_record_relevance_source"
            ) as read_source,
            self.assertRaisesRegex(
                RelevanceHostProjectionMaintenanceUnavailable,
                "maintenance permission revoked",
            ),
        ):
            _materialize_change(
                app_home=self.home,
                plugin_source_roots=(),
                prepared=prepared,
                change=change,
                require_current=deny,
            )
        read_source.assert_not_called()

    def _create(
        self,
        *,
        generation: int,
        source_plugin_id: str | None = None,
        authority_scope=None,
    ):
        scope = self.scope if authority_scope is None else authority_scope
        value = metadata(
            generation,
            source_plugin_id=source_plugin_id or scope.source_plugin_id,
            provider_id=scope.provider_id,
            provider_plugin_id=scope.provider_plugin_id,
            maintenance_authority_scope_digest=scope.digest,
        )
        with closing(connect_existing_database(database_path(self.home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime = RuntimeService(
                runtime=SQLiteRuntimeStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            store = SQLiteRelevanceHostProjectionCoordinationStore(
                connection,
                transactions=transactions,
            )
            with transactions.transaction() as transaction_scope:
                job = runtime.create_job_in_current_transaction(
                    scope=transaction_scope,
                    job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                    payload=value.payload,
                    actor_id="test",
                )
                return store.create(
                    scope=transaction_scope,
                    authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                        job_id=job.id,
                        metadata=value,
                    ),
                    target_corpus_revision=1,
                    now=NOW,
                )

    def _grant(self, authority_scope=None) -> None:
        scope = self.scope if authority_scope is None else authority_scope
        with sqlite_storage_provider(self.home).session() as session:
            grant = scope.grant
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope=scope.payload,
                authority_scope_digest=scope.digest,
                actor_id="test",
            )

    def _revoke(self) -> None:
        with sqlite_storage_provider(self.home).session() as session:
            grant = self.scope.grant
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=self.scope.digest,
                actor_id="test",
            )

    def _record(self, job_id: str):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            record = SQLiteRelevanceHostProjectionCoordinationStore(connection).get(job_id)
        assert record is not None
        return record

    def _job(self, job_id: str):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            job = SQLiteRuntimeStore(connection).get_job(job_id)
        assert job is not None
        return job

    def _recoverable(self):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            (record,) = SQLiteRelevanceHostProjectionCoordinationStore(connection).list_recoverable(
                limit=1
            )
        return record
