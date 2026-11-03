from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import contextmanager
from threading import RLock
from typing import Any, Self

from branespace.app.services.extensions.runtime import (
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .corpus_binding import MemoryCorpusOperationBinding
from .corpus_controller import _SelectedMemoryTransactionController
from .corpus_view import unavailable
from .dtos import (
    MemoryProviderDatabaseOperationSnapshot,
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


class _MemoryProviderSessionAuthority:
    """Closed host check of the selected binding in its callback transaction."""

    __slots__ = ("_prepared", "_scope", "_provider", "_runtime", "_publication")

    def __init__(self, prepared, scope):
        from branespace.app.services.agents.tools.preparation.storage import (
            runtime_storage_provider,
        )

        if (
            type(prepared) is not _PreparedMemoryProviderDatabase
            or type(scope) is not PluginRuntimeOperationScope
        ):
            raise unavailable()
        self._prepared, self._scope = prepared, scope
        self._runtime = prepared._mounted_runtime.loading_result
        self._publication = self._runtime._publication_metadata
        self._provider = runtime_storage_provider(prepared._app_home, self._runtime)

    def require_selected_provider(self, provider):
        self._scope.ensure_active()
        if (provider is not self._provider
                or self._prepared._mounted_runtime.loading_result is not self._runtime
                or self._runtime._publication_metadata is not self._publication):
            raise unavailable()

    @contextmanager
    def read_session(self, provider, *, completion):
        self.require_selected_provider(provider)
        runtime, publication = self._runtime, self._publication
        if publication is None or publication.storage_provider is not provider:
            raise unavailable()
        phase_completed = False
        try:
            with provider.phase_session(
                readonly=True, expected_history=publication.history
            ) as owner:
                with owner.admitted_read() as (session, history):
                    if history != publication.history:
                        raise unavailable()
                    yield session
                phase_completed = True
        except Exception as error:
            if phase_completed:
                raise TransactionOutcomeUnknownError(
                    "Memory read transport release is unconfirmed."
                ) from error
            raise
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Memory read cleanup is unconfirmed.")
        completion.owner_closed = True
        if (self._prepared._mounted_runtime.loading_result is not runtime
                or runtime._publication_metadata is not publication):
            raise unavailable()
        self.require_selected_provider(provider)

    def __call__(self, session):
        self._scope.ensure_active()
        _revalidate_prepared_memory_provider_database(self._prepared, storage_session=session)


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

    def __init__(self, prepared: _PreparedMemoryProviderDatabase, *, corpus_binding) -> None:
        self._closed = False
        if type(corpus_binding) not in {
            MemoryCorpusOperationBinding,
            MemoryManagerOperationBinding,
            MemoryRebuildOperationBinding,
        }:
            raise MemoryProviderDatabaseFacetUnavailable(
                MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
            )
        self._corpus_binding = corpus_binding
        self._controller: _SelectedMemoryTransactionController | None = None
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
        controller: _SelectedMemoryTransactionController | None = None
        context: MemoryProviderDatabaseContext | None = None
        try:
            if type(self._prepared) is not _PreparedMemoryProviderDatabase:
                raise ValueError
            scope = self._prepared._mounted_runtime.open_operation_scope()
            scope.ensure_active()

            def revalidate() -> None:
                scope.ensure_active()
                _revalidate_prepared_memory_provider_database(self._prepared)

            revalidate_in_session = _MemoryProviderSessionAuthority(self._prepared, scope)

            controller = self._open_controller(
                revalidate=revalidate, revalidate_in_session=revalidate_in_session
            )

            def invoke(work: Callable[[Any], Any]) -> Any:
                if context is None:
                    raise unavailable() from None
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

    def _open_controller(self, *, revalidate, revalidate_in_session=None):
        # Every Memory operation binds a typed selected-store view. Missing
        # coordinates cannot open a private database or invent a new corpus.
        return self._corpus_binding.open(
            self._prepared,
            require_authority=revalidate,
            require_session_authority=revalidate_in_session,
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
        controller: _SelectedMemoryTransactionController | None = None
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

            controller = self._open_controller(revalidate=revalidate)

            def invoke(work: Callable[[Any], Any]) -> Any:
                if context is None:
                    raise unavailable() from None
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
    corpus_binding,
) -> MemoryProviderDatabaseOperation:
    """Create an unentered host operation around one sealed preparation."""

    return MemoryProviderDatabaseOperation(prepared, corpus_binding=corpus_binding)


def _open_memory_profile_provider_database(
    prepared: _PreparedMemoryProfileProviderDatabase,
    *,
    corpus_binding,
) -> _MemoryProfileProviderDatabaseOperation:
    """Create an unentered Task-7 operation for one exact profile preparation."""

    return _MemoryProfileProviderDatabaseOperation(prepared, corpus_binding=corpus_binding)


def _invoke_provider_transaction(
    *,
    controller: _SelectedMemoryTransactionController,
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
                raise unavailable() from None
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
        raise unavailable() from None
    return result


def _operation_snapshot_from_controller(
    snapshot: MemoryProviderDatabaseOperationSnapshot,
) -> MemoryProviderDatabaseOperationSnapshot:
    try:
        if type(snapshot) is not MemoryProviderDatabaseOperationSnapshot:
            raise ValueError
        snapshot.__post_init__()
    except Exception:
        valid = False
    else:
        valid = True
    if not valid:
        raise MemoryProviderDatabaseFacetUnavailable(
            MEMORY_PROVIDER_DATABASE_FACET_UNAVAILABLE_REASON
        ) from None
    return snapshot


def _is_async_callable(value: Any) -> bool:
    if inspect.iscoroutinefunction(value):
        return True
    return callable(value) and inspect.iscoroutinefunction(type(value).__call__)


def _revoked_database_work(_work: Callable[[Any], Any]) -> Any:
    raise unavailable() from None


def _interrupt_controller_no_raise(
    controller: _SelectedMemoryTransactionController | None,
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
