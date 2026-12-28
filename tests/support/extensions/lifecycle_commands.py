"""Controlled lifecycle commands and authority for HTTP worker tests."""

from __future__ import annotations

from typing import Any


class RecordingLifecycleCommand:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def install(self, **kwargs: Any) -> object:
        self.calls.append(("install", kwargs))
        raise AssertionError("command must not be reached")

    def enable(self, **kwargs: Any) -> object:
        self.calls.append(("enable", kwargs))
        raise AssertionError("command must not be reached")

    def disable(self, **kwargs: Any) -> object:
        self.calls.append(("disable", kwargs))
        raise AssertionError("command must not be reached")

    def activate(self, **kwargs: Any) -> object:
        self.calls.append(("activate", kwargs))
        raise AssertionError("command must not be reached")
