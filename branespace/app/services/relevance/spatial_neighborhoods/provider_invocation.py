"""Exact provider routing and bounded single-flight neighborhood invocation."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any, Literal, Protocol

from branespace.app.services.extensions.management.lifecycle.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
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
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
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


def _inspect_durable_plugin_runtime_identity(
    *,
    app_home: Path,
    plugin_id: str,
) -> ActivatedPluginManifestDigest | None:
    """Read current durable admission without remounting or importing a plugin.

    A running process may retain an immutable handler snapshot after another
    local process disables or replaces the plugin.  That snapshot remains
    executable code, but it no longer has durable lifecycle authority.  Join
    the current lifecycle record and latest activation event to the exact
    loaded artifact identity so a query fails closed immediately on drift.
    """

    lifecycle_records, lifecycle_error = lifecycle_records_for_home(app_home)
    activation_statuses, activation_error = activation_statuses_for_home(app_home)
    if lifecycle_error is not None or activation_error is not None:
        return None
    records = tuple(record for record in lifecycle_records if record.plugin_id == plugin_id)
    if len(records) != 1:
        return None
    record = records[0]
    status = activation_statuses.get(plugin_id)
    if (
        record.state is not PluginLifecycleState.ENABLED
        or status is None
        or not status.activated
        or status.version != record.version
    ):
        return None
    try:
        return ActivatedPluginManifestDigest(
            plugin_id=plugin_id,
            manifest_digest=status.manifest_digest,
            runtime_artifact_revision=status.runtime_artifact_revision,
        )
    except TypeError, ValueError:
        return None


def _validate_deadline(value: float) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError("deadline_seconds must be a finite positive number.")
