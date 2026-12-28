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


def _select_rank_provider[Selection](
    owner,
    command_origin: str,
    *,
    paged: bool,
    provider_type: type,
    selection_type: type[Selection],
    caller_plugin_id: str,
    capability_name: str,
    provider_id: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
) -> Selection:
    """Preflight and seal the exact neighborhood rank contract without invoking the provider."""
    try:
        supplied = owner._current_runtime_snapshot()
        preflight = owner._provider_preflight_inspector(
            storage_provider=owner._storage_provider if paged else owner._storage.provider,
            home=owner._app_home,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            command_origin=command_origin,
            provider_id=provider_id,
            plugin_source_roots=owner._plugin_source_roots,
            runtime_loading_result=supplied,
        )
    except Exception:
        return selection_type(state="unavailable")
    if type(preflight) is not CapabilityInvocationPreflightInspectionResult:
        return selection_type(state="unavailable")

    # V1 captures plugin identity first. Paged queries check
    # the provider ID first and read plugin identity again for the result.
    plugin_id = None if paged else preflight.selected_provider_plugin_id
    provider = (
        provider_type(
            provider_id=preflight.selected_provider_id,
            provider_plugin_id=preflight.selected_provider_plugin_id if paged else plugin_id,
            capability_name=preflight.selected_capability_name,
        )
        if (
            preflight.selected_provider_id == provider_id
            and (preflight.selected_provider_plugin_id if paged else plugin_id) == caller_plugin_id
            and preflight.selected_capability_name == capability_name
        )
        else None
    )
    if (
        preflight.preflight_state == "ready"
        and preflight.command_allowed is True
        and preflight.caller_plugin_id == caller_plugin_id
        and preflight.capability_name == capability_name
        and preflight.requested_provider_id == provider_id
        and preflight.permission_allowed is True
        # V1 checks risk before handler readiness. Paged queries check it afterward.
        and (paged or preflight.selected_risk_class == RiskClass.LOW.value)
        and preflight.caller_active is True
        and preflight.caller_declares_capability is True
        and preflight.selected_provider_handler_registered is True
        and preflight.handler_ready is True
        and (not paged or preflight.selected_risk_class == RiskClass.LOW.value)
        and provider is not None
    ):
        snapshot = preflight.runtime_loading_result
        if type(snapshot) is not PluginRuntimeLoadingResult or (
            supplied is not None and snapshot is not supplied
        ):
            return selection_type(state="unavailable", provider=provider)
        try:
            route = owner._provider_runtime_route_sealer(
                runtime_snapshot=snapshot,
                provider_id=provider.provider_id,
                provider_plugin_id=provider.provider_plugin_id,
                capability_name=provider.capability_name,
                risk_class=RiskClass.LOW,
                contract_steward_plugin_id=contract_steward_plugin_id,
                contract_id=contract_id,
                contract_digest=contract_digest,
                require_context=False,
            )
            owner._provider_runtime_route_revalidator(runtime_snapshot=snapshot, seal=route)
        except Exception:
            return selection_type(state="unavailable", provider=provider)
        return selection_type(
            state="ready", provider=provider, runtime_snapshot=snapshot, runtime_route=route
        )
    if preflight.preflight_state in {"command_denied", "admission_denied"}:
        return selection_type(state="denied", provider=provider)
    return selection_type(state="unavailable", provider=provider)
