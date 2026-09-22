from collections.abc import Mapping
from contextlib import suppress
from typing import Any

from branespace.kernel.domain.substrate.native_stats import (
    NativeStatsObservation,
    validate_native_metrics,
)
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository


class InvocationNativeStats:
    """Optional per-invocation observations; no authority or result semantics."""

    def __init__(
        self,
        repository: NativeStatsRepository,
        *,
        invocation_id: str,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str,
        provider_plugin_id: str,
    ) -> None:
        self._repository = repository
        self._identity = {
            "invocation_id": invocation_id,
            "caller_plugin_id": caller_plugin_id,
            "capability_name": capability_name,
            "provider_id": provider_id,
            "provider_plugin_id": provider_plugin_id,
        }
        self._metrics: dict[str, int] = {}
        self._closed = False

    def record(self, metrics: Mapping[str, Any]) -> None:
        if self._closed:
            return
        try:
            values = validate_native_metrics(metrics, self._identity["capability_name"])
            merged = {**values, **self._metrics}  # First observation wins; never sum duplicates.
            self._metrics = dict(validate_native_metrics(merged, self._identity["capability_name"]))
        except TypeError, ValueError:
            return

    def finish(self) -> None:
        if self._closed:
            return
        self._closed = True
        if not self._metrics:
            return
        # A write may have committed before failing. Never retry or change the
        # model outcome; missing observations remain visible as incomplete usage.
        with suppress(Exception):
            self._repository.record(NativeStatsObservation(**self._identity, metrics=self._metrics))
