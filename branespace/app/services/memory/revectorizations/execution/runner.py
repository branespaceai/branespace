from __future__ import annotations

from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseOperation,
    _open_memory_provider_database,
)
from branespace.app.services.memory.provider_databases.rebuild_binding import (
    MemoryRebuildOperationBinding,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.common.memory_corpus.coordination import (
    acquire_memory_active_generation_exclusive_scope_fence,
    try_acquire_memory_active_generation_shared_scope_fence,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.memory.memory_operations import MemoryRevectorizeRequest
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutProvisioner
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from ..provider.checkpoints import (
    _checkpoint_memory_revectorization_provider_attempt,
    _MemoryRevectorizationCheckpointUnavailable,
    _reserve_memory_revectorization_cutover,
)
from ..provider.context import (
    _MemoryRevectorizationKnownPrivateOutcome,
    _MemoryRevectorizationProviderContextController,
    _MemoryRevectorizationProviderContextPhase,
    _MemoryRevectorizationProviderContextSnapshot,
)
from .acquisition import (
    _acquire_memory_revectorization_job,
    _MemoryRevectorizationJobAcquisition,
    _MemoryRevectorizationJobAcquisitionLane,
    _MemoryRevectorizationJobAcquisitionResultState,
    _revalidate_loaded_job_authorization,
)
from .reacquisition import (
    _MemoryRevectorizationReacquiredProviderAttempt,
    _MemoryRevectorizationReacquisitionUnavailable,
    _reacquire_memory_revectorization_provider_attempt,
)
from .terminal_reconciliation import (
    _MemoryRevectorizationTerminalKind,
    _MemoryRevectorizationTerminalReconciliationState,
    _reconcile_memory_revectorization_terminal,
)

__all__: tuple[str, ...] = ()

_TERMINAL_COMMITTED_REASON = "Memory revectorization runner terminal committed."
_REACQUIRE_REQUIRED_REASON = "Memory revectorization runner reacquisition required."
_LIVE_UNAVAILABLE_REASON = "Memory revectorization runner live attempt unavailable."
_OUTCOME_UNKNOWN_REASON = "Memory revectorization runner outcome unknown."


class _MemoryRevectorizationRunnerResultState(StrEnum):
    TERMINAL_COMMITTED = "terminal_committed"
    REACQUIRE_REQUIRED = "reacquire_required"
    LIVE_UNAVAILABLE = "live_unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationRunnerResult:
    """Closed result for one synchronous, operation-specific Job attempt."""

    state: _MemoryRevectorizationRunnerResultState
    reason: str
    next_lane: _MemoryRevectorizationJobAcquisitionLane | None = None
    terminal_job_state: JobState | None = None
    reconcile_native_preparation: bool = False
    reconcile_native_readiness: bool = False

    def __post_init__(self) -> None:
        if type(self.state) is not _MemoryRevectorizationRunnerResultState:
            raise ValueError(_LIVE_UNAVAILABLE_REASON)
        if (
            type(self.reconcile_native_preparation) is not bool
            or type(self.reconcile_native_readiness) is not bool
            or (
                self.reconcile_native_preparation
                and self.state is not _MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN
            )
            or (self.reconcile_native_readiness and not self.reconcile_native_preparation)
        ):
            raise ValueError(_LIVE_UNAVAILABLE_REASON)
        expected_reason = {
            _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED: (
                _TERMINAL_COMMITTED_REASON
            ),
            _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED: (
                _REACQUIRE_REQUIRED_REASON
            ),
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE: (_LIVE_UNAVAILABLE_REASON),
            _MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN: (_OUTCOME_UNKNOWN_REASON),
        }[self.state]
        if self.reason != expected_reason:
            raise ValueError(_LIVE_UNAVAILABLE_REASON)
        if self.state is _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED:
            if self.next_lane is not None or self.terminal_job_state not in (
                JobState.COMPLETED,
                JobState.CANCELLED,
            ):
                raise ValueError(_LIVE_UNAVAILABLE_REASON)
        elif self.state is _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED:
            if (
                self.next_lane
                not in (
                    _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION,
                    _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION,
                )
                or self.terminal_job_state is not None
            ):
                raise ValueError(_LIVE_UNAVAILABLE_REASON)
        elif self.next_lane is not None or self.terminal_job_state is not None:
            raise ValueError(_LIVE_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory revectorization runner result>"


def _run_memory_revectorization_job_once(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    job_id: str,
    lane: _MemoryRevectorizationJobAcquisitionLane,
    native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
) -> _MemoryRevectorizationRunnerResult:
    """Run one exact Memory revectorization lane without a generic worker seam."""

    try:
        exact_home, source_roots = _require_host_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
    except Exception:
        return _result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)

    acquired = _acquire_memory_revectorization_job(
        storage_provider=runtime_storage_provider(exact_home, mounted_runtime.loading_result),
        app_home=exact_home,
        job_id=job_id,
        lane=lane,
    )
    if acquired.state is _MemoryRevectorizationJobAcquisitionResultState.OUTCOME_UNKNOWN:
        return _result(_MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN)
    if acquired.state is not _MemoryRevectorizationJobAcquisitionResultState.ACQUIRED:
        try:
            next_lane = _stale_active_lane_successor(
                storage_provider=runtime_storage_provider(
                    exact_home, mounted_runtime.loading_result
                ),
                app_home=exact_home,
                job_id=job_id,
                requested_lane=lane,
            )
        except TransactionOutcomeUnknownError:
            return _result(_MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN)
        if next_lane is not None:
            return _result(
                _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED,
                next_lane=next_lane,
            )
        return _result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)
    acquisition = acquired.acquisition
    if type(acquisition) is not _MemoryRevectorizationJobAcquisition:
        return _result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)

    attempt: _MemoryRevectorizationReacquiredProviderAttempt | None = None
    generation_fence = None
    operation: MemoryProviderDatabaseOperation | None = None
    controller: _MemoryRevectorizationProviderContextController | None = None
    try:
        generation_fence = acquire_memory_active_generation_exclusive_scope_fence(
            app_home=exact_home,
            provider_plugin_id=acquisition.authorization_record.provider_plugin_id,
            memory_scope_id=acquisition.authorization_record.memory_scope_id,
        )
        # Reacquisition resolves every mutable provider, grant, setting, and
        # active-generation fact after any wait behind a preflight owner.
        attempt = _reacquire_memory_revectorization_provider_attempt(
            app_home=exact_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            acquisition=acquisition,
        )
        request = MemoryRevectorizeRequest.from_payload({"schema_version": 1})
        dispatch_fence = _embedding_dispatch_fence(
            app_home=exact_home,
            mounted_runtime=mounted_runtime,
            attempt=attempt,
        )
        operation = _open_memory_provider_database(
            attempt.prepared_database,
            corpus_binding=MemoryRebuildOperationBinding(
                attempt,
                on_read_page=(None if dispatch_fence is None else dispatch_fence.observe_read_page),
                on_stage_commit_page=(
                    None if dispatch_fence is None else dispatch_fence.stage_commit_page
                ),
                on_commit_page=(
                    None if dispatch_fence is None else dispatch_fence.settle_in_commit_transaction
                ),
            ),
        )
        operation.__enter__()
        controller = _provider_context_controller(
            native_vector_layouts=native_vector_layouts,
            app_home=exact_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            attempt=attempt,
            operation=operation,
            dispatch_fence=dispatch_fence,
        )
        context = controller.claim_provider_context()
        try:
            attempt.handler_certificate._invoke_certified(
                database_operation=operation,
                request=request,
                provider_context=context,
                on_handler_return=controller.interrupt,
            )
        except Exception:
            pass
        except BaseException:
            _interrupt_no_raise(controller, operation, attempt)
            raise

        fatal = controller.fatal_base_exception
        if fatal is not None and not isinstance(fatal, Exception):
            _interrupt_no_raise(controller, operation, attempt)
            raise fatal

        try:
            context_snapshot = controller.freeze()
        except Exception:
            context_snapshot = None
            with suppress(BaseException):
                controller.interrupt()
        except BaseException:
            _interrupt_no_raise(controller, operation, attempt)
            raise

        database_snapshot = None
        database_close_failed = False
        try:
            database_snapshot = operation.freeze_and_revoke()
        except Exception:
            database_close_failed = True
        except BaseException:
            _interrupt_no_raise(controller, operation, attempt)
            raise
        finally:
            attempt._revoke()

        proof_outcome = _exact_private_outcome(
            controller=controller,
            snapshot=context_snapshot,
        )
        if proof_outcome is not None:
            return _result_from_proof(
                app_home=exact_home,
                attempt=attempt,
                outcome=proof_outcome,
            )
        if (
            context_snapshot is None
            or context_snapshot.outcome_unknown
            or database_close_failed
            or (database_snapshot is not None and database_snapshot.outcome_unknown)
        ):
            reconcile_native = (
                context_snapshot is not None
                and context_snapshot.native_preparation_outcome_unknown
                and not database_close_failed
                and (database_snapshot is None or not database_snapshot.outcome_unknown)
                and attempt.phase is _MemoryRevectorizationProviderContextPhase.BUILD
                and (dispatch_fence is None or not dispatch_fence.has_pending)
            )
            reconcile_readiness = bool(
                reconcile_native
                and context_snapshot is not None
                and context_snapshot.native_preparation_readiness_unavailable
            )
            return _result(
                _MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN,
                reconcile_native_preparation=reconcile_native,
                reconcile_native_readiness=reconcile_readiness,
            )

        next_lane = _monotonic_next_lane(
            app_home=exact_home,
            source_roots=source_roots,
            attempt=attempt,
        )
        if next_lane is not None:
            return _result(
                _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED,
                next_lane=next_lane,
            )
        # A response is contract evidence only.  Even a valid "activated"
        # response cannot replace the controller-owned private outcome proof.
        return _result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)
    except _MemoryRevectorizationReacquisitionUnavailable:
        _interrupt_no_raise(controller, operation, attempt)
        return _result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)
    except TransactionOutcomeUnknownError:
        _interrupt_no_raise(controller, operation, attempt)
        return _result(_MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN)
    except Exception:
        _interrupt_no_raise(controller, operation, attempt)
        return _result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)
    except BaseException:
        _interrupt_no_raise(controller, operation, attempt)
        raise
    finally:
        if generation_fence is not None:
            with suppress(BaseException):
                generation_fence.release()


def _try_acquire_memory_revectorization_shared_scope_fence(
    *,
    app_home: Path,
    provider_plugin_id: str,
    memory_scope_id: str,
):
    return try_acquire_memory_active_generation_shared_scope_fence(
        app_home=app_home,
        provider_plugin_id=provider_plugin_id,
        memory_scope_id=memory_scope_id,
    )


def _embedding_dispatch_fence(
    *,
    app_home: Path,
    mounted_runtime: MountedPluginRuntime,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
):
    if attempt.phase is not _MemoryRevectorizationProviderContextPhase.BUILD:
        return None
    from .dispatch_fence import _MemoryRevectorizationEmbeddingDispatchFence

    return _MemoryRevectorizationEmbeddingDispatchFence(
        storage_provider=runtime_storage_provider(app_home, mounted_runtime.loading_result),
        attempt=attempt,
    )


def _provider_context_controller(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    operation: MemoryProviderDatabaseOperation,
    native_vector_layouts: MemoryNativeVectorLayoutProvisioner | None = None,
    dispatch_fence=None,
) -> _MemoryRevectorizationProviderContextController:
    acquisition = attempt.acquisition
    reserve_cutover = None
    if attempt.phase in (
        _MemoryRevectorizationProviderContextPhase.BUILD,
        _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION,
    ):

        def reserve_cutover():
            return _reserve_memory_revectorization_cutover(
                app_home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                attempt=attempt,
            )

    from .native_layouts import prepare_rebuild_generation

    build_phase = attempt.phase is _MemoryRevectorizationProviderContextPhase.BUILD
    return _MemoryRevectorizationProviderContextController(
        host_prepare_generation=(
            None
            if native_vector_layouts is None or not build_phase
            else lambda: prepare_rebuild_generation(attempt, native_vector_layouts)
        ),
        host_build_index=(
            None
            if native_vector_layouts is None or not build_phase
            else lambda: prepare_rebuild_generation(
                attempt, native_vector_layouts, build_index=True
            )
        ),
        host_embedding_dispatch=dispatch_fence,
        app_home=app_home,
        plugin_source_roots=source_roots,
        job_id=acquisition.job.id,
        job_authorization_digest=(acquisition.authorization_record.authorization_digest),
        acquisition_generation=acquisition.acquisition_generation,
        phase=attempt.phase,
        memory_scope_id=acquisition.authorization_record.memory_scope_id,
        operation_binding_digest=attempt.binding.digest,
        desired_embedding_settings_revision=(attempt.desired_embedding_settings_revision),
        source_vector_space=attempt.source_vector_space,
        target_vector_space=attempt.target_vector_space,
        active_generation_role=attempt.active_generation_role,
        active_generation_pin=attempt._claim_active_generation_pin(),
        provider_database=operation.provider_context,
        mounted_runtime=mounted_runtime,
        document_embedding_child=attempt.document_embedding_child,
        command_origin=acquisition.metadata.payload["command_origin"],
        host_checkpoint=lambda: _checkpoint_memory_revectorization_provider_attempt(
            app_home=app_home,
            plugin_source_roots=source_roots,
            attempt=attempt,
        ),
        host_reserve_cutover=reserve_cutover,
    )


def _exact_private_outcome(
    *,
    controller: _MemoryRevectorizationProviderContextController,
    snapshot: _MemoryRevectorizationProviderContextSnapshot | None,
) -> _MemoryRevectorizationKnownPrivateOutcome | None:
    if type(snapshot) is not _MemoryRevectorizationProviderContextSnapshot:
        return None
    outcome = snapshot.known_private_outcome
    if type(outcome) is not _MemoryRevectorizationKnownPrivateOutcome:
        return None
    try:
        controller.require_exact_private_outcome_proof(
            snapshot=snapshot,
            expected_outcome=outcome,
        )
    except Exception:
        return None
    return outcome


def _result_from_proof(
    *,
    app_home: Path,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
    outcome: _MemoryRevectorizationKnownPrivateOutcome,
) -> _MemoryRevectorizationRunnerResult:
    phase = attempt.phase
    if (
        phase is _MemoryRevectorizationProviderContextPhase.BUILD
        and outcome is _MemoryRevectorizationKnownPrivateOutcome.PROMOTION_COMMITTED
    ):
        return _result(
            _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED,
            next_lane=(_MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION),
        )

    terminal_kind: _MemoryRevectorizationTerminalKind | None = None
    terminal_job_state: JobState | None = None
    if (
        phase is _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION
        and outcome is _MemoryRevectorizationKnownPrivateOutcome.PROMOTION_COMMITTED
    ) or (
        phase is _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION
        and outcome is _MemoryRevectorizationKnownPrivateOutcome.PROMOTION_CONFIRMED
    ):
        terminal_kind = _MemoryRevectorizationTerminalKind.PROMOTION
        terminal_job_state = JobState.COMPLETED
    elif (
        phase is _MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION
        and outcome is _MemoryRevectorizationKnownPrivateOutcome.ABANDONMENT_COMMITTED
    ):
        terminal_kind = _MemoryRevectorizationTerminalKind.ABANDONMENT
        terminal_job_state = JobState.CANCELLED
    if terminal_kind is None or terminal_job_state is None:
        return _result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)

    reconciled = _reconcile_memory_revectorization_terminal(
        storage_provider=runtime_storage_provider(
            app_home, attempt.prepared_database._mounted_runtime.loading_result
        ),
        app_home=app_home,
        acquisition=attempt.acquisition,
        terminal_kind=terminal_kind,
    )
    if reconciled.state is _MemoryRevectorizationTerminalReconciliationState.COMMITTED:
        return _result(
            _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED,
            terminal_job_state=terminal_job_state,
        )
    if reconciled.state is (_MemoryRevectorizationTerminalReconciliationState.OUTCOME_UNKNOWN):
        return _result(_MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN)
    return _result(_MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE)


def _monotonic_next_lane(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    attempt: _MemoryRevectorizationReacquiredProviderAttempt,
) -> _MemoryRevectorizationJobAcquisitionLane | None:
    if attempt.acquisition.authorization_record.state is not (
        MemoryRevectorizeJobAuthorizationState.ACTIVE
    ):
        return None
    try:
        checkpoint = _checkpoint_memory_revectorization_provider_attempt(
            app_home=app_home,
            plugin_source_roots=source_roots,
            attempt=attempt,
        )
    except _MemoryRevectorizationCheckpointUnavailable:
        return None
    state = checkpoint.authorization_state
    return {
        MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED: (
            _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION
        ),
        MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED: (
            _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
        ),
    }.get(state)


def _stale_active_lane_successor(
    *,
    storage_provider: ConversationStorageProvider,
    app_home: Path,
    job_id: str,
    requested_lane: _MemoryRevectorizationJobAcquisitionLane,
) -> _MemoryRevectorizationJobAcquisitionLane | None:
    """Classify only an exact ACTIVE acquisition that lost a monotonic race."""

    if requested_lane is not _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH:
        return None
    try:
        with storage_provider.session() as session:
            transactions = session
            runtime_store = session.runtime
            authorization_store = session.memory_authorizations
            with transactions.transaction():
                job = runtime_store.get_job(job_id)
                record = authorization_store.get(job_id)
                state = None if record is None else record.state
                successor = {
                    MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED: (
                        _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION
                    ),
                    MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED: (
                        _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
                    ),
                }.get(state)
                if successor is None:
                    return None
                _revalidate_loaded_job_authorization(
                    job=job,
                    record=record,
                    lane=successor,
                )
                return successor
    except TransactionOutcomeUnknownError:
        raise
    except Exception:
        return None


def _interrupt_no_raise(
    controller: _MemoryRevectorizationProviderContextController | None,
    operation: MemoryProviderDatabaseOperation | None,
    attempt: _MemoryRevectorizationReacquiredProviderAttempt | None,
) -> None:
    if type(controller) is _MemoryRevectorizationProviderContextController:
        with suppress(BaseException):
            controller.interrupt()
    if type(operation) is MemoryProviderDatabaseOperation:
        with suppress(BaseException):
            operation.interrupt_and_revoke()
    if type(attempt) is _MemoryRevectorizationReacquiredProviderAttempt:
        with suppress(BaseException):
            attempt._revoke()


def _require_host_inputs(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
) -> tuple[Path, tuple[Path, ...]]:
    if not isinstance(app_home, Path) or isinstance(
        plugin_source_roots,
        str | bytes | Path,
    ):
        raise ValueError
    home = resolve_home(app_home)
    roots = tuple(Path(root).expanduser() for root in plugin_source_roots)
    if (
        not roots
        or type(mounted_runtime) is not MountedPluginRuntime
        or not mounted_runtime._matches_host_identity(
            app_home=home,
            source_roots=roots,
        )
    ):
        raise ValueError
    return home, roots


def _result(
    state: _MemoryRevectorizationRunnerResultState,
    *,
    next_lane: _MemoryRevectorizationJobAcquisitionLane | None = None,
    terminal_job_state: JobState | None = None,
    reconcile_native_preparation: bool = False,
    reconcile_native_readiness: bool = False,
) -> _MemoryRevectorizationRunnerResult:
    reason = {
        _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED: (_TERMINAL_COMMITTED_REASON),
        _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED: (_REACQUIRE_REQUIRED_REASON),
        _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE: (_LIVE_UNAVAILABLE_REASON),
        _MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN: (_OUTCOME_UNKNOWN_REASON),
    }[state]
    return _MemoryRevectorizationRunnerResult(
        state=state,
        reason=reason,
        next_lane=next_lane,
        terminal_job_state=terminal_job_state,
        reconcile_native_preparation=reconcile_native_preparation,
        reconcile_native_readiness=reconcile_native_readiness,
    )
