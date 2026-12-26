"""Exact provider routing and bounded single-flight neighborhood invocation."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any, Literal, Protocol

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
)
from branespace.app.services.extensions.runtime.loading.dtos import ActivatedPluginManifestDigest
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.kernel.domain.governance.permissions import RiskClass

from .dtos import (
    SpatialSemanticNeighborhoodProvider,
)

_DeadlineState = Literal["completed", "busy", "failed", "timed_out"]


@dataclass(frozen=True, slots=True)
class SpatialProviderDeadlineResult:
    state: _DeadlineState
    invocation: CapabilityProviderInvocationResult | None = None


class SpatialProviderInvocationLane:
    """Run at most one provider call while bounding how long its caller waits.

    Python cannot safely preempt an arbitrary in-process provider handler.  A
    deadline therefore abandons only the result: the daemon worker may settle
    after the caller has received ``timed_out``.  The single-flight gate keeps
    that honest non-cancellation behavior from creating unbounded workers, and
    a late result is never published by a later query.
    """

    __slots__ = ("_in_flight", "_lock")

    def __init__(self) -> None:
        self._lock = Lock()
        self._in_flight = False

    def invoke(
        self,
        operation: Callable[[], CapabilityProviderInvocationResult],
        *,
        deadline_seconds: float,
    ) -> SpatialProviderDeadlineResult:
        _validate_deadline(deadline_seconds)
        completion = Event()
        outcome: list[SpatialProviderDeadlineResult] = []
        with self._lock:
            if self._in_flight:
                return SpatialProviderDeadlineResult(state="busy")
            self._in_flight = True

        def run() -> None:
            try:
                invocation = operation()
                outcome.append(
                    SpatialProviderDeadlineResult(
                        state="completed",
                        invocation=invocation,
                    )
                )
            except BaseException:
                outcome.append(SpatialProviderDeadlineResult(state="failed"))
            finally:
                with self._lock:
                    self._in_flight = False
                completion.set()

        worker = Thread(
            target=run,
            name="branespace-spatial-provider-invocation",
            daemon=True,
        )
        try:
            worker.start()
        except Exception:
            with self._lock:
                self._in_flight = False
            return SpatialProviderDeadlineResult(state="failed")

        if not completion.wait(deadline_seconds):
            return SpatialProviderDeadlineResult(state="timed_out")
        if len(outcome) != 1:
            return SpatialProviderDeadlineResult(state="failed")
        return outcome[0]


class _ProviderInvoker(Protocol):
    def __call__(
        self,
        *,
        home: Path | None,
        caller_plugin_id: str,
        capability_name: str,
        command_origin: str,
        payload: Any,
        storage_provider,
        provider_id: str | None = None,
        plugin_source_roots: Iterable[Path] = (),
        runtime_loading_result: Any | None = None,
    ) -> CapabilityProviderInvocationResult: ...


class _ProviderPreflightInspector(Protocol):
    def __call__(
        self,
        *,
        home: Path | None,
        caller_plugin_id: str,
        capability_name: str,
        command_origin: str,
        storage_provider,
        provider_id: str | None = None,
        plugin_source_roots: Iterable[Path] = (),
        runtime_loading_result: Any | None = None,
    ) -> CapabilityInvocationPreflightInspectionResult: ...


class _ProviderRuntimeRouteSealer(Protocol):
    def __call__(
        self,
        *,
        runtime_snapshot: PluginRuntimeLoadingResult,
        provider_id: str,
        provider_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        contract_steward_plugin_id: str,
        contract_id: str,
        contract_digest: str,
        require_context: bool,
    ) -> object: ...


class _ProviderRuntimeRouteRevalidator(Protocol):
    def __call__(
        self,
        *,
        runtime_snapshot: PluginRuntimeLoadingResult,
        seal: object,
    ) -> None: ...


class _ProviderDurableLifecycleInspector(Protocol):
    def __call__(
        self,
        *,
        app_home: Path,
        plugin_id: str,
    ) -> ActivatedPluginManifestDigest | None: ...


@dataclass(frozen=True, slots=True)
class _ProviderSelection:
    state: Literal["ready", "denied", "unavailable"]
    provider: SpatialSemanticNeighborhoodProvider | None = None
    runtime_snapshot: PluginRuntimeLoadingResult | None = None
    runtime_route: object | None = None


def _validate_deadline(value: float, field_name: str = "deadline_seconds") -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{field_name} must be a finite positive number.")
