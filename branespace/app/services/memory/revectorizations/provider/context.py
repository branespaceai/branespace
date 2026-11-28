from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from threading import RLock, get_ident
from typing import Any
from uuid import uuid4

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _VolatileMemoryActiveGenerationPin,
)
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseContext,
)
from branespace.app.services.models.embedding.bound_invocations import (
    _invoke_presealed_model_embedding,
    _PresealedModelEmbeddingChild,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingResponse
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
)

from .access import _MemoryRevectorizationProviderContext
from .contracts import (
    _CONTEXT_OUTCOME_UNKNOWN_REASON as _CONTEXT_OUTCOME_UNKNOWN_REASON,
)
from .contracts import (
    _CONTEXT_UNAVAILABLE_REASON as _CONTEXT_UNAVAILABLE_REASON,
)
from .contracts import (
    _LIVE_AUTHORIZATION_STATES as _LIVE_AUTHORIZATION_STATES,
)
from .contracts import (
    _SHA256_DIGEST_PATTERN as _SHA256_DIGEST_PATTERN,
)
from .contracts import (
    _close_escaped_callable_result,
    _context_outcome_unknown,
    _context_unavailable,
    _expected_state_for_phase,
    _finalize_embedding_dispatch,
    _is_escaped_async_or_generator,
    _MemoryRevectorizationActiveGenerationRole,
    _MemoryRevectorizationContextCheckpoint,
    _MemoryRevectorizationContextOutcomeUnknown,
    _MemoryRevectorizationContextUnavailable,
    _MemoryRevectorizationKnownPrivateOutcome,
    _MemoryRevectorizationPrivateOutcomeProof,
    _MemoryRevectorizationProviderContextPhase,
    _MemoryRevectorizationProviderContextSnapshot,
    _MemoryRevectorizationTargetVectorSpace,
    _MemoryRevectorizationVectorSpaceIdentity,
    _rejects_async_or_generator_callable,
    _rejects_embedding_dispatch_fence,
    _require_identifier,
    _require_sha256_digest,
    _require_source_roots,
    _require_uuid,
    _validate_embedding_child,
    _validate_phase_role,
)

__all__: tuple[str, ...] = ()

_COMMAND_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)


class _MemoryRevectorizationProviderContextController:
    """Owner-thread, one-invocation, revocable database/model/cutover fence."""

    __slots__ = (
        "_active",
        "_active_generation_pin",
        "_active_generation_role_value",
        "_app_home",
        "_claimed",
        "_command_origin",
        "_database_confirmation",
        "_database_in_flight",
        "_desired_embedding_settings_revision",
        "_document_embedding_child",
        "_embedding_in_flight",
        "_embedding_requires_private_commit",
        "_failure_state",
        "_fatal_base_exception",
        "_host_checkpoint",
        "_host_prepare_generation",
        "_host_build_index",
        "_host_embedding_dispatch",
        "_index_prepared",
        "_native_preparation_outcome_unknown",
        "_native_preparation_readiness_unavailable",
        "_preparation_in_flight",
        "_generation_prepared",
        "_host_reserve_cutover",
        "_job_authorization_digest",
        "_job_id",
        "_known_private_outcome",
        "_lock",
        "_memory_scope_id",
        "_mounted_runtime",
        "_operation_binding_digest",
        "_outcome_unknown",
        "_owner_thread_id",
        "_phase",
        "_plugin_source_roots",
        "_private_outcome_proof",
        "_provider_database",
        "_snapshot",
        "_source_confirmation_committed",
        "_source_vector_space",
        "_target_vector_space",
        "_terminal_in_flight",
        "_terminal_invoked",
        "_acquisition_generation",
        "_proof_owner",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        job_id: str,
        job_authorization_digest: str,
        acquisition_generation: int,
        phase: _MemoryRevectorizationProviderContextPhase,
        memory_scope_id: str,
        operation_binding_digest: str,
        desired_embedding_settings_revision: str,
        source_vector_space: _MemoryRevectorizationVectorSpaceIdentity,
        target_vector_space: _MemoryRevectorizationTargetVectorSpace,
        active_generation_role: _MemoryRevectorizationActiveGenerationRole,
        active_generation_pin: _VolatileMemoryActiveGenerationPin,
        provider_database: MemoryProviderDatabaseContext,
        mounted_runtime: MountedPluginRuntime,
        document_embedding_child: _PresealedModelEmbeddingChild | None,
        command_origin: str,
        host_checkpoint: Callable[[], _MemoryRevectorizationContextCheckpoint],
        host_reserve_cutover: (Callable[[], _MemoryRevectorizationContextCheckpoint] | None),
        host_prepare_generation: Callable[[], None] | None = None,
        host_build_index: Callable[[], None] | None = None,
        host_embedding_dispatch: Any = None,
    ) -> None:
        try:
            if not isinstance(app_home, Path):
                raise ValueError
            source_roots = _require_source_roots(plugin_source_roots)
            _require_uuid(job_id)
            _require_sha256_digest(job_authorization_digest)
            if type(acquisition_generation) is not int or acquisition_generation < 1:
                raise ValueError
            if type(phase) is not _MemoryRevectorizationProviderContextPhase:
                raise ValueError
            _require_identifier(memory_scope_id)
            _require_sha256_digest(operation_binding_digest)
            _require_identifier(desired_embedding_settings_revision)
            if type(source_vector_space) is not _MemoryRevectorizationVectorSpaceIdentity:
                raise ValueError
            if type(target_vector_space) is not _MemoryRevectorizationTargetVectorSpace:
                raise ValueError
            if (
                type(active_generation_role) is not _MemoryRevectorizationActiveGenerationRole
                or type(active_generation_pin) is not _VolatileMemoryActiveGenerationPin
                or type(provider_database) is not MemoryProviderDatabaseContext
                or type(mounted_runtime) is not MountedPluginRuntime
                or type(command_origin) is not str
                or command_origin not in _COMMAND_ORIGINS
                or _rejects_async_or_generator_callable(host_checkpoint)
            ):
                raise ValueError
            if phase in (
                _MemoryRevectorizationProviderContextPhase.BUILD,
                _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION,
            ):
                if _rejects_async_or_generator_callable(host_reserve_cutover):
                    raise ValueError
            elif host_reserve_cutover is not None:
                raise ValueError
            _validate_phase_role(
                phase=phase,
                role=active_generation_role,
            )
            if (host_prepare_generation is None) != (host_build_index is None):
                raise ValueError
            if any(
                callback is not None and _rejects_async_or_generator_callable(callback)
                for callback in (host_prepare_generation, host_build_index)
            ) or _rejects_embedding_dispatch_fence(host_embedding_dispatch):
                raise ValueError
            _validate_embedding_child(
                phase=phase,
                child=document_embedding_child,
                target=target_vector_space,
            )
        except Exception:
            with suppress(BaseException):
                active_generation_pin._revoke()
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON) from None

        self._active = True
        self._active_generation_pin = active_generation_pin
        self._active_generation_role_value = active_generation_role
        self._app_home = resolve_home(app_home)
        self._claimed = False
        self._command_origin = command_origin
        self._database_confirmation = False
        self._database_in_flight = False
        self._desired_embedding_settings_revision = desired_embedding_settings_revision
        self._document_embedding_child = document_embedding_child
        self._embedding_in_flight = False
        self._embedding_requires_private_commit = False
        self._failure_state: str | None = None
        self._fatal_base_exception: BaseException | None = None
        self._host_checkpoint = host_checkpoint
        self._host_prepare_generation = host_prepare_generation
        self._host_build_index = host_build_index
        self._host_embedding_dispatch = host_embedding_dispatch
        self._index_prepared = host_build_index is None
        self._native_preparation_outcome_unknown = False
        self._native_preparation_readiness_unavailable = False
        self._preparation_in_flight = False
        self._generation_prepared = host_prepare_generation is None
        self._host_reserve_cutover = host_reserve_cutover
        self._job_authorization_digest = job_authorization_digest
        self._job_id = job_id
        self._known_private_outcome: _MemoryRevectorizationKnownPrivateOutcome | None = None
        self._lock = RLock()
        self._memory_scope_id = memory_scope_id
        self._operation_binding_digest = operation_binding_digest
        self._outcome_unknown = False
        self._owner_thread_id = get_ident()
        self._phase = phase
        self._plugin_source_roots = source_roots
        self._private_outcome_proof: _MemoryRevectorizationPrivateOutcomeProof | None = None
        self._provider_database = provider_database
        self._mounted_runtime = mounted_runtime
        self._snapshot: _MemoryRevectorizationProviderContextSnapshot | None = None
        self._source_confirmation_committed = False
        self._source_vector_space = source_vector_space
        self._target_vector_space = target_vector_space
        self._terminal_in_flight = False
        self._terminal_invoked = False
        self._acquisition_generation = acquisition_generation
        self._proof_owner = object()

    def claim_provider_context(self) -> _MemoryRevectorizationProviderContext:
        """Issue the one provider facade owned by this controller."""

        with self._lock:
            if (
                not self._active
                or get_ident() != self._owner_thread_id
                or self._claimed
                or self._failure_state is not None
                or self._outcome_unknown
            ):
                raise _context_unavailable() from None
            self._claimed = True
        return _MemoryRevectorizationProviderContext(controller=self)

    @property
    def fatal_base_exception(self) -> BaseException | None:
        with self._lock:
            return self._fatal_base_exception

    def freeze(self) -> _MemoryRevectorizationProviderContextSnapshot:
        with self._lock:
            if get_ident() != self._owner_thread_id:
                self._mark_failure_locked("provider_failed")
            if self._activity_in_flight_locked():
                self._mark_outcome_unknown_locked(None)
            if (
                self._host_embedding_dispatch is not None
                and self._host_embedding_dispatch.has_pending
                and self._known_private_outcome is None
            ):
                self._mark_outcome_unknown_locked(None)
            if self._embedding_requires_private_commit and self._known_private_outcome is None:
                self._mark_failure_locked("provider_failed")
            native_preparation_unknown = (
                self._native_preparation_outcome_unknown
                and self._outcome_unknown
                and not self._activity_in_flight_locked()
                and not self._embedding_requires_private_commit
                and (
                    self._host_embedding_dispatch is None
                    or not self._host_embedding_dispatch.has_pending
                )
                and not self._terminal_invoked
                and self._known_private_outcome is None
            )
            native_preparation_readiness = (
                native_preparation_unknown and self._native_preparation_readiness_unavailable
            )
            self._active = False
            if self._snapshot is None:
                self._snapshot = _MemoryRevectorizationProviderContextSnapshot(
                    failure_state=self._failure_state,
                    outcome_unknown=self._outcome_unknown,
                    known_private_outcome=self._known_private_outcome,
                    private_outcome_proof=self._private_outcome_proof,
                    fatal_base_exception=self._fatal_base_exception,
                    native_preparation_outcome_unknown=native_preparation_unknown,
                    native_preparation_readiness_unavailable=native_preparation_readiness,
                )
            snapshot = self._snapshot
        self._revoke_pin_no_raise()
        return snapshot

    def require_exact_private_outcome_proof(
        self,
        *,
        snapshot: _MemoryRevectorizationProviderContextSnapshot,
        expected_outcome: _MemoryRevectorizationKnownPrivateOutcome,
    ) -> _MemoryRevectorizationPrivateOutcomeProof:
        """Return only this controller's identity-bound proof from its frozen snapshot."""

        with self._lock:
            proof = self._private_outcome_proof
            if (
                type(snapshot) is not _MemoryRevectorizationProviderContextSnapshot
                or snapshot is not self._snapshot
                or type(expected_outcome) is not _MemoryRevectorizationKnownPrivateOutcome
                or snapshot.known_private_outcome is not expected_outcome
                or snapshot.private_outcome_proof is not proof
                or type(proof) is not _MemoryRevectorizationPrivateOutcomeProof
                or proof.outcome is not expected_outcome
                or proof._owner is not self._proof_owner
                or proof.job_id != self._job_id
                or proof.acquisition_generation != self._acquisition_generation
                or proof.operation_binding_digest != self._operation_binding_digest
                or self._outcome_unknown
            ):
                raise _context_unavailable() from None
            return proof

    def interrupt(self) -> None:
        with self._lock:
            self._active = False
            if self._preparation_in_flight:
                self._mark_outcome_unknown_locked(None)
            if self._known_private_outcome is None and not self._outcome_unknown:
                self._mark_failure_locked("provider_failed")
        self._revoke_pin_no_raise()

    def _active_generation_role(self) -> str:
        with self._lock:
            self._require_live_owner_locked()
            return self._active_generation_role_value.value

    def _confirm_current_active_generation(
        self,
        *,
        generation_pin: object,
        embedding_provider_id: object,
        embedding_model_id: object,
        vector_space_schema_id: object,
        vector_space_digest: object,
    ) -> None:
        with self._lock:
            self._require_live_owner_locked()
            supplied = (
                generation_pin,
                embedding_provider_id,
                embedding_model_id,
                vector_space_schema_id,
                vector_space_digest,
            )
            if (
                not self._database_in_flight
                or self._embedding_in_flight
                or self._database_confirmation
                or any(type(value) is not str for value in supplied)
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            expected = self._active_identity_locked()
            try:
                matches = (
                    self._active_generation_pin._matches_for_same_provider_context(generation_pin)
                    and embedding_provider_id == expected.provider_id
                    and embedding_model_id == expected.model_id
                    and vector_space_schema_id == expected.schema_id
                    and vector_space_digest == expected.digest
                )
            except Exception:
                matches = False
            if not matches:
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            self._database_confirmation = True

    def _checkpoint(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> str:
        with self._lock:
            self._require_live_owner_locked()
            if args or kwargs or self._activity_in_flight_locked():
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
        checkpoint = self._read_host_checkpoint()
        return checkpoint.authorization_state.value

    def _with_transaction(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> Any:
        work = self._require_work_call(args=args, kwargs=kwargs, terminal=False)
        expected_state = _expected_state_for_phase(self._phase)
        dispatch = self._host_embedding_dispatch
        if dispatch is not None:
            dispatch.clear_in_tx()
        try:
            result = self._run_private_transaction(
                work=work,
                expected_state=expected_state,
                terminal=False,
            )
        except BaseException:
            if dispatch is not None:
                dispatch.clear_in_tx()
            raise
        page_committed = True if dispatch is None else dispatch.confirm_committed()
        with self._lock:
            if self._active_generation_role_value is (
                _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
            ):
                self._source_confirmation_committed = True
                if page_committed:
                    self._embedding_requires_private_commit = False
        return result

    def _prepare_generation(self, *, args: tuple[object, ...], kwargs: dict[str, object]) -> None:
        self._prepare_native(args=args, kwargs=kwargs, build_index=False)

    def _prepare_index(self, *, args: tuple[object, ...], kwargs: dict[str, object]) -> None:
        self._prepare_native(args=args, kwargs=kwargs, build_index=True)

    def _prepare_native(self, *, args, kwargs, build_index):
        callback = self._host_build_index if build_index else self._host_prepare_generation
        with self._lock:
            self._require_live_owner_locked()
            if (
                args
                or kwargs
                or self._phase is not _MemoryRevectorizationProviderContextPhase.BUILD
                or self._active_generation_role_value
                is not _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
                or self._activity_in_flight_locked()
                or not self._source_confirmation_committed
                or self._embedding_requires_private_commit
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            self._preparation_in_flight = True
        try:
            self._require_checkpoint_state(MemoryRevectorizeJobAuthorizationState.ACTIVE)
            if callback is not None:
                from branespace.kernel.ports.memory.native_vector_layouts import (
                    MemoryNativeVectorPreconditionUnavailable,
                    MemoryNativeVectorReadinessUnavailable,
                )

                try:
                    result = callback()
                    if _is_escaped_async_or_generator(result):
                        _close_escaped_callable_result(result)
                        raise _context_unavailable()
                    if result is not None:
                        raise _context_unavailable()
                except MemoryNativeVectorPreconditionUnavailable:
                    # The owner proved a prerequisite failed before any DDL intent.
                    with self._lock:
                        self._mark_failure_locked("unavailable")
                    raise _context_unavailable() from None
                except MemoryNativeVectorReadinessUnavailable as exc:
                    with self._lock:
                        if not self._outcome_unknown:
                            self._native_preparation_outcome_unknown = True
                            self._native_preparation_readiness_unavailable = True
                        self._mark_outcome_unknown_locked(exc)
                    raise _context_outcome_unknown() from None
                except BaseException as exc:
                    # The adapter may have committed DDL before acknowledgement,
                    # or evidence may be incomplete. Keep uncertainty intact.
                    with self._lock:
                        if isinstance(exc, Exception) and not self._outcome_unknown:
                            self._native_preparation_outcome_unknown = True
                        self._mark_outcome_unknown_locked(exc)
                    if not isinstance(exc, Exception):
                        raise
                    raise _context_outcome_unknown() from None
            self._require_checkpoint_state(MemoryRevectorizeJobAuthorizationState.ACTIVE)
            with self._lock:
                self._require_live_owner_locked()
                if build_index:
                    self._index_prepared = True
                else:
                    self._generation_prepared = True
        finally:
            with self._lock:
                self._preparation_in_flight = False

    def _embed_documents(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> ModelEmbeddingResponse:
        attempt_id, dispatch_recorded, dispatch_uncertain = str(uuid4()), False, False
        dispatch = self._host_embedding_dispatch
        with self._lock:
            self._require_live_owner_locked()
            text_inputs = kwargs.get("text_inputs") if not args else None
            if (
                args
                or set(kwargs) != {"text_inputs"}
                or type(text_inputs) is not tuple
                or not text_inputs
                or any(type(value) is not str for value in text_inputs)
                or self._phase is not _MemoryRevectorizationProviderContextPhase.BUILD
                or self._active_generation_role_value
                is not _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
                or type(self._document_embedding_child) is not _PresealedModelEmbeddingChild
                or self._activity_in_flight_locked()
                or not self._source_confirmation_committed
                or not self._generation_prepared
                or self._embedding_requires_private_commit
                or (dispatch is not None and not dispatch.bind_dispatch(attempt_id, text_inputs))
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            self._source_confirmation_committed = False
            self._embedding_in_flight = True

        before_dispatch: Callable[[], str | None] | None = None
        if dispatch is not None:

            def before_dispatch() -> str | None:
                nonlocal dispatch_recorded, dispatch_uncertain
                try:
                    state = dispatch.start(attempt_id)
                except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
                    dispatch_uncertain = True
                    return "unavailable"
                except Exception:
                    return "unavailable"
                if state is None:
                    dispatch_recorded = True
                return state

        try:
            result = _invoke_presealed_model_embedding(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                child=self._document_embedding_child,
                text_inputs=text_inputs,
                command_origin=self._command_origin,
                vault=None,
                pre_provider_revalidation=self._revalidate_before_embedding_provider,
                before_provider_dispatch=before_dispatch,
                _mounted_runtime=self._mounted_runtime,
            )
        except BaseException as exc:
            with self._lock:
                self._mark_outcome_unknown_locked(exc)
            raise
        finally:
            with self._lock:
                self._embedding_in_flight = False

        outcome, value = _finalize_embedding_dispatch(
            dispatch=dispatch,
            attempt_id=attempt_id,
            dispatch_recorded=dispatch_recorded,
            dispatch_uncertain=dispatch_uncertain,
            result=result,
        )
        if outcome == "succeeded":
            with self._lock:
                self._embedding_requires_private_commit = True
            return value
        if outcome == "outcome_unknown":
            with self._lock:
                self._mark_outcome_unknown_locked(value)
            if value is not None and not isinstance(value, Exception):
                raise value
            raise _context_outcome_unknown() from None
        with self._lock:
            self._mark_failure_locked("unavailable")
        raise _context_unavailable() from None

    def _promote(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> _MemoryRevectorizationPrivateOutcomeProof:
        work = self._require_work_call(args=args, kwargs=kwargs, terminal=True)
        with self._lock:
            if (
                self._phase
                not in (
                    _MemoryRevectorizationProviderContextPhase.BUILD,
                    _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION,
                )
                or self._active_generation_role_value
                is not _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
                or self._embedding_requires_private_commit
                or not self._index_prepared
                or _rejects_async_or_generator_callable(self._host_reserve_cutover)
            ):
                self._mark_failure_locked("provider_failed")
                self._terminal_in_flight = False
                raise _context_unavailable() from None

        try:
            if self._phase is _MemoryRevectorizationProviderContextPhase.BUILD:
                self._require_checkpoint_state(MemoryRevectorizeJobAuthorizationState.ACTIVE)
            reserved = self._invoke_host_checkpoint_callback(self._host_reserve_cutover)
            self._validate_checkpoint(reserved)
            if reserved.authorization_state is not (
                MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED
            ):
                raise _context_unavailable() from None
            self._require_checkpoint_state(MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED)
            self._run_private_transaction(
                work=work,
                expected_state=MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
                terminal=True,
            )
        except TransactionOutcomeUnknownError as exc:
            with self._lock:
                self._mark_outcome_unknown_locked(exc)
            raise _context_outcome_unknown() from exc
        except _MemoryRevectorizationContextOutcomeUnknown:
            raise
        except _MemoryRevectorizationContextUnavailable:
            with self._lock:
                self._mark_failure_locked("unavailable")
            raise
        except Exception:
            with self._lock:
                self._mark_failure_locked("unavailable")
            raise _context_unavailable() from None
        except BaseException as exc:
            with self._lock:
                self._mark_outcome_unknown_locked(exc)
            raise
        finally:
            with self._lock:
                self._terminal_in_flight = False

        return self._record_known_private_outcome(
            _MemoryRevectorizationKnownPrivateOutcome.PROMOTION_COMMITTED
        )

    def _confirm_promoted(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> _MemoryRevectorizationPrivateOutcomeProof:
        work = self._require_work_call(args=args, kwargs=kwargs, terminal=True)
        with self._lock:
            if (
                self._phase
                is not _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION
                or self._active_generation_role_value
                is not _MemoryRevectorizationActiveGenerationRole.TARGET_ACTIVE
            ):
                self._mark_failure_locked("provider_failed")
                self._terminal_in_flight = False
                raise _context_unavailable() from None
        try:
            self._run_private_transaction(
                work=work,
                expected_state=MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
                terminal=True,
            )
        finally:
            with self._lock:
                self._terminal_in_flight = False
        return self._record_known_private_outcome(
            _MemoryRevectorizationKnownPrivateOutcome.PROMOTION_CONFIRMED
        )

    def _complete_abandonment(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> _MemoryRevectorizationPrivateOutcomeProof:
        work = self._require_work_call(args=args, kwargs=kwargs, terminal=True)
        with self._lock:
            if (
                self._phase is not _MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION
                or self._active_generation_role_value
                is not _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
            ):
                self._mark_failure_locked("provider_failed")
                self._terminal_in_flight = False
                raise _context_unavailable() from None
        try:
            self._run_private_transaction(
                work=work,
                expected_state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                terminal=True,
            )
        finally:
            with self._lock:
                self._terminal_in_flight = False
        return self._record_known_private_outcome(
            _MemoryRevectorizationKnownPrivateOutcome.ABANDONMENT_COMMITTED
        )

    def _require_work_call(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
        terminal: bool,
    ) -> Callable[[Any], Any]:
        with self._lock:
            self._require_live_owner_locked()
            valid = (
                len(args) == 1
                and not kwargs
                and not _rejects_async_or_generator_callable(args[0])
                and not self._activity_in_flight_locked()
            )
            if terminal:
                valid = valid and not self._terminal_invoked
            if not valid:
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            work = args[0]
            if terminal:
                self._terminal_invoked = True
                self._terminal_in_flight = True
        return work

    def _run_private_transaction(
        self,
        *,
        work: Callable[[Any], Any],
        expected_state: MemoryRevectorizeJobAuthorizationState,
        terminal: bool,
    ) -> Any:
        self._require_checkpoint_state(expected_state)
        with self._lock:
            self._require_live_owner_locked()
            if self._database_in_flight or self._embedding_in_flight or self._preparation_in_flight:
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            if not terminal and self._terminal_in_flight:
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            self._database_in_flight = True
            self._database_confirmation = False

        callback_invocations = 0
        provider_work_failed = False
        confirmation_at_return = False

        def guarded_work(database: Any) -> Any:
            nonlocal callback_invocations, provider_work_failed, confirmation_at_return
            callback_invocations += 1
            if callback_invocations != 1:
                provider_work_failed = True
                with self._lock:
                    self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            try:
                result = work(database)
            except Exception:
                provider_work_failed = True
                raise
            except BaseException:
                raise
            if _is_escaped_async_or_generator(result):
                provider_work_failed = True
                _close_escaped_callable_result(result)
                raise _context_unavailable() from None
            with self._lock:
                if (
                    not self._active
                    or self._failure_state is not None
                    or self._outcome_unknown
                    or not self._database_confirmation
                ):
                    provider_work_failed = True
                    self._mark_failure_locked("provider_failed")
                    raise _context_unavailable() from None
                confirmation_at_return = True
            return result

        try:
            result = self._provider_database.with_transaction(guarded_work)
            if _is_escaped_async_or_generator(result):
                _close_escaped_callable_result(result)
                with self._lock:
                    self._mark_outcome_unknown_locked(None)
                raise _context_outcome_unknown() from None
            if callback_invocations != 1 or not confirmation_at_return:
                with self._lock:
                    self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            return result
        except TransactionOutcomeUnknownError as exc:
            with self._lock:
                self._mark_outcome_unknown_locked(exc)
            raise _context_outcome_unknown() from exc
        except _MemoryRevectorizationContextOutcomeUnknown:
            raise
        except _MemoryRevectorizationContextUnavailable:
            if provider_work_failed:
                with self._lock:
                    self._mark_failure_locked("provider_failed")
            raise
        except Exception as exc:
            if provider_work_failed:
                with self._lock:
                    self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            with self._lock:
                self._mark_outcome_unknown_locked(exc)
            raise _context_outcome_unknown() from exc
        except BaseException as exc:
            with self._lock:
                self._mark_outcome_unknown_locked(exc)
            raise
        finally:
            with self._lock:
                self._database_in_flight = False
                self._database_confirmation = False

    def _revalidate_before_embedding_provider(self) -> str | None:
        with self._lock:
            if (
                not self._active
                or get_ident() != self._owner_thread_id
                or self._failure_state is not None
                or self._outcome_unknown
                or self._database_in_flight
                or not self._embedding_in_flight
                or self._terminal_in_flight
            ):
                self._mark_failure_locked("unavailable")
                return "unavailable"
        try:
            checkpoint = self._read_host_checkpoint()
        except _MemoryRevectorizationContextUnavailable:
            return "unavailable"
        except BaseException:
            return "unavailable"
        return (
            None
            if checkpoint.authorization_state is MemoryRevectorizeJobAuthorizationState.ACTIVE
            else "authority_denied"
        )

    def _require_checkpoint_state(
        self,
        expected: MemoryRevectorizeJobAuthorizationState,
    ) -> _MemoryRevectorizationContextCheckpoint:
        checkpoint = self._read_host_checkpoint()
        if checkpoint.authorization_state is not expected:
            with self._lock:
                self._mark_failure_locked("unavailable")
            raise _context_unavailable() from None
        return checkpoint

    def _read_host_checkpoint(self) -> _MemoryRevectorizationContextCheckpoint:
        try:
            checkpoint = self._invoke_host_checkpoint_callback(self._host_checkpoint)
            self._validate_checkpoint(checkpoint)
            return checkpoint
        except TransactionOutcomeUnknownError as exc:
            with self._lock:
                self._mark_outcome_unknown_locked(exc)
            raise _context_outcome_unknown() from exc
        except _MemoryRevectorizationContextOutcomeUnknown:
            raise
        except _MemoryRevectorizationContextUnavailable:
            with self._lock:
                self._mark_failure_locked("unavailable")
            raise
        except Exception:
            with self._lock:
                self._mark_failure_locked("unavailable")
            raise _context_unavailable() from None
        except BaseException as exc:
            with self._lock:
                self._mark_outcome_unknown_locked(exc)
            raise

    def _invoke_host_checkpoint_callback(
        self,
        callback: Callable[[], _MemoryRevectorizationContextCheckpoint] | None,
    ) -> _MemoryRevectorizationContextCheckpoint:
        if _rejects_async_or_generator_callable(callback):
            raise _context_unavailable() from None
        result = callback()
        if _is_escaped_async_or_generator(result):
            _close_escaped_callable_result(result)
            raise _context_unavailable() from None
        if type(result) is not _MemoryRevectorizationContextCheckpoint:
            raise _context_unavailable() from None
        return result

    def _validate_checkpoint(
        self,
        checkpoint: _MemoryRevectorizationContextCheckpoint,
    ) -> None:
        if (
            type(checkpoint) is not _MemoryRevectorizationContextCheckpoint
            or checkpoint.job_id != self._job_id
            or checkpoint.job_authorization_digest != self._job_authorization_digest
            or checkpoint.acquisition_generation != self._acquisition_generation
            or checkpoint.memory_scope_id != self._memory_scope_id
            or checkpoint.operation_binding_digest != self._operation_binding_digest
            or checkpoint.desired_embedding_settings_revision
            != self._desired_embedding_settings_revision
            or checkpoint.target_vector_space_digest != self._target_vector_space.digest
        ):
            raise _context_unavailable() from None

    def _record_known_private_outcome(
        self,
        outcome: _MemoryRevectorizationKnownPrivateOutcome,
    ) -> _MemoryRevectorizationPrivateOutcomeProof:
        with self._lock:
            if (
                type(outcome) is not _MemoryRevectorizationKnownPrivateOutcome
                or self._known_private_outcome is not None
                or self._private_outcome_proof is not None
                or self._outcome_unknown
                or self._failure_state is not None
            ):
                self._mark_outcome_unknown_locked(None)
                raise _context_outcome_unknown() from None
            proof = _MemoryRevectorizationPrivateOutcomeProof(
                _owner=self._proof_owner,
                job_id=self._job_id,
                acquisition_generation=self._acquisition_generation,
                operation_binding_digest=self._operation_binding_digest,
                outcome=outcome,
            )
            self._known_private_outcome = outcome
            self._private_outcome_proof = proof
            return proof

    def _active_identity_locked(
        self,
    ) -> _MemoryRevectorizationVectorSpaceIdentity | _MemoryRevectorizationTargetVectorSpace:
        if self._active_generation_role_value is (
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
        ):
            return self._source_vector_space
        return self._target_vector_space

    def _require_live_owner_locked(self) -> None:
        if not self._active:
            raise _context_unavailable() from None
        if (
            not self._claimed
            or get_ident() != self._owner_thread_id
            or self._failure_state is not None
            or self._outcome_unknown
            or self._known_private_outcome is not None
        ):
            self._mark_failure_locked("provider_failed")
            raise _context_unavailable() from None

    def _activity_in_flight_locked(self) -> bool:
        return (
            self._database_in_flight
            or self._embedding_in_flight
            or self._terminal_in_flight
            or self._preparation_in_flight
        )

    def _mark_failure_locked(self, state: str) -> None:
        if self._known_private_outcome is not None or self._outcome_unknown:
            return
        if self._failure_state is None:
            self._failure_state = state

    def _mark_outcome_unknown_locked(self, exc: BaseException | None) -> None:
        if self._known_private_outcome is not None:
            return
        self._outcome_unknown = True
        self._failure_state = None
        if exc is not None and self._fatal_base_exception is None:
            self._fatal_base_exception = exc

    def _revoke_pin_no_raise(self) -> None:
        with suppress(BaseException):
            self._active_generation_pin._revoke()

    def __repr__(self) -> str:
        return "<Memory revectorization provider-context controller>"
