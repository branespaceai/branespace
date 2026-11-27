"""Portable native commands and actual application receipt custody."""

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.relevance.maintenance.custody import (
    _ProjectionAdmissionBusy,
    advance_projection_checkpoint_fixed,
)
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionMaintenanceService,
)
from branespace.data_layer.common.relevance.commands import write
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState,
)
from branespace.kernel.ports.relevance.projection_commands import (
    ProjectionJobAcquisition,
    ProjectionReceiptSettlement,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.relevance.maintenance._fixtures import NOW, digest


def assert_fixed_receipt_cleanup_does_not_replay(case):
    service, authorization = case.start()
    native = type(case.storage)
    phase_session, apply = native.phase_session, write._apply
    pending, receipts = [], []

    def apply_receipt(session, scope, command, facts, **options):
        result = apply(session, scope, command, facts, **options)
        if type(command) is ProjectionReceiptSettlement:
            pending.append(True)
            receipts.append(command)
        return result

    @contextmanager
    def unconfirmed_receipt(provider, **options):
        with phase_session(provider, **options) as owner:
            yield owner
        if pending:
            pending.pop()
            owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

    with (
        patch.object(write, "_apply", apply_receipt),
        patch.object(native, "phase_session", unconfirmed_receipt),
    ):
        attempt = service.run_once()
    case.assertEqual(len(receipts), 1)  # Prove the fixed writer fault was exercised.
    case.assertFalse(pending)
    case.assertEqual(attempt.reason_code, "relevance.maintenance.provider_receipt_settlement_retry")
    with service._read_storage() as storage:
        record = storage.projections.get(attempt.job_id)
        case.assertIsNone(record.inflight_operation)
        case.assertGreater(record.checkpoint.indexed_through_revision, 0)
    case.finish(service, authorization)
    case.assertEqual(case.call_log.read_text().splitlines(), ["called"])


def assert_fixed_projection_commands(case):
    case.prepare()
    case.permission()
    record = case.queued()
    owner = case.owner()._storage
    command = ProjectionJobAcquisition(owner.history, owner._principal, record, case.authority, NOW)
    before = case.facts()
    callbacks = []

    class SuppliedString(str):
        def strip(self, *args):
            callbacks.append(True)
            return super().strip(*args)

    foreign = replace(command)
    object.__setattr__(foreign, "now", SuppliedString(NOW))
    with (
        patch.object(type(owner.provider), "phase_session", side_effect=AssertionError("lease")),
        case.assertRaises(ValueError),
    ):
        owner.execute_command(foreign)
    case.assertFalse(callbacks)

    read = write.read_command_facts

    def mutate_acquisition(session, *args, **kwargs):
        facts = read(session, *args, **kwargs)
        session.events.append(
            event_type="synthetic.projection.unowned",
            source="synthetic.test",
            actor_id="synthetic.operator",
            payload={"schema_version": 1},
        )
        return facts

    with (
        patch.object(write, "read_command_facts", mutate_acquisition),
        case.assertRaises(TransactionScopeError),
    ):
        owner.execute_command(command)
    case.assertEqual(case.facts(), before)

    with owner.provider.session() as session:
        store_type = type(session.relevance_projections)
        transaction_type = type(session.transactions)
    with (
        patch.object(store_type, "acquire", side_effect=RuntimeError("synthetic fixed fragment")),
        case.assertRaisesRegex(RuntimeError, "fixed fragment"),
    ):
        owner.execute_command(command)
    case.assertEqual(case.facts(), before)
    case.assertEqual(case.current(record.job_id)[1].state, JobState.QUEUED)

    transaction = transaction_type.transaction
    admission_options = []

    @contextmanager
    def capture_admission(transactions, **options):
        admission_options.append(options.copy())
        with transaction(transactions, **options) as scope:
            yield scope

    with patch.object(transaction_type, "transaction", capture_admission):
        acquired = owner.execute_command(command)
    if ".sqlite." not in transaction_type.__module__:
        case.assertIs(admission_options[0].get("defer_unstarted"), True)
    case.assertEqual(acquired.acquisition_generation, 1)
    case.assertEqual(case.current(record.job_id)[1].state, JobState.RUNNING)
    with case.assertRaises(ValueError):
        owner.execute_command(command)
    acquired = owner.execute_command(replace(command, record=acquired))
    case.assertEqual(acquired.acquisition_generation, 2)
    with owner.provider.session() as session:
        opened = case.begin(session, acquired)
    receipt = ProjectionReceiptSettlement(
        owner.history,
        owner._principal,
        opened,
        case.authority,
        opened.inflight_operation,
        1,
        RelevanceHostProjectionCoverageState.COMPLETE,
        digest("a"),
        False,
        NOW,
    )
    service = object.__new__(RelevanceHostProjectionMaintenanceService)
    service._storage, service._now = owner, lambda: NOW
    values = dict(
        record=opened,
        prepared=SimpleNamespace(maintenance_authority_scope=case.authority),
        operation=opened.inflight_operation,
        receipt=SimpleNamespace(indexed_through_revision=1, digest=digest("a")),
        recovered=False,
        effective_coverage=RelevanceHostProjectionCoverageState.COMPLETE,
    )
    with (
        patch.object(owner, "execute_command", side_effect=TransactionAdmissionBusy("unstarted")),
        case.assertRaises(_ProjectionAdmissionBusy),
    ):
        advance_projection_checkpoint_fixed(service, **values)
    with (
        patch.object(
            owner, "execute_command", side_effect=TransactionOutcomeUnknownError("unknown")
        ),
        case.assertRaises(TransactionOutcomeUnknownError),
    ):
        advance_projection_checkpoint_fixed(service, **values)
    case.permission(active=False)
    with case.assertRaises(ValueError):
        owner.execute_command(receipt)
    case.assertEqual(case.current(record.job_id)[0], opened)
    case.permission()
    settled = owner.execute_command(receipt)
    case.assertEqual(settled.checkpoint.revision, 1)
    case.assertEqual(owner.execute_command(receipt), settled)
    case.assertIsNone(settled.inflight_operation)

    native = type(owner.provider)
    phase_session = native.phase_session

    @contextmanager
    def lose_cleanup(provider, **options):
        with phase_session(provider, **options) as owner:
            yield owner
        raise RuntimeError("synthetic committed cleanup failure")

    with (
        patch.object(native, "phase_session", lose_cleanup),
        case.assertRaises(TransactionOutcomeUnknownError),
    ):
        owner.execute_command(replace(command, record=settled))
    durable = case.current(record.job_id)[0]
    case.assertEqual(durable.acquisition_generation, 3)
    final = owner.execute_command(replace(command, record=durable))
    case.assertEqual(final.acquisition_generation, 4)

    @contextmanager
    def unconfirmed_cleanup(provider, **options):
        with phase_session(provider, **options) as session_owner:
            yield session_owner
        session_owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

    with (
        patch.object(native, "phase_session", unconfirmed_cleanup),
        patch.object(write, "_apply", wraps=write._apply) as apply,
        case.assertRaises(TransactionOutcomeUnknownError),
    ):
        owner.execute_command(replace(command, record=final))
    case.assertEqual(apply.call_count, 1)
    case.assertEqual(case.current(record.job_id)[0].acquisition_generation, 5)


def assert_model_dispatch_releases_core_writer(self):
    from branespace.app.services.models.embedding import (
        bound_invocations,
        bound_storage,
        currentness,
    )
    from branespace.app.services.relevance.maintenance import worker_protocol
    from branespace.kernel.domain.models.model_embedding import (
        MODEL_EMBED_CAPABILITY_NAME,
        MODEL_EMBED_REQUIRED_RISK_CLASS,
    )
    from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService

    service, authorization = self.start()
    invoke = worker_protocol._invoke_presealed_model_embedding
    observed, shared_reads, closed_parent_reads = [], [], []
    active_parents, active_preflight, preflight_reads, attempts = [], [], [], []
    preparation_read = currentness._route_preparation_read
    read_grant = bound_storage.read_exact_embedding_grant
    operation_read = type(self.storage).projection_operation_session

    @contextmanager
    def observe_parent(provider, request, **options):
        with operation_read(provider, request, **options) as result:
            self.assertEqual(result[2].request, request)
            closed_parent_reads.append((result[0], result[2]))
            active_parents.append(result[0])
            try:
                yield result
            finally:
                self.assertIs(active_parents.pop(), result[0])

    @contextmanager
    def observe_preflight(*args, **options):
        with preparation_read(*args, **options) as session:
            active_preflight.append(session)
            try:
                yield session
            finally:
                self.assertIs(active_preflight.pop(), session)

    def observe_grant(**values):
        session = values.get("_session")
        if active_parents:
            self.assertIs(
                session,
                active_parents[-1],
                "The child must borrow the currently active parent operation observation.",
            )
        if session is not None:
            session.require_coherent_read()
            if active_parents:
                shared_reads.append(session)
            else:
                self.assertTrue(
                    active_preflight,
                    "A separate grant read must belong to an active route-preparation read.",
                )
                self.assertIs(session, active_preflight[-1])
                preflight_reads.append(session)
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
            result = invoke(**values)
        attempts.append((values.get("_operation_inputs") is not None, result is NotImplemented))
        if result is NotImplemented:
            # Only an untouched owned claim may request ordinary preparation.
            self.assertFalse(self.call_log.exists())
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    len(
                        session.events.list_events_by_type(
                            event_types=(
                                "kernel.model.embedding.started",
                                "kernel.model.embedding.completed",
                            )
                        )
                    ),
                    0,
                )
        return result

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
        patch.object(currentness, "_route_preparation_read", observe_preflight),
    ):
        self.finish(service, authorization)
    self.assertIn(
        tuple(attempts),
        (
            ((True, False),),
            ((False, False),),
            ((True, True), (False, False)),
        ),
        "At most one untouched owned claim may fall back to one ordinary preparation.",
    )
    self.assertEqual(len(observed), len(attempts))
    self.assertFalse(active_parents)
    self.assertFalse(active_preflight)
    self.assertGreaterEqual(len(shared_reads), 2)
    self.assertGreaterEqual(len(closed_parent_reads), 4)
    for session, _current in closed_parent_reads:
        with self.assertRaises(TransactionScopeError):
            session.require_coherent_read()
    for session in preflight_reads:
        with self.assertRaises(TransactionScopeError):
            session.require_coherent_read()
    self.assertLessEqual(
        resolve.call_count,
        1,
        "One child resolves at most once, or borrows its validated published binding.",
    )
    self.message(self.focus, text="Synthetic later message after the first embedding")
    self.assertEqual(service.reconcile().created, 1)
    invoke = worker_protocol._invoke_presealed_model_embedding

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
        return invoke(**values)

    with patch.object(worker_protocol, "_invoke_presealed_model_embedding", revoke_child):
        for _ in range(3):
            if str(service.run_once().state) == "retry":
                break
        else:
            self.fail("Revoked child authority was not withheld.")
    self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
