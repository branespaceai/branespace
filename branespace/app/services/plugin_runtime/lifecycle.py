"""Process-local app lifecycle delivery.

This dispatcher invokes synchronous handlers cooperatively in the current
process and does not provide hard preemption or background supervision.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from .dtos import (
    APP_LIFECYCLE_READY_SIGNAL,
    AppLifecycleHookDescriptor,
    require_non_empty,
    validate_app_lifecycle_signal,
)


class AppLifecycleLoadingSnapshot(Protocol):
    app_lifecycle_hooks: tuple[AppLifecycleHookDescriptor, ...]
    app_lifecycle_hook_handlers: tuple[AppLifecycleHookHandlerReference, ...]


class PluginRuntimeObservationRecorder(Protocol):
    def record_observation(
        self,
        *,
        plugin_id: str,
        hook_id: str,
        signal_name: str,
        kind: str,
        data: Mapping[str, Any],
    ) -> Any: ...


@dataclass(frozen=True)
class AppLifecycleSignalContext:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    observation_recorder: PluginRuntimeObservationRecorder | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "hook_id", require_non_empty("hook_id", self.hook_id))
        object.__setattr__(
            self,
            "hook_plugin_id",
            require_non_empty("hook_plugin_id", self.hook_plugin_id),
        )
        object.__setattr__(
            self,
            "signal_name",
            validate_app_lifecycle_signal(self.signal_name),
        )

    def record_observation(
        self,
        *,
        kind: str,
        data: Mapping[str, Any] | None = None,
    ) -> Any:
        if self.observation_recorder is None:
            raise RuntimeError("plugin runtime observation recorder is not configured")
        return self.observation_recorder.record_observation(
            plugin_id=self.hook_plugin_id,
            hook_id=self.hook_id,
            signal_name=self.signal_name,
            kind=kind,
            data={} if data is None else data,
        )


AppLifecycleHookHandler = Callable[[AppLifecycleSignalContext], Any]


@dataclass(frozen=True)
class AppLifecycleHookHandlerReference:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    handler: AppLifecycleHookHandler

    def __post_init__(self) -> None:
        object.__setattr__(self, "hook_id", require_non_empty("hook_id", self.hook_id))
        object.__setattr__(
            self,
            "hook_plugin_id",
            require_non_empty("hook_plugin_id", self.hook_plugin_id),
        )
        object.__setattr__(
            self,
            "signal_name",
            validate_app_lifecycle_signal(self.signal_name),
        )
        if not callable(self.handler):
            raise TypeError("app lifecycle hook handler must be callable.")


class AppLifecycleHookDeliveryState(StrEnum):
    DELIVERED = "delivered"
    SKIPPED_NO_HANDLER = "skipped_no_handler"
    FAILED = "failed"


@dataclass(frozen=True)
class AppLifecycleHookDeliveryResult:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    state: AppLifecycleHookDeliveryState
    detail: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "hook_id", require_non_empty("hook_id", self.hook_id))
        object.__setattr__(
            self,
            "hook_plugin_id",
            require_non_empty("hook_plugin_id", self.hook_plugin_id),
        )
        object.__setattr__(
            self,
            "signal_name",
            validate_app_lifecycle_signal(self.signal_name),
        )
        object.__setattr__(self, "detail", require_non_empty("detail", self.detail))


@dataclass(frozen=True)
class AppLifecycleSignalDeliveryResult:
    signal_name: str
    hook_results: tuple[AppLifecycleHookDeliveryResult, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "signal_name",
            validate_app_lifecycle_signal(self.signal_name),
        )

    @property
    def delivered_count(self) -> int:
        return count_hook_results(self.hook_results, AppLifecycleHookDeliveryState.DELIVERED)

    @property
    def skipped_count(self) -> int:
        return count_hook_results(
            self.hook_results,
            AppLifecycleHookDeliveryState.SKIPPED_NO_HANDLER,
        )

    @property
    def failed_count(self) -> int:
        return count_hook_results(self.hook_results, AppLifecycleHookDeliveryState.FAILED)


def count_hook_results(
    hook_results: Iterable[AppLifecycleHookDeliveryResult],
    state: AppLifecycleHookDeliveryState,
) -> int:
    return sum(1 for result in hook_results if result.state is state)


def deliver_app_lifecycle_ready(
    loading_result: AppLifecycleLoadingSnapshot,
    *,
    observation_recorder: PluginRuntimeObservationRecorder | None = None,
) -> AppLifecycleSignalDeliveryResult:
    return deliver_app_lifecycle_signal(
        signal_name=APP_LIFECYCLE_READY_SIGNAL,
        descriptors=loading_result.app_lifecycle_hooks,
        handlers=loading_result.app_lifecycle_hook_handlers,
        observation_recorder=observation_recorder,
    )


def deliver_app_lifecycle_signal(
    *,
    signal_name: str,
    descriptors: Iterable[AppLifecycleHookDescriptor],
    handlers: Iterable[AppLifecycleHookHandlerReference],
    observation_recorder: PluginRuntimeObservationRecorder | None = None,
) -> AppLifecycleSignalDeliveryResult:
    signal_name = validate_app_lifecycle_signal(signal_name)
    descriptors = tuple(
        sorted(
            (descriptor for descriptor in descriptors if descriptor.signal_name == signal_name),
            key=lambda descriptor: (descriptor.hook_plugin_id, descriptor.hook_id),
        )
    )
    handlers_by_key = {
        lifecycle_hook_key(handler.hook_plugin_id, handler.hook_id, handler.signal_name): handler
        for handler in handlers
        if handler.signal_name == signal_name
    }
    results: list[AppLifecycleHookDeliveryResult] = []
    for descriptor in descriptors:
        handler_ref = handlers_by_key.get(
            lifecycle_hook_key(
                descriptor.hook_plugin_id,
                descriptor.hook_id,
                descriptor.signal_name,
            )
        )
        if handler_ref is None:
            results.append(
                delivery_result(
                    descriptor,
                    AppLifecycleHookDeliveryState.SKIPPED_NO_HANDLER,
                    "no process-local handler registered",
                )
            )
            continue

        if inspect.iscoroutinefunction(handler_ref.handler):
            results.append(
                delivery_result(
                    descriptor,
                    AppLifecycleHookDeliveryState.FAILED,
                    "async lifecycle hook handlers are not supported by this dispatcher",
                )
            )
            continue

        try:
            returned = handler_ref.handler(
                AppLifecycleSignalContext(
                    hook_id=descriptor.hook_id,
                    hook_plugin_id=descriptor.hook_plugin_id,
                    signal_name=descriptor.signal_name,
                    observation_recorder=observation_recorder,
                )
            )
            if inspect.isawaitable(returned):
                close = getattr(returned, "close", None)
                if callable(close):
                    close()
                results.append(
                    delivery_result(
                        descriptor,
                        AppLifecycleHookDeliveryState.FAILED,
                        "async lifecycle hook handlers are not supported by this dispatcher",
                    )
                )
            else:
                results.append(
                    delivery_result(
                        descriptor,
                        AppLifecycleHookDeliveryState.DELIVERED,
                        "delivered",
                    )
                )
        except Exception as exc:
            results.append(
                delivery_result(
                    descriptor,
                    AppLifecycleHookDeliveryState.FAILED,
                    bounded_exception_detail(exc),
                )
            )
    return AppLifecycleSignalDeliveryResult(
        signal_name=signal_name,
        hook_results=tuple(results),
    )


def lifecycle_hook_key(
    hook_plugin_id: str,
    hook_id: str,
    signal_name: str,
) -> tuple[str, str, str]:
    return (
        require_non_empty("hook_plugin_id", hook_plugin_id),
        require_non_empty("hook_id", hook_id),
        validate_app_lifecycle_signal(signal_name),
    )


def delivery_result(
    descriptor: AppLifecycleHookDescriptor,
    state: AppLifecycleHookDeliveryState,
    detail: str,
) -> AppLifecycleHookDeliveryResult:
    return AppLifecycleHookDeliveryResult(
        hook_id=descriptor.hook_id,
        hook_plugin_id=descriptor.hook_plugin_id,
        signal_name=descriptor.signal_name,
        state=state,
        detail=bounded_detail(detail),
    )


def bounded_exception_detail(exc: Exception) -> str:
    return bounded_detail(f"{type(exc).__name__}: {exc}")


def bounded_detail(detail: str, *, limit: int = 240) -> str:
    if len(detail) <= limit:
        return detail
    return detail[: limit - 3] + "..."
