"""Caller-retained publication custody for selected-v2 bound Memory runtime."""

from __future__ import annotations

from typing import NoReturn

from branespace.app.services.agents.runs.sequential.construction.production.thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)

_HANDOFF_GUARD = object()
_HANDOFF_UNAVAILABLE = "selected v2 bound Memory runtime handoff is unavailable."


class _SequentialResponseConstructionMemoryRuntimeHandoff:
    """Publish one exact runtime owner without an authority-bearing return."""

    __slots__ = (
        "_lock",
        "_thread_guard",
        "_runtime",
        "_source",
        "_state",
        "_token",
    )
    __hash__ = None

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _HANDOFF_GUARD:
            raise TypeError(_HANDOFF_UNAVAILABLE) from None
        self._runtime = None
        self._source = None
        self._token = None
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=True,
        )
        self._state = "new"

    def _bind(self, *, source: object) -> None:
        from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
            SequentialResponseConstructionBoundMemoryRunCustody,
        )

        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                self._state in {"bound", "deposited", "published", "claimed"}
                and self._source is source
            ):
                return
            if (
                self._state != "new"
                or type(source) is not SequentialResponseConstructionBoundMemoryRunCustody
            ):
                raise RuntimeError(_HANDOFF_UNAVAILABLE) from None
            self._source = source
            self._state = "bound"

    def _deposit(self, *, source: object, runtime: object) -> None:
        from .runtime_transfer import (
            _SequentialResponseConstructionBoundMemoryRuntimeTransfer,
        )

        self._require_thread()
        with self._lock:
            self._require_thread()
            if (
                self._state in {"deposited", "published", "claimed"}
                and self._source is source
                and self._runtime is runtime
            ):
                return
            if (
                self._state != "bound"
                or source is not self._source
                or type(runtime) is not _SequentialResponseConstructionBoundMemoryRuntimeTransfer
            ):
                raise RuntimeError(_HANDOFF_UNAVAILABLE) from None
            self._runtime = runtime
            self._token = runtime._handoff_token
            self._state = "deposited"

    def _publish(self, *, source: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state == "published" and self._source is source:
                return
            if self._state != "deposited" or source is not self._source:
                raise RuntimeError(_HANDOFF_UNAVAILABLE) from None
            self._state = "published"

    def _recover_publication(self, *, source: object) -> bool:
        try:
            self._require_thread()
            with self._lock:
                self._require_thread()
                if self._source is not source or self._state not in {"deposited", "published"}:
                    return False
            self._publish(source=source)
            return True
        except BaseException:
            return False

    def _claim(self):
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state not in {"published", "claimed"} or self._runtime is None:
                raise RuntimeError(_HANDOFF_UNAVAILABLE) from None
            self._state = "claimed"
            return self._runtime

    def _acknowledge(self, *, runtime: object) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            token = self._token
            source = self._source
            retained = self._runtime
            if self._state == "acknowledged":
                if getattr(runtime, "_handoff_token", None) is token:
                    self._runtime = None
                    self._source = None
                    return
                raise RuntimeError(_HANDOFF_UNAVAILABLE) from None
            if self._state != "claimed" or runtime is not retained or source is None:
                raise RuntimeError(_HANDOFF_UNAVAILABLE) from None
        source._acknowledge_memory_runtime_handoff(
            destination=self,
            runtime=runtime,
            token=token,
        )
        with self._lock:
            self._require_thread()
            if self._source is not source or self._token is not token:
                raise RuntimeError(_HANDOFF_UNAVAILABLE) from None
            self._state = "acknowledged"
            self._runtime = None
            self._source = None

    def _require_thread(self) -> None:
        self._thread_guard.require_current()

    def __copy__(self) -> NoReturn:
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __getstate__(self) -> NoReturn:
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 bound Memory runtime handoff material=redacted>"


def _open_sequential_response_construction_memory_runtime_handoff() -> (
    _SequentialResponseConstructionMemoryRuntimeHandoff
):
    return _SequentialResponseConstructionMemoryRuntimeHandoff(_guard=_HANDOFF_GUARD)


def _publish_sequential_response_construction_memory_runtime_attempt(
    source: object,
    *,
    session: object,
    event_reader: object,
    vault: object | None,
    destination: object,
) -> bool:
    """Build and publish runtime custody while the source remains a backstop."""

    try:
        from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
            SequentialResponseConstructionBoundMemoryRunCustody,
        )
        from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
            InitializedSequentialAgentSessionClaim,
        )

        from .runtime_transfer import (
            _build_sequential_response_construction_memory_runtime_owners,
        )

        if (
            type(source) is not SequentialResponseConstructionBoundMemoryRunCustody
            or type(destination) is not _SequentialResponseConstructionMemoryRuntimeHandoff
            or type(session) is not InitializedSequentialAgentSessionClaim
            or not callable(getattr(event_reader, "get_event", None))
            or not callable(getattr(event_reader, "list_events_by_type", None))
        ):
            return False
        source._require_thread()
        destination._bind(source=source)
        with source._lock:
            if source._state == "ready":
                scope = session.delegation.scope.payload
                if (
                    source._recall_owner is None
                    or source._observe_owner is None
                    or session.binding is not source._binding
                    or session.authority_scope is not source._authority_scope
                    or session.job.id != source._job_id
                    or session.run.id != source._run_id
                    or session.delegation.delegation_id != source._delegation_id
                    or scope["challenge_id"] != source._challenge_id
                    or scope["invocation_id"] != source._invocation_id
                ):
                    return False
                source._runtime_handoff_destination = destination
                source._state = "building"
            elif source._runtime_handoff_destination is not destination or source._state not in {
                "building",
                "runtime_retained",
                "runtime_deposited",
                "runtime_published",
            }:
                return False
            runtime = source._runtime_cleanup_delegate
            if runtime is None:
                build_values = (
                    source._app_home,
                    source._source_roots,
                    source._mounted_runtime,
                    source._pair_seal,
                    source._recall_owner,
                    source._observe_owner,
                    source._execution_identity,
                    source._generation_fence,
                    source._observe_plan,
                    source._binding,
                    source._authority_scope,
                    source._envelope,
                    source._invocation_id,
                    source._command_origin,
                )
        if runtime is None:
            (
                app_home,
                roots,
                mounted,
                pair,
                recall,
                observe,
                execution,
                generation_fence,
                observe_plan,
                binding,
                authority,
                envelope,
                invocation_id,
                command_origin,
            ) = build_values
            _build_sequential_response_construction_memory_runtime_owners(
                app_home=app_home,
                source_roots=roots,
                mounted_runtime=mounted,
                pair_seal=pair,
                recall_prepared_owner=recall,
                observe_prepared_owner=observe,
                execution_identity=execution,
                generation_fence=generation_fence,
                observe_plan=observe_plan,
                binding=binding,
                authority_scope=authority,
                envelope=envelope,
                session=session,
                event_reader=event_reader,
                vault=vault,
                invocation_id=invocation_id,
                command_origin=command_origin,
                handoff_source=source,
                handoff_destination=destination,
            )
            with source._lock:
                runtime = source._runtime_cleanup_delegate
        destination._deposit(source=source, runtime=runtime)
        with source._lock:
            if source._runtime_cleanup_delegate is not runtime:
                return False
            if source._state in {"runtime_retained", "runtime_deposited"}:
                source._clear_transferred_fields()
                source._state = "runtime_deposited"
            elif source._state != "runtime_published":
                return False
        destination._publish(source=source)
        with source._lock:
            if source._runtime_cleanup_delegate is not runtime:
                return False
            source._state = "runtime_published"
        return True
    except BaseException:
        try:
            with source._lock:
                if source._state == "building" and source._runtime_cleanup_delegate is None:
                    source._state = "cleanup_pending"
        except BaseException:
            pass
        return False


__all__: tuple[str, ...] = ()
