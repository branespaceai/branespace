from __future__ import annotations

import inspect
from collections.abc import Callable
from threading import RLock
from typing import Any, Self

from branespace.app.services.plugin_runtime import PluginRuntimeOperationScope
from branespace.data_layer.sqlite.plugins.provider_database import (
    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
    MemoryProviderDatabaseControllerSnapshot,
    MemoryProviderDatabaseUnavailable,
    SQLiteMemoryProviderDatabaseController,
    seal_existing_memory_provider_database,
)

from .queries import (
    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON,
    MemoryProviderDatabaseFacetUnavailable,
    _PreparedMemoryProviderDatabase,
    _revalidate_prepared_memory_provider_database,
)


class MemoryProviderDatabaseContext:
    """The complete, dedicated database surface passed to a Memory provider."""

    __slots__ = ("__invoke",)

    def __init__(self, invoke: Callable[[Callable[[Any], Any]], Any]) -> None:
        self.__invoke = invoke

    def with_transaction(self, work: Callable[[Any], Any]) -> Any:
        return self.__invoke(work)

    def _revoke(self) -> None:
        self.__invoke = _revoked_database_work

    def __repr__(self) -> str:
        return "<memory provider database context>"


class MemoryProviderDatabaseOperation:
    """Host-owned operation lifetime; only ``provider_context`` crosses boundary."""

    __slots__ = (
        "_closed",
        "_controller",
        "_entered",
        "_lock",
        "_prepared",
        "_provider_context",
        "_runtime_scope",
        "_snapshot",
    )

    def __init__(self, prepared: _PreparedMemoryProviderDatabase) -> None:
        self._closed = False
        self._controller: SQLiteMemoryProviderDatabaseController | None = None
        self._entered = False
        self._lock = RLock()
        self._prepared = prepared
        self._provider_context: MemoryProviderDatabaseContext | None = None
        self._runtime_scope: PluginRuntimeOperationScope | None = None
        self._snapshot: MemoryProviderDatabaseControllerSnapshot | None = None

    @property
    def provider_context(self) -> MemoryProviderDatabaseContext:
        with self._lock:
            context = self._provider_context
            if not self._entered or self._closed or context is None:
                raise MemoryProviderDatabaseFacetUnavailable(
                    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
                ) from None
            return context

    @property
    def snapshot(self) -> MemoryProviderDatabaseControllerSnapshot | None:
        with self._lock:
            return self._snapshot

    def __enter__(self) -> Self:
        with self._lock:
            if self._entered or self._closed:
                raise MemoryProviderDatabaseFacetUnavailable(
                    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
                ) from None
            self._entered = True
        scope: PluginRuntimeOperationScope | None = None
        controller: SQLiteMemoryProviderDatabaseController | None = None
        try:
            if type(self._prepared) is not _PreparedMemoryProviderDatabase:
                raise ValueError
            scope = self._prepared._mounted_runtime.open_operation_scope()
            scope.ensure_active()
            _revalidate_prepared_memory_provider_database(self._prepared)
            sqlite_binding = seal_existing_memory_provider_database(
                app_home=self._prepared._app_home,
                binding=self._prepared.binding,
            )

            def revalidate() -> None:
                scope.ensure_active()
                _revalidate_prepared_memory_provider_database(self._prepared)

            controller = SQLiteMemoryProviderDatabaseController(
                binding=sqlite_binding,
                cancelled=lambda: not scope.active,
                revalidate=revalidate,
            )
            context: MemoryProviderDatabaseContext

            def invoke(work: Callable[[Any], Any]) -> Any:
                return _invoke_provider_transaction(
                    controller=controller,
                    context=context,
                    work=work,
                )

            context = MemoryProviderDatabaseContext(invoke)
            with self._lock:
                if self._closed:
                    raise ValueError
                self._runtime_scope = scope
                self._controller = controller
                self._provider_context = context
        except Exception:
            admitted = False
        except BaseException:
            _interrupt_controller_no_raise(controller)
            _revoke_scope_no_raise(scope)
            with self._lock:
                self._closed = True
            raise
        else:
            admitted = True
        if not admitted:
            _interrupt_controller_no_raise(controller)
            _revoke_scope_no_raise(scope)
            with self._lock:
                self._closed = True
            raise MemoryProviderDatabaseFacetUnavailable(
                MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
            ) from None
        return self

    def freeze_and_revoke(self) -> MemoryProviderDatabaseControllerSnapshot | None:
        return self._close(interrupt=False)

    def interrupt_and_revoke(self) -> MemoryProviderDatabaseControllerSnapshot | None:
        """Host-only cancellation path; never expose this object to provider code."""

        return self._close(interrupt=True)

    def _close(
        self,
        *,
        interrupt: bool,
    ) -> MemoryProviderDatabaseControllerSnapshot | None:
        with self._lock:
            self._closed = True
            context = self._provider_context
            controller = self._controller
            scope = self._runtime_scope
        if context is not None:
            context._revoke()
        snapshot = None
        if controller is not None:
            snapshot = (
                controller.interrupt_and_revoke() if interrupt else controller.freeze_and_revoke()
            )
        if scope is not None:
            scope.revoke()
        with self._lock:
            if self._snapshot is None:
                self._snapshot = snapshot
            return self._snapshot

    def __exit__(self, *_exc_info: object) -> None:
        self.freeze_and_revoke()

    def __repr__(self) -> str:
        return "<memory provider database operation>"


def _open_memory_provider_database(
    prepared: _PreparedMemoryProviderDatabase,
) -> MemoryProviderDatabaseOperation:
    """Create an unentered host operation around one sealed preparation."""

    return MemoryProviderDatabaseOperation(prepared)


def _invoke_provider_transaction(
    *,
    controller: SQLiteMemoryProviderDatabaseController,
    context: MemoryProviderDatabaseContext,
    work: Callable[[Any], Any],
) -> Any:
    if not callable(work) or _is_async_callable(work):
        failed = True
        result = None
    else:

        def synchronous_work(session: Any) -> Any:
            callback_result = work(session)
            if inspect.isawaitable(callback_result):
                close = getattr(callback_result, "close", None)
                if callable(close):
                    close()
                raise MemoryProviderDatabaseUnavailable(
                    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON
                ) from None
            return callback_result

        try:
            result = controller.with_transaction(synchronous_work)
        except Exception:
            failed = True
            result = None
        except BaseException:
            context._revoke()
            _interrupt_controller_no_raise(controller)
            raise
        else:
            failed = False
    if failed:
        context._revoke()
        _interrupt_controller_no_raise(controller)
        raise MemoryProviderDatabaseUnavailable(
            MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON
        ) from None
    return result


def _is_async_callable(value: Any) -> bool:
    if inspect.iscoroutinefunction(value):
        return True
    return callable(value) and inspect.iscoroutinefunction(type(value).__call__)


def _revoked_database_work(_work: Callable[[Any], Any]) -> Any:
    raise MemoryProviderDatabaseUnavailable(MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON) from None


def _interrupt_controller_no_raise(
    controller: SQLiteMemoryProviderDatabaseController | None,
) -> None:
    if controller is None:
        return
    try:
        controller.interrupt_and_revoke()
    except BaseException:
        return


def _revoke_scope_no_raise(scope: PluginRuntimeOperationScope | None) -> None:
    if scope is None:
        return
    try:
        scope.revoke()
    except BaseException:
        return
