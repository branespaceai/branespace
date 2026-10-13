from __future__ import annotations

import time
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import UUID

from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
    PhysicalResourceGateAcquireState,
)
from branespace.app.services.computer_executions.direct import commands, lifecycle
from branespace.app.services.computer_executions.direct.dtos import (
    ExecuteSupervisedComputerCommand,
    PrepareSupervisedComputerCommand,
)
from branespace.app.services.computer_executions.persistence.operations import (
    ComputerChallengePreparationPersistenceResult,
    ComputerChallengePreparationReceipt,
    ComputerExecutionDuplicateClassification,
    ComputerExecutionT1PersistenceState,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeInvalidationCode,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationState,
)
from tests.support.computer.service.fixtures import (
    AUTHORITY_ID,
    CHALLENGE_ID,
    NOW,
    OPERATION_ID,
    PROVIDER_EXCEPTION_MARKER,
    QUARANTINING_OPERATION_ID,
    _Fixture,
    _prepare_command,
)


class _HttpLease:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.close_error: BaseException | None = None
        self.closed = False

    def close(self) -> None:
        self.events.append("http.close")
        if self.close_error is not None:
            raise self.close_error
        self.closed = True


class _PhysicalHandoff:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.close_error: BaseException | None = None
        self.claim_error: BaseException | None = None
        self.quarantine_error: BaseException | None = None
        self.abandon_error: BaseException | None = None
        self.published = False
        self.claimed = False
        self.closed = False
        self.quarantined = False

    def claim(self) -> None:
        self.events.append("physical.claim")
        if self.claim_error is not None:
            raise self.claim_error
        if not self.published:
            raise RuntimeError("physical handoff not published")
        self.claimed = True

    def quarantine_post_t1(self) -> None:
        self.events.append("physical.quarantine")
        if self.quarantine_error is not None:
            raise self.quarantine_error
        if not self.claimed:
            raise RuntimeError("physical handoff not claimed")
        self.quarantined = True

    def close_proven_pre_t1(self) -> None:
        self.events.append("physical.close_pre_t1")
        if self.close_error is not None:
            raise self.close_error
        self.closed = True

    def close_after_confirmed_t2(self) -> None:
        self.events.append("physical.close_confirmed_t2")
        if self.close_error is not None:
            raise self.close_error
        if not self.claimed:
            raise RuntimeError("physical handoff not claimed")
        self.closed = True

    def abandon_post_t1(self) -> None:
        self.events.append("physical.abandon")
        if self.abandon_error is not None:
            raise self.abandon_error
        if not self.quarantined:
            raise RuntimeError("physical handoff not quarantined")
        self.closed = True


class _ShutdownFinalizer:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def close_http_idempotency(self, lease: _HttpLease) -> None:
        self.events.append("shutdown.http.close")
        if lease.close_error is not None:
            raise lease.close_error
        lease.closed = True

    def close_physical_proven_pre_t1(self, handoff: _PhysicalHandoff) -> None:
        self.events.append("shutdown.physical.close_pre_t1")
        if handoff.close_error is not None:
            raise handoff.close_error
        handoff.closed = True

    def close_physical_after_confirmed_t2(self, handoff: _PhysicalHandoff) -> None:
        self.events.append("shutdown.physical.close_confirmed_t2")
        if handoff.close_error is not None:
            raise handoff.close_error
        handoff.closed = True

    def quarantine_physical_post_t1(self, handoff: _PhysicalHandoff) -> None:
        self.events.append("shutdown.physical.quarantine")
        if handoff.quarantine_error is not None:
            raise handoff.quarantine_error
        handoff.quarantined = True

    def abandon_physical_post_t1(self, handoff: _PhysicalHandoff) -> None:
        self.events.append("shutdown.physical.abandon")
        if handoff.abandon_error is not None:
            raise handoff.abandon_error
        if not handoff.quarantined:
            raise RuntimeError("physical handoff not quarantined")
        handoff.closed = True


class _Gates:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.http_lease = _HttpLease(events)
        self.physical_handoff: _PhysicalHandoff | None = None
        self.physical_state = PhysicalResourceGateAcquireState.ACQUIRED
        self.quarantining_operation_id: str | None = QUARANTINING_OPERATION_ID
        self.shutdown_finalizer = _ShutdownFinalizer(events)
        self.finish_timeouts: list[float] = []
        self.shutdown_result = ComputerExecutionProcessGateShutdownResult(
            state=ComputerExecutionProcessGateShutdownState.COMPLETE,
            active_http_leases=0,
            active_physical_leases=0,
            newly_quarantined_physical_resources=0,
        )

    def acquire_http_idempotency(self, **kwargs: object) -> _HttpLease:
        del kwargs
        self.events.append("http.acquire")
        return self.http_lease

    def try_acquire_physical_resource(self, **kwargs: object) -> Any:
        self.events.append("physical.acquire")
        self.last_physical_kwargs = kwargs
        handoff = kwargs["handoff"]
        assert isinstance(handoff, _PhysicalHandoff)
        self.physical_handoff = handoff
        handoff.published = self.physical_state is PhysicalResourceGateAcquireState.ACQUIRED
        return SimpleNamespace(state=self.physical_state)

    def quarantined_operation_id(self, **kwargs: object) -> str | None:
        del kwargs
        self.events.append("physical.quarantine_lookup")
        return self.quarantining_operation_id

    def begin_shutdown(self) -> _ShutdownFinalizer:
        self.events.append("gates.begin_shutdown")
        return self.shutdown_finalizer

    def finish_shutdown(self, **kwargs: object) -> ComputerExecutionProcessGateShutdownResult:
        self.events.append("gates.finish_shutdown")
        self.finish_timeouts.append(float(kwargs["timeout_seconds"]))
        return self.shutdown_result


class _RaiseAfterPhysicalAcquire:
    def __init__(self, gates: ComputerExecutionProcessGates) -> None:
        self._gates = gates

    def try_acquire_physical_resource(self, **kwargs: object) -> Any:
        self._gates.try_acquire_physical_resource(**kwargs)
        raise KeyboardInterrupt()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._gates, name)


class _Handoff:
    def __init__(self, events: list[str], response: object) -> None:
        self.events = events
        self.response = response
        self.invoke_error: BaseException | None = None
        self.claim_error: BaseException | None = None
        self.close_error: BaseException | None = None
        self.close_errors: list[BaseException] = []
        self.published = False
        self.invoke_count = 0

    def close_proven_pre_t1(self) -> None:
        self.events.append("handoff.close_pre_t1")
        if self.close_errors:
            raise self.close_errors.pop(0)
        if self.close_error is not None:
            raise self.close_error

    def claim(self) -> None:
        self.events.append("handoff.claim")
        if self.claim_error is not None:
            raise self.claim_error
        if not self.published:
            raise RuntimeError("handoff not published")

    def invoke(self, **kwargs: object) -> object:
        self.events.append("handoff.invoke")
        self.last_invoke_kwargs = kwargs
        self.invoke_count += 1
        if self.invoke_error is not None:
            raise self.invoke_error
        return self.response


class _Catalog:
    def __init__(
        self,
        events: list[str],
        preparation: object,
    ) -> None:
        self.events = events
        self.preparation = preparation
        self.prepare_error: BaseException | None = None
        self.freeze_error: BaseException | None = None
        self.retain_error: BaseException | None = None
        self.retain_delay_seconds = 0.0
        self.prepare_snapshots: list[tuple[str, ...]] = []
        self.challenge_prepare_snapshots: list[tuple[str, ...]] = []
        self.freeze_snapshots: list[tuple[str, ...]] = []
        self.revoked_challenge_preparations: list[object] = []

    def prepare_resource(self, **kwargs: object) -> object:
        self.events.append("catalog.prepare")
        self.prepare_snapshots.append(
            tuple(kwargs["durable_quarantined_physical_resource_lock_ids"])
        )
        if self.prepare_error is not None:
            raise self.prepare_error
        return self.preparation

    def prepare_resource_for_challenge(self, **kwargs: object) -> object:
        self.events.append("catalog.prepare_challenge")
        self.challenge_prepare_snapshots.append(
            tuple(kwargs["durable_quarantined_physical_resource_lock_ids"])
        )
        self.last_challenge_resource_reference = kwargs["resource_reference"]
        if self.prepare_error is not None:
            raise self.prepare_error
        return self.preparation

    def freeze_prepared_resource(self, **kwargs: object) -> None:
        self.events.append("catalog.freeze")
        self.freeze_snapshots.append(
            tuple(kwargs["durable_quarantined_physical_resource_lock_ids"])
        )
        if self.freeze_error is not None:
            raise self.freeze_error
        handoff = kwargs["handoff"]
        handoff.published = True

    def revoke_prepared_resource_for_challenge(self, preparation: object) -> None:
        self.revoked_challenge_preparations.append(preparation)

    def retain_process_local_quarantine(self, preparation: object) -> None:
        del preparation
        self.events.append("catalog.retain_quarantine")
        if self.retain_delay_seconds:
            time.sleep(self.retain_delay_seconds)
        if self.retain_error is not None:
            raise self.retain_error


class _Harness:
    def __init__(self, fixture: _Fixture) -> None:
        self.fixture = fixture
        self.events: list[str] = []
        self.gates = _Gates(self.events)
        self.catalog = _Catalog(self.events, fixture.preparation)
        self.physical_handoff = _PhysicalHandoff(self.events)
        self.handoff = _Handoff(self.events, fixture.response)
        self.read_challenge: ComputerSupervisedChallenge | None = fixture.approved_challenge
        self.accessed_challenge: ComputerSupervisedChallenge | None = fixture.approved_challenge
        self.duplicate_classifications: list[object] = [
            self._duplicate(ComputerExecutionDuplicateClassification.ABSENT),
            self._duplicate(ComputerExecutionDuplicateClassification.ABSENT),
        ]
        self.quarantine_snapshots: list[tuple[str, ...]] = [(), ()]
        self.quarantining_operation: object | None = SimpleNamespace(
            operation_id=QUARANTINING_OPERATION_ID
        )
        self.t1_result: object = SimpleNamespace(
            state=ComputerExecutionT1PersistenceState.WRITTEN,
            receipt=object(),
            idempotency_record=None,
        )
        self.confirm_t1_result: object = object()
        self.t2_receipt: object = object()
        self.confirm_t2_result: object = object()
        self.persist_t1_error: BaseException | None = None
        self.confirm_t1_error: BaseException | None = None
        self.persist_t2_error: BaseException | None = None
        self.confirm_t2_error: BaseException | None = None
        self.clock_error_after_calls: int | None = None
        self.clock_calls = 0
        self.monotonic_error: BaseException | None = None
        self.persist_t2_calls = 0
        self.invalidate_codes: list[ComputerSupervisedChallengeInvalidationCode] = []
        self.last_persist_t1: dict[str, object] | None = None
        self.last_persist_t2: dict[str, object] | None = None
        self.last_service: commands.DirectSupervisedComputerExecutionService | None = None

    @staticmethod
    def _duplicate(
        classification: ComputerExecutionDuplicateClassification,
    ) -> object:
        inspection = (
            None
            if classification
            in {
                ComputerExecutionDuplicateClassification.ABSENT,
                ComputerExecutionDuplicateClassification.CONFLICT,
            }
            else SimpleNamespace(operation=SimpleNamespace(operation_id=QUARANTINING_OPERATION_ID))
        )
        return SimpleNamespace(
            classification=classification,
            inspection=inspection,
        )

    def utc_clock(self) -> datetime:
        self.clock_calls += 1
        if (
            self.clock_error_after_calls is not None
            and self.clock_calls > self.clock_error_after_calls
        ):
            raise RuntimeError(PROVIDER_EXCEPTION_MARKER)
        return NOW

    def monotonic_ns(self) -> int:
        self.events.append("clock.monotonic")
        if self.monotonic_error is not None:
            raise self.monotonic_error
        return 1_000

    @contextmanager
    def installed(self, *, fake_physical_handoff: bool = True) -> Any:
        def read(**kwargs: object) -> object:
            del kwargs
            self.events.append("persistence.read_challenge")
            return self.read_challenge

        def classify(**kwargs: object) -> object:
            del kwargs
            self.events.append("persistence.classify")
            return self.duplicate_classifications.pop(0)

        def access(**kwargs: object) -> object:
            del kwargs
            self.events.append("persistence.access_challenge")
            return self.accessed_challenge

        def durable_snapshot(**kwargs: object) -> tuple[str, ...]:
            del kwargs
            self.events.append("query.quarantine_snapshot")
            return self.quarantine_snapshots.pop(0)

        def quarantine_operation(**kwargs: object) -> object:
            del kwargs
            self.events.append("query.quarantine_operation")
            return self.quarantining_operation

        def invalidate(**kwargs: object) -> object:
            self.events.append("persistence.invalidate")
            self.invalidate_codes.append(kwargs["invalidation_code"])
            return replace(
                kwargs["expected"],
                state=kwargs["expected"].state,
            )

        def snapshot_preparation(preparation: object) -> object:
            if preparation is not self.fixture.preparation:
                raise RuntimeError("unexpected preparation")
            return SimpleNamespace(
                binding=self.fixture.binding,
                policy=self.fixture.policy,
                limits=self.fixture.limits,
                resource_reference=self.fixture.binding.resource_reference,
                physical_resource_lock_id=(self.fixture.binding.physical_resource_lock_id),
            )

        def t1(**kwargs: object) -> object:
            self.events.append("persistence.t1")
            self.last_persist_t1 = kwargs
            if self.persist_t1_error is not None:
                raise self.persist_t1_error
            return self.t1_result

        def t1_confirm(**kwargs: object) -> object:
            del kwargs
            self.events.append("persistence.confirm_t1")
            if self.confirm_t1_error is not None:
                raise self.confirm_t1_error
            return self.confirm_t1_result

        def t2(**kwargs: object) -> object:
            self.events.append("persistence.t2")
            self.persist_t2_calls += 1
            self.last_persist_t2 = kwargs
            if self.persist_t2_error is not None:
                raise self.persist_t2_error
            return self.t2_receipt

        def t2_confirm(**kwargs: object) -> object:
            del kwargs
            self.events.append("persistence.confirm_t2")
            if self.confirm_t2_error is not None:
                raise self.confirm_t2_error
            return self.confirm_t2_result

        with ExitStack() as stack:
            replacements = {
                "read_durable_challenge": read,
                "classify_http_duplicate": classify,
                "access_durable_challenge": access,
                "durable_quarantined_computer_resource_lock_ids": durable_snapshot,
                "get_quarantining_computer_execution_for_physical_resource": (quarantine_operation),
                "invalidate_approved_challenge": invalidate,
                "snapshot_prepared_computer_resource": snapshot_preparation,
                "persist_t1": t1,
                "confirm_t1": t1_confirm,
                "persist_t2": t2,
                "confirm_t2": t2_confirm,
                "ComputerResourceOperationHandoff": lambda: self.handoff,
            }
            if fake_physical_handoff:
                replacements["PhysicalResourceGateOperationHandoff"] = lambda: self.physical_handoff
            for name, replacement in replacements.items():
                stack.enter_context(patch.object(lifecycle, name, replacement))
            yield

    def service(
        self,
        *,
        process_gates: Any | None = None,
    ) -> commands.DirectSupervisedComputerExecutionService:
        identities = iter((UUID(OPERATION_ID), UUID(AUTHORITY_ID)))
        service = commands.DirectSupervisedComputerExecutionService(
            storage_provider=SQLiteConversationStorageProvider(
                database_path(Path("/tmp/brane-direct-service"))
            ),
            app_home=Path("/tmp/brane-direct-service"),
            catalog=self.catalog,
            process_gates=self.gates if process_gates is None else process_gates,
            utc_clock=self.utc_clock,
            monotonic_ns=self.monotonic_ns,
            uuid_factory=lambda: next(identities),
        )
        self.last_service = service
        return service

    def execute(
        self,
        command: ExecuteSupervisedComputerCommand | None = None,
    ) -> Any:
        with self.installed():
            return self.service().execute_supervised(command or self.fixture.command)


class _PreparationHarness:
    def __init__(self, fixture: _Fixture) -> None:
        self.fixture = fixture
        self.events: list[str] = []
        self.catalog = _Catalog(self.events, fixture.preparation)
        self.gates = _Gates(self.events)
        self.quarantine_snapshot: tuple[str, ...] = ()
        self.query_error: BaseException | None = None
        self.snapshot_error: BaseException | None = None
        self.limits_error: BaseException | None = None
        self.persistence_error: BaseException | None = None
        self.persistence_state = ComputerChallengePreparationState.PREPARED
        self.entropy_value: object = bytes(range(32))
        self.snapshot_resource_reference = fixture.binding.resource_reference
        self.last_persistence_kwargs: dict[str, object] | None = None
        self.clock_calls = 0
        self.uuid_calls = 0
        self.entropy_calls = 0

    def utc_clock(self) -> datetime:
        self.events.append("clock.utc")
        self.clock_calls += 1
        return NOW

    def uuid_factory(self) -> UUID:
        self.events.append("identity.uuid")
        self.uuid_calls += 1
        return UUID(CHALLENGE_ID)

    def challenge_token_entropy(self) -> bytes:
        self.events.append("entropy.token")
        self.entropy_calls += 1
        return self.entropy_value  # type: ignore[return-value]

    @contextmanager
    def installed(self) -> Any:
        real_parser = commands.parse_computer_execution_prepare_request
        real_limits_validator = commands.revalidate_computer_execution_request_against_limits

        def quarantine_snapshot(**kwargs: object) -> tuple[str, ...]:
            del kwargs
            self.events.append("query.quarantine_snapshot")
            if self.query_error is not None:
                raise self.query_error
            return self.quarantine_snapshot

        def snapshot(preparation: object) -> object:
            self.events.append("resource.snapshot")
            if self.snapshot_error is not None:
                raise self.snapshot_error
            if preparation is not self.fixture.preparation:
                raise RuntimeError("unexpected preparation")
            return SimpleNamespace(
                binding=self.fixture.binding,
                policy=self.fixture.policy,
                limits=self.fixture.limits,
                resource_reference=self.snapshot_resource_reference,
                physical_resource_lock_id=(self.fixture.binding.physical_resource_lock_id),
            )

        def parse(value: object, *, contract_id: str) -> object:
            self.events.append("request.parse")
            return real_parser(value, contract_id=contract_id)

        def validate(request: object, *, limits: object) -> object:
            self.events.append("request.validate_limits")
            if self.limits_error is not None:
                raise self.limits_error
            return real_limits_validator(request, limits=limits)

        def persist(**kwargs: object) -> object:
            self.events.append("persistence.prepare")
            self.last_persistence_kwargs = kwargs
            if self.persistence_error is not None:
                raise self.persistence_error
            challenge = kwargs["challenge"]
            assert isinstance(challenge, ComputerSupervisedChallenge)
            receipt = (
                ComputerChallengePreparationReceipt(challenge=challenge)
                if self.persistence_state is ComputerChallengePreparationState.PREPARED
                else None
            )
            return ComputerChallengePreparationPersistenceResult(
                state=self.persistence_state,
                receipt=receipt,
            )

        replacements = {
            "durable_quarantined_computer_resource_lock_ids": quarantine_snapshot,
            "snapshot_prepared_computer_resource": snapshot,
            "parse_computer_execution_prepare_request": parse,
            "revalidate_computer_execution_request_against_limits": validate,
            "prepare_durable_challenge": persist,
            "reconcile_live_computer_challenge_owner": lambda **_kwargs: None,
            "register_direct_live_computer_challenge_owner": lambda **_kwargs: None,
        }
        with ExitStack() as stack:
            for name, replacement in replacements.items():
                stack.enter_context(patch.object(commands, name, replacement))
            yield

    def service(self) -> commands.DirectSupervisedComputerExecutionService:
        return commands.DirectSupervisedComputerExecutionService(
            storage_provider=SQLiteConversationStorageProvider(
                database_path(Path("/tmp/brane-direct-prepare-service"))
            ),
            app_home=Path("/tmp/brane-direct-prepare-service"),
            catalog=self.catalog,
            process_gates=self.gates,
            utc_clock=self.utc_clock,
            monotonic_ns=lambda: 1_000,
            uuid_factory=self.uuid_factory,
            challenge_token_entropy=self.challenge_token_entropy,
        )

    def prepare(
        self,
        command: PrepareSupervisedComputerCommand | None = None,
    ) -> Any:
        with self.installed():
            return self.service().prepare_supervised(command or _prepare_command(self.fixture))
