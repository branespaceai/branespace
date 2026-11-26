"""Current source eligibility at the actual selected embedding boundary."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.models.embedding.bound_operation import _BoundEmbeddingOperation
from branespace.app.services.relevance.maintenance import worker_protocol
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.persistence.provider_state import (
    SelectedProjectionStateController,
)
from branespace.app.services.relevance.persistence.vector_sources import (
    require_material_sources_current,
)
from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from tests.integration.models.embedding import (
    test_model_embedding_profile_scoped_route_currentness as metadata_cases,
)
from tests.integration.relevance.custody import test_selected_sources as source_cases
from tests.integration.relevance.runtime import test_selected_worker_reporting as worker_cases


class EmbeddingSourceEligibilityTests(unittest.TestCase):
    @contextmanager
    def worker(self):
        case = worker_cases.SQLiteSelectedWorkerReportingTests(
            "test_embedding_claim_orders_started_bookkeeping_and_settles_exact_facts"
        )
        try:
            case.setUp()
            service, _ = case._embedding_apply()
            with case.storage.session(readonly=True) as session, session.read_snapshot():
                (message,) = session.relevance_messages.focus_page(case.focus)
            yield case, service, message.message_id
        finally:
            case.doCleanups()

    def mutate_and_prove(self, case, message_id, *, archived):
        with case.storage.session(readonly=True) as session, session.read_snapshot():
            before = session.conversations.get_private_session(case.focus, case.principal)
        updated, duplicate = source_cases.SelectedSourcesContract.mutate(
            case, case.focus, "archive" if archived else "restore"
        )
        self.assertFalse(duplicate)
        self.assertIs(updated.archived, archived)
        self.assertGreater(updated.session_revision, before.session_revision)
        with case.storage.session(readonly=True) as session, session.read_snapshot():
            current = session.conversations.get_private_session(case.focus, case.principal)
            message = session.relevance_messages.get(message_id)
            self.assertEqual(current.session_revision, updated.session_revision)
            self.assertIs(current.archived, archived)
            self.assertEqual(message.conversation_id, case.focus)
            self.assertIs(message.eligible, not archived)
        # Mutation completion is recorded by callers only after acknowledged
        # write/read cleanup; a sanitized callback exception cannot count as proof.

    @contextmanager
    def observed_source_checks(self, completed):
        original = worker_protocol.require_material_sources_current
        checks = []

        def require(**values):
            after = bool(completed)
            try:
                result = original(**values)
            except Exception as error:
                if after:
                    checks.append(
                        "RelevanceHostProjectionMaintenanceUnavailable"
                        if isinstance(error, RelevanceHostProjectionMaintenanceUnavailable)
                        else type(error).__name__
                    )
                raise
            if after:
                checks.append("current")
            return result

        with patch.object(worker_protocol, "require_material_sources_current", require):
            yield checks

    def test_archive_after_options_resolver_blocks_new_embedding(self):
        with self.worker() as (case, service, message_id):
            completed = []

            def archive():
                self.mutate_and_prove(case, message_id, archived=True)
                completed.append(True)

            with (
                patch.object(worker_protocol, "claim_inputs", return_value=None),
                self.observed_source_checks(completed) as checks,
                metadata_cases.OwnedEmbeddingMetadataCurrentnessTests.after_resolver(
                    self, case, archive
                ) as calls,
            ):
                attempt = service.run_once()
            self.assertEqual(calls, [True])
            self.assertEqual(completed, [True])
            self.assertTrue(checks, "post-callback source admission was never reached")
            self.assertEqual(str(attempt.state), "retry", attempt)
            self.assertEqual(
                (
                    case.call_log.read_text().splitlines() if case.call_log.exists() else [],
                    case._embedding_facts(attempt.job_id),
                ),
                ([], ((0, 0, 0), 0, ("reserved",), 0)),
                checks,
            )
            self.assertIn("RelevanceHostProjectionMaintenanceUnavailable", checks)

    def test_archive_after_dispatch_bookkeeping_blocks_handler_without_replay(self):
        with self.worker() as (case, service, message_id):
            transaction = SelectedProjectionStateController.with_transaction
            completed = []

            def checkpoint(controller, callback):
                result = transaction(controller, callback)
                if callback.__name__ == "_dispatch":
                    self.mutate_and_prove(case, message_id, archived=True)
                    completed.append(True)
                return result

            with (
                self.observed_source_checks(completed) as checks,
                patch.object(SelectedProjectionStateController, "with_transaction", checkpoint),
            ):
                attempt = service.run_once()
            self.assertEqual(completed, [True])
            self.assertTrue(checks, "post-bookkeeping source admission was never reached")
            self.assertEqual(str(attempt.state), "invalidated", attempt)
            self.assertEqual(
                (
                    case.call_log.read_text().splitlines() if case.call_log.exists() else [],
                    case._embedding_facts(attempt.job_id),
                ),
                ([], ((1, 0, 1), 1, ("aborted",), 0)),
                checks,
            )
            self.assertIn("RelevanceHostProjectionMaintenanceUnavailable", checks)
            case._no_embedding_replay(service)

    def test_clean_late_archive_closes_exact_unentered_operation(self):
        with self.worker() as (case, service, message_id):
            with case.storage.session(readonly=True) as session, session.read_snapshot():
                (before,) = session.relevance_projections.list_recoverable(limit=20)
            transaction = SelectedProjectionStateController.with_transaction
            completed = []

            def checkpoint(controller, callback):
                result = transaction(controller, callback)
                if callback.__name__ == "_dispatch":
                    self.mutate_and_prove(case, message_id, archived=True)
                    completed.append(True)
                return result

            with patch.object(SelectedProjectionStateController, "with_transaction", checkpoint):
                attempt = service.run_once()
            self.assertEqual(completed, [True])
            self.assertEqual(str(attempt.state), "invalidated", attempt)
            self.assertEqual(
                (
                    case.call_log.read_text().splitlines() if case.call_log.exists() else [],
                    case._embedding_facts(attempt.job_id),
                ),
                ([], ((1, 0, 1), 1, ("aborted",), 0)),
            )
            with case.storage.session(readonly=True) as session, session.read_snapshot():
                after = session.relevance_projections.get(attempt.job_id)
                (journal,) = session.relevance_journal.list_page(job_id=attempt.job_id)
                job = session.runtime.get_job(attempt.job_id)
            self.assertEqual(after.terminal_provider_outcome, "not_committed")
            self.assertEqual(after.checkpoint.revision, before.checkpoint.revision)
            self.assertEqual(str(job.state), "failed")
            self.assertTrue(journal.embedding_was_dispatched)
            self.assertIsNotNone(journal.recovery_request_digest)
            self.assertIsNotNone(journal.response_utf8)
            case._no_embedding_replay(service)
            self.assertEqual(str(service.run_once().state), "idle")

    def test_no_entry_proof_is_exact_once_and_retired_child_cannot_reenter(self):
        from dataclasses import replace

        from branespace.app.services.governance.connection_context import (
            RuntimeConnectionResolutionError,
        )
        from branespace.app.services.relevance.runtime.worker_context import (
            RelevanceHostProjectionWorkerContext,
        )

        with self.worker() as (case, service, message_id):
            transaction = SelectedProjectionStateController.with_transaction
            seal = worker_protocol._seal_relevance_host_projection_worker_context
            recover = service._recover_operation
            retired, proofs = [], []

            def context(**values):
                result = seal(**values)
                if values["embed_documents"] is not None:
                    self.assertIs(type(result), RelevanceHostProjectionWorkerContext)
                    retired.append(result)
                return result

            def checkpoint(controller, callback):
                result = transaction(controller, callback)
                if callback.__name__ == "_dispatch":
                    self.mutate_and_prove(case, message_id, archived=True)
                return result

            def recovery(**values):
                proof, record = values["_no_entry"], values["record"]
                proofs.append(proof)
                with self.assertRaises(ValueError):
                    proof.take(
                        replace(record, acquisition_generation=record.acquisition_generation + 1),
                        proof.history,
                    )
                foreign = replace(
                    proof.history,
                    identity=replace(
                        proof.history.identity,
                        bootstrap_digest="f" * 64,
                    ),
                )
                with self.assertRaises(ValueError):
                    proof.take(record, foreign)
                from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
                    ProjectionStorageUnavailable,
                )

                with self.assertRaises(ProjectionStorageUnavailable):
                    SelectedProjectionStateController(
                        provider=case.storage,
                        history=proof.history,
                        record=record,
                        request_digest="sha256:" + "1" * 64,
                        phase="recover_receipt",
                        observe_current=lambda _session: record,
                        no_entry_proof=object(),
                    )
                result = recover(**values)
                with self.assertRaises(ValueError):
                    proof.take(record, proof.history)
                return result

            with (
                patch.object(
                    worker_protocol, "_seal_relevance_host_projection_worker_context", context
                ),
                patch.object(SelectedProjectionStateController, "with_transaction", checkpoint),
                patch.object(service, "_recover_operation", recovery),
            ):
                attempt = service.run_once()
            self.assertEqual(str(attempt.state), "invalidated", attempt)
            self.assertEqual((len(retired), len(proofs)), (1, 1))
            with self.assertRaises(RuntimeConnectionResolutionError):
                retired[0].embed_documents(
                    text_inputs=("synthetic late child",), before_dispatch=lambda: None
                )
            with self.assertRaises(RuntimeConnectionResolutionError):
                _ = retired[0].projection_storage
            self.assertFalse(case.call_log.exists())
            self.assertEqual(case._embedding_facts(attempt.job_id)[2:], (("aborted",), 0))

    def test_unstarted_settlement_retry_preserves_live_no_entry_proof(self):
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        with self.worker() as (case, service, message_id):
            transaction = SelectedProjectionStateController.with_transaction
            phase, attempts = _BoundEmbeddingOperation._phase, []

            def checkpoint(controller, callback):
                result = transaction(controller, callback)
                if callback.__name__ == "_dispatch":
                    self.mutate_and_prove(case, message_id, archived=True)
                return result

            @contextmanager
            def contend(operation, **options):
                if operation.state == "settling":
                    attempts.append(True)
                    if len(attempts) == 1:
                        raise TransactionAdmissionBusy("synthetic unstarted writer")
                with phase(operation, **options) as values:
                    yield values

            with (
                patch.object(SelectedProjectionStateController, "with_transaction", checkpoint),
                patch.object(_BoundEmbeddingOperation, "_phase", contend),
            ):
                attempt = service.run_once()
            self.assertEqual(str(attempt.state), "invalidated", attempt)
            self.assertEqual(len(attempts), 2)
            self.assertFalse(case.call_log.exists())
            self.assertEqual(case._embedding_facts(attempt.job_id), ((1, 0, 1), 1, ("aborted",), 0))
            case._no_embedding_replay(service)

    def _assert_late_archive_uncertain(self, fault):
        from contextlib import ExitStack

        from branespace.app.services.governance.connection_context import ProviderInvocationContext
        from branespace.app.services.models.embedding import bound_operation
        from branespace.app.services.relevance.persistence.current_operation import (
            ProjectionChildNotEntered,
        )
        from branespace.app.services.relevance.runtime.worker_context import (
            RelevanceHostProjectionWorkerContext,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        with self.worker() as (case, service, message_id):
            transaction = SelectedProjectionStateController.with_transaction
            clean, settle = bound_operation._require_clean, _BoundEmbeddingOperation.settle
            invalidate = ProviderInvocationContext._invalidate_operation_scope
            revoke = RelevanceHostProjectionWorkerContext._revoke
            invoke = service._invoke_worker
            completed, injected = [], []

            def inject(kind):
                if fault == kind and completed and not injected:
                    injected.append(kind)
                    raise TransactionOutcomeUnknownError("synthetic acknowledgement lost")

            def checkpoint(controller, callback):
                result = transaction(controller, callback)
                if callback.__name__ == "_dispatch":
                    self.mutate_and_prove(case, message_id, archived=True)
                    completed.append(True)
                    inject("dispatch")
                return result

            def read_cleanup(session):
                clean(session)
                inject("read_cleanup")

            def settled(operation, **values):
                result = settle(operation, **values)
                inject("settlement")
                return result

            def context_retired(context):
                invalidate(context)
                inject("provider_cleanup")

            def worker_retired(context):
                revoke(context)
                inject("worker_retirement")

            def child_result(**values):
                try:
                    return invoke(**values)
                except ProjectionChildNotEntered:
                    inject("lost_live_proof")
                    raise

            with ExitStack() as stack:
                for target, name, value in (
                    (SelectedProjectionStateController, "with_transaction", checkpoint),
                    (bound_operation, "_require_clean", read_cleanup),
                    (_BoundEmbeddingOperation, "settle", settled),
                    (ProviderInvocationContext, "_invalidate_operation_scope", context_retired),
                    (RelevanceHostProjectionWorkerContext, "_revoke", worker_retired),
                    (service, "_invoke_worker", child_result),
                ):
                    stack.enter_context(patch.object(target, name, value))
                attempt = service.run_once()
            self.assertEqual(completed, [True])
            self.assertEqual(injected, [fault])
            self.assertEqual(str(attempt.state), "retry", attempt)
            self.assertEqual(
                case.call_log.read_text().splitlines() if case.call_log.exists() else [], []
            )
            self.assertEqual(
                case._embedding_facts(attempt.job_id)[2:], (("embedding_dispatched",), 0)
            )
            case._no_embedding_replay(service)
            with case.storage.session(readonly=True) as session, session.read_snapshot():
                record = session.relevance_projections.get(attempt.job_id)
                (journal,) = session.relevance_journal.list_page(job_id=attempt.job_id)
            self.assertEqual(str(record.lifecycle_state), "outcome_unknown")
            self.assertEqual(str(journal.state), "effect_unresolved")
            self.assertTrue(journal.embedding_was_dispatched)
            self.assertEqual(str(service.run_once().state), "idle")

    def test_lost_dispatch_ack_cannot_supply_no_entry_proof(self):
        self._assert_late_archive_uncertain("dispatch")

    def test_lost_refusal_read_cleanup_cannot_supply_no_entry_proof(self):
        self._assert_late_archive_uncertain("read_cleanup")

    def test_lost_child_settlement_cannot_supply_no_entry_proof(self):
        self._assert_late_archive_uncertain("settlement")

    def test_lost_provider_retirement_cannot_supply_no_entry_proof(self):
        self._assert_late_archive_uncertain("provider_cleanup")

    def test_lost_worker_retirement_cannot_supply_no_entry_proof(self):
        self._assert_late_archive_uncertain("worker_retirement")

    def test_lost_live_handoff_keeps_restart_recovery_unknown(self):
        self._assert_late_archive_uncertain("lost_live_proof")

    def test_lost_no_entry_tombstone_ack_recovers_exact_receipt_without_replay(self):
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        with self.worker() as (case, service, message_id):
            transaction = SelectedProjectionStateController.with_transaction
            completed, lost = [], []

            def checkpoint(controller, callback):
                result = transaction(controller, callback)
                if callback.__name__ == "_dispatch":
                    self.mutate_and_prove(case, message_id, archived=True)
                    completed.append(True)
                elif type(result) is dict and result.get("operation_state") == "aborted":
                    lost.append(True)
                    raise TransactionOutcomeUnknownError("synthetic tombstone acknowledgement lost")
                return result

            with patch.object(SelectedProjectionStateController, "with_transaction", checkpoint):
                attempt = service.run_once()
            self.assertEqual((completed, lost), ([True], [True]))
            self.assertEqual(str(attempt.state), "retry")
            self.assertEqual(case._embedding_facts(attempt.job_id)[2:], (("aborted",), 0))
            with patch.object(worker_protocol, "_invoke_presealed_model_embedding") as invoke:
                recovered = service.run_once()
            invoke.assert_not_called()
            self.assertEqual(str(recovered.state), "invalidated", recovered)
            with case.storage.session(readonly=True) as session, session.read_snapshot():
                record = session.relevance_projections.get(attempt.job_id)
            self.assertEqual(record.terminal_provider_outcome, "not_committed")
            self.assertEqual(
                case.call_log.read_text().splitlines() if case.call_log.exists() else [], []
            )

    def test_archive_before_independent_confirmation_blocks_handler(self):
        from branespace.data_layer.sqlite.substrate.events.profile_preparation_changes import (
            SQLiteProfilePreparationChangeReader,
        )

        with self.worker() as (case, service, message_id):
            current = _BoundEmbeddingOperation.current_for_callback
            confirm = SQLiteProfilePreparationChangeReader.observe_phase
            active, completed, outcomes, injections = [], [], [], []

            def inspect(operation):
                active.append(True)
                try:
                    result = current(operation)
                    outcomes.append(result)
                    return result
                finally:
                    active.pop()

            def archive(reader, acquire, *, cursor=None):
                request = getattr(getattr(acquire, "__self__", None), "request", None)
                if active and not completed and getattr(request, "material", None) is not None:
                    injections.append("entered")
                    try:
                        # Confirmation deliberately forbids same-owner reentry;
                        # exercise a separately owned canonical mutation instead.
                        with ThreadPoolExecutor(max_workers=1) as executor:
                            executor.submit(
                                self.mutate_and_prove, case, message_id, archived=True
                            ).result(timeout=5)
                    except Exception as error:
                        injections.append(type(error).__name__)
                        raise
                    completed.append(True)
                return confirm(reader, acquire, cursor=cursor)

            with (
                patch.object(_BoundEmbeddingOperation, "current_for_callback", inspect),
                patch.object(SQLiteProfilePreparationChangeReader, "observe_phase", archive),
            ):
                attempt = service.run_once()
            self.assertEqual(completed, [True], injections)
            self.assertEqual(str(attempt.state), "retry", attempt)
            self.assertEqual(
                (
                    outcomes,
                    case.call_log.read_text().splitlines() if case.call_log.exists() else [],
                    case._embedding_facts(attempt.job_id),
                ),
                ([False], [], ((1, 0, 1), 1, ("embedding_dispatched",), 0)),
            )
            case._no_embedding_replay(service)

    def test_archive_after_effect_keeps_actual_terminal_and_trace_without_vectors(self):
        with self.worker() as (case, service, message_id):
            settle, completed = _BoundEmbeddingOperation.settle, []

            def archive(operation, **values):
                self.assertEqual(values["state"], "succeeded")
                self.assertEqual(case.call_log.read_text().splitlines(), ["called"])
                self.mutate_and_prove(case, message_id, archived=True)
                completed.append(True)
                return settle(operation, **values)

            with patch.object(_BoundEmbeddingOperation, "settle", archive):
                attempt = service.run_once()
            self.assertEqual(completed, [True])
            self.assertEqual(str(attempt.state), "retry", attempt)
            self.assertEqual(case.call_log.read_text().splitlines(), ["called"])
            self.assertEqual(
                case._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("embedding_dispatched",), 0)
            )
            case._no_embedding_replay(service)

    def test_healthy_and_restored_source_admit_one_call(self):
        for restore in (False, True):
            with self.subTest(restore=restore), self.worker() as (case, service, message_id):
                completed = []

                def current(restore=restore, completed=completed):
                    if restore:
                        self.mutate_and_prove(case, message_id, archived=True)
                        self.mutate_and_prove(case, message_id, archived=False)
                    completed.append(True)

                with (
                    patch.object(worker_protocol, "claim_inputs", return_value=None),
                    metadata_cases.OwnedEmbeddingMetadataCurrentnessTests.after_resolver(
                        self, case, current
                    ) as calls,
                ):
                    attempt = service.run_once()
                self.assertEqual(calls, [True])
                self.assertEqual(completed, [True])
                self.assertEqual(str(attempt.state), "applied", attempt)
                self.assertEqual(case.call_log.read_text().splitlines(), ["called"])
                self.assertEqual(
                    case._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("completed",), 1)
                )

    def test_actual_handler_entry_without_request_cannot_become_non_entry(self):
        from tests.support.models import embedding_provider

        original = embedding_provider._provider_runtime_source

        def provider(**values):
            source = original(**values)
            start = "def handle_model_embed(request, context):\n"
            self.assertEqual(source.count(start), 1)
            return source.replace(
                start,
                start
                + (
                    "    with open(CALL_LOG_PATH + '.entry', 'a', encoding='utf-8') as entered:\n"
                    "        entered.write('entered\\n')\n"
                    "    raise RuntimeError('synthetic before request')\n"
                ),
            )

        with (
            patch.object(embedding_provider, "_provider_runtime_source", provider),
            self.worker() as (case, service, message_id),
        ):
            settle, entered = _BoundEmbeddingOperation.settle, []

            def settlement(operation, **values):
                self.assertTrue(operation.entry.entered)
                self.assertFalse(operation.entry.confirmed_no_entry)
                self.assertEqual(
                    case.call_log.with_name(case.call_log.name + ".entry").read_text(), "entered\n"
                )
                self.mutate_and_prove(case, message_id, archived=True)
                entered.append(True)
                return settle(operation, **values)

            with patch.object(_BoundEmbeddingOperation, "settle", settlement):
                attempt = service.run_once()
            self.assertEqual(entered, [True])
            self.assertEqual(str(attempt.state), "retry", attempt)
            self.assertFalse(case.call_log.exists(), "Synthetic handler sent no request")
            case._no_embedding_replay(service)
            with case.storage.session(readonly=True) as session, session.read_snapshot():
                record = session.relevance_projections.get(attempt.job_id)
                (journal,) = session.relevance_journal.list_page(job_id=attempt.job_id)
            self.assertEqual(str(record.lifecycle_state), "outcome_unknown")
            self.assertEqual(str(journal.state), "effect_unresolved")

    def test_child_runtime_cleanup_cannot_release_non_entry_receipt(self):
        from pathlib import Path

        from branespace.app.services.models.embedding import bound_invocations
        from branespace.app.services.models.embedding.bound_types import (
            _NO_ENTRY_SEAL,
            _EmbeddingNoEntryProof,
        )

        retired = []

        class Runtime:
            def close(self):
                retired.append(True)
                raise RuntimeError("synthetic runtime cleanup acknowledgement lost")

        def child(**values):
            values["_own_runtime"](Runtime())
            return bound_invocations._bound_result(
                "unavailable",
                no_entry=_EmbeddingNoEntryProof(
                    "synthetic-child",
                    "sha256:" + "1" * 64,
                    object(),
                    _NO_ENTRY_SEAL,
                ),
            )

        with (
            patch.object(bound_invocations, "_invoke_current_model_embedding", child),
            self.assertRaisesRegex(RuntimeError, "synthetic runtime cleanup acknowledgement lost"),
        ):
            bound_invocations._invoke_presealed_model_embedding(
                app_home=Path("/synthetic-not-opened"),
                plugin_source_roots=(),
                child=object(),
                command_origin="local.cli",
                vault=None,
                pre_provider_revalidation=lambda: None,
            )
        self.assertEqual(retired, [True])

    def test_optional_provider_proof_is_absent_by_default(self):
        from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
            ProjectionStateTransaction,
        )

        class OrdinaryTransaction(ProjectionStateTransaction):
            pass

        self.assertIs(OrdinaryTransaction().no_entry_confirmed(), False)

    def test_malformed_fallback_eligibility_is_not_positive_non_entry_evidence(self):
        from branespace.app.services.relevance.maintenance.contracts import (
            RelevanceMaterialIneligible,
        )

        for eligibility in (None, 0, 1, "false"):
            with self.subTest(eligibility=eligibility):
                message = SimpleNamespace(eligible=eligibility)
                source = SimpleNamespace(
                    messages=SimpleNamespace(get=lambda _identity, message=message: message),
                    require_messages_material_authority=lambda *_args, **_kwargs: None,
                )
                with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable) as caught:
                    require_material_sources_current(
                        source=SimpleNamespace(source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID),
                        items=({"target": {"brane_id": "synthetic"}},),
                        tombstones=(),
                        storage=SimpleNamespace(source=source, current_operation=None),
                    )
                self.assertNotIsInstance(caught.exception, RelevanceMaterialIneligible)

    def test_generic_material_checks_eligibility_and_preserves_tombstone_cleanup(self):
        case = source_cases.SQLiteSelectedSourcesTests(
            "test_cleanup_facet_cannot_authorize_live_material_from_deleted_message"
        )
        try:
            case.setUp()
            case.arrange()
            message_id, _ = case.message(case.focus)
            self.mutate_and_prove(case, message_id, archived=True)
            item = {"target": {"brane_id": message_id}}
            with case.storage.session(readonly=True) as session:
                source = RelevanceSourceStorage(session=session)
                arguments = dict(
                    source=SimpleNamespace(source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID),
                    storage=SimpleNamespace(source=source, current_operation=None),
                )
                with source.snapshot():
                    require_material_sources_current(items=(), tombstones=(item,), **arguments)
                for tombstones in ((), (item,)):
                    with (
                        self.subTest(tombstones=bool(tombstones)),
                        source.snapshot(),
                        self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable),
                    ):
                        require_material_sources_current(
                            items=(item,), tombstones=tombstones, **arguments
                        )
            self.mutate_and_prove(case, message_id, archived=False)
            with case.storage.session(readonly=True) as session:
                source = RelevanceSourceStorage(session=session)
                with source.snapshot():
                    require_material_sources_current(
                        items=(item,),
                        tombstones=(),
                        source=SimpleNamespace(source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID),
                        storage=SimpleNamespace(source=source, current_operation=None),
                    )
        finally:
            case.doCleanups()
