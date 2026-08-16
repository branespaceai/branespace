"""Exact mounted-runtime lifetime fence for construction operator dispatch."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeOperationScope,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
)


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ConstructionRuntimeFence:
    mounted_runtime: MountedPluginRuntime = field(repr=False, compare=False)
    runtime_snapshot: PluginRuntimeLoadingResult = field(repr=False, compare=False)
    app_home: Path = field(repr=False)
    source_roots: tuple[Path, ...] = field(repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.mounted_runtime) is not MountedPluginRuntime
            or type(self.runtime_snapshot) is not PluginRuntimeLoadingResult
            or not isinstance(self.app_home, Path)
            or type(self.source_roots) is not tuple
            or any(not isinstance(root, Path) for root in self.source_roots)
            or not self.static_current()
        ):
            raise ValueError("construction runtime fence is unavailable.")
        probe: PluginRuntimeOperationScope | None = None
        failed = False
        try:
            probe = self.mounted_runtime.open_operation_scope()
            if type(probe) is not PluginRuntimeOperationScope:
                raise ValueError
            probe._run_while_active(self.require_static_current)
        except BaseException:
            failed = True
        finally:
            _revoke_raw_scope(probe)
        if failed:
            raise ValueError("construction runtime fence is unavailable.")

    def __repr__(self) -> str:
        return "<construction runtime fence>"

    def static_current(self) -> bool:
        return self.static_currentness_reason() is ConstructionAdmissionReason.CURRENT

    def static_currentness_reason(self) -> ConstructionAdmissionReason:
        """Classify the exact host snapshot without exporting raw host custody."""

        try:
            current = self.mounted_runtime.loading_result_for_host(
                app_home=self.app_home,
                source_roots=self.source_roots,
            )
        except BaseException:
            return ConstructionAdmissionReason.UNAVAILABLE
        if current is self.runtime_snapshot:
            return ConstructionAdmissionReason.CURRENT
        return ConstructionAdmissionReason.IDENTITY_DRIFT

    def open_scope(self) -> _ConstructionRuntimeScope:
        if not self.static_current():
            raise ValueError("construction runtime fence is unavailable.")
        raw_scope: PluginRuntimeOperationScope | None = None
        bound_scope: _ConstructionRuntimeScope | None = None
        failed = False
        try:
            raw_scope = self.mounted_runtime.open_operation_scope()
            if type(raw_scope) is not PluginRuntimeOperationScope:
                raise ValueError
            raw_scope._run_while_active(self.require_static_current)
            bound_scope = _ConstructionRuntimeScope(_fence=self, _raw_scope=raw_scope)
        except BaseException:
            failed = True
        if failed or bound_scope is None:
            _revoke_raw_scope(raw_scope)
            raise ValueError("construction runtime fence is unavailable.")
        return bound_scope

    def current(self, scope: _ConstructionRuntimeScope) -> bool:
        if type(scope) is not _ConstructionRuntimeScope or scope._fence is not self:
            return False
        try:
            return scope._raw_scope._run_while_active(self.static_current) is True
        except BaseException:
            return False

    def run_while_current[ResultT](
        self,
        scope: _ConstructionRuntimeScope,
        work: Callable[[], ResultT],
    ) -> ResultT:
        if (
            type(scope) is not _ConstructionRuntimeScope
            or scope._fence is not self
            or not callable(work)
        ):
            raise ValueError("construction runtime fence is unavailable.")

        def guarded() -> ResultT:
            self.require_static_current()
            return work()

        return scope._raw_scope._run_while_active(guarded)

    def require_static_current(self) -> None:
        if not self.static_current():
            raise ValueError("construction runtime fence is unavailable.")


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ConstructionRuntimeScope:
    _fence: _ConstructionRuntimeFence = field(repr=False, compare=False)
    _raw_scope: PluginRuntimeOperationScope = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if (
            type(self._fence) is not _ConstructionRuntimeFence
            or type(self._raw_scope) is not PluginRuntimeOperationScope
        ):
            raise ValueError("construction runtime scope is unavailable.")

    def __repr__(self) -> str:
        return "<construction runtime scope>"


def _bind_construction_runtime(
    *,
    mounted_runtime: MountedPluginRuntime,
    runtime_snapshot: PluginRuntimeLoadingResult,
    app_home: Path,
    source_roots: tuple[Path, ...],
) -> _ConstructionRuntimeFence:
    return _ConstructionRuntimeFence(
        mounted_runtime=mounted_runtime,
        runtime_snapshot=runtime_snapshot,
        app_home=app_home,
        source_roots=source_roots,
    )


def _revoke_construction_scope(scope: _ConstructionRuntimeScope | None) -> None:
    if type(scope) is _ConstructionRuntimeScope:
        _revoke_raw_scope(scope._raw_scope)


def _revoke_raw_scope(scope: PluginRuntimeOperationScope | None) -> None:
    if type(scope) is PluginRuntimeOperationScope:
        with suppress(BaseException):
            scope.revoke()
