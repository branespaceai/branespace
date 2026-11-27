"""Selected worker failures, startup reconciliation and completion notices."""

import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
)
from tests.integration.relevance.lineage.worker_receipts import WorkerReceiptRecoveryContract
from tests.integration.relevance.runtime import test_selected_worker as worker
from tests.integration.relevance.runtime.test_selected_worker import SelectedWorkerContract
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class SelectedWorkerReportingContract(WorkerReceiptRecoveryContract):
    arrange = SelectedWorkerContract.arrange
    message = SelectedWorkerContract.message
    prepare = SelectedWorkerContract.prepare
    route = SelectedWorkerContract.route
    authorize = SelectedWorkerContract.authorize
    start = SelectedWorkerContract.start
    finish = SelectedWorkerContract.finish

    def test_embedding_claim_orders_started_bookkeeping_and_settles_exact_facts(self):
        import inspect
        from pathlib import Path

        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )
        from branespace.app.services.relevance.persistence.provider_state import (
            SelectedProjectionStateController,
        )
        from branespace.data_layer.common.transactions.connections import ConnectionOwner
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        self.prepare(text_only_source=True)
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
        owners, milestones, checkpoints, claims, settlements = set(), [], [], [], []
        claim, settle = _BoundEmbeddingOperation.claim, _BoundEmbeddingOperation.settle
        transaction = SelectedProjectionStateController.with_transaction
        lease, profile = ConnectionOwner.lease, meter._callback
        handlers = {
            inspect.unwrap(value.handler).__code__
            for value in self.mounted.loading_result.provider_handlers
            if value.capability_name == "model.embed"
        }
        self.assertEqual(len(handlers), 1)
        resolvers = {
            inspect.unwrap(value.resolver).__code__
            for value in self.mounted.loading_result.model_provider_option_resolvers
            if value.capability_name == "model.embed"
        }
        self.assertEqual(len(resolvers), 1)
        metadata_order, claim_planning = [], []

        def acquired(owner, *args, **kwargs):
            owners.add(owner)
            frame = inspect.currentframe()
            while frame is not None:
                if frame.f_code.co_name == "_inspect_current_embedding_child":
                    metadata_order.append("read")
                    break
                frame = frame.f_back
            return lease(owner, *args, **kwargs)

        def observe(frame, event, argument):
            profile(frame, event, argument)
            if event == "call" and frame.f_code in handlers:
                milestones.append(("handler", sum(owner.state().active for owner in owners)))
            if event == "call" and frame.f_code in resolvers:
                self.assertEqual(sum(owner.state().active for owner in owners), 0)
                metadata_order.append("resolver")

        def claimed(operation):
            claim_planning.append(operation.inputs.inspect_claim is not None)
            result = claim(operation)
            claims.append((result, operation.state))
            milestones.append(("claim", sum(owner.state().active for owner in owners)))
            return result

        def dispatched(controller, callback):
            if callback.__name__ == "_dispatch":
                with (
                    meter.fixture("checkpoint_assertion"),
                    self.storage.session(readonly=True) as session,
                    session.read_snapshot(),
                ):
                    checkpoints.append(
                        tuple(
                            session.events.list_events_by_type(
                                event_types=("kernel.model.embedding.started",),
                            )
                        )
                    )
                milestones.append(("bookkeeping", sum(owner.state().active for owner in owners)))
            return transaction(controller, callback)

        def settled(operation, **values):
            result = settle(operation, **values)
            settlements.append((values["state"], result, operation.state))
            milestones.append(("settlement", sum(owner.state().active for owner in owners)))
            return result

        meter._callback = observe
        with (
            patch.object(ConnectionOwner, "lease", acquired),
            patch.object(_BoundEmbeddingOperation, "claim", claimed),
            patch.object(_BoundEmbeddingOperation, "settle", settled),
            patch.object(SelectedProjectionStateController, "with_transaction", dispatched),
            meter.enabled(),
            meter.measure("embedding.apply"),
        ):
            attempt = service.run_once()
        self.embedding_probe = meter.report()
        self.embedding_probe["milestones"] = milestones
        self.embedding_probe["attempt_state"] = str(attempt.state)
        self.assertEqual(str(attempt.state), "applied", attempt)
        unused = int(bool(claims) and claims[0][1] == "unprepared")
        self.assertEqual(claims, [("unavailable", "unprepared")] * unused + [(None, "claimed")])
        self.assertEqual(settlements, [("succeeded", None, "settled")])
        self.assertEqual(
            milestones,
            [("claim", 0)] * unused
            + [
                ("claim", 0),
                ("bookkeeping", 0),
                ("handler", 0),
                ("settlement", 0),
            ],
        )
        self.assertEqual(tuple(map(len, checkpoints)), (1,))
        self.assertEqual(metadata_order, [] if claim_planning[-1] else ["read", "resolver", "read"])
        self.assertTrue(all(owner.state().active == 0 for owner in owners))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            terminal = session.events.list_events_by_type(
                event_types=("kernel.model.embedding.completed",),
            )
            traces = session.events.list_events_by_type(
                event_types=("kernel.capability.invocation.traced",),
                capability_name="model.embed",
            )
            self.assertEqual(len(terminal), 1)
            self.assertEqual(
                terminal[0].payload["invocation_id"], checkpoints[0][0].payload["invocation_id"]
            )
            self.assertEqual(len(traces), 1)
            record = session.relevance_projections.get_build_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            self.assertEqual(session.message_vectors.count(job_id=record.job_id), 1)
            journal = session.relevance_journal.list_page(job_id=record.job_id)
            self.assertEqual(len(journal), 1)
            self.assertEqual(str(journal[0].state), "completed")
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_terminal_projection_and_job_commit_or_rollback_together(self):
        service, authorization = self.start()
        with service._storage.read() as storage:
            failure_type = type(storage.source.session.operational_failures)
            queued = storage.projections.list_recoverable(limit=1)[0]
        terminalize = service._job_custody.terminalize_job

        def fail_invalidation(job_id, state, *, storage=None):
            terminalize(job_id, state, storage=storage)
            raise RuntimeError("synthetic failed invalidation acknowledgement")

        with patch.object(service._job_custody, "terminalize_job", fail_invalidation):
            attempt = service._invalidate_record(record=queued, reason_code="synthetic.invalidated")
        self.assertEqual(str(attempt.state), "retry", attempt)
        with service._storage.read() as storage:
            self.assertEqual(storage.projections.get(queued.job_id), queued)
            self.assertEqual(storage.runtime.get_job(queued.job_id).state, JobState.QUEUED)

        with patch.object(
            failure_type, "get_active", side_effect=RuntimeError("unavailable")
        ) as lookup:
            self.assertEqual(str(service.run_once().state), "applied")
        lookup.assert_called_once()
        for expected in ("finalized", "promotion_reserved"):
            self.assertEqual(str(service.run_once().state), expected)
        route = authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)

        def read():
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                record = session.relevance_projections.get_build_for_route(route)
                if record is None:
                    record = session.relevance_projections.get_promoted_for_route(route)
                return record, session.runtime.get_job(record.job_id)

        borrows = []

        def fail_after_terminal_write(job_id, state, *, storage=None):
            self.assertIsNotNone(storage)
            borrows.append(storage)
            terminalize(job_id, state, storage=storage)
            raise RuntimeError("synthetic failure after the Job transition")

        with patch.object(service._job_custody, "terminalize_job", fail_after_terminal_write):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry", attempt)
        record, job = read()
        self.assertEqual(str(record.lifecycle_state), "promotion_reserved")
        self.assertIsNone(record.promotion.promoted_at)
        self.assertEqual(job.state, JobState.RUNNING)
        self.assertEqual(len(borrows), 1)

        # An acknowledgement lost after the combined commit must leave both
        # facts durable, without replaying the embedding or its finalization.
        write = service._storage.write
        completed = False

        def complete(job_id, state, *, storage=None):
            nonlocal completed
            terminalize(job_id, state, storage=storage)
            completed = state is JobState.COMPLETED

        @contextmanager
        def lose_acknowledgement(**options):
            with write(**options) as storage:
                yield storage
            if completed:
                raise TransactionOutcomeUnknownError("synthetic lost completion acknowledgement")

        with (
            patch.object(service._job_custody, "terminalize_job", complete),
            patch.object(service._storage, "write", lose_acknowledgement),
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry", attempt)
        record, job = read()
        self.assertEqual(str(record.lifecycle_state), "promoted")
        self.assertIsNotNone(record.promotion.promoted_at)
        self.assertEqual(job.state, JobState.COMPLETED)
        with patch.object(service, "_invoke_worker", side_effect=AssertionError("no replay")):
            self.assertEqual(str(service.run_once().state), "idle")
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def _embedding_apply(self):
        self.prepare(text_only_source=True)
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        return service, authorization

    def _embedding_facts(self, job_id):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            counts = tuple(
                len(session.events.list_events_by_type(event_types=(kind,)))
                for kind in (
                    "kernel.model.embedding.started",
                    "kernel.model.embedding.completed",
                    "kernel.model.embedding.failed",
                )
            )
            traces = session.events.list_events_by_type(
                event_types=("kernel.capability.invocation.traced",),
                capability_name="model.embed",
            )
            journal = session.relevance_journal.list_page(job_id=job_id)
            return (
                counts,
                len(traces),
                tuple(str(row.state) for row in journal),
                (session.message_vectors.count(job_id=job_id)),
            )

    def _no_embedding_replay(self, service):
        previous = self.call_log.read_bytes() if self.call_log.exists() else b""
        with patch.object(worker.worker_protocol, "_invoke_presealed_model_embedding") as invoke:
            service.run_once()
        invoke.assert_not_called()
        self.assertEqual(self.call_log.read_bytes() if self.call_log.exists() else b"", previous)

    def _revoke_embedding(self, operation):
        from branespace.app.services.models.embedding.bound_types import _scope_from_binding

        binding = operation.prepared.operation_binding_context
        authority = _scope_from_binding(binding)
        with self.storage.session() as session, session.transaction() as scope:
            worker.ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session,
            ).revoke_in_current_transaction(
                scope=scope,
                caller_plugin_id=binding.caller_plugin_id,
                capability_name=worker.MODEL_EMBED_CAPABILITY_NAME,
                risk_class=worker.MODEL_EMBED_REQUIRED_RISK_CLASS,
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id=None,
            )

    def test_embedding_claim_ack_loss_never_marks_dispatch_or_enters_handler(self):
        from branespace.app.services.models.embedding import bound_operation
        from branespace.app.services.relevance.persistence.provider_state import (
            SelectedProjectionStateController,
        )

        service, _ = self._embedding_apply()
        clean, checkpoints = bound_operation._require_clean, []
        transaction = SelectedProjectionStateController.with_transaction

        def lose(session):
            clean(session)
            raise TransactionOutcomeUnknownError("Synthetic claim acknowledgement loss")

        def checkpoint(controller, callback):
            if callback.__name__ == "_dispatch":
                checkpoints.append(True)
            return transaction(controller, callback)

        with (
            patch.object(bound_operation, "_require_clean", lose),
            patch.object(SelectedProjectionStateController, "with_transaction", checkpoint),
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry", attempt)
        self.assertEqual(checkpoints, [])
        self.assertFalse(self.call_log.exists())
        self.assertEqual(self._embedding_facts(attempt.job_id), ((1, 0, 0), 0, ("reserved",), 0))
        self._no_embedding_replay(service)

    def test_embedding_checkpoint_revocation_blocks_handler_after_acknowledged_start(self):
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )
        from branespace.app.services.relevance.persistence.provider_state import (
            SelectedProjectionStateController,
        )

        service, _ = self._embedding_apply()
        claim, claimed, revoked = _BoundEmbeddingOperation.claim, [], []
        transaction = SelectedProjectionStateController.with_transaction

        def capture(operation):
            state = claim(operation)
            if state is None:
                claimed.append(operation)
            return state

        def checkpoint(controller, callback):
            result = transaction(controller, callback)
            if callback.__name__ == "_dispatch":
                self.assertEqual(len(claimed), 1)
                self._revoke_embedding(claimed[0])
                revoked.append(True)
            return result

        with (
            patch.object(_BoundEmbeddingOperation, "claim", capture),
            patch.object(SelectedProjectionStateController, "with_transaction", checkpoint),
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry", attempt)
        self.assertEqual(revoked, [True])
        self.assertFalse(self.call_log.exists())
        self.assertEqual(
            self._embedding_facts(attempt.job_id), ((1, 0, 1), 1, ("embedding_dispatched",), 0)
        )
        self._no_embedding_replay(service)

    def test_embedding_effect_then_parent_revocation_retains_outcome_and_withholds_vectors(self):
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )

        service, authorization = self._embedding_apply()
        settle, revoked = _BoundEmbeddingOperation.settle, []

        def revoke(operation, **values):
            self.assertEqual(values["state"], "succeeded")
            SelectedWorkerContract.revoke(self, authorization)
            revoked.append(True)
            return settle(operation, **values)

        with patch.object(_BoundEmbeddingOperation, "settle", revoke):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry", attempt)
        self.assertEqual(revoked, [True])
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.assertEqual(
            self._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("embedding_dispatched",), 0)
        )
        self._no_embedding_replay(service)

    def _embedding_runtime_reference_change(self, kind, *, checkpoint=False):
        from branespace.app.services.models.embedding import invocation_events
        from branespace.app.services.relevance.persistence.provider_state import (
            SelectedProjectionStateController,
        )

        service, _ = self._embedding_apply()
        runtime, changed = self.mounted.loading_result, []
        record = invocation_events.record_model_embedding_started_event
        transaction = SelectedProjectionStateController.with_transaction

        def change_reference():
            name = "provider_handlers" if kind == "handler" else "model_provider_option_resolvers"
            references = getattr(runtime, name)
            selected = next(
                value
                for value in references
                if kind != "handler" or value.capability_name == "model.embed"
            )
            replacement = replace(selected)
            object.__setattr__(
                runtime,
                name,
                tuple(replacement if value is selected else value for value in references),
            )
            self.addCleanup(lambda: object.__setattr__(runtime, name, references))
            changed.append(kind)

        def started(**values):
            result = record(**values)
            if not checkpoint:
                change_reference()
            return result

        def bookkeeping(controller, callback):
            result = transaction(controller, callback)
            if checkpoint and callback.__name__ == "_dispatch":
                change_reference()
            return result

        with (
            patch.object(invocation_events, "record_model_embedding_started_event", started),
            patch.object(SelectedProjectionStateController, "with_transaction", bookkeeping),
        ):
            attempt = service.run_once()
        self.assertEqual(changed, [kind])
        self.assertFalse(self.call_log.exists(), "Changed runtime must not enter the model handler")
        counts, _, _, vectors = self._embedding_facts(attempt.job_id)
        self.assertEqual((counts[:2], vectors), ((1, 0), 0))

    def test_embedding_started_handler_reference_change_blocks_dispatch(self):
        self._embedding_runtime_reference_change("handler")

    def test_embedding_started_resolver_reference_change_blocks_dispatch(self):
        self._embedding_runtime_reference_change("resolver")

    def test_embedding_checkpoint_handler_reference_change_blocks_dispatch(self):
        self._embedding_runtime_reference_change("handler", checkpoint=True)

    def test_embedding_checkpoint_resolver_reference_change_blocks_dispatch(self):
        self._embedding_runtime_reference_change("resolver", checkpoint=True)

    def test_embedding_settlement_cleanup_loss_retains_facts_without_vector_release_or_replay(self):
        from branespace.app.services.models.embedding import bound_operation

        service, _ = self._embedding_apply()
        settle = bound_operation._BoundEmbeddingOperation.settle
        clean, settling, lost = bound_operation._require_clean, [], []

        def settling_outcome(operation, **values):
            settling.append(True)
            try:
                return settle(operation, **values)
            finally:
                settling.pop()

        def lose(session):
            clean(session)
            if settling:
                lost.append(True)
                raise TransactionOutcomeUnknownError(
                    "Synthetic settlement cleanup acknowledgement loss"
                )

        with (
            patch.object(bound_operation._BoundEmbeddingOperation, "settle", settling_outcome),
            patch.object(bound_operation, "_require_clean", lose),
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry", attempt)
        self.assertEqual(lost, [True])
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.assertEqual(
            self._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("embedding_dispatched",), 0)
        )
        self._no_embedding_replay(service)

    def _embedding_settlement_admission(
        self,
        *,
        repeated=False,
        entered=False,
        revoke=False,
        after_commit=False,
        foreign=False,
    ):
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        service, _ = self._embedding_apply()
        phase, attempts = _BoundEmbeddingOperation._phase, []

        class ForeignBusy(TransactionAdmissionBusy):
            pass

        @contextmanager
        def contend(operation, **options):
            settling = operation.state == "settling"
            if settling:
                attempts.append(True)
                if not entered and not after_commit and (repeated or len(attempts) == 1):
                    if revoke:
                        self._revoke_embedding(operation)
                    error = ForeignBusy if foreign else TransactionAdmissionBusy
                    raise error("synthetic unstarted writer")
            with phase(operation, **options) as values:
                yield values
                if settling and entered:
                    raise TransactionAdmissionBusy("body already entered")
            if settling and after_commit:
                raise TransactionAdmissionBusy("writer already committed")

        with patch.object(_BoundEmbeddingOperation, "_phase", contend):
            attempt = service.run_once()
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        return service, attempt, len(attempts)

    def test_embedding_settlement_retries_only_unstarted_local_writer(self):
        _, attempt, count = self._embedding_settlement_admission()
        self.assertEqual(str(attempt.state), "applied", attempt)
        self.assertEqual(count, 2)
        self.assertEqual(self._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("completed",), 1))

    def test_embedding_settlement_busy_retry_is_bounded_without_model_replay(self):
        service, attempt, count = self._embedding_settlement_admission(repeated=True)
        self.assertEqual(str(attempt.state), "retry", attempt)
        self.assertEqual(count, 2)
        self.assertEqual(
            self._embedding_facts(attempt.job_id), ((1, 0, 0), 0, ("embedding_dispatched",), 0)
        )
        self._no_embedding_replay(service)

    def test_embedding_settlement_body_busy_marker_never_retries(self):
        service, attempt, count = self._embedding_settlement_admission(entered=True)
        self.assertEqual(str(attempt.state), "retry", attempt)
        self.assertEqual(count, 1)
        self.assertEqual(
            self._embedding_facts(attempt.job_id), ((1, 0, 0), 0, ("embedding_dispatched",), 0)
        )
        self._no_embedding_replay(service)

    def test_embedding_settlement_retry_rereads_release_permission(self):
        service, attempt, count = self._embedding_settlement_admission(revoke=True)
        self.assertEqual(str(attempt.state), "retry", attempt)
        self.assertEqual(count, 2)
        self.assertEqual(
            self._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("embedding_dispatched",), 0)
        )
        self._no_embedding_replay(service)

    def test_embedding_settlement_post_commit_marker_never_retries(self):
        service, attempt, count = self._embedding_settlement_admission(after_commit=True)
        self.assertEqual(str(attempt.state), "retry", attempt)
        self.assertEqual(count, 1)
        self.assertEqual(
            self._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("embedding_dispatched",), 0)
        )
        self._no_embedding_replay(service)

    def test_embedding_settlement_foreign_busy_marker_never_retries(self):
        service, attempt, count = self._embedding_settlement_admission(foreign=True)
        self.assertEqual(str(attempt.state), "retry", attempt)
        self.assertEqual(count, 1)
        self.assertEqual(
            self._embedding_facts(attempt.job_id), ((1, 0, 0), 0, ("embedding_dispatched",), 0)
        )
        self._no_embedding_replay(service)

    def test_embedding_custom_parent_reader_keeps_separate_admission(self):
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )

        service, _ = self._embedding_apply()
        read, reads = service._storage.read_operation, []

        @contextmanager
        def custom(request):
            with read(request) as selected:
                reads.append(selected)
                yield selected

        with (
            patch.object(service._storage, "read_operation", custom),
            patch.object(
                service._storage, "write_operation", side_effect=AssertionError("custom writer")
            ),
            patch.object(
                _BoundEmbeddingOperation, "claim", side_effect=AssertionError("owned claim")
            ) as claim,
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "applied", attempt)
        claim.assert_not_called()
        self.assertGreaterEqual(len(reads), 4)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.assertEqual(self._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("completed",), 1))

    def _embedding_rebound_parent_fallback(self, method):
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )
        from branespace.app.services.relevance.persistence.projections import (
            RelevanceProjectionStorage,
            uses_original_projection_operation,
        )

        service, _ = self._embedding_apply()
        storage = service._storage
        other = RelevanceProjectionStorage(
            self.home,
            storage_provider=self.storage,
            expected_history=self.history,
        )
        with (
            patch.object(storage, method, getattr(other, method)),
            patch.object(
                _BoundEmbeddingOperation, "claim", side_effect=AssertionError("rebound owner")
            ) as claim,
        ):
            self.assertFalse(uses_original_projection_operation(storage))
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "applied", attempt)
        claim.assert_not_called()
        self.assertEqual(self._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("completed",), 1))
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_embedding_rebound_read_keeps_separate_parent_admission(self):
        self._embedding_rebound_parent_fallback("read_operation")

    def test_embedding_rebound_write_keeps_separate_parent_admission(self):
        self._embedding_rebound_parent_fallback("write_operation")

    def test_embedding_rebound_binder_keeps_separate_parent_admission(self):
        self._embedding_rebound_parent_fallback("bind_session")

    def test_failed_shared_reporting_read_reacquires_required_inputs_once(self):
        service, authorization = self.start()
        read = service._storage.read
        observations, acquisitions = [], []
        with read() as storage:
            failure_type = type(storage.source.session.operational_failures)
        acquire = service._acquire_job

        @contextmanager
        def observed():
            with read() as selected:
                observations.append(selected.source.transactions._storage_phase)
                yield selected

        def acquired(**values):
            acquisitions.append(len(observations))
            self.assertTrue(all(phase._closed for phase in observations))
            return acquire(**values)

        with (
            patch.object(service._storage, "read", observed),
            patch.object(service, "_acquire_job", acquired),
            patch.object(
                failure_type, "get_active", side_effect=RuntimeError("unavailable")
            ) as failure,
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "applied", attempt)
        failure.assert_called_once()
        self.assertEqual(acquisitions, [2])
        self.finish(service, authorization)

    def test_projection_invalidation_and_failed_job_roll_back_together(self):
        service, _ = self.start()
        with service._storage.read() as storage:
            record = storage.projections.list_recoverable(limit=1)[0]
        terminalize = service._job_custody.terminalize_job

        def fail_after_job_write(job_id, state, *, storage=None):
            self.assertIsNotNone(storage)
            terminalize(job_id, state, storage=storage)
            raise RuntimeError("synthetic failure after invalidation Job write")

        with patch.object(service._job_custody, "terminalize_job", fail_after_job_write):
            attempt = service._invalidate_record(record=record, reason_code="synthetic.invalidated")
        self.assertEqual(str(attempt.state), "retry", attempt)
        with service._storage.read() as storage:
            self.assertEqual(storage.projections.get(record.job_id), record)
            self.assertEqual(storage.runtime.get_job(record.job_id).state, JobState.QUEUED)
        attempt = service._invalidate_record(record=record, reason_code="synthetic.invalidated")
        self.assertEqual(str(attempt.state), "invalidated", attempt)
        with service._storage.read() as storage:
            self.assertEqual(storage.runtime.get_job(record.job_id).state, JobState.FAILED)
        self.assertFalse(self.call_log.exists())

    def test_optional_read_failure_does_not_reuse_permission_revoked_before_fallback(self):
        service, authorization = self.start()
        read = service._storage.read
        with read() as storage:
            failure_type = type(storage.source.session.operational_failures)
        revoked = False

        @contextmanager
        def revoke_after_failed_read():
            nonlocal revoked
            try:
                with read() as selected:
                    yield selected
            except Exception:
                if not revoked:
                    SelectedWorkerContract.revoke(self, authorization)
                    revoked = True
                raise

        with (
            patch.object(service._storage, "read", revoke_after_failed_read),
            patch.object(
                failure_type, "get_active", side_effect=RuntimeError("unavailable")
            ) as lookup,
        ):
            attempt = service.run_once()
        lookup.assert_called_once()
        self.assertTrue(revoked)
        self.assertEqual(str(attempt.state), "invalidated", attempt)
        self.assertFalse(self.call_log.exists())


class SQLiteSelectedWorkerReportingTests(SelectedWorkerReportingContract, unittest.TestCase):
    def setUp(self):
        worker.SQLiteSelectedWorkerTests.setUp(self)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()

    def test_embedding_postcheckpoint_independent_confirmation_rejects_source_deletion(self):
        from branespace.app.services.models.embedding.bound_operation import (
            _BoundEmbeddingOperation,
        )
        from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
            SQLiteProfilePreparationChangeReader,
        )

        service, _ = self._embedding_apply()
        current, active, outcomes, deleted = (
            _BoundEmbeddingOperation.current_for_callback,
            [],
            [],
            [],
        )
        confirm = SQLiteProfilePreparationChangeReader.observe_phase

        def callback_authority(operation):
            active.append(True)
            try:
                result = current(operation)
                outcomes.append(result)
                return result
            finally:
                active.pop()

        def delete_before_confirmation(reader, acquire, *, cursor=None):
            request = getattr(getattr(acquire, "__self__", None), "request", None)
            if active and not deleted and getattr(request, "material", None) is not None:
                deleted.append(True)
                worker.SelectedSourcesContract.mutate(self, self.focus, "archive")
                with self.storage.session() as session, session.transaction() as scope:
                    worker.delete_owned_conversation_in_transaction(
                        session=session,
                        transaction_scope=scope,
                        principal_scope=self.principal,
                        clock=worker.clock,
                        conversation_id=self.focus,
                        authority_scope="owner-probe",
                        idempotency_key="delete-source",
                        actor_id=self.principal.principal_id,
                        origin="managed.http",
                    )
            return confirm(reader, acquire, cursor=cursor)

        with (
            patch.object(_BoundEmbeddingOperation, "current_for_callback", callback_authority),
            patch.object(
                SQLiteProfilePreparationChangeReader, "observe_phase", delete_before_confirmation
            ),
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry", attempt)
        self.assertEqual(deleted, [True])
        self.assertEqual(outcomes, [False])
        self.assertFalse(self.call_log.exists())
        self.assertEqual(
            self._embedding_facts(attempt.job_id), ((1, 0, 1), 1, ("embedding_dispatched",), 0)
        )


class PostgreSQLSelectedWorkerReportingTests(
    SelectedWorkerReportingContract, PostgreSQLRestoreFixture
):
    def setUp(self):
        # Keep the native fixture's cooperative super() chain in this concrete class.
        super().setUp()
        import tempfile
        from pathlib import Path

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
