from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from threading import RLock, get_ident
from typing import Any
from uuid import UUID

from branespace.app.services.memory_operations.active_generation_pin_values import (
    _VolatileMemoryActiveGenerationPin,
)
from branespace.app.services.memory_provider_databases.commands import (
    MemoryProviderDatabaseContext,
)
from branespace.app.services.model_embedding.bound_invocations import (
    _BoundModelEmbeddingInvocationResult,
    _invoke_presealed_model_embedding,
    _PresealedModelEmbeddingChild,
)
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.memory_revectorizations import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
    ModelEmbeddingResponse,
    ModelEmbeddingVectorSpace,
)
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError

__all__: tuple[str, ...] = ()

_CONTEXT_UNAVAILABLE_REASON = "Memory revectorization provider context unavailable."
_CONTEXT_OUTCOME_UNKNOWN_REASON = "Memory revectorization private outcome is unknown."
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_COMMAND_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
_LIVE_AUTHORIZATION_STATES = (
    MemoryRevectorizeJobAuthorizationState.ACTIVE,
    MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
    MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED,
)


class _MemoryRevectorizationProviderContextPhase(StrEnum):
    BUILD = "build"
    CANCEL_RECONCILIATION = "cancel_reconciliation"
    CUTOVER_RECONCILIATION = "cutover_reconciliation"
    PROMOTION_RECONCILIATION = "promotion_reconciliation"


class _MemoryRevectorizationActiveGenerationRole(StrEnum):
    SOURCE_ACTIVE = "source_active"
    TARGET_ACTIVE = "target_active"


class _MemoryRevectorizationKnownPrivateOutcome(StrEnum):
    PROMOTION_COMMITTED = "promotion_committed"
    PROMOTION_CONFIRMED = "promotion_confirmed"
    ABANDONMENT_COMMITTED = "abandonment_committed"


class _MemoryRevectorizationContextUnavailable(RuntimeError):
    """Fixed provider-visible failure for a denied or revoked context operation."""


class _MemoryRevectorizationContextOutcomeUnknown(RuntimeError):
    """Fixed host-visible failure when a private transaction cannot be classified."""


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationVectorSpaceIdentity:
    """Closed content-free identity for the sealed source vector space."""

    provider_id: str
    model_id: str
    schema_id: str
    digest: str

    def __post_init__(self) -> None:
        try:
            _require_identifier(self.provider_id)
            _require_identifier(self.model_id)
            if self.schema_id != MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID:
                raise ValueError
            _require_sha256_digest(self.digest)
        except Exception:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON) from None

    def __repr__(self) -> str:
        return "<Memory revectorization vector-space identity>"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationTargetVectorSpace:
    """Closed target identity plus its complete deeply frozen vector-space payload."""

    provider_id: str
    model_id: str
    schema_id: str
    digest: str
    payload: Mapping[str, Any] = field(repr=False)

    def __post_init__(self) -> None:
        try:
            _require_identifier(self.provider_id)
            _require_identifier(self.model_id)
            if self.schema_id != MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID:
                raise ValueError
            _require_sha256_digest(self.digest)
            vector_space = ModelEmbeddingVectorSpace.from_payload(self.payload)
            if (
                vector_space.payload["provider_id"] != self.provider_id
                or vector_space.model_id != self.model_id
                or vector_space.digest != self.digest
            ):
                raise ValueError
            object.__setattr__(self, "payload", vector_space.payload)
        except Exception:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON) from None

    @classmethod
    def from_vector_space(
        cls,
        *,
        provider_id: str,
        vector_space: ModelEmbeddingVectorSpace,
    ) -> _MemoryRevectorizationTargetVectorSpace:
        if type(vector_space) is not ModelEmbeddingVectorSpace:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON)
        return cls(
            provider_id=provider_id,
            model_id=vector_space.model_id,
            schema_id=MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
            digest=vector_space.digest,
            payload=vector_space.payload,
        )

    def __repr__(self) -> str:
        return "<Memory revectorization target vector space>"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationContextCheckpoint:
    """Exact host evidence returned by one current Job/settings fence read."""

    job_id: str
    job_authorization_digest: str
    acquisition_generation: int
    memory_scope_id: str
    operation_binding_digest: str
    desired_embedding_settings_revision: str
    target_vector_space_digest: str
    authorization_state: MemoryRevectorizeJobAuthorizationState

    def __post_init__(self) -> None:
        try:
            _require_uuid(self.job_id)
            _require_sha256_digest(self.job_authorization_digest)
            if type(self.acquisition_generation) is not int or self.acquisition_generation < 1:
                raise ValueError
            _require_identifier(self.memory_scope_id)
            _require_sha256_digest(self.operation_binding_digest)
            _require_identifier(self.desired_embedding_settings_revision)
            _require_sha256_digest(self.target_vector_space_digest)
            if (
                type(self.authorization_state) is not MemoryRevectorizeJobAuthorizationState
                or self.authorization_state not in _LIVE_AUTHORIZATION_STATES
            ):
                raise ValueError
        except Exception:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON) from None

    def __repr__(self) -> str:
        return "<Memory revectorization context checkpoint>"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationPrivateOutcomeProof:
    """Opaque proof issued only after one known private transaction commit."""

    _owner: object = field(repr=False, compare=False)
    job_id: str
    acquisition_generation: int
    operation_binding_digest: str
    outcome: _MemoryRevectorizationKnownPrivateOutcome

    def __post_init__(self) -> None:
        try:
            if type(self._owner) is not object:
                raise ValueError
            _require_uuid(self.job_id)
            if type(self.acquisition_generation) is not int or self.acquisition_generation < 1:
                raise ValueError
            _require_sha256_digest(self.operation_binding_digest)
            if type(self.outcome) is not _MemoryRevectorizationKnownPrivateOutcome:
                raise ValueError
        except Exception:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON) from None

    def __repr__(self) -> str:
        return "<Memory revectorization private-outcome proof>"


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRevectorizationProviderContextSnapshot:
    """Host-only frozen evidence from one revoked provider-context invocation."""

    failure_state: str | None
    outcome_unknown: bool
    known_private_outcome: _MemoryRevectorizationKnownPrivateOutcome | None
    private_outcome_proof: _MemoryRevectorizationPrivateOutcomeProof | None = field(repr=False)
    fatal_base_exception: BaseException | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        if (
            self.failure_state not in (None, "provider_failed", "unavailable")
            or type(self.outcome_unknown) is not bool
            or (self.known_private_outcome is None and self.private_outcome_proof is not None)
            or (
                type(self.known_private_outcome) is _MemoryRevectorizationKnownPrivateOutcome
                and (
                    type(self.private_outcome_proof)
                    is not _MemoryRevectorizationPrivateOutcomeProof
                    or self.private_outcome_proof.outcome is not self.known_private_outcome
                )
            )
            or (
                self.known_private_outcome is not None
                and type(self.known_private_outcome)
                is not _MemoryRevectorizationKnownPrivateOutcome
            )
            or (self.outcome_unknown and self.known_private_outcome is not None)
            or (
                self.fatal_base_exception is not None
                and not isinstance(self.fatal_base_exception, BaseException)
            )
        ):
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory revectorization provider-context snapshot>"


class _MemoryRevectorizationActiveGeneration:
    """Same-context equality confirmation for one volatile private generation pin."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryRevectorizationProviderContextController) -> None:
        self.__controller = controller

    @property
    def role(self) -> str:
        return self.__controller._active_generation_role()

    def confirm_current(
        self,
        *,
        generation_pin: object,
        embedding_provider_id: object,
        embedding_model_id: object,
        vector_space_schema_id: object,
        vector_space_digest: object,
    ) -> None:
        self.__controller._confirm_current_active_generation(
            generation_pin=generation_pin,
            embedding_provider_id=embedding_provider_id,
            embedding_model_id=embedding_model_id,
            vector_space_schema_id=vector_space_schema_id,
            vector_space_digest=vector_space_digest,
        )

    def __repr__(self) -> str:
        return "<Memory revectorization active generation>"


class _MemoryRevectorizationProviderDatabase:
    """Interlocked private-transaction surface for one revectorization handler."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryRevectorizationProviderContextController) -> None:
        self.__controller = controller

    def with_transaction(self, *args: object, **kwargs: object) -> Any:
        return self.__controller._with_transaction(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory revectorization provider database>"


class _MemoryRevectorizationProviderContext:
    """The complete narrow API exposed to one exact Memory revectorization handler."""

    __slots__ = (
        "__active_generation",
        "__controller",
        "__desired_embedding_settings_revision",
        "__job_id",
        "__memory_scope_id",
        "__operation_binding_digest",
        "__phase",
        "__provider_database",
        "__source_vector_space",
        "__target_vector_space",
    )

    def __init__(
        self,
        *,
        controller: _MemoryRevectorizationProviderContextController,
    ) -> None:
        if type(controller) is not _MemoryRevectorizationProviderContextController:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON)
        self.__controller = controller
        self.__job_id = controller._job_id
        self.__phase = controller._phase.value
        self.__memory_scope_id = controller._memory_scope_id
        self.__operation_binding_digest = controller._operation_binding_digest
        self.__desired_embedding_settings_revision = controller._desired_embedding_settings_revision
        self.__source_vector_space = controller._source_vector_space
        self.__target_vector_space = controller._target_vector_space
        self.__active_generation = _MemoryRevectorizationActiveGeneration(controller)
        self.__provider_database = _MemoryRevectorizationProviderDatabase(controller)

    @property
    def job_id(self) -> str:
        return self.__job_id

    @property
    def phase(self) -> str:
        return self.__phase

    @property
    def memory_scope_id(self) -> str:
        return self.__memory_scope_id

    @property
    def operation_binding_digest(self) -> str:
        return self.__operation_binding_digest

    @property
    def desired_embedding_settings_revision(self) -> str:
        return self.__desired_embedding_settings_revision

    @property
    def source_vector_space(self) -> _MemoryRevectorizationVectorSpaceIdentity:
        return self.__source_vector_space

    @property
    def target_vector_space(self) -> _MemoryRevectorizationTargetVectorSpace:
        return self.__target_vector_space

    @property
    def active_generation(self) -> _MemoryRevectorizationActiveGeneration:
        return self.__active_generation

    @property
    def provider_database(self) -> _MemoryRevectorizationProviderDatabase:
        return self.__provider_database

    def checkpoint(self, *args: object, **kwargs: object) -> str:
        return self.__controller._checkpoint(args=args, kwargs=kwargs)

    def embed_documents(self, *args: object, **kwargs: object) -> ModelEmbeddingResponse:
        return self.__controller._embed_documents(args=args, kwargs=kwargs)

    def promote(
        self,
        *args: object,
        **kwargs: object,
    ) -> _MemoryRevectorizationPrivateOutcomeProof:
        return self.__controller._promote(args=args, kwargs=kwargs)

    def confirm_promoted(
        self,
        *args: object,
        **kwargs: object,
    ) -> _MemoryRevectorizationPrivateOutcomeProof:
        return self.__controller._confirm_promoted(args=args, kwargs=kwargs)

    def complete_abandonment(
        self,
        *args: object,
        **kwargs: object,
    ) -> _MemoryRevectorizationPrivateOutcomeProof:
        return self.__controller._complete_abandonment(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory revectorization provider context>"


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
        "_host_reserve_cutover",
        "_job_authorization_digest",
        "_job_id",
        "_known_private_outcome",
        "_lock",
        "_memory_scope_id",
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
        document_embedding_child: _PresealedModelEmbeddingChild | None,
        command_origin: str,
        host_checkpoint: Callable[[], _MemoryRevectorizationContextCheckpoint],
        host_reserve_cutover: (Callable[[], _MemoryRevectorizationContextCheckpoint] | None),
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
        self._app_home = app_home.expanduser().resolve()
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
            if self._database_in_flight or self._embedding_in_flight or self._terminal_in_flight:
                self._mark_outcome_unknown_locked(None)
            if self._embedding_requires_private_commit and self._known_private_outcome is None:
                self._mark_failure_locked("provider_failed")
            self._active = False
            if self._snapshot is None:
                self._snapshot = _MemoryRevectorizationProviderContextSnapshot(
                    failure_state=self._failure_state,
                    outcome_unknown=self._outcome_unknown,
                    known_private_outcome=self._known_private_outcome,
                    private_outcome_proof=self._private_outcome_proof,
                    fatal_base_exception=self._fatal_base_exception,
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
        result = self._run_private_transaction(
            work=work,
            expected_state=expected_state,
            terminal=False,
        )
        with self._lock:
            if self._active_generation_role_value is (
                _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
            ):
                self._source_confirmation_committed = True
                self._embedding_requires_private_commit = False
        return result

    def _embed_documents(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> ModelEmbeddingResponse:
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
                or self._embedding_requires_private_commit
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            self._source_confirmation_committed = False
            self._embedding_in_flight = True

        try:
            result = _invoke_presealed_model_embedding(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                child=self._document_embedding_child,
                text_inputs=text_inputs,
                command_origin=self._command_origin,
                vault=None,
                pre_provider_revalidation=self._revalidate_before_embedding_provider,
            )
        except BaseException as exc:
            with self._lock:
                self._mark_outcome_unknown_locked(exc)
            raise
        finally:
            with self._lock:
                self._embedding_in_flight = False

        with self._lock:
            try:
                if type(result) is not _BoundModelEmbeddingInvocationResult:
                    raise ValueError
                result.__post_init__()
            except Exception:
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            if result.invocation_state == "outcome_unknown":
                self._mark_outcome_unknown_locked(None)
                raise _context_outcome_unknown() from None
            if result.invocation_state != "succeeded" or type(result.response) is not (
                ModelEmbeddingResponse
            ):
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            self._embedding_requires_private_commit = True
            return result.response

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
            if self._database_in_flight or self._embedding_in_flight:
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
        return self._database_in_flight or self._embedding_in_flight or self._terminal_in_flight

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


def _validate_phase_role(
    *,
    phase: _MemoryRevectorizationProviderContextPhase,
    role: _MemoryRevectorizationActiveGenerationRole,
) -> None:
    expected_role = {
        _MemoryRevectorizationProviderContextPhase.BUILD: (
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
        ),
        _MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION: (
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
        ),
        _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION: (
            _MemoryRevectorizationActiveGenerationRole.SOURCE_ACTIVE
        ),
        _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION: (
            _MemoryRevectorizationActiveGenerationRole.TARGET_ACTIVE
        ),
    }[phase]
    if role is not expected_role:
        raise ValueError


def _validate_embedding_child(
    *,
    phase: _MemoryRevectorizationProviderContextPhase,
    child: _PresealedModelEmbeddingChild | None,
    target: _MemoryRevectorizationTargetVectorSpace,
) -> None:
    if phase is not _MemoryRevectorizationProviderContextPhase.BUILD:
        if child is not None:
            raise ValueError
        return
    if type(child) is not _PresealedModelEmbeddingChild:
        raise ValueError
    binding = child.binding
    if (
        child.purpose != MODEL_EMBED_DOCUMENT_PURPOSE
        or binding.provider_id != target.provider_id
        or binding.model_id != target.model_id
        or binding.vector_space_digest != target.digest
        or binding.vector_space.payload != target.payload
    ):
        raise ValueError


def _expected_state_for_phase(
    phase: _MemoryRevectorizationProviderContextPhase,
) -> MemoryRevectorizeJobAuthorizationState:
    return {
        _MemoryRevectorizationProviderContextPhase.BUILD: (
            MemoryRevectorizeJobAuthorizationState.ACTIVE
        ),
        _MemoryRevectorizationProviderContextPhase.CANCEL_RECONCILIATION: (
            MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED
        ),
        _MemoryRevectorizationProviderContextPhase.CUTOVER_RECONCILIATION: (
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED
        ),
        _MemoryRevectorizationProviderContextPhase.PROMOTION_RECONCILIATION: (
            MemoryRevectorizeJobAuthorizationState.CUTOVER_RESERVED
        ),
    }[phase]


def _rejects_async_or_generator_callable(value: object) -> bool:
    if not callable(value):
        return True
    if (
        inspect.iscoroutinefunction(value)
        or inspect.isgeneratorfunction(value)
        or inspect.isasyncgenfunction(value)
    ):
        return True
    declared_call = inspect.getattr_static(type(value), "__call__", None)
    return bool(
        inspect.iscoroutinefunction(declared_call)
        or inspect.isgeneratorfunction(declared_call)
        or inspect.isasyncgenfunction(declared_call)
    )


def _is_escaped_async_or_generator(value: object) -> bool:
    return inspect.isawaitable(value) or inspect.isgenerator(value) or inspect.isasyncgen(value)


def _close_escaped_callable_result(value: object) -> None:
    if inspect.isasyncgen(value):
        pending_close = value.aclose()
        try:
            pending_close.send(None)
        except StopIteration:
            pass
        except Exception:
            pass
        finally:
            close = getattr(pending_close, "close", None)
            if callable(close):
                with suppress(Exception):
                    close()
        return
    if inspect.iscoroutine(value) or inspect.isgenerator(value):
        with suppress(Exception):
            value.close()


def _require_source_roots(value: object) -> tuple[Path, ...]:
    if type(value) is not tuple or any(not isinstance(root, Path) for root in value):
        raise ValueError
    return tuple(root.expanduser() for root in value)


def _require_uuid(value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError
    parsed = UUID(value)
    if str(parsed) != value:
        raise ValueError
    return value


def _require_identifier(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value) > 255
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise ValueError
    return value


def _require_sha256_digest(value: object) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ValueError
    return value


def _context_unavailable() -> _MemoryRevectorizationContextUnavailable:
    return _MemoryRevectorizationContextUnavailable(_CONTEXT_UNAVAILABLE_REASON)


def _context_outcome_unknown() -> _MemoryRevectorizationContextOutcomeUnknown:
    return _MemoryRevectorizationContextOutcomeUnknown(_CONTEXT_OUTCOME_UNKNOWN_REASON)
