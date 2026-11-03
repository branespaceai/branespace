"""Exact ADR-123 bound-model callback for one sequential agent Run.

The lifecycle owner allocates and closes each just-in-time Move.  The callback
keeps process-local custody and delegates its content-free T1/T2 facts plus the
single presealed model effect to cohesive private modules.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import replace
from threading import RLock, get_ident
from typing import Any

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveCallbackResult,
    SequentialMoveOutcomeUnknown,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.kernel.domain.extensions.runtime import Move

from .contracts import (
    SEQUENTIAL_MODEL_CALLBACK_UNAVAILABLE_REASON,
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
    SequentialAgentModelCallbackIdentity,
    SequentialAgentModelCallbackUnavailable,
    SequentialAgentModelFactsLedger,
    SequentialAgentModelLayoutReference,
    SequentialAgentModelMoveLifecycle,
    SequentialAgentResolvedModelLayout,
    SequentialBoundModelEffectCustody,
    SequentialBoundModelSessionCustody,
    model_move_metadata,
    require_child_matches_identity,
    validate_generation,
    validate_layout_for_identity,
)
from .facts import (
    KnownModelEffect,
    SequentialModelMoveFacts,
)
from .ledger import (
    SequentialAgentModelFactLedgerAdapter,
)


class SequentialAgentModelCallback:
    """Repeatable, sequential, exact-bound model callback for one worker session."""

    __slots__ = (
        "_custody",
        "_frozen",
        "_identity",
        "_in_flight",
        "_ledger",
        "_storage",
        "_ledger_for_phase",
        "_lifecycle",
        "_lock",
        "_owner_thread_id",
        "_poisoned",
        "_session",
        "_terminal_move",
        "_model_input_capture",
        "_capture_profile",
        "_retained_context",
    )

    def __init__(
        self,
        *,
        identity: SequentialAgentModelCallbackIdentity,
        custody: SequentialBoundModelEffectCustody,
        session: SequentialBoundModelSessionCustody,
        ledger: SequentialAgentModelFactsLedger | None = None,
        lifecycle: SequentialAgentModelMoveLifecycle,
        model_input_capture=None,
        capture_profile=None,
        storage=None,
        ledger_for_phase=None,
    ) -> None:
        if type(identity) is not SequentialAgentModelCallbackIdentity:
            raise TypeError("identity must be exact sequential model callback identity.")
        if type(custody) is not SequentialBoundModelEffectCustody:
            raise TypeError("custody must be exact bound model custody.")
        if not callable(getattr(session, "require_callback_delegation_revision", None)):
            raise TypeError("bound model session revision custody is incomplete.")
        require_child_matches_identity(custody.child, identity)
        self._identity = identity
        self._custody = custody
        from branespace.app.services.models.context.tool_retention import RetainedToolContext

        self._retained_context = (
            None
            if custody.conversation_source is None
            else RetainedToolContext(custody.conversation_source.context_owner, identity.run_id)
        )
        self._session = session
        self._ledger = ledger
        self._storage, self._ledger_for_phase = storage, ledger_for_phase
        if storage is not None:
            from branespace.app.services.agents.runs.function_tools.execution.persistence import (
                RunStorage,
            )

            if (
                type(storage) is not RunStorage
                or ledger is not None
                or not callable(ledger_for_phase)
            ):
                raise TypeError("model callback requires exact phase storage composition.")
        elif ledger_for_phase is not None or ledger is None:
            raise TypeError("model callback ledger is unavailable.")
        self._lifecycle = lifecycle
        self._model_input_capture, self._capture_profile = model_input_capture, capture_profile
        self._owner_thread_id = get_ident()
        self._frozen = False
        self._poisoned = False
        self._in_flight = False
        self._terminal_move: Move | None = None
        self._lock = RLock()

    @property
    def history_text(self):
        source = self._custody.conversation_source
        if source is None:
            return ()
        from branespace.app.services.models.context.agent_layout import history_reference

        return (history_reference(source),)

    @property
    def terminal_move(self) -> Move | None:
        """Return the latest exact known-terminal Move on the owner thread."""

        with self._lock:
            self._require_owner_thread()
            return self._terminal_move

    def invoke(
        self,
        *,
        layout: SequentialAgentResolvedModelLayout,
        generation: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        """Admit one JIT Move, invoke one exact leaf effect, and return no provider ids."""

        self._begin_callback()
        try:
            result = None
            with ExitStack() as owners:

                def own_runtime(runtime):
                    owners.enter_context(
                        runtime_result_scope(
                            runtime,
                            owned=True,
                            preserve_result=lambda: (
                                type(result) is SequentialMoveCallbackResult
                                and type(result.value) is KnownModelEffect
                            ),
                        )
                    )

                revision = self._require_revision(
                    run_id=self._identity.run_id,
                    delegation_id=self._identity.delegation_id,
                    delegation_scope_digest=self._identity.delegation_scope_digest,
                    binding_digest=self._identity.binding_digest,
                    worker_generation_id=self._identity.worker_generation_id,
                )
                if type(revision) is not int or revision < 1:
                    raise SequentialAgentModelCallbackUnavailable("unavailable")
                identity = replace(
                    self._identity,
                    delegation_revision_at_admission=revision,
                )
                facts = SequentialModelMoveFacts(
                    identity=identity,
                    custody=self._custody,
                    session=self._session,
                    ledger=self._ledger,
                    storage=self._storage,
                    ledger_for_phase=self._ledger_for_phase,
                    layout=validate_layout_for_identity(layout, identity),
                    generation=validate_generation(generation),
                    model_input_capture=self._model_input_capture,
                    capture_profile=self._capture_profile,
                    retained_context=self._retained_context,
                    _own_runtime=own_runtime,
                )
                result = self._lifecycle.invoke_model_move(
                    move_metadata=model_move_metadata(identity),
                    facts=facts,
                    execute_effect=facts.execute_effect,
                )
                if (
                    type(result) is not SequentialMoveCallbackResult
                    or type(result.value) is not KnownModelEffect
                    or result.value.move_id != result.move.id
                    or result.value.callback_ordinal != result.callback_ordinal
                ):
                    raise SequentialAgentModelCallbackUnavailable("unavailable")
                self._terminal_move = result.move
                facts.record_context_use()
                effect = result.value
                if result.fatal:
                    raise SequentialAgentModelCallbackUnavailable(
                        effect.callback_error_reason or "unavailable"
                    )
                if effect.callback_result is None:
                    raise SequentialAgentModelCallbackUnavailable("response_invalid")
                return effect.callback_result.payload
        except SequentialMoveOutcomeUnknown:
            self._poisoned = True
            raise
        except SequentialAgentModelCallbackUnavailable:
            self._poisoned = True
            raise
        except Exception:
            self._poisoned = True
            raise SequentialAgentModelCallbackUnavailable("unavailable") from None
        finally:
            self._in_flight = False

    def _require_revision(self, **values):
        if self._storage is None:
            return self._session.require_callback_delegation_revision(**values)
        with self._storage.read("sequential_model_delegation") as storage_phase:
            return self._session.require_callback_delegation_revision(
                **values, storage_phase=storage_phase
            )

    def freeze(self) -> None:
        with self._lock:
            self._require_owner_thread()
            if self._in_flight:
                raise SequentialAgentModelCallbackUnavailable("unavailable")
            self._frozen = True

    def _begin_callback(self) -> None:
        with self._lock:
            self._require_owner_thread()
            if self._frozen or self._poisoned or self._in_flight:
                self._poisoned = True
                raise SequentialAgentModelCallbackUnavailable("unavailable")
            self._in_flight = True

    def _require_owner_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            self._poisoned = True
            raise SequentialAgentModelCallbackUnavailable("unavailable")


__all__ = [
    "SEQUENTIAL_MODEL_CALLBACK_UNAVAILABLE_REASON",
    "SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE",
    "SequentialAgentModelCallback",
    "SequentialAgentModelCallbackIdentity",
    "SequentialAgentModelCallbackUnavailable",
    "SequentialAgentModelFactsLedger",
    "SequentialAgentModelFactLedgerAdapter",
    "SequentialAgentModelLayoutReference",
    "SequentialAgentModelMoveLifecycle",
    "SequentialAgentResolvedModelLayout",
    "SequentialBoundModelEffectCustody",
    "SequentialBoundModelSessionCustody",
]
