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
from branespace.data_layer.relevance.commands import write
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

    with (patch.object(write, "_apply", apply_receipt),
            patch.object(native, "phase_session", unconfirmed_receipt)):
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
    with (patch.object(type(owner.provider), "phase_session", side_effect=AssertionError("lease")),
            case.assertRaises(ValueError)):
        owner.execute_command(foreign)
    case.assertFalse(callbacks)

    read = write.read_command_facts
    def mutate_acquisition(session, *args, **kwargs):
        facts = read(session, *args, **kwargs)
        session.events.append(event_type="synthetic.projection.unowned", source="synthetic.test",
            actor_id="synthetic.operator", payload={"schema_version": 1})
        return facts
    with patch.object(write, "read_command_facts", mutate_acquisition), case.assertRaises(TransactionScopeError):
        owner.execute_command(command)
    case.assertEqual(case.facts(), before)

    with owner.provider.session() as session:
        store_type = type(session.relevance_projections)
        transaction_type = type(session.transactions)
    with (patch.object(store_type, "acquire", side_effect=RuntimeError("synthetic fixed fragment")),
            case.assertRaisesRegex(RuntimeError, "fixed fragment")):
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
    receipt = ProjectionReceiptSettlement(owner.history, owner._principal, opened, case.authority,
        opened.inflight_operation, 1, RelevanceHostProjectionCoverageState.COMPLETE,
        digest("a"), False, NOW)
    service = object.__new__(RelevanceHostProjectionMaintenanceService)
    service._storage, service._now = owner, lambda: NOW
    values = dict(record=opened, prepared=SimpleNamespace(maintenance_authority_scope=case.authority),
        operation=opened.inflight_operation, receipt=SimpleNamespace(indexed_through_revision=1,
            digest=digest("a")), recovered=False,
        effective_coverage=RelevanceHostProjectionCoverageState.COMPLETE)
    with (patch.object(owner, "execute_command", side_effect=TransactionAdmissionBusy("unstarted")),
            case.assertRaises(_ProjectionAdmissionBusy)):
        advance_projection_checkpoint_fixed(service, **values)
    with (patch.object(owner, "execute_command", side_effect=TransactionOutcomeUnknownError("unknown")),
            case.assertRaises(TransactionOutcomeUnknownError)):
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
    with patch.object(native, "phase_session", lose_cleanup), case.assertRaises(TransactionOutcomeUnknownError):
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
    with (patch.object(native, "phase_session", unconfirmed_cleanup),
            patch.object(write, "_apply", wraps=write._apply) as apply,
            case.assertRaises(TransactionOutcomeUnknownError)):
        owner.execute_command(replace(command, record=final))
    case.assertEqual(apply.call_count, 1)
    case.assertEqual(case.current(record.job_id)[0].acquisition_generation, 5)
