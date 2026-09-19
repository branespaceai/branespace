"""Exact mounted-runtime lifetime fence for construction operator dispatch."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeRegistry,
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
    _generation_lock: object = field(init=False, repr=False, compare=False)
    _host_app_home: Path = field(init=False, repr=False, compare=False)
    _host_identity: object = field(init=False, repr=False, compare=False)
    _host_source_roots: tuple[Path, ...] = field(init=False, repr=False, compare=False)
    _operation_scope_registry: PluginRuntimeOperationScopeRegistry = field(
        init=False,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        if (
            type(self.mounted_runtime) is not MountedPluginRuntime
            or type(self.runtime_snapshot) is not PluginRuntimeLoadingResult
            or not isinstance(self.app_home, Path)
            or type(self.source_roots) is not tuple
            or any(not isinstance(root, Path) for root in self.source_roots)
        ):
            raise ValueError("construction runtime fence is unavailable.")
        try:
            if (
                self.mounted_runtime.loading_result_for_host(
                    app_home=self.app_home,
                    source_roots=self.source_roots,
                )
                is not self.runtime_snapshot
            ):
                raise ValueError
            host_identity = object.__getattribute__(self.mounted_runtime, "_host_identity")
            generation_lock = object.__getattribute__(self.mounted_runtime, "_generation_lock")
            operation_scope_registry = object.__getattribute__(
                self.mounted_runtime,
                "_operation_scope_registry",
            )
            host_app_home = object.__getattribute__(host_identity, "app_home")
            host_source_roots = object.__getattribute__(host_identity, "source_roots")
            if (
                not isinstance(host_app_home, Path)
                or type(host_source_roots) is not tuple
                or type(operation_scope_registry) is not PluginRuntimeOperationScopeRegistry
            ):
                raise ValueError
        except BaseException:
            raise ValueError("construction runtime fence is unavailable.") from None
        object.__setattr__(self, "_host_identity", host_identity)
        object.__setattr__(self, "_generation_lock", generation_lock)
        object.__setattr__(self, "_host_app_home", host_app_home)
        object.__setattr__(self, "_host_source_roots", host_source_roots)
        object.__setattr__(self, "_operation_scope_registry", operation_scope_registry)
        probe: PluginRuntimeOperationScope | None = None
        failed = False
        try:
            probe = self._operation_scope_registry.open_scope()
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
            mounted = self.mounted_runtime
            if (
                object.__getattribute__(mounted, "_host_identity") is not self._host_identity
                or object.__getattribute__(mounted, "_generation_lock") is not self._generation_lock
                or object.__getattribute__(mounted, "_operation_scope_registry")
                is not self._operation_scope_registry
                or object.__getattribute__(self._host_identity, "app_home")
                is not self._host_app_home
                or object.__getattribute__(self._host_identity, "source_roots")
                is not self._host_source_roots
            ):
                return ConstructionAdmissionReason.IDENTITY_DRIFT
            with self._generation_lock:  # type: ignore[attr-defined]
                current = object.__getattribute__(mounted, "_loading_result")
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
            raw_scope = self._operation_scope_registry.open_scope()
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
