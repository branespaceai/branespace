"""Bounded cooperative process-local app lifecycle delivery.

Handlers must be async and cooperative. The dispatcher applies per-hook and
aggregate deadlines but does not claim it can preempt Python code that never
yields control.
"""

from __future__ import annotations

import asyncio
import inspect
import math
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from branespace.app.services.governance.notifications.publication import (
    NotificationPublicationError,
    PluginNotificationPublisher,
    create_lifecycle_notification_publisher,
)
from branespace.app.services.operational_failures.fallback import (
    capture_lifecycle_failures,
    report_lifecycle_delivery,
)

from ..loading.dtos import (
    APP_LIFECYCLE_READY_SIGNAL,
    ActivatedPluginManifestDigest,
    AppLifecycleHookDescriptor,
    require_non_empty,
    validate_app_lifecycle_signal,
)


class AppLifecycleLoadingSnapshot(Protocol):
    app_lifecycle_hooks: tuple[AppLifecycleHookDescriptor, ...]
    app_lifecycle_hook_handlers: tuple[AppLifecycleHookHandlerReference, ...]
    activated_manifest_digests: tuple[ActivatedPluginManifestDigest, ...]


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
    _notification_publisher: PluginNotificationPublisher | None = field(
        default=None, repr=False, compare=False, kw_only=True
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

    def publish_notification(
        self,
        *,
        source_key: str,
        title: str,
        body: str,
        severity: str = "info",
    ) -> str:
        if self._notification_publisher is None:
            raise NotificationPublicationError("Notification publication is not configured.")
        return self._notification_publisher(
            source_key=source_key, title=title, body=body, severity=severity
        )


APP_LIFECYCLE_PER_HOOK_TIMEOUT_SECONDS = 1.0
APP_LIFECYCLE_TOTAL_TIMEOUT_SECONDS = 5.0

AppLifecycleHookHandler = Callable[[AppLifecycleSignalContext], Awaitable[Any]]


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
        if not inspect.iscoroutinefunction(self.handler):
            raise TypeError("app lifecycle hook handler must be a cooperative async function.")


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


async def deliver_app_lifecycle_ready(
    loading_result: AppLifecycleLoadingSnapshot,
    *,
    home: Path | None = None,
    storage_provider=None,
    expected_history=None,
    observation_recorder: PluginRuntimeObservationRecorder | None = None,
    per_hook_timeout_seconds: float = APP_LIFECYCLE_PER_HOOK_TIMEOUT_SECONDS,
    total_timeout_seconds: float = APP_LIFECYCLE_TOTAL_TIMEOUT_SECONDS,
) -> AppLifecycleSignalDeliveryResult:
    return await deliver_app_lifecycle_signal(
        signal_name=APP_LIFECYCLE_READY_SIGNAL,
        home=home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        descriptors=loading_result.app_lifecycle_hooks,
        handlers=loading_result.app_lifecycle_hook_handlers,
        activated_manifest_digests=loading_result.activated_manifest_digests,
        observation_recorder=observation_recorder,
        per_hook_timeout_seconds=per_hook_timeout_seconds,
        total_timeout_seconds=total_timeout_seconds,
    )


async def deliver_app_lifecycle_signal(
    *,
    home: Path | None = None,
    storage_provider=None,
    expected_history=None,
    signal_name: str,
    descriptors: Iterable[AppLifecycleHookDescriptor],
    handlers: Iterable[AppLifecycleHookHandlerReference],
    activated_manifest_digests: Iterable[ActivatedPluginManifestDigest] = (),
    observation_recorder: PluginRuntimeObservationRecorder | None = None,
    per_hook_timeout_seconds: float = APP_LIFECYCLE_PER_HOOK_TIMEOUT_SECONDS,
    total_timeout_seconds: float = APP_LIFECYCLE_TOTAL_TIMEOUT_SECONDS,
) -> AppLifecycleSignalDeliveryResult:
    signal_name = validate_app_lifecycle_signal(signal_name)
    per_hook_timeout_seconds = validate_delivery_budget(
        "per_hook_timeout_seconds",
        per_hook_timeout_seconds,
    )
    total_timeout_seconds = validate_delivery_budget(
        "total_timeout_seconds",
        total_timeout_seconds,
    )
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
    loaded_releases = tuple(activated_manifest_digests)
    results: list[AppLifecycleHookDeliveryResult] = []
    previous_failures = capture_lifecycle_failures(
        home, descriptors, storage_provider=storage_provider, expected_history=expected_history
    )
    loop = asyncio.get_running_loop()
    delivery_deadline = loop.time() + total_timeout_seconds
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

        if not inspect.iscoroutinefunction(handler_ref.handler):
            results.append(
                delivery_result(
                    descriptor,
                    AppLifecycleHookDeliveryState.FAILED,
                    "lifecycle hook handler must be cooperative async",
                )
            )
            continue

        remaining_seconds = delivery_deadline - loop.time()
        if remaining_seconds <= 0:
            results.append(
                delivery_result(
                    descriptor,
                    AppLifecycleHookDeliveryState.FAILED,
                    "app lifecycle signal delivery budget exhausted.",
                )
            )
            continue
        timeout_seconds = min(per_hook_timeout_seconds, remaining_seconds)
        try:
            returned = await asyncio.wait_for(
                _invoke_lifecycle_hook(
                    handler_ref,
                    descriptor=descriptor,
                    home=home,
                    storage_provider=storage_provider,
                    expected_history=expected_history,
                    loaded_releases=loaded_releases,
                    observation_recorder=observation_recorder,
                    deadline=loop.time() + timeout_seconds,
                ),
                timeout=timeout_seconds,
            )
            if inspect.isawaitable(returned):
                close = getattr(returned, "close", None)
                if callable(close):
                    close()
                results.append(
                    delivery_result(
                        descriptor,
                        AppLifecycleHookDeliveryState.FAILED,
                        "lifecycle hook handler returned a nested awaitable",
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
        except TimeoutError:
            results.append(
                delivery_result(
                    descriptor,
                    AppLifecycleHookDeliveryState.FAILED,
                    "app lifecycle hook timed out.",
                )
            )
        except Exception:
            results.append(
                delivery_result(
                    descriptor,
                    AppLifecycleHookDeliveryState.FAILED,
                    "app lifecycle hook failed.",
                )
            )
    report_lifecycle_delivery(
        home,
        results,
        previous_failures,
        storage_provider=storage_provider,
        expected_history=expected_history,
    )
    return AppLifecycleSignalDeliveryResult(
        signal_name=signal_name,
        hook_results=tuple(results),
    )


async def _invoke_lifecycle_hook(
    handler_ref: AppLifecycleHookHandlerReference,
    *,
    descriptor: AppLifecycleHookDescriptor,
    home: Path | None,
    storage_provider,
    expected_history,
    loaded_releases: tuple[ActivatedPluginManifestDigest, ...],
    observation_recorder: PluginRuntimeObservationRecorder | None,
    deadline: float,
) -> Any:
    publisher = None
    revoke = None
    releases = tuple(
        release for release in loaded_releases if release.plugin_id == descriptor.hook_plugin_id
    )
    # A manifest alone cannot identify exact executable bytes. Legacy hooks
    # still run, but receive no publisher until their loaded release is pinned.
    if (
        home is not None
        and storage_provider is not None
        and len(releases) == 1
        and releases[0].runtime_artifact_revision is not None
    ):
        release = releases[0]
        publisher, revoke = create_lifecycle_notification_publisher(
            storage_provider=storage_provider,
            expected_history=expected_history,
            plugin_id=descriptor.hook_plugin_id,
            manifest_digest=release.manifest_digest,
            runtime_artifact_revision=release.runtime_artifact_revision,
            hook_id=descriptor.hook_id,
            signal_name=descriptor.signal_name,
            deadline=deadline,
        )
    try:
        return await handler_ref.handler(
            AppLifecycleSignalContext(
                hook_id=descriptor.hook_id,
                hook_plugin_id=descriptor.hook_plugin_id,
                signal_name=descriptor.signal_name,
                observation_recorder=observation_recorder,
                _notification_publisher=publisher,
            )
        )
    finally:
        if revoke is not None:
            revoke()


def validate_delivery_budget(field_name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{field_name} must be a number.")
    normalized = float(value)
    if not math.isfinite(normalized) or normalized <= 0:
        raise ValueError(f"{field_name} must be finite and greater than zero.")
    return normalized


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


def bounded_detail(detail: str, *, limit: int = 240) -> str:
    if len(detail) <= limit:
        return detail
    return detail[: limit - 3] + "..."
