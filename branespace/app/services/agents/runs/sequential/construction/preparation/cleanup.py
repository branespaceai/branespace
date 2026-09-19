"""Interruption-resumable selected-v2 prepared-execution settlement."""

from __future__ import annotations

from contextlib import suppress
from threading import get_ident


def _require_exact_prepared_execution_memory_destination_attempt(
    destination: object,
    *,
    runtime: object,
    currentness: object,
    recall_owner: object,
    observe_owner: object,
    recall_revalidate: object,
    generation_fence: object,
    expected_token: object | None,
):
    from branespace.app.services.agents.runs.sequential.construction.memory.runtime_transfer import (
        _SequentialResponseConstructionBoundMemoryRuntimeTransfer,
    )
    from branespace.app.services.agents.runs.sequential.construction.memory.transfer_token import (
        _SequentialResponseConstructionMemoryExecutionTransferToken,
    )
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
        _SequentialResponseConstructionPreparedExecutionOwner,
    )
    from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
        SQLiteMemoryActiveGenerationFenceCustody,
    )

    if (
        type(destination) is not _SequentialResponseConstructionPreparedExecutionOwner
        or type(runtime) is not _SequentialResponseConstructionBoundMemoryRuntimeTransfer
        or type(generation_fence) is not SQLiteMemoryActiveGenerationFenceCustody
    ):
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    generation_fence._require_active()
    destination._require_thread()
    with destination._lock:
        destination._require_thread()
        if destination._state != "ready":
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        custody = destination._custody
        token = destination._memory_transfer_token
        retained_fence = destination._memory_generation_fence
    prepared = _peek_unclaimed_prepared(custody)
    if (
        type(token) is not _SequentialResponseConstructionMemoryExecutionTransferToken
        or (expected_token is not None and expected_token is not token)
        or prepared.memory_currentness is not currentness
        or prepared.memory_recall_owner is not recall_owner
        or prepared.memory_observe_owner is not observe_owner
        or prepared.memory_recall_revalidate is not recall_revalidate
        or (retained_fence is not None and retained_fence is not generation_fence)
    ):
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    with destination._lock:
        if (
            destination._state != "ready"
            or destination._custody is not custody
            or destination._memory_transfer_token is not token
            or destination._memory_generation_fence_release is not None
            or (
                destination._memory_generation_fence is not None
                and destination._memory_generation_fence is not generation_fence
            )
        ):
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        destination._memory_generation_fence = generation_fence
    return token


def _peek_unclaimed_prepared(custody: object):
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
    )
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
        _SequentialPreparedExecution,
    )

    if type(custody) is not _SequentialAgentRunExecutionCustody:
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    custody._response_construction_thread_guard.require_current()
    with custody._lock:
        custody._response_construction_thread_guard.require_current()
        if (
            get_ident() != custody._owner_thread_id
            or custody._response_construction_cleanup_delegate is not None
            or custody._claimed
            or type(custody._prepared) is not _SequentialPreparedExecution
        ):
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        return custody._prepared


def _peek_prepared(custody: object):
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
    )
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
        _SequentialPreparedExecution,
    )

    if type(custody) is not _SequentialAgentRunExecutionCustody:
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    custody._response_construction_thread_guard.require_current()
    with custody._lock:
        custody._response_construction_thread_guard.require_current()
        if get_ident() != custody._owner_thread_id:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        journal = custody._response_construction_cleanup_delegate
        if journal is None:
            prepared = custody._prepared
        elif (
            type(journal) is tuple
            and len(journal) == 3
            and journal[2]
            in {
                "detached",
                "installed",
            }
        ):
            prepared = journal[0]
        else:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        if type(prepared) is not _SequentialPreparedExecution:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        return prepared


def _require_prepared_memory_fence_release_journal(
    owner: object,
    journal: object,
) -> tuple[object, object, str]:
    from branespace.app.services.agents.runs.sequential.construction.memory.transfer_token import (
        _SequentialResponseConstructionMemoryExecutionTransferToken,
    )
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
    )
    from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
        SQLiteMemoryActiveGenerationFenceCustody,
    )

    if (
        type(journal) is not tuple
        or len(journal) != 3
        or type(journal[0]) is not SQLiteMemoryActiveGenerationFenceCustody
        or type(journal[1]) is not _SequentialResponseConstructionMemoryExecutionTransferToken
        or journal[1] is not owner._memory_transfer_token
        or journal[2] not in {"retained", "released"}
    ):
        raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
    return journal


def _claim_prepared_execution_for_foreground_run(owner: object):
    """Release one exact bound-Memory fence before foreground custody escapes."""

    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
        _SequentialResponseConstructionPreparedExecutionOwner,
    )
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
    )
    from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
        SQLiteMemoryActiveGenerationFenceCustody,
    )

    if type(owner) is not _SequentialResponseConstructionPreparedExecutionOwner:
        raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
    owner._require_thread()
    with owner._lock:
        owner._require_thread()
        state = owner._state
        custody = owner._custody
        generation_fence = owner._memory_generation_fence
        release_journal = owner._memory_generation_fence_release
        transfer_token = owner._memory_transfer_token
        if type(custody) is not _SequentialAgentRunExecutionCustody:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        if state == "running":
            if generation_fence is not None:
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            if release_journal is not None:
                retained_fence, retained_token, phase = (
                    _require_prepared_memory_fence_release_journal(owner, release_journal)
                )
                if phase != "released" or retained_token is not transfer_token:
                    raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
                del retained_fence
                owner._memory_generation_fence_release = None
            return custody
        if state != "ready":
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None

    if release_journal is None:
        prepared = _peek_unclaimed_prepared(custody)
        try:
            memory_mode = prepared.session.binding.payload["memory_mode"]
        except BaseException:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        owner._require_thread()
        with owner._lock:
            owner._require_thread()
            if (
                owner._state != "ready"
                or owner._custody is not custody
                or owner._memory_transfer_token is not transfer_token
                or owner._memory_generation_fence_release is not None
            ):
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            generation_fence = owner._memory_generation_fence
            if memory_mode == "disabled":
                if generation_fence is not None:
                    raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
                owner._state = "running"
                return custody
            if (
                memory_mode != "bound"
                or type(generation_fence) is not SQLiteMemoryActiveGenerationFenceCustody
            ):
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            release_journal = (generation_fence, transfer_token, "retained")
            owner._memory_generation_fence_release = release_journal
    else:
        retained_fence, retained_token, phase = _require_prepared_memory_fence_release_journal(
            owner, release_journal
        )
        if (
            retained_token is not transfer_token
            or (phase == "retained" and generation_fence is not retained_fence)
            or (
                phase == "released"
                and generation_fence is not None
                and generation_fence is not retained_fence
            )
        ):
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        generation_fence = retained_fence

    generation_fence._release_for_sequential_response_construction_cleanup()
    owner._require_thread()
    with owner._lock:
        owner._require_thread()
        if (
            owner._state != "ready"
            or owner._custody is not custody
            or owner._memory_transfer_token is not transfer_token
        ):
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        retained_fence, retained_token, phase = _require_prepared_memory_fence_release_journal(
            owner,
            owner._memory_generation_fence_release,
        )
        if retained_fence is not generation_fence or retained_token is not transfer_token:
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        if phase == "retained":
            if owner._memory_generation_fence is not generation_fence:
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
            owner._memory_generation_fence_release = (
                generation_fence,
                transfer_token,
                "released",
            )
        elif (
            owner._memory_generation_fence is not None
            and owner._memory_generation_fence is not generation_fence
        ):
            raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
        owner._memory_generation_fence = None
        owner._state = "running"
        owner._memory_generation_fence_release = None
        return custody


def _detach_prepared(custody: object, *, allow_detached: bool = False):
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
    )
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
        _SequentialPreparedExecution,
    )

    if type(custody) is not _SequentialAgentRunExecutionCustody:
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    custody._response_construction_thread_guard.require_current()
    with custody._lock:
        custody._response_construction_thread_guard.require_current()
        if get_ident() != custody._owner_thread_id:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        journal = custody._response_construction_cleanup_delegate
        if journal is None:
            prepared = custody._prepared
            if type(prepared) is not _SequentialPreparedExecution:
                raise RuntimeError(_CLEANUP_UNAVAILABLE)
            custody._response_construction_cleanup_delegate = (
                prepared,
                None,
                "detached",
            )
        elif (
            type(journal) is tuple
            and len(journal) == 3
            and journal[2] == "detached"
            and type(journal[0]) is _SequentialPreparedExecution
            and journal[1] is None
        ):
            prepared = journal[0]
        elif (
            allow_detached
            and type(journal) is tuple
            and journal == (None, custody._response_construction_handoff_seal, "acknowledged")
        ):
            return None
        else:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        custody._claimed = True
        custody._prepared = None
        return prepared


def _install_execution_cleanup_delegate(
    custody: object,
    *,
    prepared: object,
    cleanup: object,
) -> None:
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
        _SequentialResponseConstructionProductionCleanupCustody,
    )
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
        _SequentialPreparedExecution,
    )

    if (
        type(custody) is not _SequentialAgentRunExecutionCustody
        or type(prepared) is not _SequentialPreparedExecution
        or type(cleanup) is not _SequentialResponseConstructionProductionCleanupCustody
    ):
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    custody._response_construction_thread_guard.require_current()
    with custody._lock:
        custody._response_construction_thread_guard.require_current()
        if get_ident() != custody._owner_thread_id:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        journal = custody._response_construction_cleanup_delegate
        if journal is None:
            if custody._prepared is not prepared:
                raise RuntimeError(_CLEANUP_UNAVAILABLE)
            custody._response_construction_cleanup_delegate = (
                prepared,
                cleanup,
                "installed",
            )
        elif not (
            type(journal) is tuple
            and len(journal) == 3
            and journal[0] is prepared
            and journal[1] is cleanup
            and journal[2] == "installed"
        ):
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        custody._claimed = True
        custody._prepared = None


def _claim_execution_cleanup_delegate(custody: object, *, expected: object):
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
        _SequentialResponseConstructionProductionCleanupCustody,
    )
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
    )

    if (
        type(custody) is not _SequentialAgentRunExecutionCustody
        or type(expected) is not _SequentialResponseConstructionProductionCleanupCustody
    ):
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    custody._response_construction_thread_guard.require_current()
    with custody._lock:
        custody._response_construction_thread_guard.require_current()
        if get_ident() != custody._owner_thread_id:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        journal = custody._response_construction_cleanup_delegate
        if (
            type(journal) is tuple
            and len(journal) == 3
            and journal[1] is expected
            and journal[2] == "installed"
        ):
            custody._claimed = True
            custody._prepared = None
            custody._response_construction_cleanup_delegate = (None, expected, "claimed")
            return expected
        if journal == (None, expected, "claimed"):
            return expected
        if journal == (None, expected._transfer_seal, "acknowledged"):
            return expected
        raise RuntimeError(_CLEANUP_UNAVAILABLE)


def _acknowledge_execution_cleanup_delegate(custody: object, *, expected: object) -> None:
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
        _SequentialResponseConstructionProductionCleanupCustody,
    )
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
    )

    if (
        type(custody) is not _SequentialAgentRunExecutionCustody
        or type(expected) is not _SequentialResponseConstructionProductionCleanupCustody
    ):
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    custody._response_construction_thread_guard.require_current()
    with custody._lock:
        custody._response_construction_thread_guard.require_current()
        if get_ident() != custody._owner_thread_id:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        journal = custody._response_construction_cleanup_delegate
        acknowledged = (None, expected._transfer_seal, "acknowledged")
        if journal == acknowledged:
            return
        if journal != (None, expected, "claimed"):
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        custody._response_construction_cleanup_delegate = acknowledged


def _acknowledge_detached_prepared(custody: object) -> None:
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
    )
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
    )

    if type(custody) is not _SequentialAgentRunExecutionCustody:
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    custody._response_construction_thread_guard.require_current()
    with custody._lock:
        custody._response_construction_thread_guard.require_current()
        if get_ident() != custody._owner_thread_id:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        journal = custody._response_construction_cleanup_delegate
        acknowledged = (None, custody._response_construction_handoff_seal, "acknowledged")
        if journal == acknowledged:
            return
        if not (
            type(journal) is tuple
            and len(journal) == 3
            and journal[1] is None
            and journal[2] == "detached"
        ):
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        custody._response_construction_cleanup_delegate = acknowledged


def _installed_execution_cleanup_delegate(custody: object):
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
        _SequentialResponseConstructionProductionCleanupCustody,
    )
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
    )

    if type(custody) is not _SequentialAgentRunExecutionCustody:
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    custody._response_construction_thread_guard.require_current()
    with custody._lock:
        custody._response_construction_thread_guard.require_current()
        if get_ident() != custody._owner_thread_id:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        journal = custody._response_construction_cleanup_delegate
        if (
            type(journal) is tuple
            and len(journal) == 3
            and journal[2]
            in {
                "installed",
                "claimed",
            }
        ):
            cleanup = journal[1]
            if type(cleanup) is not _SequentialResponseConstructionProductionCleanupCustody:
                raise RuntimeError(_CLEANUP_UNAVAILABLE)
            if journal[2] == "installed":
                custody._claimed = True
                custody._prepared = None
            return cleanup
        return None


def _settle_prepared_execution_attempt(
    owner: object,
    *,
    execution: object,
    coordinator_failed: bool,
    coordinator_started: bool,
):
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
        _cleanup_from_prepared,
        _execution_settled_worker,
        _SequentialResponseConstructionPreparedExecutionOwner,
        _SequentialResponseConstructionProductionCleanupCustody,
    )

    if type(owner) is not _SequentialResponseConstructionPreparedExecutionOwner:
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    owner._require_thread()
    with owner._lock:
        owner._require_thread()
        if owner._state == "settled":
            terminal = True
            cleanup = owner._cleanup
            custody = owner._custody
            owner_state = owner._state
        else:
            terminal = False
            owner_state = owner._state
            if owner._state == "cleanup_ready":
                cleanup = owner._cleanup
                if type(cleanup) is not _SequentialResponseConstructionProductionCleanupCustody:
                    raise RuntimeError(_CLEANUP_UNAVAILABLE)
                custody = owner._custody
            elif owner._state in {"settling_clean", "running"}:
                custody = owner._custody
                cleanup = None
            else:
                raise RuntimeError(_CLEANUP_UNAVAILABLE)
        generation_fence = owner._memory_generation_fence
    if terminal:
        return _finish_settled_prepared_owner(owner, custody=custody, cleanup=cleanup)
    if type(cleanup) is _SequentialResponseConstructionProductionCleanupCustody:
        cleanup._require_thread()
        with cleanup._lock:
            cleanup_settled = cleanup._state == "settled"
        if cleanup_settled:
            if custody is not None:
                _claim_execution_cleanup_delegate(custody, expected=cleanup)
            with owner._lock:
                owner._state = "settled"
            return _finish_settled_prepared_owner(
                owner,
                custody=custody,
                cleanup=cleanup,
            )
        if custody is not None:
            _claim_execution_cleanup_delegate(custody, expected=cleanup)
        return cleanup
    if owner_state == "settling_clean":
        _detach_prepared(custody, allow_detached=True)
        with owner._lock:
            owner._state = "settled"
        return _finish_settled_prepared_owner(owner, custody=custody, cleanup=None)
    installed = _installed_execution_cleanup_delegate(custody)
    if type(installed) is _SequentialResponseConstructionProductionCleanupCustody:
        with owner._lock:
            owner._cleanup = installed
            owner._state = "cleanup_ready"
        return _settle_prepared_execution_attempt(
            owner,
            execution=None,
            coordinator_failed=True,
            coordinator_started=coordinator_started,
        )
    prepared = _peek_prepared(custody)
    clean = not coordinator_failed and _execution_settled_worker(
        prepared,
        execution=execution,
    )
    if clean:
        if generation_fence is not None:
            cleanup = _cleanup_from_prepared(
                prepared,
                memory_runtime=None,
                coordinator_started=coordinator_started,
                memory_generation_fence=generation_fence,
                memory_only=True,
            )
            _install_execution_cleanup_delegate(
                custody,
                prepared=prepared,
                cleanup=cleanup,
            )
            with owner._lock:
                owner._cleanup = cleanup
                owner._state = "cleanup_ready"
            with suppress(RuntimeError):
                cleanup._retry_cleanup()
            return _settle_prepared_execution_attempt(
                owner,
                execution=None,
                coordinator_failed=False,
                coordinator_started=coordinator_started,
            )
        with owner._lock:
            owner._state = "settling_clean"
        return _settle_prepared_execution_attempt(
            owner,
            execution=None,
            coordinator_failed=False,
            coordinator_started=coordinator_started,
        )
    cleanup = _cleanup_from_prepared(
        prepared,
        memory_runtime=None,
        coordinator_started=coordinator_started,
        memory_generation_fence=generation_fence,
    )
    _install_execution_cleanup_delegate(
        custody,
        prepared=prepared,
        cleanup=cleanup,
    )
    with owner._lock:
        owner._cleanup = cleanup
        owner._state = "cleanup_ready"
    return _settle_prepared_execution_attempt(
        owner,
        execution=None,
        coordinator_failed=True,
        coordinator_started=coordinator_started,
    )


def _settle_prepared_before_run_attempt(owner: object):
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
        _cleanup_from_prepared,
        _SequentialResponseConstructionPreparedExecutionOwner,
        _SequentialResponseConstructionProductionCleanupCustody,
    )

    if type(owner) is not _SequentialResponseConstructionPreparedExecutionOwner:
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    owner._require_thread()
    with owner._lock:
        owner._require_thread()
        if owner._state == "cleanup_ready":
            cleanup = owner._cleanup
            custody = owner._custody
        elif owner._state in {"ready", "settling_before_run"}:
            owner._state = "settling_before_run"
            cleanup = None
            custody = owner._custody
        else:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        generation_fence = owner._memory_generation_fence
        release_journal = owner._memory_generation_fence_release
        if release_journal is not None:
            retained_fence, retained_token, phase = _require_prepared_memory_fence_release_journal(
                owner, release_journal
            )
            if (
                retained_token is not owner._memory_transfer_token
                or (phase == "retained" and generation_fence is not retained_fence)
                or (
                    phase == "released"
                    and generation_fence is not None
                    and generation_fence is not retained_fence
                )
            ):
                raise RuntimeError(_CLEANUP_UNAVAILABLE) from None
    if type(cleanup) is _SequentialResponseConstructionProductionCleanupCustody:
        if custody is not None:
            _claim_execution_cleanup_delegate(custody, expected=cleanup)
        return cleanup
    installed = _installed_execution_cleanup_delegate(custody)
    if type(installed) is _SequentialResponseConstructionProductionCleanupCustody:
        with owner._lock:
            owner._cleanup = installed
            owner._state = "cleanup_ready"
        return _settle_prepared_before_run_attempt(owner)
    prepared = _peek_unclaimed_prepared(custody)
    cleanup = _cleanup_from_prepared(
        prepared,
        memory_runtime=None,
        coordinator_started=False,
        memory_generation_fence=generation_fence,
    )
    _install_execution_cleanup_delegate(
        custody,
        prepared=prepared,
        cleanup=cleanup,
    )
    with owner._lock:
        owner._cleanup = cleanup
        owner._state = "cleanup_ready"
    return _settle_prepared_before_run_attempt(owner)


def _finish_settled_prepared_owner(owner: object, *, custody: object, cleanup: object):
    from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
        _CLEANUP_UNAVAILABLE,
        _SequentialResponseConstructionPreparedExecutionOwner,
        _SequentialResponseConstructionProductionCleanupCustody,
    )
    from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
        _SequentialAgentRunExecutionCustody,
    )

    if type(owner) is not _SequentialResponseConstructionPreparedExecutionOwner:
        raise RuntimeError(_CLEANUP_UNAVAILABLE)
    if custody is not None:
        if type(custody) is not _SequentialAgentRunExecutionCustody:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        if type(cleanup) is _SequentialResponseConstructionProductionCleanupCustody:
            _claim_execution_cleanup_delegate(custody, expected=cleanup)
            _acknowledge_execution_cleanup_delegate(custody, expected=cleanup)
        elif cleanup is None:
            _detach_prepared(custody, allow_detached=True)
            _acknowledge_detached_prepared(custody)
        else:
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
    owner._require_thread()
    with owner._lock:
        owner._require_thread()
        if owner._state != "settled":
            raise RuntimeError(_CLEANUP_UNAVAILABLE)
        owner._custody = None
        owner._cleanup = None
        owner._memory_generation_fence = None
        owner._memory_generation_fence_release = None
    return None


__all__: tuple[str, ...] = ()
