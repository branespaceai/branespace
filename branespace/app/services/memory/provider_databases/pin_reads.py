from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from branespace.app.services.extensions.runtime import PluginRuntimeOperationScope
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MemoryProviderDatabaseControllerSnapshot as SQLiteMemoryProviderDatabaseControllerSnapshot,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MemoryProviderDatabaseSessionOutcome as SQLiteMemoryProviderDatabaseSessionOutcome,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MemoryProviderDatabaseSessionSnapshot as SQLiteMemoryProviderDatabaseSessionSnapshot,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    SQLiteMemoryProviderDatabaseController,
    seal_existing_memory_active_generation_pin_database,
)
from branespace.kernel.domain.memory.memory_operations import MemoryProviderDatabaseMode

from .queries import (
    _PreparedMemoryActiveGenerationPinDatabase,
    _PreparedMemoryProfileActiveGenerationPinDatabase,
    _revalidate_prepared_memory_active_generation_pin_database,
    _revalidate_prepared_memory_profile_active_generation_pin_database,
)

MEMORY_ACTIVE_GENERATION_PIN_DATABASE_READ_UNAVAILABLE_REASON = (
    "memory active-generation pin database read unavailable."
)


class MemoryActiveGenerationPinDatabaseReadUnavailable(RuntimeError):
    """Fixed internal failure for the one-shot active-generation database read."""


def _read_prepared_memory_active_generation_pin_database(
    *,
    prepared: _PreparedMemoryActiveGenerationPinDatabase,
    work: Callable[[Any], Any],
    revalidate: Callable[[], None],
) -> Any:
    """Run exactly one host-owned read and close custody before returning output."""

    scope: PluginRuntimeOperationScope | None = None
    controller: SQLiteMemoryProviderDatabaseController | None = None
    result: Any = None
    succeeded = False
    try:
        if type(prepared) is not _PreparedMemoryActiveGenerationPinDatabase:
            raise ValueError
        if (
            not callable(work)
            or _is_async_or_streaming_callable(work)
            or not callable(revalidate)
            or _is_async_or_streaming_callable(revalidate)
        ):
            raise ValueError
        scope = prepared._mounted_runtime.open_operation_scope()
        scope.ensure_active()

        def revalidate_all() -> None:
            scope.ensure_active()
            _revalidate_prepared_memory_active_generation_pin_database(prepared)
            revalidation_result = revalidate()
            if revalidation_result is not None:
                _close_invalid_result_no_raise(revalidation_result)
                raise ValueError

        revalidate_all()
        sqlite_binding = seal_existing_memory_active_generation_pin_database(
            app_home=prepared._app_home,
            binding=prepared.binding,
        )

        controller = SQLiteMemoryProviderDatabaseController(
            binding=sqlite_binding,
            cancelled=lambda: not scope.active,
            revalidate=revalidate_all,
        )
        if controller.mode is not MemoryProviderDatabaseMode.READ:
            raise ValueError

        def synchronous_work(database: Any) -> Any:
            revalidate_all()
            callback_result = work(database)
            if (
                inspect.isawaitable(callback_result)
                or inspect.isgenerator(callback_result)
                or inspect.isasyncgen(callback_result)
            ):
                _close_invalid_result_no_raise(callback_result)
                raise ValueError
            return callback_result

        result = controller.with_transaction(synchronous_work)
        snapshot = controller.freeze_and_revoke()
        scope.revoke()
        if scope.active:
            raise ValueError
        _require_exact_one_shot_read_snapshot(snapshot)
        succeeded = True
    except Exception:
        pass
    except BaseException:
        _interrupt_controller_no_raise(controller)
        _revoke_scope_no_raise(scope)
        raise
    finally:
        _interrupt_controller_no_raise(controller)
        _revoke_scope_no_raise(scope)
    if not succeeded:
        raise _pin_read_unavailable() from None
    return result


def _read_prepared_memory_profile_active_generation_pin_database(
    *,
    prepared: _PreparedMemoryProfileActiveGenerationPinDatabase,
    work: Callable[[Any], Any],
    revalidate: Callable[[], None],
) -> Any:
    """Run one read bound to an already-selected exact profile contract route."""

    scope: PluginRuntimeOperationScope | None = None
    controller: SQLiteMemoryProviderDatabaseController | None = None
    result: Any = None
    succeeded = False
    try:
        if type(prepared) is not _PreparedMemoryProfileActiveGenerationPinDatabase:
            raise ValueError
        if (
            not callable(work)
            or _is_async_or_streaming_callable(work)
            or not callable(revalidate)
            or _is_async_or_streaming_callable(revalidate)
        ):
            raise ValueError
        scope = prepared._mounted_runtime.open_operation_scope()
        scope.ensure_active()

        def revalidate_all() -> None:
            scope.ensure_active()
            _revalidate_prepared_memory_profile_active_generation_pin_database(prepared)
            revalidation_result = revalidate()
            if revalidation_result is not None:
                _close_invalid_result_no_raise(revalidation_result)
                raise ValueError

        revalidate_all()
        sqlite_binding = seal_existing_memory_active_generation_pin_database(
            app_home=prepared._app_home,
            binding=prepared.binding,
        )

        # Full host currentness is explicit around this one-shot read. The
        # controller still owns the database deadline and scope cancellation.
        controller = SQLiteMemoryProviderDatabaseController(
            binding=sqlite_binding,
            cancelled=lambda: not scope.active,
        )
        if controller.mode is not MemoryProviderDatabaseMode.READ:
            raise ValueError

        def synchronous_work(database: Any) -> Any:
            revalidate_all()
            callback_result = work(database)
            if (
                inspect.isawaitable(callback_result)
                or inspect.isgenerator(callback_result)
                or inspect.isasyncgen(callback_result)
            ):
                _close_invalid_result_no_raise(callback_result)
                raise ValueError
            return callback_result

        result = controller.with_transaction(synchronous_work)
        # Never release a result that crossed a host-currentness change.
        revalidate_all()
        snapshot = controller.freeze_and_revoke()
        scope.revoke()
        if scope.active:
            raise ValueError
        _require_exact_one_shot_read_snapshot(snapshot)
        succeeded = True
    except Exception:
        pass
    except BaseException:
        _interrupt_controller_no_raise(controller)
        _revoke_scope_no_raise(scope)
        raise
    finally:
        _interrupt_controller_no_raise(controller)
        _revoke_scope_no_raise(scope)
    if not succeeded:
        raise _pin_read_unavailable() from None
    return result


def _require_exact_one_shot_read_snapshot(
    snapshot: SQLiteMemoryProviderDatabaseControllerSnapshot,
) -> None:
    if (
        type(snapshot) is not SQLiteMemoryProviderDatabaseControllerSnapshot
        or type(snapshot.sessions) is not tuple
        or len(snapshot.sessions) != 1
        or type(snapshot.revoked) is not bool
        or not snapshot.revoked
        or type(snapshot.outcome_unknown) is not bool
        or snapshot.outcome_unknown
    ):
        raise ValueError
    session = snapshot.sessions[0]
    if (
        type(session) is not SQLiteMemoryProviderDatabaseSessionSnapshot
        or type(session.ordinal) is not int
        or session.ordinal != 1
        or type(session.mode) is not MemoryProviderDatabaseMode
        or session.mode is not MemoryProviderDatabaseMode.READ
        or type(session.outcome) is not SQLiteMemoryProviderDatabaseSessionOutcome
        or session.outcome is not SQLiteMemoryProviderDatabaseSessionOutcome.KNOWN_READ
    ):
        raise ValueError


def _is_async_or_streaming_callable(value: Any) -> bool:
    if (
        inspect.iscoroutinefunction(value)
        or inspect.isgeneratorfunction(value)
        or inspect.isasyncgenfunction(value)
    ):
        return True
    declared_call = inspect.getattr_static(type(value), "__call__", None)
    return callable(value) and (
        inspect.iscoroutinefunction(declared_call)
        or inspect.isgeneratorfunction(declared_call)
        or inspect.isasyncgenfunction(declared_call)
    )


def _close_invalid_result_no_raise(value: Any) -> None:
    if not (inspect.iscoroutine(value) or inspect.isgenerator(value)):
        return
    try:
        value.close()
    except BaseException:
        return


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


def _pin_read_unavailable() -> MemoryActiveGenerationPinDatabaseReadUnavailable:
    return MemoryActiveGenerationPinDatabaseReadUnavailable(
        MEMORY_ACTIVE_GENERATION_PIN_DATABASE_READ_UNAVAILABLE_REASON
    )


__all__: tuple[str, ...] = ()
