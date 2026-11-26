from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from pathlib import Path
from threading import (
    RLock,
    get_ident,
)
from typing import Any

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeOperationScope,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinState,
    _VolatileMemoryActiveGenerationPin,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
)
from branespace.app.services.memory.operation_databases.database_facets import (
    _MemoryOperationDatabaseContext,
    _MemoryOperationDatabaseFacetOperation,
)
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _require_profile_database_context,
)
from branespace.app.services.memory.operation_invocations.observe_context_values import (
    _OBSERVE_CONTEXT_UNAVAILABLE_REASON,
    _OUTER_AUTHORITY_DENIED,
    _child_failure_state,
    _close_escaped_callable_result,
    _context_unavailable,
    _CurrentMemoryObserveState,
    _inspect_current_participant,
    _inspect_outer_revalidation,
    _inspect_profile_revalidation,
    _is_valid_opaque_generation_pin,
    _MemoryObserveContextSnapshot,
    _MemoryObserveContextUnavailable,
    _same_prepared_observe_participant,
)
from branespace.app.services.models.embedding.bound_invocations import (
    _BoundModelEmbeddingInvocationResult,
    _invoke_presealed_model_embedding,
    _PresealedModelEmbeddingChild,
)
from branespace.app.services.models.embedding.bound_storage import _EmbeddingParentRead
from branespace.app.services.models.inference.bound_invocations import (
    _BoundModelInferenceInvocationResult,
    _invoke_presealed_model_inference,
    _invoke_presealed_structured_model_inference,
    _PresealedModelInferenceChild,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

__all__: tuple[str, ...] = ()


class _MemoryObserveContextController:
    """Owner-thread lifetime and database/model exclusion fence."""

    __slots__ = (
        "_active",
        "_initial_preparation",
        "_native_preparation_in_flight",
        "_app_home",
        "_command_origin",
        "_database_in_flight",
        "_database_generation_confirmation",
        "_database_generation_establishment",
        "_database_operation",
        "_document_embedding_attempt_count",
        "_document_embedding_child",
        "_document_embedding_in_flight",
        "_document_embedding_succeeded",
        "_embedding_generation_enforced",
        "_embedding_generation_pin_state",
        "_generation_confirmation_available",
        "_generation_confirmed_after_embedding",
        "_failure_state",
        "_fatal_base_exception",
        "_lock",
        "_mounted_runtime",
        "_outer_revalidation",
        "_owner_thread_id",
        "_input_owner",
        "_participant",
        "_plugin_source_roots",
        "_profile_revalidation",
        "_provider_database",
        "_active_generation_pin",
        "_desired_embedding_revision",
        "_retention_inference_attempt_count",
        "_retention_inference_child",
        "_retention_inference_in_flight",
        "_runtime_scope",
        "_snapshot",
        "_vault",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        participant: PreparedMemoryObserveParticipant,
        database_operation: _MemoryOperationDatabaseFacetOperation,
        provider_database: _MemoryOperationDatabaseContext,
        retention_inference_child: _PresealedModelInferenceChild | None,
        document_embedding_child: _PresealedModelEmbeddingChild | None,
        embedding_generation_pin_state: _MemoryActiveGenerationPinState | None,
        active_generation_pin: _VolatileMemoryActiveGenerationPin | None,
        command_origin: str,
        vault: SecretVault | None,
        outer_revalidation: Callable[[], str | None],
        profile_revalidation: Callable[[], str | None] | None = None,
        initial_preparation=None,
        input_owner=None,
    ) -> None:
        if profile_revalidation is not None and not callable(profile_revalidation):
            raise ValueError(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)
        if profile_revalidation is not None:
            _require_profile_database_context(database_operation, provider_database, participant)
        self._initial_preparation = initial_preparation
        self._native_preparation_in_flight = False
        self._active = True
        self._app_home = app_home
        self._command_origin = command_origin
        self._database_in_flight = False
        self._database_generation_confirmation = False
        self._database_generation_establishment = False
        self._database_operation = database_operation
        self._document_embedding_attempt_count = 0
        self._document_embedding_child = document_embedding_child
        self._document_embedding_in_flight = False
        self._document_embedding_succeeded = False
        self._embedding_generation_enforced = embedding_generation_pin_state is not None
        self._embedding_generation_pin_state = embedding_generation_pin_state
        self._generation_confirmation_available = False
        self._generation_confirmed_after_embedding = False
        self._failure_state: str | None = None
        self._fatal_base_exception: BaseException | None = None
        self._lock = RLock()
        self._mounted_runtime = mounted_runtime
        self._outer_revalidation = outer_revalidation
        self._owner_thread_id = get_ident()
        self._participant = participant
        self._input_owner = input_owner
        self._plugin_source_roots = plugin_source_roots
        self._profile_revalidation = profile_revalidation
        self._provider_database = provider_database
        self._active_generation_pin = active_generation_pin
        self._desired_embedding_revision = (
            participant.selection.dependency.desired_embedding_settings_revision
        )
        self._retention_inference_attempt_count = 0
        self._retention_inference_child = retention_inference_child
        self._retention_inference_in_flight = False
        self._validate_embedding_generation_inputs()
        runtime_scope = mounted_runtime.open_operation_scope()
        try:
            runtime_scope.ensure_active()
        except BaseException:
            runtime_scope.revoke()
            raise
        self._runtime_scope: PluginRuntimeOperationScope = runtime_scope
        self._snapshot: _MemoryObserveContextSnapshot | None = None
        self._vault = vault

    @property
    def fatal_base_exception(self) -> BaseException | None:
        with self._lock:
            return self._fatal_base_exception

    def _validate_embedding_generation_inputs(self) -> None:
        state = self._embedding_generation_pin_state
        active_pin = self._active_generation_pin
        revision = self._desired_embedding_revision
        if not self._embedding_generation_enforced:
            if state is not None or active_pin is not None:
                raise ValueError(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)
            return
        if self._document_embedding_child is None or type(state) is not (
            _MemoryActiveGenerationPinState
        ):
            raise ValueError(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)
        if state is _MemoryActiveGenerationPinState.ACTIVE:
            if type(active_pin) is not _VolatileMemoryActiveGenerationPin or revision is not None:
                raise ValueError(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)
            return
        if active_pin is not None or type(revision) is not str:
            raise ValueError(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)

    def _embedding_generation_state(self) -> str:
        with self._lock:
            self._require_embedding_generation_access_locked(database_required=False)
            state = self._embedding_generation_pin_state
            if type(state) is not _MemoryActiveGenerationPinState:
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            return state.value

    def _desired_embedding_settings_revision(self) -> str | None:
        with self._lock:
            self._require_embedding_generation_access_locked(database_required=False)
            return self._desired_embedding_revision

    def _confirm_current_embedding_generation(
        self,
        *,
        generation_pin: object,
        embedding_provider_id: object,
        embedding_model_id: object,
        vector_space_schema_id: object,
        vector_space_digest: object,
    ) -> None:
        with self._lock:
            self._require_embedding_generation_access_locked(database_required=True)
            state = self._embedding_generation_pin_state
            if (
                state
                not in (
                    _MemoryActiveGenerationPinState.ACTIVE,
                    _MemoryActiveGenerationPinState.EMPTY,
                )
                or self._database_generation_confirmation
                or self._database_generation_establishment
                or (
                    state is _MemoryActiveGenerationPinState.EMPTY
                    and self._document_embedding_succeeded
                )
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            supplied = (
                generation_pin,
                embedding_provider_id,
                embedding_model_id,
                vector_space_schema_id,
                vector_space_digest,
            )
            if state is _MemoryActiveGenerationPinState.EMPTY:
                if all(value is None for value in supplied):
                    self._database_generation_confirmation = True
                    return
                if all(type(value) is str for value in supplied):
                    self._mark_failure_locked("unavailable")
                else:
                    self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            if any(type(value) is not str for value in supplied):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            if not self._embedding_target_matches_locked(
                embedding_provider_id=embedding_provider_id,
                embedding_model_id=embedding_model_id,
                vector_space_schema_id=vector_space_schema_id,
                vector_space_digest=vector_space_digest,
            ):
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            active_pin = self._active_generation_pin
            try:
                pin_matches = (
                    type(active_pin) is _VolatileMemoryActiveGenerationPin
                    and active_pin._matches_for_same_provider_context(generation_pin)
                )
            except Exception:
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            if not pin_matches:
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            self._database_generation_confirmation = True

    def _prepare_initial_generation(self, *, generation):
        if self._initial_preparation is None:
            raise _context_unavailable()
        return self._initial_preparation.prepare(self, generation=generation)

    def _confirm_established_embedding_generation(
        self,
        *,
        generation_pin: str,
        embedding_provider_id: str,
        embedding_model_id: str,
        vector_space_schema_id: str,
        vector_space_digest: str,
        desired_embedding_settings_revision: str,
    ) -> None:
        with self._lock:
            self._require_embedding_generation_access_locked(database_required=True)
            if (
                self._embedding_generation_pin_state is not _MemoryActiveGenerationPinState.EMPTY
                or not self._document_embedding_succeeded
                or (
                    self._initial_preparation is not None
                    and not self._initial_preparation.matches_establishment(
                        generation_pin, vector_space_digest, desired_embedding_settings_revision
                    )
                )
                or self._database_generation_confirmation
                or self._database_generation_establishment
                or not _is_valid_opaque_generation_pin(generation_pin)
                or type(desired_embedding_settings_revision) is not str
                or desired_embedding_settings_revision != self._desired_embedding_revision
                or not self._embedding_target_matches_locked(
                    embedding_provider_id=embedding_provider_id,
                    embedding_model_id=embedding_model_id,
                    vector_space_schema_id=vector_space_schema_id,
                    vector_space_digest=vector_space_digest,
                )
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            self._database_generation_establishment = True

    def _require_embedding_generation_access_locked(
        self,
        *,
        database_required: bool,
    ) -> None:
        if not self._active:
            raise _context_unavailable() from None
        if (
            get_ident() != self._owner_thread_id
            or self._failure_state is not None
            or not self._embedding_generation_enforced
            or self._native_preparation_in_flight
            or (database_required and not self._database_in_flight)
        ):
            self._mark_failure_locked("provider_failed")
            raise _context_unavailable() from None

    def _embedding_target_matches_locked(
        self,
        *,
        embedding_provider_id: object,
        embedding_model_id: object,
        vector_space_schema_id: object,
        vector_space_digest: object,
    ) -> bool:
        child = self._document_embedding_child
        if child is None:
            return False
        binding = child.binding
        return (
            type(embedding_provider_id) is str
            and embedding_provider_id == binding.provider_id
            and type(embedding_model_id) is str
            and embedding_model_id == binding.model_id
            and type(vector_space_schema_id) is str
            and vector_space_schema_id == MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID
            and type(vector_space_digest) is str
            and vector_space_digest == binding.vector_space_digest
        )

    def freeze(self) -> _MemoryObserveContextSnapshot:
        with self._lock:
            try:
                self._runtime_scope.ensure_active()
            except Exception:
                self._mark_failure_locked("unavailable")
            if (
                self._embedding_generation_enforced
                and self._embedding_generation_pin_state is _MemoryActiveGenerationPinState.ACTIVE
                and self._document_embedding_succeeded
                and not self._generation_confirmed_after_embedding
            ):
                self._mark_failure_locked("provider_failed")
            self._active = False
            if self._snapshot is None:
                self._snapshot = _MemoryObserveContextSnapshot(
                    failure_state=self._failure_state,
                    retention_inference_attempt_count=(self._retention_inference_attempt_count),
                    document_embedding_attempt_count=(self._document_embedding_attempt_count),
                    embedding_generation_state=(
                        self._embedding_generation_pin_state.value
                        if self._embedding_generation_enforced
                        and type(self._embedding_generation_pin_state)
                        is _MemoryActiveGenerationPinState
                        else None
                    ),
                    document_embedding_succeeded=(
                        self._document_embedding_succeeded
                        if self._embedding_generation_enforced
                        else False
                    ),
                    generation_confirmed_after_embedding=(
                        self._generation_confirmed_after_embedding
                        if self._embedding_generation_enforced
                        else False
                    ),
                )
            snapshot = self._snapshot
        self._runtime_scope.revoke()
        if type(self._active_generation_pin) is _VolatileMemoryActiveGenerationPin:
            self._active_generation_pin._revoke()
        return snapshot

    def interrupt(self) -> None:
        with self._lock:
            self._active = False
            if self._failure_state is None:
                self._failure_state = "provider_failed"
        self._runtime_scope.revoke()
        if type(self._active_generation_pin) is _VolatileMemoryActiveGenerationPin:
            self._active_generation_pin._revoke()

    def _with_transaction(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> Any:
        with self._lock:
            if not self._active:
                raise _context_unavailable() from None
            if get_ident() != self._owner_thread_id:
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            if (
                len(args) != 1
                or kwargs
                or not callable(args[0])
                or inspect.iscoroutinefunction(args[0])
                or inspect.isasyncgenfunction(args[0])
                or self._failure_state is not None
                or self._database_in_flight
                or self._retention_inference_in_flight
                or self._document_embedding_in_flight
                or self._native_preparation_in_flight
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            work = args[0]
            self._database_in_flight = True
            self._database_generation_confirmation = False
            self._database_generation_establishment = False

        provider_work_failed = False
        transaction_confirmed = False
        transaction_established = False

        def guarded_work(database: Any) -> Any:
            nonlocal provider_work_failed, transaction_confirmed, transaction_established
            try:
                result = work(database)
            except Exception:
                provider_work_failed = True
                raise
            if (
                inspect.isawaitable(result)
                or inspect.isgenerator(result)
                or inspect.isasyncgen(result)
            ):
                provider_work_failed = True
                _close_escaped_callable_result(result)
                raise _context_unavailable() from None
            with self._lock:
                if self._failure_state is not None or not self._active:
                    provider_work_failed = True
                    raise _context_unavailable() from None
                if self._embedding_generation_enforced:
                    if (
                        self._embedding_generation_pin_state
                        is _MemoryActiveGenerationPinState.ACTIVE
                        and not self._database_generation_confirmation
                    ) or (
                        self._embedding_generation_pin_state
                        is _MemoryActiveGenerationPinState.EMPTY
                        and (
                            (
                                self._document_embedding_succeeded
                                and not self._database_generation_establishment
                            )
                            or (
                                not self._document_embedding_succeeded
                                and not self._database_generation_confirmation
                            )
                        )
                    ):
                        provider_work_failed = True
                        self._mark_failure_locked("provider_failed")
                        raise _context_unavailable() from None
                    transaction_confirmed = self._database_generation_confirmation
                    transaction_established = self._database_generation_establishment
            return result

        try:
            gate_state = self._revalidate_before_database_transaction()
            if gate_state is not None:
                with self._lock:
                    self._mark_failure_locked(gate_state)
                raise _context_unavailable() from None
            result = self._provider_database.with_transaction(guarded_work)
            with self._lock:
                if self._embedding_generation_enforced and transaction_confirmed:
                    self._generation_confirmation_available = True
                    if (
                        self._embedding_generation_pin_state
                        is _MemoryActiveGenerationPinState.ACTIVE
                        and self._document_embedding_succeeded
                    ):
                        self._generation_confirmed_after_embedding = True
                elif (
                    self._embedding_generation_enforced
                    and self._embedding_generation_pin_state
                    is _MemoryActiveGenerationPinState.EMPTY
                    and transaction_established
                ):
                    self._generation_confirmed_after_embedding = True
            return result
        except _MemoryObserveContextUnavailable:
            raise
        except Exception:
            try:
                state = self._database_failure_state(provider_work_failed=provider_work_failed)
            except Exception:
                state = "unavailable"
            except BaseException as exc:
                with self._lock:
                    self._record_fatal_locked(exc)
                raise
            with self._lock:
                self._mark_failure_locked(state)
            raise _context_unavailable() from None
        except BaseException as exc:
            with self._lock:
                self._record_fatal_locked(exc)
            raise
        finally:
            with self._lock:
                self._database_in_flight = False
                self._database_generation_confirmation = False
                self._database_generation_establishment = False

    def _infer_retention(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> Any:
        return self._run_retention_inference(args=args, kwargs=kwargs, structured=False)

    def _infer_retention_structured(
        self, *, args: tuple[object, ...], kwargs: dict[str, object]
    ) -> Any:
        return self._run_retention_inference(args=args, kwargs=kwargs, structured=True)

    def _run_retention_inference(
        self, *, args: tuple[object, ...], kwargs: dict[str, object], structured: bool
    ) -> Any:
        with self._lock:
            if not self._active:
                raise _context_unavailable() from None
            if get_ident() != self._owner_thread_id:
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            self._retention_inference_attempt_count = min(
                self._retention_inference_attempt_count + 1,
                2,
            )
            expected_fields = {"text_inputs", "result_schema"} if structured else {"text_inputs"}
            child = self._retention_inference_child
            structured_child = child is not None and (
                child.provider_contract.contract_id,
                child.provider_contract.contract_digest,
            ) == (MODEL_INFER_STRUCTURED_CONTRACT_ID, MODEL_INFER_STRUCTURED_CONTRACT_DIGEST)
            result_schema = kwargs.get("result_schema")
            if (
                args
                or set(kwargs) not in (expected_fields, expected_fields | {"max_output_tokens"})
                or structured is not structured_child
                or self._retention_inference_attempt_count != 1
                or self._failure_state is not None
                or self._database_in_flight
                or self._retention_inference_in_flight
                or self._document_embedding_in_flight
                or self._native_preparation_in_flight
                or self._retention_inference_child is None
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            text_inputs = kwargs["text_inputs"]
            max_output_tokens = kwargs.get("max_output_tokens")
            if self._embedding_generation_enforced:
                self._generation_confirmation_available = False
            self._retention_inference_in_flight = True

        try:
            schema_fields = {}
            if structured:
                try:
                    if (
                        not isinstance(result_schema, Mapping)
                        or set(result_schema)
                        != {"schema_language", "schema_canonical_json", "max_result_bytes"}
                        or result_schema["schema_language"] != "model.result_schema.v1"
                    ):
                        raise _context_unavailable()
                    schema_fields = {
                        "result_schema_canonical_json": result_schema["schema_canonical_json"],
                        "max_result_bytes": result_schema["max_result_bytes"],
                    }
                except Exception:
                    raise _context_unavailable() from None
            invoke = (
                _invoke_presealed_structured_model_inference
                if structured
                else _invoke_presealed_model_inference
            )
            result = invoke(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                child=self._retention_inference_child,
                text_inputs=text_inputs,
                max_output_tokens=max_output_tokens,
                command_origin=self._command_origin,
                vault=self._vault,
                pre_provider_revalidation=self._revalidate_before_retention_provider,
                **schema_fields,
            )
        except BaseException as exc:
            with self._lock:
                self._record_fatal_locked(exc)
            raise
        finally:
            with self._lock:
                self._retention_inference_in_flight = False

        return self._require_successful_child_result(
            result,
            expected_type=_BoundModelInferenceInvocationResult,
        )

    def _embed_documents(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> Any:
        with self._lock:
            if not self._active:
                raise _context_unavailable() from None
            if get_ident() != self._owner_thread_id:
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            self._document_embedding_attempt_count = min(
                self._document_embedding_attempt_count + 1,
                2,
            )
            if (
                args
                or set(kwargs) != {"text_inputs"}
                or self._document_embedding_attempt_count != 1
                or self._failure_state is not None
                or self._database_in_flight
                or self._retention_inference_in_flight
                or self._document_embedding_in_flight
                or self._native_preparation_in_flight
                or self._document_embedding_child is None
                or (
                    self._embedding_generation_enforced
                    and not self._generation_confirmation_available
                )
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            text_inputs = kwargs["text_inputs"]
            if self._embedding_generation_enforced:
                self._generation_confirmation_available = False
            self._document_embedding_in_flight = True

        try:
            result = _invoke_presealed_model_embedding(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                child=self._document_embedding_child,
                text_inputs=text_inputs,
                command_origin=self._command_origin,
                vault=self._vault,
                pre_provider_revalidation=(
                    _EmbeddingParentRead(
                        self._acquire_embedding_inputs,
                        before_read=lambda: self._revalidate_current_operation(
                            expected_activity="document_embedding", _defer_final_read=True
                        ),
                    )
                    if self._input_owner is not None
                    else self._revalidate_before_embedding_provider
                ),
                _mounted_runtime=self._mounted_runtime,
            )
        except BaseException as exc:
            with self._lock:
                self._record_fatal_locked(exc)
            raise
        finally:
            with self._lock:
                self._document_embedding_in_flight = False

        response = self._require_successful_child_result(
            result,
            expected_type=_BoundModelEmbeddingInvocationResult,
        )
        with self._lock:
            if self._failure_state is not None or not self._active:
                raise _context_unavailable() from None
            if self._embedding_generation_enforced:
                self._document_embedding_succeeded = True
                if self._initial_preparation is not None:
                    self._initial_preparation.response_space = response.vector_space
                self._generation_confirmed_after_embedding = False
        return response

    def _require_successful_child_result(
        self,
        result: Any,
        *,
        expected_type: type[_BoundModelInferenceInvocationResult]
        | type[_BoundModelEmbeddingInvocationResult],
    ) -> Any:
        with self._lock:
            try:
                if type(result) is not expected_type:
                    raise ValueError
                result.__post_init__()
                state = result.invocation_state
                response = result.response
            except Exception:
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            if state != "succeeded" or response is None:
                self._mark_failure_locked(
                    _child_failure_state(state if type(state) is str else "unavailable")
                )
                raise _context_unavailable() from None
            if self._failure_state is not None or not self._active:
                raise _context_unavailable() from None
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            with self._lock:
                self._mark_failure_locked("unavailable")
            raise _context_unavailable() from None
        return response

    def _revalidate_before_database_transaction(self) -> str | None:
        return self._revalidate_current_operation(expected_activity="database")

    def _revalidate_before_retention_provider(self) -> str | None:
        return self._revalidate_current_operation(expected_activity="retention_inference")

    @contextmanager
    def _acquire_embedding_inputs(self):
        with self._input_owner.acquire() as (session, state):
            try:
                self._runtime_scope.ensure_active()
                with self._lock:
                    valid = (
                        self._active
                        and get_ident() == self._owner_thread_id
                        and self._failure_state is None
                        and not self._database_in_flight
                        and self._document_embedding_in_flight
                        and not self._retention_inference_in_flight
                        and not self._native_preparation_in_flight
                    )
                    if not valid:
                        self._mark_failure_locked("unavailable")
            except Exception:
                valid = False
            yield session, state if state is not None else (None if valid else "unavailable")

    def _revalidate_before_embedding_provider(self) -> str | None:
        return self._revalidate_current_operation(expected_activity="document_embedding")

    def _revalidate_current_operation(
        self, *, expected_activity: str, _defer_final_read=False
    ) -> str | None:
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            with self._lock:
                self._mark_failure_locked("unavailable")
            return "unavailable"
        with self._lock:
            activity_matches = {
                "native_preparation": (
                    self._native_preparation_in_flight
                    and not self._database_in_flight
                    and not self._retention_inference_in_flight
                    and not self._document_embedding_in_flight
                ),
                "database": (
                    self._database_in_flight
                    and not self._retention_inference_in_flight
                    and not self._document_embedding_in_flight
                ),
                "retention_inference": (
                    not self._database_in_flight
                    and self._retention_inference_in_flight
                    and not self._document_embedding_in_flight
                ),
                "document_embedding": (
                    not self._database_in_flight
                    and not self._retention_inference_in_flight
                    and self._document_embedding_in_flight
                ),
            }.get(expected_activity, False)
            if expected_activity != "native_preparation" and self._native_preparation_in_flight:
                activity_matches = False
            if (
                not self._active
                or get_ident() != self._owner_thread_id
                or self._failure_state is not None
                or not activity_matches
            ):
                self._mark_failure_locked("unavailable")
                return "unavailable"

        if self._profile_revalidation is not None:
            profile_state = (
                _inspect_outer_revalidation(self._outer_revalidation)
                if expected_activity == "database"
                else _inspect_profile_revalidation(self._profile_revalidation)
            )
            if profile_state is not _CurrentMemoryObserveState.READY:
                return (
                    _OUTER_AUTHORITY_DENIED
                    if profile_state is _CurrentMemoryObserveState.DENIED
                    else "unavailable"
                )
            if expected_activity == "database":
                # The bound corpus writer admits participant authority after
                # waiting. This frontend owns outer custody and local lifetime.
                try:
                    _require_profile_database_context(
                        self._database_operation,
                        self._provider_database,
                        self._participant,
                    )
                except Exception:
                    return "unavailable"
        else:
            current = _inspect_current_participant(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                mounted_runtime=self._mounted_runtime,
                participant=self._participant,
                input_owner=self._input_owner,
            )
            if current.state is not _CurrentMemoryObserveState.READY:
                return (
                    _OUTER_AUTHORITY_DENIED
                    if current.state is _CurrentMemoryObserveState.DENIED
                    else "unavailable"
                )
            try:
                operation_participant = self._database_operation.participant
            except Exception:
                return "unavailable"
            if not _same_prepared_observe_participant(operation_participant, current.participant):
                return _OUTER_AUTHORITY_DENIED
            outer_state = _inspect_outer_revalidation(self._outer_revalidation)
            if outer_state is not _CurrentMemoryObserveState.READY:
                return (
                    _OUTER_AUTHORITY_DENIED
                    if outer_state is _CurrentMemoryObserveState.DENIED
                    else "unavailable"
                )
            if not _defer_final_read:
                current = _inspect_current_participant(
                    app_home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                    mounted_runtime=self._mounted_runtime,
                    participant=self._participant,
                    input_owner=self._input_owner,
                )
                if current.state is not _CurrentMemoryObserveState.READY:
                    return (
                        _OUTER_AUTHORITY_DENIED
                        if current.state is _CurrentMemoryObserveState.DENIED
                        else "unavailable"
                    )
            try:
                operation_participant = self._database_operation.participant
            except Exception:
                return "unavailable"
            if not _same_prepared_observe_participant(operation_participant, current.participant):
                return _OUTER_AUTHORITY_DENIED
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            with self._lock:
                self._mark_failure_locked("unavailable")
            return "unavailable"
        with self._lock:
            if (
                not self._active
                or get_ident() != self._owner_thread_id
                or self._failure_state is not None
            ):
                self._mark_failure_locked("unavailable")
                return "unavailable"
        return None

    def _database_failure_state(self, *, provider_work_failed: bool) -> str:
        with self._lock:
            existing = self._failure_state
        if existing is not None:
            return existing
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            return "unavailable"
        if self._profile_revalidation is not None:
            profile_state = _inspect_profile_revalidation(self._profile_revalidation)
            if profile_state is _CurrentMemoryObserveState.DENIED:
                return "authority_denied"
            if profile_state is not _CurrentMemoryObserveState.READY:
                return "unavailable"
            return "provider_failed" if provider_work_failed else "unavailable"
        current = _inspect_current_participant(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            participant=self._participant,
            input_owner=self._input_owner,
        )
        if current.state is _CurrentMemoryObserveState.DENIED:
            return "authority_denied"
        if current.state is not _CurrentMemoryObserveState.READY:
            return "unavailable"
        outer_state = _inspect_outer_revalidation(self._outer_revalidation)
        if outer_state is _CurrentMemoryObserveState.DENIED:
            return "authority_denied"
        if outer_state is not _CurrentMemoryObserveState.READY:
            return "unavailable"
        current = _inspect_current_participant(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            participant=self._participant,
            input_owner=self._input_owner,
        )
        if current.state is _CurrentMemoryObserveState.DENIED:
            return "authority_denied"
        if current.state is not _CurrentMemoryObserveState.READY:
            return "unavailable"
        return "provider_failed" if provider_work_failed else "unavailable"

    def _mark_failure_locked(self, state: str) -> None:
        if not self._active or state not in _CONTEXT_FAILURE_PRECEDENCE:
            return
        existing = self._failure_state
        if (
            existing is None
            or _CONTEXT_FAILURE_PRECEDENCE[state] > _CONTEXT_FAILURE_PRECEDENCE[existing]
        ):
            self._failure_state = state

    def _record_fatal_locked(self, exc: BaseException) -> None:
        if self._fatal_base_exception is None:
            self._fatal_base_exception = exc
        self._mark_failure_locked("provider_failed")
        self._active = False

    def __repr__(self) -> str:
        return "<Memory observe context controller>"


_CONTEXT_FAILURE_PRECEDENCE = {
    "provider_failed": 1,
    "response_invalid": 2,
    "unavailable": 3,
    "authority_denied": 4,
    "outcome_unknown": 5,
}
