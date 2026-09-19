"""Retryable cleanup for the exact selected-v2 local.http production owner."""

from __future__ import annotations

from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
    _SequentialResponseConstructionProductionCleanupCustody,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
    SequentialRunResponseConstructionSessionCleanupCustody,
    _settle_sequential_response_construction_session_cleanup,
)
from branespace.app.services.agents.runs.sequential.construction.session.failure_cleanup import (
    _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
)

from .foreground import (
    _acknowledge_local_http_foreground_cleanup,
    _close_local_http_foreground_before_run,
    _reconcile_local_http_response_construction_foreground,
)

_UNAVAILABLE = "selected v2 local.http production cleanup is unavailable."


def _settle_local_http_response_construction_executor(owner: object) -> bool:
    """Retry every retained exact owner; return true only after full scrub."""

    from .production import (
        ProductionSequentialHttpResponseConstructionExecutor,
    )

    if type(owner) is not ProductionSequentialHttpResponseConstructionExecutor:
        raise TypeError(_UNAVAILABLE) from None
    owner._thread_guard.require_current()
    _settle_pre_lifecycle_abandon(owner)
    _settle_session_cleanup(owner)
    _settle_foreground(owner)
    _settle_launch(owner)
    _settle_production_cleanup(owner)
    _settle_live(owner)
    with owner._lock:
        owner._thread_guard.require_current()
        session_unresolved = (
            owner._session_pre_lifecycle_abandon_pending
            or owner._session_initialized_pending
            or owner._session_cleanup_required_pending
            or owner._session_reconciliation_pending
            or owner._session_cleanup is not None
            or (owner._session_handoff is not None and not owner._session_cleanup_settled)
        )
        return not session_unresolved and not any(
            (
                owner._foreground,
                owner._launch,
                owner._production_cleanup,
                owner._live,
            )
        )


def _settle_local_http_response_construction_control(owner: object) -> bool:
    """Close live-control roots and scrub the internal destination after output."""

    from .production import (
        ProductionSequentialHttpResponseConstructionExecutor,
    )

    if type(owner) is not ProductionSequentialHttpResponseConstructionExecutor:
        raise TypeError(_UNAVAILABLE) from None
    _settle_control(owner)
    with owner._lock:
        owner._thread_guard.require_current()
        if owner._live_slot is not None or owner._live_hooks is not None:
            return False
        destination = owner._destination
    if destination is not None:
        destination._retire(source=owner)
        with owner._lock:
            owner._thread_guard.require_current()
            if owner._destination is destination:
                owner._destination = None
    return True


def _settle_pre_lifecycle_abandon(owner: object) -> None:
    with owner._lock:
        owner._thread_guard.require_current()
        pending = owner._session_pre_lifecycle_abandon_pending
        handoff = owner._session_handoff
    if not pending:
        return
    if type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff:
        return
    try:
        settled = handoff.settle_pre_lifecycle_abandon()
    except BaseException:
        return
    if not settled:
        return
    with owner._lock:
        owner._thread_guard.require_current()
        if owner._session_handoff is handoff:
            owner._session_handoff = None
            owner._session_approved = None
            owner._session_live_control = None
            owner._session_pre_lifecycle_abandon_pending = False


def _settle_session_cleanup(owner: object) -> None:
    with owner._lock:
        owner._thread_guard.require_current()
        cleanup = owner._session_cleanup
        handoff = owner._session_handoff
        acknowledged = owner._session_cleanup_acknowledged
    if (
        type(cleanup)
        not in {
            SequentialRunResponseConstructionSessionCleanupCustody,
            _SequentialRunResponseConstructionPreLiveSessionCleanupCustody,
        }
        or type(handoff) is not SequentialResponseConstructionSessionInitializationHandoff
    ):
        return
    if not acknowledged:
        try:
            handoff.acknowledge_cleanup_required(cleanup)
        except BaseException:
            return
        with owner._lock:
            owner._thread_guard.require_current()
            if owner._session_cleanup is cleanup and owner._session_handoff is handoff:
                owner._session_cleanup_acknowledged = True
    settled = False
    try:
        settled = _settle_sequential_response_construction_session_cleanup(cleanup)
    except BaseException:
        settled = False
    if settled:
        with owner._lock:
            if owner._session_cleanup is cleanup:
                owner._session_cleanup_settled = True
                owner._session_cleanup = None


def _settle_foreground(owner: object) -> None:
    with owner._lock:
        owner._thread_guard.require_current()
        foreground = owner._foreground
        admission = owner._foreground_admission
        launch = owner._launch
        destination = owner._destination
    if foreground is None:
        return
    if launch is not None:
        try:
            prepared = launch._prepared_execution_for_foreground_cleanup()
            state, execution = _reconcile_local_http_response_construction_foreground(
                foreground,
                prepared_owner=prepared,
                destination=destination,
                source=owner,
            )
            if state != "published":
                _acknowledge_local_http_foreground_cleanup(
                    foreground,
                    destination=destination,
                )
            cleanup = prepared._settle_after_foreground_run(
                execution=execution,
                coordinator_failed=state != "published" or execution is None,
                coordinator_started=state != "not_started",
            )
            if cleanup is None:
                launch._acknowledge_foreground_execution_settled(prepared)
            else:
                launch._retain_execution_cleanup(cleanup=cleanup, delegate=prepared)
                _retain_production_cleanup(owner, cleanup)
            with owner._lock:
                if owner._foreground is foreground:
                    owner._foreground = None
                    owner._foreground_admission = None
                    owner._execution = None
            return
        except BaseException:
            pass
    try:
        _close_local_http_foreground_before_run(
            foreground,
            destination=destination,
            admission=admission,
        )
    except BaseException:
        return
    with owner._lock:
        if owner._foreground is foreground:
            owner._foreground = None
            owner._foreground_admission = None
            owner._execution = None


def _settle_launch(owner: object) -> None:
    with owner._lock:
        owner._thread_guard.require_current()
        launch = owner._launch
        cleanup_transferred = owner._launch_cleanup_transferred
    if launch is None:
        return
    if not cleanup_transferred:
        try:
            cleanup = launch._claim_cleanup_before_execution()
            if cleanup is not None:
                _retain_production_cleanup(owner, cleanup)
                launch._acknowledge_cleanup_before_execution(cleanup)
            with owner._lock:
                if owner._launch is launch:
                    owner._launch_cleanup_transferred = True
        except BaseException:
            return
    with owner._lock:
        no_live = owner._live is None
        no_foreground = owner._foreground is None
        no_cleanup = owner._production_cleanup is None
    if no_live and no_foreground and no_cleanup:
        try:
            launch._scrub_after_execution()
        except BaseException:
            return
        with owner._lock:
            if owner._launch is launch:
                owner._launch = None
                owner._launch_cleanup_transferred = False


def _settle_production_cleanup(owner: object) -> None:
    with owner._lock:
        owner._thread_guard.require_current()
        cleanup = owner._production_cleanup
    if type(cleanup) is not _SequentialResponseConstructionProductionCleanupCustody:
        return
    try:
        cleanup._retry_cleanup()
    except BaseException:
        return
    quarantined = False
    try:
        quarantined = cleanup._requires_process_local_quarantine()
    except BaseException:
        return
    with owner._lock:
        if owner._production_cleanup is cleanup:
            owner._production_cleanup = None
            owner._resource_quarantined = owner._resource_quarantined or quarantined


def _settle_live(owner: object) -> None:
    with owner._lock:
        owner._thread_guard.require_current()
        live = owner._live
        ready = owner._foreground is None and owner._production_cleanup is None
    if live is None or not ready:
        return
    try:
        live._revoke_after_execution()
    except BaseException:
        return
    with owner._lock:
        if owner._live is live:
            owner._live = None
    _settle_launch(owner)


def _settle_control(owner: object) -> None:
    with owner._lock:
        owner._thread_guard.require_current()
        if any(
            (
                owner._session_handoff,
                owner._session_initialized_pending,
                owner._session_approved,
                owner._session_cleanup_required_pending,
                owner._session_reconciliation_pending,
                owner._session_pre_lifecycle_abandon_pending,
                owner._session_cleanup,
                owner._foreground,
                owner._launch,
                owner._production_cleanup,
                owner._live,
            )
        ):
            return
        slot = owner._live_slot
        hooks = owner._live_hooks
        settlement = owner._settlement
    if slot is not None:
        try:
            slot._close_from_owner()
        except BaseException:
            return
    if hooks is not None:
        try:
            hooks.close()
        except BaseException:
            return
    if settlement is not None:
        settlement.close_unproven()
    with owner._lock:
        if owner._live_slot is slot:
            owner._live_slot = None
        if owner._live_hooks is hooks:
            owner._live_hooks = None
        if owner._settlement is settlement:
            owner._settlement = None


def _retain_production_cleanup(owner: object, cleanup: object) -> None:
    if type(cleanup) is not _SequentialResponseConstructionProductionCleanupCustody:
        raise TypeError(_UNAVAILABLE) from None
    with owner._lock:
        owner._thread_guard.require_current()
        if owner._production_cleanup is None:
            owner._production_cleanup = cleanup
        elif owner._production_cleanup is not cleanup:
            raise RuntimeError(_UNAVAILABLE) from None


__all__: tuple[str, ...] = ()
