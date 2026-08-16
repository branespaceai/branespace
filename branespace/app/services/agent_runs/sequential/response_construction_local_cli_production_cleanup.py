"""Retryable local.cli cleanup retained by one selected-v2 result root."""

from __future__ import annotations

from typing import NoReturn

from branespace.app.services.agent_runs.sequential.foreground_execution import (
    _SequentialAgentForegroundExecutionOwner,
)
from branespace.app.services.agent_runs.sequential.response_construction_consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_cleanup import (
    _SequentialResponseConstructionProductionCleanupCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_launch_owner import (
    _SequentialResponseConstructionProductionLaunchOwner,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)

_CLEANUP_GUARD = object()
_UNAVAILABLE = "selected v2 local.cli sequential production execution is unavailable."


class _LocalCliSequentialResponseConstructionProductionCleanupCustody:
    """Retry unresolved local cleanup before the CLI may emit one result."""

    __slots__ = (
        "_foreground",
        "_launch",
        "_live",
        "_lock",
        "_production",
        "_resource_quarantined",
        "_source",
        "_terminal",
        "_thread_guard",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        live: SequentialRunResponseConstructionConsumedLiveCustody | None,
        production: _SequentialResponseConstructionProductionCleanupCustody | None,
        foreground: _SequentialAgentForegroundExecutionOwner | None,
        launch: _SequentialResponseConstructionProductionLaunchOwner | None,
        source: object,
        terminal: object,
    ) -> None:
        from branespace.app.services.agent_runs.sequential.response_construction_local_cli_production_result import (
            _LocalCliSequentialResponseConstructionProductionResultHandoff,
        )
        from branespace.app.services.agent_runs.sequential.response_construction_production_execution import (
            LocalCliSequentialResponseConstructionProductionExecutionOwner,
        )

        if (
            _guard is not _CLEANUP_GUARD
            or (
                live is not None
                and type(live) is not SequentialRunResponseConstructionConsumedLiveCustody
            )
            or (
                production is not None
                and type(production) is not _SequentialResponseConstructionProductionCleanupCustody
            )
            or (
                foreground is not None
                and type(foreground) is not _SequentialAgentForegroundExecutionOwner
            )
            or (
                launch is not None
                and type(launch) is not _SequentialResponseConstructionProductionLaunchOwner
            )
            or type(source) is not LocalCliSequentialResponseConstructionProductionExecutionOwner
            or type(terminal) is not _LocalCliSequentialResponseConstructionProductionResultHandoff
            or not any((live, production, foreground, launch))
        ):
            del _guard, live, production, foreground, launch, source, terminal
            raise TypeError(_UNAVAILABLE) from None
        terminal._require_cleanup_context(source=source, foreground=foreground)
        if source._launch_destination is not launch:
            raise RuntimeError(_UNAVAILABLE) from None
        self._live = live
        self._production = production
        self._resource_quarantined = False
        self._foreground = foreground
        self._launch = launch
        self._source = source
        self._terminal = terminal
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=False,
        )

    def _attempt_before_runtime_fence(self) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            production = self._production
            foreground = self._foreground
            live = self._live
            launch = self._launch
            source = self._source
            terminal = self._terminal
        if foreground is not None and launch is not None:
            try:
                prepared = launch._prepared_execution_for_foreground_cleanup()
                foreground_state, foreground_execution = (
                    foreground._reconcile_response_construction_cleanup(
                        prepared_owner=prepared,
                        destination=terminal,
                        source=source,
                    )
                )
                if foreground_state != "published":
                    foreground._acknowledge_response_construction_cleanup(
                        destination=terminal,
                    )
                reconciled_cleanup = prepared._settle_after_foreground_run(
                    execution=foreground_execution,
                    coordinator_failed=(
                        foreground_state != "published" or foreground_execution is None
                    ),
                    coordinator_started=foreground_state != "not_started",
                )
                if reconciled_cleanup is not None:
                    launch._retain_execution_cleanup(
                        cleanup=reconciled_cleanup,
                        delegate=prepared,
                    )
                    with self._lock:
                        if self._production is None:
                            self._production = reconciled_cleanup
                            production = reconciled_cleanup
                        elif self._production is not reconciled_cleanup:
                            raise RuntimeError(_UNAVAILABLE)
                else:
                    launch._acknowledge_foreground_execution_settled(prepared)
                with self._lock:
                    if self._foreground is foreground:
                        self._foreground = None
                        foreground = None
            except BaseException:
                pass
        launch_prepared = launch is None
        if launch is not None:
            try:
                launch_cleanup = launch._claim_cleanup_before_execution()
                with self._lock:
                    if launch_cleanup is not None:
                        if self._production is None:
                            self._production = launch_cleanup
                            production = launch_cleanup
                        elif self._production is not launch_cleanup:
                            raise RuntimeError(_UNAVAILABLE)
                if launch_cleanup is not None:
                    launch._acknowledge_cleanup_before_execution(launch_cleanup)
                launch_prepared = True
            except BaseException:
                launch_cleanup = None
        if production is not None:
            try:
                production._retry_cleanup()
            except BaseException:
                try:
                    quarantined = production._requires_process_local_quarantine()
                except BaseException:
                    quarantined = False
                with self._lock:
                    self._resource_quarantined = self._resource_quarantined or quarantined
            else:
                quarantined = production._requires_process_local_quarantine()
                with self._lock:
                    self._resource_quarantined = self._resource_quarantined or quarantined
                    if self._production is production:
                        self._production = None
        if foreground is not None:
            try:
                foreground._close_before_response_construction_run()
            except BaseException:
                pass
            else:
                with self._lock:
                    if self._foreground is foreground:
                        self._foreground = None
        if live is not None and launch is not None:
            with self._lock:
                launch_ready = (
                    launch_prepared and self._production is None and self._foreground is None
                )
        else:
            launch_ready = True
        if live is not None and launch_ready:
            try:
                live._revoke_after_execution()
            except BaseException:
                pass
            else:
                with self._lock:
                    if self._live is live:
                        self._live = None
        if (
            launch is not None
            and self._production is None
            and self._foreground is None
            and self._live is None
        ):
            try:
                launch._scrub_after_execution()
            except BaseException:
                pass
            else:
                with self._lock:
                    if self._launch is launch:
                        self._launch = None
                        self._terminal = None
                        self._source = None
        with self._lock:
            if any((self._live, self._production, self._foreground, self._launch)):
                raise RuntimeError(_UNAVAILABLE) from None

    def _resource_quarantined_evidence(self) -> bool:
        self._require_thread()
        with self._lock:
            self._require_thread()
            return self._resource_quarantined

    def _require_thread(self) -> None:
        self._thread_guard.require_current()

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 local.cli cleanup custody material=redacted>"


def _open_local_cli_response_construction_cleanup(
    *,
    live: SequentialRunResponseConstructionConsumedLiveCustody | None,
    production: _SequentialResponseConstructionProductionCleanupCustody | None,
    foreground: _SequentialAgentForegroundExecutionOwner | None,
    launch: _SequentialResponseConstructionProductionLaunchOwner | None,
    source: object,
    terminal: object,
) -> _LocalCliSequentialResponseConstructionProductionCleanupCustody:
    return _LocalCliSequentialResponseConstructionProductionCleanupCustody(
        _guard=_CLEANUP_GUARD,
        live=live,
        production=production,
        foreground=foreground,
        launch=launch,
        source=source,
        terminal=terminal,
    )


def _settle_local_cli_response_construction_cleanup_after_runtime_fence(
    *,
    terminal: object,
    source: object,
    evidence: object,
) -> None:
    from branespace.app.services.agent_runs.sequential.response_construction_local_cli_production_result import (
        LocalCliSequentialResponseConstructionProductionExecutionResult,
        _LocalCliSequentialResponseConstructionProductionResultHandoff,
        _mint_local_cli_response_construction_result,
    )
    from branespace.app.services.agent_runs.sequential.response_construction_local_cli_projection import (
        _cleanup_outcome_unknown,
        _mark_resource_quarantined,
    )
    from branespace.app.services.agent_runs.sequential.response_construction_local_cli_runtime_fence import (
        _require_local_cli_sequential_response_construction_runtime_fenced,
    )
    from branespace.app.services.agent_runs.sequential.response_construction_production_execution import (
        LocalCliSequentialResponseConstructionProductionExecutionOwner,
    )
    from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
        AgentRunSequentialResponseConstructionCommandResult,
    )

    if (
        type(terminal) is not _LocalCliSequentialResponseConstructionProductionResultHandoff
        or type(source) is not LocalCliSequentialResponseConstructionProductionExecutionOwner
    ):
        raise TypeError(_UNAVAILABLE) from None
    terminal._require_thread()
    with terminal._lock:
        terminal._require_thread()
        if source is not terminal._source or terminal._state not in {
            "cleanup_pending",
            "cleanup_required",
            "result_deposited",
            "result_published",
            "result_claimed",
        }:
            raise RuntimeError(_UNAVAILABLE) from None
        runtime_binding, destination_binding = terminal._require_runtime_fence_material()
        retained_result = terminal._result
    _require_local_cli_sequential_response_construction_runtime_fenced(
        evidence,
        expected_binding=runtime_binding,
        expected_destination_binding=destination_binding,
    )
    if type(retained_result) is not LocalCliSequentialResponseConstructionProductionExecutionResult:
        cleanup = terminal._ensure_cleanup_custody(source=source)
        cleanup._attempt_before_runtime_fence()
        quarantined = cleanup._resource_quarantined_evidence()
        with terminal._lock:
            terminal._require_thread()
            correlation = terminal._cleanup_projection
            retained_result = terminal._result
        if type(correlation) is not AgentRunSequentialResponseConstructionCommandResult:
            raise RuntimeError(_UNAVAILABLE) from None
        if (
            type(retained_result)
            is not LocalCliSequentialResponseConstructionProductionExecutionResult
        ):
            projection = _cleanup_outcome_unknown(correlation)
            if quarantined and projection.lifecycle_present:
                projection = _mark_resource_quarantined(projection)
            retained_result = _mint_local_cli_response_construction_result(
                state="projected",
                command_result=projection,
                operation=None,
            )
            source._retain_terminal_result_publication(retained_result)
            terminal._deposit_result(source=source, result=retained_result)
    terminal._publish_result(source=source)


__all__: tuple[str, ...] = ()
