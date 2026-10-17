from __future__ import annotations

import inspect
from collections.abc import Callable
from threading import RLock
from typing import Any, Self

from branespace.app.services.extensions.runtime import (
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
    MemoryProviderDatabaseUnavailable,
    SQLiteMemoryProviderDatabaseController,
    seal_existing_memory_provider_database,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MemoryProviderDatabaseControllerSnapshot as SQLiteMemoryProviderDatabaseControllerSnapshot,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MemoryProviderDatabaseSessionOutcome as SQLiteMemoryProviderDatabaseSessionOutcome,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MemoryProviderDatabaseSessionSnapshot as SQLiteMemoryProviderDatabaseSessionSnapshot,
)
from branespace.kernel.domain.memory.memory_operations import MemoryProviderDatabaseMode

from .corpus_binding import MemoryCorpusOperationBinding
from .corpus_controller import _SelectedMemoryTransactionController
from .dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
    MemoryProviderDatabaseSessionSnapshot,
)
from .manager_binding import MemoryManagerOperationBinding
from .queries import (
    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON,
    MemoryProviderDatabaseFacetUnavailable,
    _PreparedMemoryProfileProviderDatabase,
    _PreparedMemoryProviderDatabase,
    _revalidate_prepared_memory_profile_provider_database,
    _revalidate_prepared_memory_provider_database,
)
from .rebuild_binding import MemoryRebuildOperationBinding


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
        "_corpus_binding",
        "_controller",
        "_entered",
        "_lock",
        "_prepared",
        "_provider_context",
        "_runtime_scope",
        "_snapshot",
    )

    def __init__(self, prepared: _PreparedMemoryProviderDatabase, *, corpus_binding=None) -> None:
        self._closed = False
        if corpus_binding is not None and type(corpus_binding) not in {
            MemoryCorpusOperationBinding,
            MemoryManagerOperationBinding,
            MemoryRebuildOperationBinding,
        }:
            raise MemoryProviderDatabaseFacetUnavailable(
                MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
            )
        self._corpus_binding = corpus_binding
        self._controller: (
            SQLiteMemoryProviderDatabaseController | _SelectedMemoryTransactionController | None
        ) = None
        self._entered = False
        self._lock = RLock()
        self._prepared = prepared
        self._provider_context: MemoryProviderDatabaseContext | None = None
        self._runtime_scope: PluginRuntimeOperationScope | None = None
        self._snapshot: MemoryProviderDatabaseOperationSnapshot | None = None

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
    def snapshot(self) -> MemoryProviderDatabaseOperationSnapshot | None:
        with self._lock:
            return self._snapshot

    def _run_host_work_while_runtime_active(
        self,
        *,
        prepared: _PreparedMemoryProviderDatabase,
        work: Callable[[], Any],
    ) -> Any:
        """Run one exact host callback under this operation's runtime fence."""

        if (
            type(prepared) is not _PreparedMemoryProviderDatabase
            or not callable(work)
            or _is_async_callable(work)
        ):
            raise MemoryProviderDatabaseFacetUnavailable(
                MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
            ) from None
        with self._lock:
            scope = self._runtime_scope
            if (
                not self._entered
                or self._closed
                or prepared is not self._prepared
                or type(scope) is not PluginRuntimeOperationScope
            ):
                raise MemoryProviderDatabaseFacetUnavailable(
                    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
                ) from None
            work_started = False

            def guarded_work() -> Any:
                nonlocal work_started
                work_started = True
                return work()

            try:
                return scope._run_while_active(guarded_work)
            except PluginRuntimeOperationScopeUnavailable:
                if work_started:
                    raise
                raise MemoryProviderDatabaseFacetUnavailable(
                    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
                ) from None

    def __enter__(self) -> Self:
        with self._lock:
            if self._entered or self._closed:
                raise MemoryProviderDatabaseFacetUnavailable(
                    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
                ) from None
            self._entered = True
        scope: PluginRuntimeOperationScope | None = None
        controller: (
            SQLiteMemoryProviderDatabaseController | _SelectedMemoryTransactionController | None
        ) = None
        context: MemoryProviderDatabaseContext | None = None
        try:
            if type(self._prepared) is not _PreparedMemoryProviderDatabase:
                raise ValueError
            scope = self._prepared._mounted_runtime.open_operation_scope()
            scope.ensure_active()
            _revalidate_prepared_memory_provider_database(self._prepared)

            def revalidate() -> None:
                scope.ensure_active()
                _revalidate_prepared_memory_provider_database(self._prepared)

            controller = self._open_controller(revalidate=revalidate, scope=scope)

            def invoke(work: Callable[[Any], Any]) -> Any:
                if context is None:
                    raise MemoryProviderDatabaseUnavailable(
                        MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON
                    ) from None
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
            _revoke_context_no_raise(context)
            _interrupt_controller_no_raise(controller)
            _revoke_scope_no_raise(scope)
            with self._lock:
                self._closed = True
            raise
        else:
            admitted = True
        if not admitted:
            _revoke_context_no_raise(context)
            _interrupt_controller_no_raise(controller)
            _revoke_scope_no_raise(scope)
            with self._lock:
                self._closed = True
            raise MemoryProviderDatabaseFacetUnavailable(
                MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
            ) from None
        return self

    def _open_controller(self, *, revalidate, scope):
        if self._corpus_binding is not None:
            return self._corpus_binding.open(self._prepared, require_authority=revalidate)
        # Revectorization still uses its old facet until its typed lifecycle
        # operations are complete. Selected-corpus failure never falls back.
        sqlite_binding = seal_existing_memory_provider_database(
            app_home=self._prepared._app_home, binding=self._prepared.binding
        )
        return SQLiteMemoryProviderDatabaseController(
            binding=sqlite_binding, cancelled=lambda: not scope.active, revalidate=revalidate
        )

    def freeze_and_revoke(self) -> MemoryProviderDatabaseOperationSnapshot | None:
        return self._close(interrupt=False)

    def interrupt_and_revoke(self) -> MemoryProviderDatabaseOperationSnapshot | None:
        """Host-only cancellation path; never expose this object to provider code."""

        return self._close(interrupt=True)

    def _close(
        self,
        *,
        interrupt: bool,
    ) -> MemoryProviderDatabaseOperationSnapshot | None:
        with self._lock:
            self._closed = True
            context = self._provider_context
            controller = self._controller
            scope = self._runtime_scope
        snapshot: MemoryProviderDatabaseOperationSnapshot | None = None
        failed = False
        try:
            _revoke_context_no_raise(context)
            if controller is not None:
                controller_snapshot = (
                    controller.interrupt_and_revoke()
                    if interrupt
                    else controller.freeze_and_revoke()
                )
                snapshot = _operation_snapshot_from_controller(controller_snapshot)
        except Exception:
            failed = True
        finally:
            _revoke_context_no_raise(context)
            _interrupt_controller_no_raise(controller)
            _revoke_scope_no_raise(scope)
        with self._lock:
            if self._snapshot is None:
                self._snapshot = snapshot
            result = self._snapshot
        if failed:
            raise MemoryProviderDatabaseFacetUnavailable(
                MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
            ) from None
        return result

    def __exit__(self, *_exc_info: object) -> None:
        self.freeze_and_revoke()

    def __repr__(self) -> str:
        return "<memory provider database operation>"


class _MemoryProfileProviderDatabaseOperation(MemoryProviderDatabaseOperation):
    """Task-7 lifetime bound to exact Memory-profile provider currentness."""

    __slots__ = ()

    def _run_host_work_while_runtime_active(
        self,
        *,
        prepared: _PreparedMemoryProfileProviderDatabase,
        work: Callable[[], Any],
    ) -> Any:
        if (
            type(prepared) is not _PreparedMemoryProfileProviderDatabase
            or not callable(work)
            or _is_async_callable(work)
        ):
            raise MemoryProviderDatabaseFacetUnavailable(
                MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
            ) from None
        with self._lock:
            scope = self._runtime_scope
            if (
                not self._entered
                or self._closed
                or prepared is not self._prepared
                or type(scope) is not PluginRuntimeOperationScope
            ):
                raise MemoryProviderDatabaseFacetUnavailable(
                    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
                ) from None
            work_started = False

            def guarded_work() -> Any:
                nonlocal work_started
                work_started = True
                return work()

            try:
                return scope._run_while_active(guarded_work)
            except PluginRuntimeOperationScopeUnavailable:
                if work_started:
                    raise
                raise MemoryProviderDatabaseFacetUnavailable(
                    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
                ) from None

    def __enter__(self) -> Self:
        with self._lock:
            if self._entered or self._closed:
                raise MemoryProviderDatabaseFacetUnavailable(
                    MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
                ) from None
            self._entered = True
        scope: PluginRuntimeOperationScope | None = None
        controller: (
            SQLiteMemoryProviderDatabaseController | _SelectedMemoryTransactionController | None
        ) = None
        context: MemoryProviderDatabaseContext | None = None
        try:
            if type(self._prepared) is not _PreparedMemoryProfileProviderDatabase:
                raise ValueError
            scope = self._prepared._mounted_runtime.open_operation_scope()
            scope.ensure_active()
            _revalidate_prepared_memory_profile_provider_database(self._prepared)

            def revalidate() -> None:
                scope.ensure_active()
                _revalidate_prepared_memory_profile_provider_database(self._prepared)

            controller = self._open_controller(revalidate=revalidate, scope=scope)

            def invoke(work: Callable[[Any], Any]) -> Any:
                if context is None:
                    raise MemoryProviderDatabaseUnavailable(
                        MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON
                    ) from None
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
            _revoke_context_no_raise(context)
            _interrupt_controller_no_raise(controller)
            _revoke_scope_no_raise(scope)
            with self._lock:
                self._closed = True
            raise
        else:
            admitted = True
        if not admitted:
            _revoke_context_no_raise(context)
            _interrupt_controller_no_raise(controller)
            _revoke_scope_no_raise(scope)
            with self._lock:
                self._closed = True
            raise MemoryProviderDatabaseFacetUnavailable(
                MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
            ) from None
        return self

    def __repr__(self) -> str:
        return "<Memory profile provider database operation>"


def _open_memory_provider_database(
    prepared: _PreparedMemoryProviderDatabase,
    *,
    corpus_binding=None,
) -> MemoryProviderDatabaseOperation:
    """Create an unentered host operation around one sealed preparation."""

    return MemoryProviderDatabaseOperation(prepared, corpus_binding=corpus_binding)


def _open_memory_profile_provider_database(
    prepared: _PreparedMemoryProfileProviderDatabase,
    *,
    corpus_binding=None,
) -> _MemoryProfileProviderDatabaseOperation:
    """Create an unentered Task-7 operation for one exact profile preparation."""

    return _MemoryProfileProviderDatabaseOperation(prepared, corpus_binding=corpus_binding)


def _invoke_provider_transaction(
    *,
    controller: SQLiteMemoryProviderDatabaseController | _SelectedMemoryTransactionController,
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
            _revoke_context_no_raise(context)
            _interrupt_controller_no_raise(controller)
            raise
        else:
            failed = False
    if failed:
        _revoke_context_no_raise(context)
        _interrupt_controller_no_raise(controller)
        raise MemoryProviderDatabaseUnavailable(
            MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON
        ) from None
    return result


def _operation_snapshot_from_controller(
    snapshot: SQLiteMemoryProviderDatabaseControllerSnapshot
    | MemoryProviderDatabaseOperationSnapshot,
) -> MemoryProviderDatabaseOperationSnapshot:
    if type(snapshot) is MemoryProviderDatabaseOperationSnapshot:
        snapshot.__post_init__()
        return snapshot
    operation_snapshot: MemoryProviderDatabaseOperationSnapshot | None = None
    try:
        if (
            type(snapshot) is not SQLiteMemoryProviderDatabaseControllerSnapshot
            or type(snapshot.sessions) is not tuple
            or type(snapshot.revoked) is not bool
            or not snapshot.revoked
        ):
            raise ValueError
        sessions = tuple(
            _session_snapshot_from_controller(session) for session in snapshot.sessions
        )
        candidate = MemoryProviderDatabaseOperationSnapshot(
            sessions=sessions,
            revoked=snapshot.revoked,
            outcome_unknown=any(
                session.outcome is MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN
                for session in sessions
            ),
        )
        if snapshot.outcome_unknown is not candidate.outcome_unknown:
            raise ValueError
        operation_snapshot = candidate
    except Exception:
        pass
    if operation_snapshot is None:
        raise MemoryProviderDatabaseFacetUnavailable(
            MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
        ) from None
    return operation_snapshot


def _session_snapshot_from_controller(
    snapshot: SQLiteMemoryProviderDatabaseSessionSnapshot,
) -> MemoryProviderDatabaseSessionSnapshot:
    if type(snapshot) is not SQLiteMemoryProviderDatabaseSessionSnapshot:
        raise ValueError
    mode = snapshot.mode
    if mode is MemoryProviderDatabaseMode.READ:
        application_mode = MemoryProviderDatabaseSessionMode.READ
    elif mode is MemoryProviderDatabaseMode.WRITE:
        application_mode = MemoryProviderDatabaseSessionMode.WRITE
    elif mode is MemoryProviderDatabaseMode.MAINTENANCE:
        application_mode = MemoryProviderDatabaseSessionMode.MAINTENANCE
    else:
        raise ValueError
    outcome = snapshot.outcome
    if outcome is SQLiteMemoryProviderDatabaseSessionOutcome.KNOWN_READ:
        application_outcome = MemoryProviderDatabaseSessionOutcome.KNOWN_READ
    elif outcome is SQLiteMemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED:
        application_outcome = MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED
    elif outcome is SQLiteMemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK:
        application_outcome = MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK
    elif outcome is SQLiteMemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN:
        application_outcome = MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN
    else:
        raise ValueError
    return MemoryProviderDatabaseSessionSnapshot(
        ordinal=snapshot.ordinal,
        mode=application_mode,
        outcome=application_outcome,
    )


def _is_async_callable(value: Any) -> bool:
    if inspect.iscoroutinefunction(value):
        return True
    return callable(value) and inspect.iscoroutinefunction(type(value).__call__)


def _revoked_database_work(_work: Callable[[Any], Any]) -> Any:
    raise MemoryProviderDatabaseUnavailable(MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON) from None


def _interrupt_controller_no_raise(
    controller: SQLiteMemoryProviderDatabaseController
    | _SelectedMemoryTransactionController
    | None,
) -> None:
    if controller is None:
        return
    try:
        controller.interrupt_and_revoke()
    except BaseException:
        return


def _revoke_context_no_raise(context: MemoryProviderDatabaseContext | None) -> None:
    if context is None:
        return
    try:
        context._revoke()
    except BaseException:
        return


def _revoke_scope_no_raise(scope: PluginRuntimeOperationScope | None) -> None:
    if scope is None:
        return
    try:
        scope.revoke()
    except BaseException:
        return
