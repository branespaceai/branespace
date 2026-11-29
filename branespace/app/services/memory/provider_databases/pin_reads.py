from __future__ import annotations

import inspect
import logging
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.runtime import PluginRuntimeOperationScope
from branespace.kernel.domain.memory.memory_active_generation_pins import (
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner

from .corpus_controller import SelectedMemoryCorpusController
from .dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
    MemoryProviderDatabaseSessionSnapshot,
)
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


def _report_pin_read_failure(error):
    """Retain bounded host evidence before the public fixed failure loses it."""
    with suppress(Exception):
        from branespace.app.services.relevance.maintenance.diagnostics import failure_evidence

        families, sites, database_errors = failure_evidence(error)
        logging.getLogger(__name__).warning(
            "memory_pin_read_failure exception_families=%s host_sites=%s database_errors=%s",
            families,
            sites,
            database_errors,
        )


def _read_prepared_memory_active_generation_pin_database(
    *,
    prepared: _PreparedMemoryActiveGenerationPinDatabase,
    work: Callable[[Any], Any],
    memory_scope_id: str,
    revalidate: Callable[[], None],
) -> Any:
    """Run exactly one host-owned read and close custody before returning output."""

    scope: PluginRuntimeOperationScope | None = None
    controller: SelectedMemoryCorpusController | None = None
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

        def revalidate_all(storage_session=None) -> None:
            scope.ensure_active()
            _revalidate_prepared_memory_active_generation_pin_database(
                prepared, storage_session=storage_session
            )
            revalidation_result = revalidate()
            if revalidation_result is not None:
                _close_invalid_result_no_raise(revalidation_result)
                raise ValueError

        revalidate_all()
        session_authority = None
        if type(prepared.binding) is MemoryRevectorizationActiveGenerationPinDatabaseBinding:
            from .commands import _MemoryProviderSessionAuthority

            def joined(session, transaction_scope):
                if transaction_scope is not None:
                    raise ValueError
                # A waiting writer can exclude new readers while this snapshot is open.
                revalidate_all(storage_session=session)

            session_authority = _MemoryProviderSessionAuthority(
                prepared, scope, lane_authority=joined
            )

        controller = SelectedMemoryCorpusController(
            storage_provider=runtime_storage_provider(
                prepared._app_home, prepared._mounted_runtime.loading_result
            ),
            owner=MemoryCorpusOwner(prepared.binding.provider_plugin_id, memory_scope_id),
            purpose="pin",
            generation_pin=None,
            causal_exclusion_id=prepared.binding.operation_nonce,
            require_authority=revalidate_all,
            require_session_authority=session_authority,
        ).__enter__()

        def synchronous_work(database: Any) -> Any:
            if session_authority is None:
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
        if session_authority is not None:
            # Check current authority again after the native snapshot has closed.
            revalidate_all()
        snapshot = controller.freeze_and_revoke()
        scope.revoke()
        if scope.active:
            raise ValueError
        _require_exact_one_shot_read_snapshot(snapshot)
        succeeded = True
    except Exception as error:
        _report_pin_read_failure(error)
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
    memory_scope_id: str,
    revalidate: Callable[[], None],
    revalidate_in_storage=None,
) -> Any:
    """Run one read bound to an already-selected exact profile contract route."""

    scope: PluginRuntimeOperationScope | None = None
    controller: SelectedMemoryCorpusController | None = None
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

        session_authority = None
        if revalidate_in_storage is not None:
            from .commands import _MemoryProviderSessionAuthority

            def joined(session, transaction_scope):
                if transaction_scope is not None:
                    raise ValueError
                scope.ensure_active()
                _revalidate_prepared_memory_profile_active_generation_pin_database(
                    prepared, storage_session=session
                )
                if revalidate_in_storage(session) is not None:
                    raise ValueError

            session_authority = _MemoryProviderSessionAuthority(
                prepared, scope, lane_authority=joined
            )

        # Enter, post-acquisition admission and result release belong to the
        # controller below. Do not duplicate its checks around inert setup.
        controller = SelectedMemoryCorpusController(
            storage_provider=runtime_storage_provider(
                prepared._app_home, prepared._mounted_runtime.loading_result
            ),
            owner=MemoryCorpusOwner(prepared.binding.provider_plugin_id, memory_scope_id),
            purpose="pin",
            generation_pin=None,
            causal_exclusion_id=prepared.binding.operation_nonce,
            require_authority=revalidate_all,
            require_session_authority=session_authority,
        ).__enter__()

        def synchronous_work(database: Any) -> Any:
            # The controller has just admitted this exact callback.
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
        # with_transaction rechecks the host after native cleanup before return.
        snapshot = controller.freeze_and_revoke()
        scope.revoke()
        if scope.active:
            raise ValueError
        _require_exact_one_shot_read_snapshot(snapshot)
        succeeded = True
    except Exception as error:
        _report_pin_read_failure(error)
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
    snapshot: MemoryProviderDatabaseOperationSnapshot,
) -> None:
    if (
        type(snapshot) is not MemoryProviderDatabaseOperationSnapshot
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
        type(session) is not MemoryProviderDatabaseSessionSnapshot
        or type(session.ordinal) is not int
        or session.ordinal != 1
        or type(session.mode) is not MemoryProviderDatabaseSessionMode
        or session.mode is not MemoryProviderDatabaseSessionMode.READ
        or type(session.outcome) is not MemoryProviderDatabaseSessionOutcome
        or session.outcome is not MemoryProviderDatabaseSessionOutcome.KNOWN_READ
        or session.cleanup_confirmed is not True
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
    controller: SelectedMemoryCorpusController | None,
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
