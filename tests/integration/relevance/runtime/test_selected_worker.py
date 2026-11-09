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
from branespace.app.services.extensions.management.settings.commands import (
    replace_plugin_settings,
)
from branespace.app.services.relevance.maintenance import worker_protocol
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceEmbeddingPermissionNeeded,
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionMaintenanceService,
)
from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.relevance.custody.test_selected_sources import SelectedSourcesContract, clock
from tests.integration.relevance.runtime.planner_inputs import WorkerCurrentInputsContract
from tests.integration.relevance.runtime.test_selected_planner import (
    VECTOR,
    SelectedPlannerContract,
)
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    SQLServerVectorFixture,
    select_initialized_native_provider,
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


class SelectedWorkerContract(WorkerCurrentInputsContract):
    arrange = SelectedPlannerContract.arrange
    message = SelectedPlannerContract.message
    prepare = SelectedPlannerContract.prepare
    route = SelectedPlannerContract.route
    authorize = SelectedPlannerContract.authorize
    graph = DirectTurnContract.graph
    require_maintenance = SelectedPlannerContract.require_maintenance

    def test_fixed_receipt_cleanup_loss_does_not_repeat_embedding(self):
        from tests.integration.relevance.commands.projection_contract import (
            assert_fixed_receipt_cleanup_does_not_replay,
        )

        assert_fixed_receipt_cleanup_does_not_replay(self)

    def test_coordination_writes_own_inputs_without_a_legacy_session(self):
        self.prepare()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        write = service._storage.write
        phases = []

        @contextmanager
        def owned_write(**options):
            with write(**options) as storage:
                phase = storage.source.transactions._storage_phase
                self.assertIsNotNone(phase)
                self.assertIsNotNone(phase.scope)
                phases.append(phase)
                yield storage

        with (
            patch.object(service._storage, "write", owned_write),
            patch.object(
                service._storage, "open", side_effect=AssertionError("legacy session opened")
            ),
            patch.object(
                service._job_custody._storage,
                "open",
                side_effect=AssertionError("legacy Job custody opened"),
            ),
        ):
            result = service.reconcile()
            self.assertEqual((result.created, result.unavailable), (1, 0), result)
            self.finish(service, authorization)
        self.assertEqual(len(phases), 11)  # Six projection writes and five Job custody writes.
        self.assertEqual(len({id(phase) for phase in phases}), len(phases))
        self.assertTrue(all(phase._closed for phase in phases))

    def test_coordination_writer_cannot_acknowledge_unowned_or_failed_changes(self):
        record, _ = self.prepared_operation()
        storage_owner = self.composition.maintenance_runtime.service._storage
        for failed_command in (False, True):
            events = []
            with self.subTest(failed_command=failed_command):
                with self.assertRaises(TransactionScopeError), storage_owner.write() as storage:

                    def append_unowned(*_, recorded=events, fail=failed_command):
                        event = storage.source.events.append(
                            event_type="synthetic.coordination.unowned",
                            source="synthetic.test",
                            actor_id="synthetic.operator",
                            payload={"schema_version": 1},
                        )
                        recorded.append(event.id)
                        if fail:
                            raise RuntimeError("synthetic transition failure")

                    def transition():
                        return storage.projections.coalesce_target(
                            job_id=record.job_id,
                            authorization_digest=record.authorization_digest,
                            expected_target_revision=record.checkpoint.target_revision,
                            target_corpus_revision=record.checkpoint.target_corpus_revision + 1,
                            now=clock(),
                        )

                    if failed_command:
                        with (
                            patch.object(storage.projections, "_exact_record", append_unowned),
                            self.assertRaisesRegex(RuntimeError, "synthetic transition"),
                        ):
                            transition()
                        # The failed adapter operation may have rolled back its
                        # savepoint. The enclosing owner must still reject it.
                    else:
                        append_unowned()
                        transition()
                self.assertEqual(len(events), 1)
                with self.storage.session(readonly=True) as session, session.read_snapshot():
                    self.assertIsNone(session.events.get_event(events[0]))
                    self.assertEqual(session.relevance_projections.get(record.job_id), record)
        self.assertFalse(self.call_log.exists())

    def test_exact_plan_revalidation_rejects_changed_settings_before_counting_source(self):
        record, prepared = self.prepared_operation()
        with self.resolver._embedding_bindings.scope():
            self.revalidate_operation(record, prepared)
            replace_plugin_settings(
                home=self.home,
                plugin_source_roots=(self.catalog,),
                plugin_id=VECTOR,
                settings=self.settings.settings,
                expected_revision=self.settings.revision,
                command_origin="local.cli",
                storage_provider=self.storage,
            )
            with (
                patch.object(
                    self.resolver,
                    "_source_item_upper_bound",
                    side_effect=AssertionError("changed plan read private source cardinality"),
                ) as count,
                self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
            ):
                self.revalidate_operation(record, prepared)
            count.assert_not_called()
        self.assertFalse(self.call_log.exists())

    def test_exact_plan_revalidation_rejects_revoked_model_before_counting_source(self):
        record, prepared = self.prepared_operation()
        with self.resolver._embedding_bindings.scope():
            self.revalidate_operation(record, prepared)
            authority = prepared.provider_plan.document_embedding_child.authority_scope
            with self.storage.session() as session, session.transaction() as scope:
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions, events=session.events, transactions=session
                ).revoke_in_current_transaction(
                    scope=scope,
                    caller_plugin_id=VECTOR,
                    capability_name=MODEL_EMBED_CAPABILITY_NAME,
                    risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope_digest=authority.digest,
                    actor_id=None,
                )
            with (
                patch.object(
                    self.resolver,
                    "_source_item_upper_bound",
                    side_effect=AssertionError("revoked model read private source cardinality"),
                ) as count,
                self.assertRaises(RelevanceEmbeddingPermissionNeeded),
            ):
                self.revalidate_operation(record, prepared)
            count.assert_not_called()
        self.assertFalse(self.call_log.exists())

    def test_exact_plan_revalidation_rejects_revoked_maintenance_before_counting_source(self):
        record, prepared = self.prepared_operation()
        with self.resolver._embedding_bindings.scope():
            self.revalidate_operation(record, prepared)
            self.revoke(prepared)
            with (
                patch.object(
                    self.resolver,
                    "_source_item_upper_bound",
                    side_effect=AssertionError(
                        "revoked maintenance read private source cardinality"
                    ),
                ) as count,
                self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
            ):
                self.revalidate_operation(record, prepared)
            count.assert_not_called()
        self.assertFalse(self.call_log.exists())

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
        self.finish(service, authorization)
        self.assertEqual(tuple((self.home / "data" / "plugins").rglob("plugin.sqlite3")), ())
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

    def test_attempt_shares_job_and_permission_observation_before_acquisition(self):
        service, authorization = self.start()
        storage_type = type(service._storage)
        read, acquire = storage_type.read, service._acquire_job
        observations, acquisitions = [], []

        @contextmanager
        def observed(storage):
            with read(storage) as selected:
                observations.append(selected)
                yield selected

        def acquired(**values):
            acquisitions.append(len(observations))
            return acquire(**values)

        with (
            patch.object(storage_type, "read", observed),
            patch.object(service, "_acquire_job", acquired),
        ):
            result = service.run_once()
        self.assertEqual(str(result.state), "applied", result)
        # Job, permission and optional failure inputs share one read. A failed
        # reporter discards that snapshot before a separate required-only read.
        self.assertEqual(acquisitions, [1])
        self.finish(service, authorization)

    def test_worker_dispatch_captures_inputs_in_its_current_plan_observation(self):
        service, authorization = self.start()
        invoker = service._worker_invoker
        current, capture = (
            invoker._require_operation_current,
            worker_protocol.capture_vector_sources,
        )
        facet_type = type(service._planner._worker_for_route(authorization.sealed_route))
        invoke = facet_type.invoke
        checking, checks = False, 0
        dispatch_checks, captures = [], []

        def checked(**values):
            nonlocal checking, checks
            checking, checks = True, checks + 1
            try:
                return current(**values)
            finally:
                checking = False

        def captured(**values):
            captures.append(checking)
            return capture(**values)

        def dispatched(facet, request, context):
            dispatch_checks.append(checks)
            return invoke(facet, request, context)

        with (
            patch.object(invoker, "_require_operation_current", checked),
            patch.object(worker_protocol, "capture_vector_sources", captured),
            patch.object(facet_type, "invoke", dispatched),
        ):
            result = service.run_once()
        self.assertEqual(str(result.state), "applied", result)
        self.assertEqual(dispatch_checks, [1])
        self.assertEqual(captures, [True])
        self.finish(service, authorization)

    def test_revocation_after_shared_inputs_stops_job_acquisition(self):
        service, authorization = self.start()
        acquire = service._acquire_job

        def revoke_before_acquisition(**values):
            self.revoke(authorization)
            return acquire(**values)

        with patch.object(service, "_acquire_job", revoke_before_acquisition):
            result = service.run_once()
        self.assertEqual(str(result.state), "retry", result)
        self.assertFalse(self.call_log.exists())
        self.assertEqual(str(service.run_once().state), "invalidated")

    def test_text_batch_authorization_reads_do_not_grow_per_message(self):
        self.prepare(text_only_source=True)
        for index in range(7):
            self.message(self.focus, text=f"Synthetic batch input {index}")
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        route = authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
        with service._read_storage() as storage:
            record = storage.projections.get_build_for_route(route)
        prepared = service._planner.prepare_for_record(
            record, require_maintenance_authorization=service._require_authorization
        )
        storage_type = type(service._storage)
        read, authorize = storage_type.read, service._require_authorization
        observations, authorizations = [], []

        @contextmanager
        def observed(storage):
            with read(storage) as selected:
                observations.append(selected)
                yield selected

        def authorized(authority, *, storage=None):
            authorizations.append(storage)
            return authorize(authority, storage=storage)

        with (
            patch.object(storage_type, "read", observed),
            patch.object(service, "_require_authorization", authorized),
        ):
            batch = service._build_batch(record=record, prepared=prepared)
        self.assertEqual(len(batch.items), 8)
        self.assertEqual(len(observations), 2)
        # The second authorization enters its fresh read using the same helper.
        self.assertEqual(authorizations, [observations[0], None, observations[1]])
        self.assertFalse(self.call_log.exists())

    def test_text_batch_withholds_material_if_authority_is_revoked_before_release(self):
        from branespace.app.services.relevance.maintenance import materialization

        record, prepared = self.prepared_operation()
        service = self.composition.maintenance_runtime.service
        read = materialization._read_message_content
        provider = service._storage.provider
        reader_factory = type(provider).preparation_reader
        materialized, revoked = False, False

        def read_content(storage, source, **options):
            nonlocal materialized
            result = read(storage, source, **options)
            materialized = True
            return result

        def confirmation_reader(instance, **options):
            reader = reader_factory(instance, **options)
            if instance is not provider:
                return reader

            class Confirmation:
                def observe_current(inner, *, cursor):
                    nonlocal revoked
                    if materialized and not revoked:
                        with ThreadPoolExecutor(max_workers=1) as writers:
                            writers.submit(self.revoke, prepared).result()
                        revoked = True
                    return reader.observe_current(cursor=cursor)

                def close(inner):
                    reader.close()

            return Confirmation()

        with (
            patch.object(materialization, "_read_message_content", read_content),
            patch.object(type(provider), "preparation_reader", confirmation_reader),
            self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
        ):
            service._build_batch(record=record, prepared=prepared)
        self.assertTrue(revoked)
        self.assertFalse(self.call_log.exists())

    def test_text_batch_joins_final_plan_observation(self):
        from branespace.app.services.relevance.maintenance import materialization

        service, authorization = self.start()
        original = materialization._read_batch_changes
        seen = []

        def capture(owner, record, prepared, storage):
            storage.source.session.require_coherent_read()
            seen.append(storage)
            return original(owner, record, prepared, storage)

        with (
            patch.object(materialization, "_read_batch_changes", capture),
            patch.object(
                service, "_build_batch", side_effect=AssertionError("separate batch phase")
            ),
        ):
            result = service.run_once()
        self.assertEqual(str(result.state), "applied", result)
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].read_completed_unchanged())
        self.finish(service, authorization)

    def _change_before_batch_release(self, *, revoke):
        from branespace.app.services.relevance.maintenance import materialization

        service, authorization = self.start()
        original = materialization._read_message_content
        read = service._read_storage
        materialized, changed = False, False

        def read_content(storage, source, **options):
            nonlocal materialized
            result = original(storage, source, **options)
            materialized = True
            return result

        @contextmanager
        def confirmation_read():
            nonlocal changed
            # Commit after materialization, before the owner's fresh release
            # observation. The old preparation-reader seam is no longer used.
            if materialized and not changed:
                with ThreadPoolExecutor(max_workers=1) as writers:
                    if revoke:
                        writers.submit(self.revoke, authorization).result(timeout=15)
                    else:
                        writers.submit(
                            SelectedSourcesContract.mutate, self, self.focus, "archive"
                        ).result(timeout=15)
                changed = True
            with read() as storage:
                yield storage

        with (
            patch.object(materialization, "_read_message_content", read_content),
            patch.object(service, "_read_storage", confirmation_read),
        ):
            result = service.run_once()
        self.assertTrue(changed)
        self.assertFalse(self.call_log.exists())
        self.assertEqual(str(result.state), "retry", result)
        with service._read_storage() as storage:
            record = storage.projections.get(result.job_id)
            self.assertIsNone(record.inflight_operation)

    def test_fused_text_batch_revocation_before_release_blocks_dispatch(self):
        self._change_before_batch_release(revoke=True)

    def test_fused_text_batch_source_change_before_release_blocks_dispatch(self):
        self._change_before_batch_release(revoke=False)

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
        select = self.resolver._select_embedding
        retained = []

        def observe_selection(**values):
            result = select(**values)
            if values.get("reuse_record") is not None and values.get("configuration") is not None:
                retained.append(result)
            return result

        def record_disclosure(**values):
            disclosures.append(
                tuple(item["text"] for item in values["material_inputs"])
                if values.get("material_inputs") is not None
                else values["text_inputs"]
            )
            return invoke(**values)

        with (
            patch.object(
                worker_protocol, "_invoke_presealed_model_embedding", side_effect=record_disclosure
            ),
            patch.object(self.resolver, "_select_embedding", side_effect=observe_selection),
        ):
            self.finish(service, authorization, calls=2)
        self.assertEqual(disclosures, [("Synthetic later private message",)])
        self.assertTrue(retained)
        self.assertTrue(all(value is not None for value in retained))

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
        transaction = RelevanceProjectionStorage.write
        pending = []

        def checkpoint(store, **values):
            result = advance(store, **values)
            pending.append(True)
            return result

        @contextmanager
        def lose_commit_acknowledgement(source, **options):
            with transaction(source, **options) as scope:
                yield scope
            if pending:
                pending.pop()
                raise TransactionOutcomeUnknownError("synthetic acknowledged commit loss")

        with (
            patch.object(store_type, "advance_checkpoint", checkpoint),
            patch.object(RelevanceProjectionStorage, "write", lose_commit_acknowledgement),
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
        self._revocation_before_operation_writer(finalize=False)

    def test_finalize_writer_rechecks_grant_before_provider_dispatch(self):
        self._revocation_before_operation_writer(finalize=True)

    def _revocation_before_operation_writer(self, *, finalize):
        service, authorization = self.start()
        if finalize:
            self.assertEqual(str(service.run_once().state), "applied")
        calls = self.call_log.read_text() if self.call_log.exists() else ""
        write = service._write_projection

        @contextmanager
        def revoke_before_writer(authority_scope=None):
            self.revoke(authorization)
            with write(authority_scope) as store:
                yield store

        with (
            patch.object(service, "_write_projection", revoke_before_writer),
            patch.object(service, "_invoke_worker", side_effect=AssertionError("revoked dispatch")),
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry")
        self.assertEqual(self.call_log.read_text() if self.call_log.exists() else "", calls)
        with service._read_storage() as storage:
            self.assertIsNone(storage.projections.get(attempt.job_id).inflight_operation)
        self.assertEqual(str(service.run_once().state), "invalidated")

    def test_model_dispatch_does_not_hold_a_core_writer(self):
        from branespace.app.services.models.embedding import bound_invocations, bound_storage

        service, authorization = self.start()
        invoke = worker_protocol._invoke_presealed_model_embedding
        observed, shared_reads, closed_parent_reads = [], [], []
        read_grant = bound_storage.read_exact_embedding_grant
        operation_read = type(self.storage).projection_operation_session

        @contextmanager
        def observe_parent(provider, request, **options):
            with operation_read(provider, request, **options) as result:
                self.assertEqual(result[2].request, request)
                closed_parent_reads.append((result[0], result[2]))
                yield result

        def observe_grant(**values):
            if (session := values.get("_session")) is not None:
                session.require_coherent_read()
                self.assertTrue(
                    any(session is current for current, _ in closed_parent_reads),
                    "The child must borrow the exact closed parent operation observation.",
                )
                shared_reads.append(session)
            return read_grant(**values)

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
            with patch.object(type(self.storage), "projection_operation_session", observe_parent):
                return invoke(**values)

        with (
            patch.object(
                bound_invocations,
                "_resolve_profile_scoped_model_embedding_operation_binding",
                wraps=bound_invocations._resolve_profile_scoped_model_embedding_operation_binding,
            ) as resolve,
            patch.object(
                worker_protocol, "_invoke_presealed_model_embedding", side_effect=independent_writer
            ),
            patch.object(bound_storage, "read_exact_embedding_grant", side_effect=observe_grant),
        ):
            self.finish(service, authorization)
        self.assertEqual(len(observed), 1)
        self.assertGreaterEqual(len(shared_reads), 2)
        self.assertGreaterEqual(len(closed_parent_reads), 4)
        for session, _current in closed_parent_reads:
            with self.assertRaises(TransactionScopeError):
                session.require_coherent_read()
        self.assertEqual(resolve.call_count, 1, "One child invocation resolves its model once.")
        self.message(self.focus, text="Synthetic later message after the first embedding")
        self.assertEqual(service.reconcile().created, 1)
        revalidate = bound_invocations.revalidate_owned_embedding_inputs

        def revoke_child(**values):
            child = values["child"]
            with self.storage.session() as session, session.transaction() as scope:
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions, events=session.events, transactions=session
                ).revoke_in_current_transaction(
                    scope=scope,
                    caller_plugin_id=child.binding.caller_plugin_id,
                    capability_name=MODEL_EMBED_CAPABILITY_NAME,
                    risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
                    authority_scope_schema_id=child.authority_scope.schema_id,
                    authority_scope_digest=child.authority_scope.digest,
                    actor_id=None,
                )
            return revalidate(**values)

        with patch.object(bound_invocations, "revalidate_owned_embedding_inputs", revoke_child):
            for _ in range(3):
                if str(service.run_once().state) == "retry":
                    break
            else:
                self.fail("Revoked child authority was not withheld.")
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])


class SQLiteSelectedWorkerTests(SelectedWorkerContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.storage = selected.conversation_storage()

    def test_contended_operation_admission_defers_without_provider_dispatch(self):
        service, authorization = self.start()
        write = service._write_projection
        phase_session = type(self.storage).phase_session

        def no_wait(provider, **options):
            return phase_session(provider, **(options | {"wait_for_locks": False}))

        @contextmanager
        def contended_writer(authority_scope=None):
            with self.storage.session() as holder:
                # An independent SQLite writer need not join our local queue.
                holder._connection.execute("BEGIN IMMEDIATE")
                try:
                    with write(authority_scope) as store:
                        yield store
                finally:
                    holder._connection.rollback()

        with (
            patch.object(service, "_write_projection", contended_writer),
            patch.object(type(self.storage), "phase_session", no_wait),
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry")
        self.assertEqual(attempt.reason_code, "relevance.maintenance.database_busy")
        self.assertFalse(attempt.more_work)
        self.assertFalse(self.call_log.exists())
        with service._read_storage() as storage:
            record = storage.projections.get(attempt.job_id)
            self.assertIsNone(record.inflight_operation)
            self.assertEqual(record.checkpoint.indexed_through_revision, 0)
        self.finish(service, authorization)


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
        self.storage = self.provider = select_initialized_native_provider(
            self, self.provider, engine="oracle", identity=self.initialization_identity
        )


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLSelectedWorkerTests(SelectedWorkerContract, MySQLVectorFixture, unittest.TestCase):
    def setUp(self):
        MySQLVectorFixture.setUp(self)
        self.storage = self.provider = select_initialized_native_provider(
            self, self.provider, engine="mysql", identity=self.native.identity
        )


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerSelectedWorkerTests(
    SelectedWorkerContract, SQLServerVectorFixture, unittest.TestCase
):
    def setUp(self):
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        SQLServerVectorFixture.setUp(self)
        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        self.storage = self.provider = select_initialized_native_provider(
            self, self.provider, engine="sqlserver", identity=self.native.identity
        )
