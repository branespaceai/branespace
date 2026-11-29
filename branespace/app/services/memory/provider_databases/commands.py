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
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    revalidate_memory_active_generation_pin_database_binding,
    revalidate_memory_revectorization_active_generation_pin_database_binding,
)
from branespace.kernel.domain.memory.memory_operations import (
    revalidate_memory_provider_database_binding,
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
    _PreparedMemoryActiveGenerationPinDatabase,
    _PreparedMemoryProfileActiveGenerationPinDatabase,
    _PreparedMemoryProfileProviderDatabase,
    _PreparedMemoryProviderDatabase,
    _require_memory_profile_database_binding,
    _revalidate_prepared_memory_profile_provider_database,
    _revalidate_prepared_memory_provider_database,
)
from .rebuild_binding import MemoryRebuildOperationBinding


class _MemoryProviderSessionAuthority:
    """Closed host check of the selected binding in its callback transaction."""

    __slots__ = ("_prepared", "_scope", "_provider", "_runtime", "_publication", "_lane_authority")

    def __init__(self, prepared, scope, *, lane_authority=None):
        from branespace.app.services.agents.tools.preparation.storage import (
            runtime_storage_provider,
        )

        if (
            type(prepared)
            not in (
                _PreparedMemoryProviderDatabase,
                _PreparedMemoryProfileProviderDatabase,
                _PreparedMemoryActiveGenerationPinDatabase,
                _PreparedMemoryProfileActiveGenerationPinDatabase,
            )
            or type(scope) is not PluginRuntimeOperationScope
        ):
            raise unavailable()
        if (
            type(prepared) is _PreparedMemoryActiveGenerationPinDatabase
            and type(prepared.binding)
            is not MemoryRevectorizationActiveGenerationPinDatabaseBinding
        ):
            raise unavailable()
        if type(prepared) in (
            _PreparedMemoryActiveGenerationPinDatabase,
            _PreparedMemoryProfileActiveGenerationPinDatabase,
        ) and not callable(lane_authority):
            raise unavailable()
        self._prepared, self._scope = prepared, scope
        self._lane_authority = lane_authority
        self._runtime = prepared._mounted_runtime.loading_result
        self._publication = self._runtime._publication_metadata
        self._provider = runtime_storage_provider(prepared._app_home, self._runtime)

    def require_selected_provider(self, provider):
        self._scope.ensure_active()
        if type(self._prepared) is _PreparedMemoryActiveGenerationPinDatabase:
            revalidate_memory_revectorization_active_generation_pin_database_binding(
                self._prepared.binding
            )
        elif type(self._prepared) is _PreparedMemoryProfileActiveGenerationPinDatabase:
            revalidate_memory_active_generation_pin_database_binding(self._prepared.binding)
        else:
            revalidate_memory_provider_database_binding(self._prepared.binding)
        if type(self._prepared) is _PreparedMemoryProfileProviderDatabase:
            _require_memory_profile_database_binding(self._prepared)
        if (
            provider is not self._provider
            or self._prepared._mounted_runtime.loading_result is not self._runtime
            or self._runtime._publication_metadata is not self._publication
        ):
            raise unavailable()

    @contextmanager
    def read_session(self, provider, *, completion):
        self.require_selected_provider(provider)
        runtime, publication = self._runtime, self._publication
        if publication is None or publication.storage_provider is not provider:
            raise unavailable()
        phase_completed = False
        session = callback_error = None
        try:
            with self.session_owner(provider, readonly=True) as owner:
                try:
                    with owner.admitted_read() as (session, history):
                        if history != publication.history:
                            raise unavailable()
                        try:
                            yield session
                        except BaseException as error:
                            callback_error = error
                            raise
                except BaseException as error:
                    if error is not callback_error:
                        raise
                    # Let the read phase unwind with its original exception,
                    # then let the transport independently acknowledge cleanup.
                else:
                    phase_completed = True
        except BaseException as error:
            if callback_error is not None:
                raise callback_error from error
            if phase_completed and isinstance(error, Exception):
                raise TransactionOutcomeUnknownError(
                    "Memory read transport release is unconfirmed."
                ) from error
            raise
        cleanup = getattr(session, "_fact_cleanup_receipt", None)
        if callback_error is not None:
            # Only an affirmative native receipt proves cleanup after failure.
            completion.owner_closed = cleanup is not None and cleanup.confirmed is True
            raise callback_error
        if cleanup is not None and cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Memory read cleanup is unconfirmed.")
        completion.owner_closed = True
        if (
            self._prepared._mounted_runtime.loading_result is not runtime
            or runtime._publication_metadata is not publication
        ):
            raise unavailable()
        self.require_selected_provider(provider)

    def session_owner(self, provider, *, readonly):
        self.require_selected_provider(provider)
        if self._publication is None or self._publication.storage_provider is not provider:
            raise unavailable()
        return provider.phase_session(readonly=readonly, expected_history=self._publication.history)

    def __call__(self, session, scope=None):
        self._scope.ensure_active()
        if session is not None and self._lane_authority is not None:
            self._lane_authority(session, scope)
            return
        if type(self._prepared) is _PreparedMemoryProfileProviderDatabase:
            from branespace.app.services.extensions.runtime.mounted.observations import (
                observe_runtime_publications,
            )

            publication = self._prepared._provider_currentness._published[0]
            with observe_runtime_publications(
                (publication,),
                storage_session=session,
                transaction_scope=scope,
            ) as observed:
                _revalidate_prepared_memory_profile_provider_database(
                    self._prepared,
                    runtime_observation=observed,
                )
        else:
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

    _prepared_type = _PreparedMemoryProviderDatabase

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
        "_lane_authority",
    )

    def __init__(
        self, prepared: _PreparedMemoryProviderDatabase, *, corpus_binding, lane_authority=None
    ) -> None:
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
        self._lane_authority = lane_authority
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
            type(prepared) is not self._prepared_type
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
            if type(self._prepared) is not self._prepared_type:
                raise ValueError
            scope = self._prepared._mounted_runtime.open_operation_scope()
            scope.ensure_active()

            def revalidate() -> None:
                scope.ensure_active()
                revalidate_in_session(None)

            revalidate_in_session = _MemoryProviderSessionAuthority(
                self._prepared,
                scope,
                lane_authority=self._lane_authority,
            )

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
    """The same callback lifetime, bound to exact profile preparation custody."""

    __slots__ = ()
    _prepared_type = _PreparedMemoryProfileProviderDatabase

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
    lane_authority=None,
) -> _MemoryProfileProviderDatabaseOperation:
    """Create an unentered Task-7 operation for one exact profile preparation."""

    return _MemoryProfileProviderDatabaseOperation(
        prepared,
        corpus_binding=corpus_binding,
        lane_authority=lane_authority,
    )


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
