"""Controlled lifecycle commands and authority for HTTP worker tests."""

from __future__ import annotations

import threading
from typing import Any

from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginLifecycleCommand,
)
from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    PluginLifecycleChangeProjection,
    PluginLifecycleCommandRejected,
)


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


class PostcommitBlockingEnableCommand:
    def __init__(self, delegate: AppPluginLifecycleCommand) -> None:
        self._delegate = delegate
        self.committed = threading.Event()
        self.release = threading.Event()
        self.completed = threading.Event()

    def enable(self, **kwargs: Any) -> PluginLifecycleChangeProjection:
        projection = self._delegate.enable(**kwargs)
        self.committed.set()
        try:
            if not self.release.wait(timeout=2.0):
                raise AssertionError("test did not release postcommit lifecycle worker")
            return projection
        finally:
            self.completed.set()


class BlockingRejectedEnableCommand:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.completed = threading.Event()

    def enable(self, **_kwargs: Any) -> object:
        self.started.set()
        try:
            if not self.release.wait(timeout=2.0):
                raise AssertionError("test did not release rejected lifecycle worker")
            raise PluginLifecycleCommandRejected
        finally:
            self.completed.set()
