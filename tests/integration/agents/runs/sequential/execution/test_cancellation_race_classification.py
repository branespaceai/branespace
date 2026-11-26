from __future__ import annotations

import unittest
from contextlib import closing, contextmanager
from dataclasses import replace as dataclass_replace
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.lifecycle import (
    cancellation as cancellation_module,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON,
    SequentialAgentRunCancellationCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation_integrity import (
    SequentialAgentRunCancellationIntegrityFence,
)
from branespace.data_layer.sqlite.agents.delegations.store import SQLiteSequentialRunDelegationStore
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationTerminalReason,
    clear_sequential_run_delegation_active_operation,
    close_sequential_run_delegation,
    expire_sequential_run_delegation_at_access,
    reserve_sequential_run_delegation_operation,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_binding_digest,
)
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from tests.integration.agents.runs.sequential.execution.test_currentness import (
    _currentness_harness,
)

_WORKER_GENERATION_ID = "40000000-0000-4000-8000-000000000022"


class SequentialAgentCancellationRaceClassificationTests(unittest.TestCase):
    def test_prior_uncertainty_precedes_every_live_race_state(self) -> None:
        with (
            _currentness_harness() as harness,
            closing(connect_existing_database(database_path(harness.app_home))) as connection,
        ):
            active = harness.claim.delegation
            operation_id = "40000000-0000-4000-8000-000000000040"
            reserved = reserve_sequential_run_delegation_operation(
                active,
                expected_revision=active.revision,
                operation_id=operation_id,
                transitioned_at="2026-08-01T12:00:03Z",
            )
            exhausted = clear_sequential_run_delegation_active_operation(
                reserved,
                expected_revision=reserved.revision,
                operation_id=operation_id,
                transitioned_at="2026-08-01T12:00:04Z",
            )
            expired = expire_sequential_run_delegation_at_access(
                active,
                expected_revision=active.revision,
                observed_at=active.scope.expires_at,
            )
            revoked = revoke_sequential_run_delegation(
                active,
                transitioned_at="2026-08-01T12:00:03Z",
            )
            delegations = _DelegationLookup(active)
            with _coordinator(
                runtime=SQLiteRuntimeStore(connection),
                delegations=delegations,
                claim=harness.claim,
            ) as coordinator:
                for current, known_state in (
                    (active, "revision_conflict"),
                    (exhausted, "revision_conflict"),
                    (expired, "revision_conflict"),
                    (revoked, "cancellation_in_progress"),
                ):
                    delegations.current = current
                    for prior_uncertainty, effects_known, expected_state in (
                        (True, True, "outcome_unknown"),
                        (False, False, known_state),
                        (False, True, known_state),
                    ):
                        with self.subTest(
                            delegation_state=current.state.value,
                            prior_uncertainty=prior_uncertainty,
                            effects_known=effects_known,
                        ):
                            owner = _CancellationOwner(
                                host_generation_id=harness.custody.host_generation_id,
                                prior_uncertainty=prior_uncertainty,
                                effects_known=effects_known,
                            )
                            result = _begin(
                                coordinator,
                                job_id=harness.claim.job.id,
                                run_id=harness.claim.run.id,
                                delegation_id=current.delegation_id,
                                expected_revision=current.revision + 1,
                                owner=owner,
                            )
                            self.assertEqual(result.state, expected_state)
                            self.assertEqual(result.delegation_revision, current.revision)
                            self.assertEqual(owner.signal_count, 0)

    def test_live_and_terminal_classification_reject_metadata_drift(self) -> None:
        with _currentness_harness() as harness:
            active = harness.claim.delegation
            revoked = revoke_sequential_run_delegation(
                active,
                transitioned_at="2026-08-01T12:00:03Z",
            )
            closed = close_sequential_run_delegation(
                revoked,
                terminal_reason=SequentialRunDelegationTerminalReason.RUN_CANCELLED,
                transitioned_at="2026-08-01T12:00:04Z",
            )
            terminal_job = dataclass_replace(harness.claim.job, state=JobState.CANCELLED)
            terminal_run = dataclass_replace(harness.claim.run, state=RunState.CANCELLED)
            runtime = _RuntimeLookup(job=harness.claim.job, run=harness.claim.run)
            delegations = _DelegationLookup(active)
            owner = _CancellationOwner(
                host_generation_id=harness.custody.host_generation_id,
            )
            with _coordinator(
                runtime=runtime,
                delegations=delegations,
                claim=harness.claim,
            ) as coordinator:
                for delegation, job, run in (
                    (active, harness.claim.job, harness.claim.run),
                    (closed, terminal_job, terminal_run),
                ):
                    delegations.current = delegation
                    runtime.run = run
                    for metadata_field in (
                        "delegation_id",
                        "delegation_scope_digest",
                        "invocation_id",
                        "computer_policy_digest",
                    ):
                        runtime.job = _job_with_metadata_drift(
                            job,
                            metadata_field=metadata_field,
                        )
                        with self.subTest(
                            delegation_state=delegation.state.value,
                            metadata_field=metadata_field,
                        ):
                            result = _begin(
                                coordinator,
                                job_id=job.id,
                                run_id=run.id,
                                delegation_id=delegation.delegation_id,
                                expected_revision=delegation.revision + 1,
                                owner=owner,
                            )
                            self.assertEqual(result.state, "unavailable")
                            self.assertEqual(result.reason_code, "structural_invalid")
                            self.assertEqual(owner.signal_count, 0)

    def test_noncanonical_root_state_is_unavailable_without_signal(self) -> None:
        with _currentness_harness() as harness:
            active = harness.claim.delegation
            closed = close_sequential_run_delegation(
                revoke_sequential_run_delegation(
                    active,
                    transitioned_at="2026-08-01T12:00:03Z",
                ),
                terminal_reason=SequentialRunDelegationTerminalReason.RUN_CANCELLED,
                transitioned_at="2026-08-01T12:00:04Z",
            )
            runtime = _RuntimeLookup(
                job=dataclass_replace(harness.claim.job, state=JobState.COMPLETED),
                run=dataclass_replace(harness.claim.run, state=RunState.COMPLETED),
            )
            delegations = _DelegationLookup(active)
            owner = _CancellationOwner(
                host_generation_id=harness.custody.host_generation_id,
            )
            with _coordinator(
                runtime=runtime,
                delegations=delegations,
                claim=harness.claim,
            ) as coordinator:
                for delegation, job, run in (
                    (
                        active,
                        dataclass_replace(harness.claim.job, state=JobState.COMPLETED),
                        dataclass_replace(harness.claim.run, state=RunState.COMPLETED),
                    ),
                    (closed, harness.claim.job, harness.claim.run),
                ):
                    delegations.current = delegation
                    runtime.job = job
                    runtime.run = run
                    with self.subTest(delegation_state=delegation.state.value):
                        result = _begin(
                            coordinator,
                            job_id=harness.claim.job.id,
                            run_id=harness.claim.run.id,
                            delegation_id=delegation.delegation_id,
                            expected_revision=delegation.revision + 1,
                            owner=owner,
                        )
                        self.assertEqual(result.state, "unavailable")
                        self.assertEqual(result.reason_code, "structural_invalid")
                        self.assertEqual(owner.signal_count, 0)

    def test_fresh_read_failure_is_unavailable_without_signal(self) -> None:
        with _currentness_harness() as harness:
            runtime = _SecondReadFailureRuntime(
                job=harness.claim.job,
                run=harness.claim.run,
            )
            owner = _CancellationOwner(
                host_generation_id=harness.custody.host_generation_id,
            )
            with _coordinator(
                runtime=runtime,
                delegations=_DelegationLookup(harness.claim.delegation),
                claim=harness.claim,
            ) as coordinator:
                result = _begin(
                    coordinator,
                    job_id=harness.claim.job.id,
                    run_id=harness.claim.run.id,
                    delegation_id=harness.claim.delegation.delegation_id,
                    expected_revision=harness.claim.delegation.revision + 1,
                    owner=owner,
                )

            self.assertEqual(result.state, "unavailable")
            self.assertEqual(result.reason_code, SEQUENTIAL_CANCELLATION_UNAVAILABLE_REASON)
            self.assertEqual(runtime.job_reads, 2)
            self.assertEqual(owner.signal_count, 0)


class LogicalCancellationStorageTests(unittest.TestCase):
    @contextmanager
    def arrange(self):
        with _currentness_harness() as harness:
            provider = harness.claim._storage_provider
            observer = SimpleNamespace(active=0)
            original = type(provider).session

            @contextmanager
            def observe(selected, *args, **kwargs):
                observer.active += 1
                try:
                    with original(selected, *args, **kwargs) as session:
                        yield session
                finally:
                    observer.active -= 1

            with (
                closing(RunStorage(provider, harness.claim._history)) as storage,
                patch.object(type(provider), "session", observe),
            ):
                phases = []

                def fence(storage_phase):
                    storage.require_phase(storage_phase)
                    phases.append(storage_phase)
                    session = storage_phase.session
                    return SequentialAgentRunCancellationIntegrityFence(
                        transactions=session.transactions,
                        currentness=harness.custody,
                        approvals=session.sequential_computer_approvals,
                        storage_phase=storage_phase,
                    )

                coordinator = SequentialAgentRunCancellationCoordinator(
                    storage=storage, fence_for_phase=fence, terminalizer=None
                )
                test = self

                class Owner(_CancellationOwner):
                    def revoke_callbacks_for_cancellation(self, **values):
                        test.assertEqual(observer.active, 0)
                        test.assertIsNone(storage._phase)
                        super().revoke_callbacks_for_cancellation(**values)

                    def terminate_and_reap_worker(self, **values):
                        test.assertEqual(observer.active, 0)
                        test.assertIsNone(storage._phase)
                        return super().terminate_and_reap_worker(**values)

                owner = Owner(host_generation_id=harness.custody.host_generation_id)
                with (
                    patch.object(
                        cancellation_module,
                        "AgentRunSequentialWorkerBootstrapSession",
                        _WorkerSession,
                    ),
                    patch.object(
                        cancellation_module,
                        "_require_agent_run_sequential_worker_termination_evidence",
                    ),
                ):
                    yield harness, coordinator, owner, storage, observer, phases

    def begin(self, harness, coordinator, owner, *, revision_delta=0):
        return _begin(
            coordinator,
            job_id=harness.claim.job.id,
            run_id=harness.claim.run.id,
            delegation_id=harness.claim.delegation.delegation_id,
            expected_revision=harness.claim.delegation.revision + revision_delta,
            owner=owner,
        )

    def test_revocation_and_readback_release_before_worker_signals(self):
        with self.arrange() as values:
            harness, coordinator, owner, storage, provider, phases = values
            result = self.begin(harness, coordinator, owner)
            self.assertEqual(result.state, "revoked")
            self.assertEqual(owner.signal_count, 2)
            self.assertIsNotNone(result.revocation_custody)
            self.assertEqual(provider.active, 0)
            self.assertIsNone(storage._phase)
            self.assertEqual(len(phases), 1)
            self.assertFalse(phases[0]._active)

    def test_revision_loser_classifies_in_fresh_read_without_worker_signal(self):
        with self.arrange() as values:
            harness, coordinator, owner, storage, provider, _ = values
            result = self.begin(harness, coordinator, owner, revision_delta=1)
            self.assertEqual(result.state, "revision_conflict")
            self.assertEqual(owner.signal_count, 0)
            self.assertEqual(provider.active, 0)
            self.assertIsNone(storage._phase)

    def test_committed_revocation_with_failed_readback_is_unknown_without_signal(self):
        original = RunStorage.read

        @contextmanager
        def failed_read(owner, operation):
            if operation == "cancellation.readback":
                raise RuntimeError("synthetic readback failure")
            with original(owner, operation) as phase:
                yield phase

        with self.arrange() as values:
            harness, coordinator, owner, storage, provider, _ = values
            with patch.object(RunStorage, "read", failed_read):
                result = self.begin(harness, coordinator, owner)
            self.assertEqual(result.state, "outcome_unknown")
            self.assertEqual(owner.signal_count, 0)
            self.assertEqual(provider.active, 0)
            with storage.read("test.inspect") as phase:
                current = phase.session.sequential_delegations.get(
                    harness.claim.delegation.delegation_id
                )
            self.assertEqual(current.state.value, "revoked")


@contextmanager
def _coordinator(*, runtime, delegations, claim):
    with (
        closing(RunStorage(claim._storage_provider, claim._history)) as storage,
        patch.object(
            cancellation_module,
            "AgentRunSequentialWorkerBootstrapSession",
            _WorkerSession,
        ),
        patch.object(SQLiteRuntimeStore, "get_job", side_effect=runtime.get_job),
        patch.object(SQLiteRuntimeStore, "get_run", side_effect=runtime.get_run),
        patch.object(
            SQLiteRuntimeStore, "list_moves_for_run", side_effect=runtime.list_moves_for_run
        ),
        patch.object(SQLiteSequentialRunDelegationStore, "get", side_effect=delegations.get),
        patch.object(
            SQLiteSequentialRunDelegationStore,
            "compare_and_set",
            side_effect=delegations.compare_and_set,
        ),
    ):
        yield SequentialAgentRunCancellationCoordinator(
            storage=storage,
            fence_for_phase=lambda phase: _NoMutationFence(),
            terminalizer=None,
        )


def _begin(
    coordinator: SequentialAgentRunCancellationCoordinator,
    *,
    job_id: str,
    run_id: str,
    delegation_id: str,
    expected_revision: int,
    owner,
):
    return coordinator.begin_cancellation(
        job_id=job_id,
        run_id=run_id,
        delegation_id=delegation_id,
        expected_delegation_revision=expected_revision,
        owner=owner,
        reason_code="operator_cancelled",
        revoked_at="2026-08-01T12:00:05Z",
        closed_at="2026-08-01T12:00:06Z",
    )


def _job_with_metadata_drift(job, *, metadata_field: str):
    metadata = dict(job.payload)
    if metadata_field == "delegation_id":
        metadata[metadata_field] = "40000000-0000-4000-8000-000000000099"
    elif metadata_field == "delegation_scope_digest":
        metadata[metadata_field] = "sha256:" + ("f" * 64)
    elif metadata_field == "invocation_id":
        metadata[metadata_field] = "40000000-0000-4000-8000-000000000098"
    elif metadata_field == "computer_policy_digest":
        binding = dict(metadata["binding"])
        computer = dict(binding["computer_binding"])
        policy_digest = "sha256:" + ("e" * 64)
        if computer["policy_digest"] == policy_digest:
            policy_digest = "sha256:" + ("d" * 64)
        computer["policy_digest"] = policy_digest
        binding["computer_binding"] = computer
        metadata["binding"] = binding
        metadata["binding_digest"] = sequential_agent_run_binding_digest(binding)
    else:
        raise AssertionError("unsupported test metadata drift")
    return dataclass_replace(job, payload=metadata)


class _WorkerSession:
    worker_generation_id = _WORKER_GENERATION_ID


class _DelegationLookup:
    def __init__(self, current) -> None:
        self.current = current

    def get(self, delegation_id: str):
        return self.current if self.current.delegation_id == delegation_id else None

    def compare_and_set(self, **_values: object) -> None:
        raise AssertionError("race classification must not mutate the delegation")


class _RuntimeLookup:
    def __init__(self, *, job, run) -> None:
        self.job = job
        self.run = run

    def get_job(self, job_id: str):
        return self.job if self.job.id == job_id else None

    def get_run(self, run_id: str):
        return self.run if self.run.id == run_id else None

    def list_moves_for_run(self, run_id: str):
        return () if self.run.id == run_id else ()


class _SecondReadFailureRuntime(_RuntimeLookup):
    def __init__(self, *, job, run) -> None:
        super().__init__(job=job, run=run)
        self.job_reads = 0

    def get_job(self, job_id: str):
        self.job_reads += 1
        if self.job_reads == 2:
            raise RuntimeError("fresh classification read failed")
        return super().get_job(job_id)


class _NoMutationFence:
    def require_cancellation_current_in_transaction(self, **_values: object) -> None:
        raise AssertionError("race classification must not reach the cancellation fence")

    def invalidate_pending_computer_approval_in_transaction(
        self,
        **_values: object,
    ) -> None:
        raise AssertionError("race classification must not mutate an approval")


class _CancellationOwner:
    def __init__(
        self,
        *,
        host_generation_id: str,
        prior_uncertainty: bool = False,
        effects_known: bool = True,
    ) -> None:
        self.host_generation_id = host_generation_id
        self.worker_session = _WorkerSession()
        self.signal_count = 0
        self.prior_uncertainty = prior_uncertainty
        self.effects_known = effects_known

    @contextmanager
    def cancellation_delivery_window(self):
        yield None

    def freeze(self) -> object:
        return object()

    def revoke_callbacks_for_cancellation(
        self,
        *,
        active_computer_operation_id: str | None = None,
    ) -> None:
        del active_computer_operation_id
        self.signal_count += 1

    def terminate_and_reap_worker(self, *, reason_code: str) -> object:
        del reason_code
        self.signal_count += 1
        return object()

    def cancellation_freeze_proof(self) -> None:
        return None

    def prior_effect_or_commit_uncertainty_recorded(self) -> bool:
        return self.prior_uncertainty

    def relevant_effect_outcomes_are_known(self) -> bool:
        return self.effects_known


if __name__ == "__main__":
    unittest.main()
