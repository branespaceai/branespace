"""Actual Local Vector indexing transitions using selected Core persistence."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.sessions.lifecycle.private_deletions import (
    delete_owned_conversation_in_transaction,
)
from branespace.app.services.relevance.maintenance import worker_protocol
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionMaintenanceService,
)
from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    SQLiteRelevanceProviderDatabaseController,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.custody.test_selected_sources import SelectedSourcesContract, clock
from tests.integration.relevance.runtime.test_selected_planner import SelectedPlannerContract
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    SQLServerVectorFixture,
)
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)
from tests.integration.substrate.persistence.test_direct_turn_storage import (
    LATER,
    DirectTurnContract,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class SelectedWorkerContract:
    arrange = SelectedPlannerContract.arrange
    message = SelectedPlannerContract.message
    prepare = SelectedPlannerContract.prepare
    route = SelectedPlannerContract.route
    authorize = SelectedPlannerContract.authorize
    graph = DirectTurnContract.graph

    def start(self):
        self.prepare()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        reconciled = service.reconcile()
        self.assertEqual((reconciled.created, reconciled.unavailable), (1, 0), reconciled)
        return service, authorization

    def finish(self, service, authorization, *, calls=1):
        states = []
        for _ in range(24):
            attempt = service.run_once()
            states.append(str(attempt.state))
            self.assertNotIn(str(attempt.state), ("retry", "outcome_unknown"), attempt)
            if str(attempt.state) == "idle":
                break
        else:
            self.fail("worker did not settle within 24 bounded transitions")
        self.assertIn("promoted", states)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            self.assertIsNotNone(record)
            self.assertEqual(session.runtime.get_job(record.job_id).state, JobState.COMPLETED)
            started = session.events.list_events_by_type(
                event_types=("kernel.model.embedding.started",)
            )
            terminal = session.events.list_events_by_type(
                event_types=("kernel.model.embedding.completed",)
            )
            self.assertEqual(len(started), calls)
            self.assertEqual(len(terminal), calls)
            traces = session.events.list_events_by_type(
                event_types=("kernel.capability.invocation.traced",), capability_name="model.embed"
            )
            self.assertEqual(len(traces), calls)
            self.assertEqual(
                {event.payload["invocation_id"] for event in started},
                {event.payload["invocation_id"] for event in terminal},
            )
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"] * calls)

    def test_real_worker_embeds_private_message_and_promotes_durable_job(self):
        service, authorization = self.start()
        with (
            patch.object(
                SQLiteRelevanceProviderDatabaseController,
                "with_transaction",
                side_effect=AssertionError("private database forbidden"),
            ),
        ):
            self.finish(service, authorization)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            vectors = session.message_vectors.read_page(job_id=record.job_id)
            self.assertEqual(len(vectors), 1)
            self.assertEqual(session.message_vectors.count(job_id=record.job_id), 1)
            source = session.relevance_messages.get(vectors[0].message_id)
            self.assertEqual(vectors[0].content_object_id.value, source.content_object_id)
            self.assertEqual(source.conversation_id, self.focus)
            self.assertEqual(
                str(session.relevance_generations.get(job_id=record.job_id).state), "ready"
            )
            journal = session.relevance_journal.list_page(job_id=record.job_id)
            self.assertEqual(len(journal), 2)
            self.assertTrue(all(str(item.state) == "completed" for item in journal))

    def test_failed_publication_rolls_back_vectors_receipt_and_progress_together(self):
        service, _authorization = self.start()
        with self.storage.session(readonly=True) as session:
            store_type = type(session.relevance_generations)
        save = store_type.save

        def fail_after_progress(store, *, record, previous, scope):
            result = save(store, record=record, previous=previous, scope=scope)
            if (
                previous is not None
                and record.indexed_through_revision > previous.indexed_through_revision
            ):
                raise RuntimeError("Synthetic failure after provider progress write")
            return result

        with patch.object(store_type, "save", fail_after_progress):
            attempt = service.run_once()
        self.assertEqual(attempt.reason_code, "relevance.maintenance.provider_outcome_unresolved")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get(attempt.job_id)
            journal = session.relevance_journal.get(
                job_id=record.job_id, operation_id=record.inflight_operation.operation_id
            )
            self.assertEqual(str(journal.state), "embedding_dispatched")
            self.assertIsNone(journal.response_utf8)
            self.assertEqual(session.message_vectors.count(job_id=record.job_id), 0)
            self.assertEqual(
                session.relevance_generations.get(job_id=record.job_id).indexed_through_revision, 0
            )
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_contended_acquisition_waits_without_dispatch_then_promotes(self):
        service, authorization = self.start()
        route = authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            before = session.relevance_projections.get_build_for_route(route)
            job = session.runtime.get_job(before.job_id)
        native_session = type(self.storage).session

        def no_wait(provider, *, readonly=False, wait_for_locks=True):
            return native_session(provider, readonly=readonly, wait_for_locks=False)

        with (
            ThreadPoolExecutor(max_workers=1) as workers,
            self.storage.session() as holder,
            holder.transaction(),
            patch.object(type(self.storage), "session", no_wait),
        ):
            attempt = workers.submit(service.run_once).result(timeout=10)
        self.assertEqual(str(attempt.state), "retry")
        self.assertEqual(attempt.reason_code, "relevance.maintenance.database_busy")
        self.assertFalse(attempt.more_work)
        self.assertFalse(self.call_log.exists())
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(before.job_id), before)
            self.assertEqual(session.runtime.get_job(before.job_id), job)
        self.finish(service, authorization)

    def test_foreign_message_cannot_enter_personal_indexing_batch(self):
        self.prepare()
        principal = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        foreign = SelectedSourcesContract.conversation(self, principal)
        self.message(foreign, text="Synthetic foreign private message")
        self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        attempt = service.run_once()
        self.assertNotEqual(str(attempt.state), "promoted", attempt)
        self.assertFalse(self.call_log.exists())

    def test_owned_deletion_receipt_allows_content_free_index_cleanup(self):
        self.prepare()
        conversation = SelectedSourcesContract.conversation(self)
        with self.storage.session() as session, session.transaction() as scope:
            queued = DirectTurnContract.queued(self, session, scope, conversation)
            event = DirectTurnContract.fact(self, session, queued, "cancelled")
            session.turns.mark_cancelled(
                turn_id=queued.turn_id,
                expected_revision=queued.revision,
                expected_state=AgentSessionTurnState.QUEUED,
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=LATER,
                agent_run_invocation_id=None,
                job_id=None,
                run_id=None,
                move_id=None,
            )
        SelectedSourcesContract.mutate(self, conversation, "archive")
        with self.storage.session() as session, session.transaction() as scope:
            delete_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.principal,
                clock=clock,
                conversation_id=conversation,
                authority_scope="index-cleanup-fixture",
                idempotency_key="delete",
                actor_id=self.principal.principal_id,
                origin="managed.http",
            )
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        with service._read_storage() as storage:
            message = storage.source.messages.get(queued.submitted_message_id)
            storage.source.require_message_material_authority(message, tombstone=True)
            for forged in (
                replace(message, eligible=True),
                replace(message, message_id=self.focus),
            ):
                with self.assertRaises(CoreStorageUnavailable):
                    storage.source.require_message_material_authority(forged, tombstone=True)
        self.assertEqual(service.reconcile().created, 1)
        self.finish(service, authorization)

    def test_incremental_generation_reuses_prior_vectors_and_embeds_only_new_message(self):
        service, authorization = self.start()
        self.finish(service, authorization)
        self.message(self.focus, text="Synthetic later private message")
        reconciled = service.reconcile()
        self.assertEqual((reconciled.created, reconciled.unavailable), (1, 0), reconciled)
        invoke = worker_protocol._invoke_presealed_model_embedding
        disclosures = []

        def record_disclosure(**values):
            disclosures.append(
                tuple(item["text"] for item in values["material_inputs"])
                if values.get("material_inputs") is not None
                else values["text_inputs"]
            )
            return invoke(**values)

        with patch.object(
            worker_protocol, "_invoke_presealed_model_embedding", side_effect=record_disclosure
        ):
            self.finish(service, authorization, calls=2)
        self.assertEqual(disclosures, [("Synthetic later private message",)])

    def test_lost_provider_response_recovers_receipt_with_a_fresh_service(self):
        service, authorization = self.start()
        invoke = service._invoke_worker

        def lose_response(**values):
            invoke(**values)
            raise RuntimeError("synthetic lost provider acknowledgement")

        with patch.object(service, "_invoke_worker", side_effect=lose_response):
            attempt = service.run_once()
        self.assertEqual(attempt.reason_code, "relevance.maintenance.provider_outcome_unresolved")
        restarted = RelevanceHostProjectionMaintenanceService(
            app_home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
            resolve_embedding_preplan=service._planner._resolve_embedding_preplan,
            complete_provider_plan=service._planner._complete_provider_plan,
        )
        with patch.object(restarted, "_build_batch", side_effect=AssertionError("receipt only")):
            self.assertEqual(str(restarted.run_once().state), "recovered")
        self.finish(restarted, authorization)

    def test_lost_checkpoint_commit_acknowledgement_does_not_repeat_embedding(self):
        service, authorization = self.start()
        with service._storage.open() as storage:
            store_type = type(storage.projections)
        advance = store_type.advance_checkpoint
        transaction = RelevanceSourceStorage.admission_transaction
        pending = []

        def checkpoint(store, **values):
            result = advance(store, **values)
            pending.append(True)
            return result

        @contextmanager
        def lose_commit_acknowledgement(source):
            with transaction(source) as scope:
                yield scope
            if pending:
                pending.pop()
                raise TransactionOutcomeUnknownError("synthetic acknowledged commit loss")

        with (
            patch.object(store_type, "advance_checkpoint", checkpoint),
            patch.object(
                RelevanceSourceStorage, "admission_transaction", lose_commit_acknowledgement
            ),
        ):
            attempt = service.run_once()
        self.assertEqual(
            attempt.reason_code, "relevance.maintenance.provider_receipt_settlement_retry"
        )
        with service._read_storage() as storage:
            record = storage.projections.get(attempt.job_id)
            self.assertIsNone(record.inflight_operation)
            self.assertGreater(record.checkpoint.indexed_through_revision, 0)
        self.finish(service, authorization)

    def test_queued_work_is_invalidated_when_its_exact_maintenance_grant_is_revoked(self):
        service, authorization = self.start()
        self.revoke(authorization)
        attempt = service.run_once()
        self.assertEqual(str(attempt.state), "invalidated")
        self.assertEqual(attempt.reason_code, "relevance.maintenance.permission_revoked")
        self.assertFalse(self.call_log.exists())
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.get_job(attempt.job_id).state, JobState.FAILED)

    def revoke(self, authorization):
        grant = authorization.maintenance_authority_scope.grant
        with self.storage.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
                actor_id="synthetic.operator",
            )

    def test_revocation_before_operation_writer_prevents_provider_dispatch(self):
        service, authorization = self.start()
        write = service._write_projection

        @contextmanager
        def revoke_before_writer(storage, authority_scope=None):
            self.revoke(authorization)
            with write(storage, authority_scope) as store:
                yield store

        with patch.object(service, "_write_projection", revoke_before_writer):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry")
        self.assertFalse(self.call_log.exists())
        with service._read_storage() as storage:
            self.assertIsNone(storage.projections.get(attempt.job_id).inflight_operation)
        self.assertEqual(str(service.run_once().state), "invalidated")

    def test_model_dispatch_does_not_hold_a_core_writer(self):
        service, authorization = self.start()
        invoke = worker_protocol._invoke_presealed_model_embedding
        observed = []

        def independent_writer(**values):
            with self.storage.session() as session, session.transaction() as scope:
                session.require_participants(scope)
                event = session.events.append(
                    event_type="synthetic.worker.independent_writer",
                    actor_id="synthetic.operator",
                    source="synthetic.test",
                    payload={"schema_version": 1},
                )
            observed.append(event.id)
            return invoke(**values)

        with patch.object(
            worker_protocol, "_invoke_presealed_model_embedding", side_effect=independent_writer
        ):
            self.finish(service, authorization)
        self.assertEqual(len(observed), 1)


class SQLiteSelectedWorkerTests(SelectedWorkerContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()


class PostgreSQLSelectedWorkerTests(SelectedWorkerContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleSelectedWorkerTests(SelectedWorkerContract, unittest.TestCase):
    def setUp(self):
        test_case = self

        class Database(OracleVectorFixture):
            @classmethod
            def addClassCleanup(cls, function, *args, **kwargs):
                test_case.addCleanup(function, *args, **kwargs)

        Database.setUpClass()
        self.runtime = Database.runtime
        self.owner = Database.owner
        self.initialization_identity = Database.initialization_identity
        OracleVectorFixture.setUp(self)
        self.storage = self.provider


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLSelectedWorkerTests(SelectedWorkerContract, MySQLVectorFixture, unittest.TestCase):
    def setUp(self):
        MySQLVectorFixture.setUp(self)
        self.storage = self.provider


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerSelectedWorkerTests(
    SelectedWorkerContract, SQLServerVectorFixture, unittest.TestCase
):
    def setUp(self):
        SQLServerVectorFixture.setUp(self)
        self.storage = self.provider
