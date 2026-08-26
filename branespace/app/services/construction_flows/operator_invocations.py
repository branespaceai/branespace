"""Dedicated exact-provider invocation for ADR-124 construction stages.

Escaped asynchronous/generator values are always uncertain. Best-effort
cleanup cannot provide hostile-finalizer diagnostic containment, so this
infrastructure slice does not make any concrete operator production-eligible.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from types import CoroutineType, GeneratorType, MappingProxyType

from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionHandlerShape,
    ConstructionStageResultState,
    Sha256Digest,
)

from .contracts import (
    _ConstructionAuthorityPhase,
    _ConstructionSubjectSnapshot,
    _verify_subject_snapshot,
)
from .json_custody import (
    _ConstructionCustodyUnavailable,
    _freeze_bounded_json_object,
)
from .operator_bindings import (
    _BoundConstructionOperator,
    _revalidate_construction_operator_binding,
)
from .runtime_fence import _ConstructionRuntimeScope

_NO_ESCAPED_RESULT = object()
_FUTURE_ESCAPE = object()
_TASK_ESCAPE = object()


@dataclass(frozen=True, slots=True, repr=False)
class _ConstructionOperatorRequestEnvelope:
    """Payload-only host envelope; authority remains outside plugin custody."""

    payload: Mapping[str, object] = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.payload) is not type(MappingProxyType({})):
            raise ValueError("construction operator payload must already be frozen.")

    def __repr__(self) -> str:
        return "<construction operator request>"


@dataclass(frozen=True, slots=True, repr=False)
class _ConstructionOperatorInvocationResult:
    state: ConstructionStageResultState
    replacement: _ConstructionSubjectSnapshot | None = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.state) is not ConstructionStageResultState:
            raise ValueError("state must be a construction stage result state.")
        if self.state is ConstructionStageResultState.SUCCEEDED:
            if type(self.replacement) is not _ConstructionSubjectSnapshot:
                raise ValueError("successful construction invocation requires a snapshot.")
        elif self.replacement is not None:
            raise ValueError("failed construction invocation cannot expose a replacement.")

    def __repr__(self) -> str:
        return f"<construction operator invocation state={self.state.value!r}>"


@dataclass(frozen=True, slots=True, repr=False)
class _ProviderCallResult:
    state: ConstructionStageResultState
    response: Mapping[str, object] | None = field(default=None, repr=False)

    def __repr__(self) -> str:
        return "<construction provider call result>"


def _invoke_bound_construction_operator(
    *,
    binding: _BoundConstructionOperator,
    snapshot: _ConstructionSubjectSnapshot,
    expected_subject_commitment: Sha256Digest,
    runtime_scope: _ConstructionRuntimeScope,
) -> _ConstructionOperatorInvocationResult:
    """Invoke the exact sealed contextless handler once, with no fallback."""

    try:
        invalid_invocation = (
            type(binding) is not _BoundConstructionOperator
            or type(snapshot) is not _ConstructionSubjectSnapshot
            or type(expected_subject_commitment) is not Sha256Digest
            or type(runtime_scope) is not _ConstructionRuntimeScope
            or snapshot.commitment != expected_subject_commitment
            or not _snapshot_current(binding=binding, snapshot=snapshot)
            or snapshot.commitment != expected_subject_commitment
        )
    except BaseException:
        return _result(ConstructionStageResultState.UNCERTAIN)
    if invalid_invocation:
        return _result(ConstructionStageResultState.UNCERTAIN)
    codec = binding.codec
    try:
        raw_encoded = codec.encode_request(snapshot, binding.configuration.payload)
        validate_capability_contract_instance(
            binding.package.request_schema,
            raw_encoded,
            budget=binding.validation_budget,
        )
        encoded = _freeze_bounded_json_object(
            raw_encoded,
            budget=binding.validation_budget,
        )
        validate_capability_contract_instance(
            binding.package.request_schema,
            encoded,
            budget=binding.validation_budget,
        )
        handler_shape = binding.stage.selection.operator.handler_shape
        if handler_shape is ConstructionHandlerShape.IMMUTABLE_SUBJECT_TRANSFORM_V1:
            request: object = _ConstructionOperatorRequestEnvelope(payload=encoded)
        elif handler_shape is ConstructionHandlerShape.FROZEN_MAPPING_TRANSFORM_V1:
            request = encoded
        else:
            raise ValueError
        # Complete every codec/canonicalization callback before entering the
        # scope. The exact reveal revalidation below is then the last callback
        # before the contextless provider handler.
        if not _snapshot_current(binding=binding, snapshot=snapshot):
            raise ValueError
        if snapshot.commitment != expected_subject_commitment:
            raise ValueError
    except ValueError:
        return _result(ConstructionStageResultState.INVALID)
    except BaseException:
        return _result(ConstructionStageResultState.UNCERTAIN)

    def dispatch() -> _ProviderCallResult:
        if (
            _revalidate_construction_operator_binding(
                binding,
                phase=_ConstructionAuthorityPhase.REVEAL,
                runtime_scope=runtime_scope,
            )
            is not ConstructionAdmissionReason.CURRENT
        ):
            return _ProviderCallResult(state=ConstructionStageResultState.UNCERTAIN)
        try:
            provider_return = binding._handler_callable(request)
        except MemoryError:
            return _ProviderCallResult(state=ConstructionStageResultState.UNCERTAIN)
        except Exception:
            return _ProviderCallResult(state=ConstructionStageResultState.FAILED)
        except BaseException:
            return _ProviderCallResult(state=ConstructionStageResultState.UNCERTAIN)
        if _is_escaped_return(provider_return):
            _dispose_escaped_return(provider_return)
            return _ProviderCallResult(state=ConstructionStageResultState.UNCERTAIN)
        try:
            # No provider-owned Mapping behavior survives runtime revocation.
            validate_capability_contract_instance(
                binding.package.response_schema,
                provider_return,
                budget=binding.validation_budget,
            )
            response = _freeze_bounded_json_object(
                provider_return,
                budget=binding.validation_budget,
            )
            validate_capability_contract_instance(
                binding.package.response_schema,
                response,
                budget=binding.validation_budget,
            )
        except ValueError:
            return _ProviderCallResult(state=ConstructionStageResultState.INVALID)
        except BaseException:
            return _ProviderCallResult(state=ConstructionStageResultState.UNCERTAIN)
        return _ProviderCallResult(
            state=ConstructionStageResultState.SUCCEEDED,
            response=response,
        )

    try:
        call = binding._runtime_fence.run_while_current(runtime_scope, dispatch)
    except BaseException:
        return _result(ConstructionStageResultState.UNCERTAIN)
    if call.state is not ConstructionStageResultState.SUCCEEDED:
        return _result(call.state)
    try:
        if call.response is None:
            raise ValueError
        replacement = codec.decode_response(call.response)
        if not _snapshot_current(binding=binding, snapshot=replacement):
            raise ValueError
    except ValueError:
        return _result(ConstructionStageResultState.INVALID)
    except BaseException:
        return _result(ConstructionStageResultState.UNCERTAIN)
    return _ConstructionOperatorInvocationResult(
        state=ConstructionStageResultState.SUCCEEDED,
        replacement=replacement,
    )


def _snapshot_current(
    *,
    binding: _BoundConstructionOperator,
    snapshot: object,
) -> bool:
    try:
        return _verify_subject_snapshot(
            snapshot=snapshot,
            subject_contract=binding.plan.subject_contract,
            codec=binding.codec,
        )
    except _ConstructionCustodyUnavailable:
        raise
    except BaseException:
        return False


def _result(
    state: ConstructionStageResultState,
) -> _ConstructionOperatorInvocationResult:
    return _ConstructionOperatorInvocationResult(state=state, replacement=None)


def _is_escaped_return(value: object) -> bool:
    return inspect.isawaitable(value) or inspect.isgenerator(value) or inspect.isasyncgen(value)


def _is_known_disposable_escape(value: object) -> bool:
    return (
        _future_escape_kind(value) is not None
        or type(value) is CoroutineType
        or type(value) is GeneratorType
    )


def _future_escape_kind(value: object) -> object | None:
    """Classify actual Future types without invoking instance hooks."""

    actual_type = type(value)
    try:
        if issubclass(actual_type, asyncio.Task):
            return _TASK_ESCAPE
        if issubclass(actual_type, asyncio.Future):
            return _FUTURE_ESCAPE
    except BaseException:
        return None
    return None


def _dispose_escaped_return(
    value: object,
    *,
    _seen: set[int] | None = None,
) -> None:
    """Best-effort cleanup without claiming escaped async work stopped."""

    if _seen is None:
        _seen = set()
    current = value
    while id(current) not in _seen:
        _seen.add(id(current))
        future_kind = _future_escape_kind(current)
        if future_kind is _TASK_ESCAPE:
            try:
                done = asyncio.Task.done(current)
            except BaseException:
                return
            if not done:
                _watch_pending_task(current, _seen=_seen)
                return
            nested = _take_task_result(current)
        elif future_kind is _FUTURE_ESCAPE:
            try:
                done = asyncio.Future.done(current)
            except BaseException:
                return
            if not done:
                _watch_pending_future(current, _seen=_seen)
                return
            nested = _take_future_result(current)
        elif type(current) is CoroutineType:
            with suppress(BaseException):
                CoroutineType.close(current)
            return
        elif type(current) is GeneratorType:
            with suppress(BaseException):
                GeneratorType.close(current)
            return
        else:
            return
        if nested is _NO_ESCAPED_RESULT or not _is_known_disposable_escape(nested):
            return
        current = nested


def _consume_future_outcome(
    future: asyncio.Future[object],
    *,
    _seen: set[int],
) -> None:
    try:
        nested = _take_future_result(future)
        if nested is not _NO_ESCAPED_RESULT and _is_known_disposable_escape(nested):
            _dispose_escaped_return(nested, _seen=_seen)
    except BaseException:
        return


def _consume_task_outcome(
    task: asyncio.Task[object],
    *,
    _seen: set[int],
) -> None:
    try:
        nested = _take_task_result(task)
        if nested is not _NO_ESCAPED_RESULT and _is_known_disposable_escape(nested):
            _dispose_escaped_return(nested, _seen=_seen)
    except BaseException:
        return


def _take_future_result(future: asyncio.Future[object]) -> object:
    with suppress(BaseException):
        asyncio.Future.exception(future)
    try:
        return asyncio.Future.result(future)
    except BaseException:
        return _NO_ESCAPED_RESULT


def _take_task_result(task: asyncio.Task[object]) -> object:
    with suppress(BaseException):
        asyncio.Task.exception(task)
    try:
        return asyncio.Task.result(task)
    except BaseException:
        return _NO_ESCAPED_RESULT


def _watch_pending_task(task: asyncio.Task[object], *, _seen: set[int]) -> None:
    with suppress(BaseException):
        asyncio.Task.add_done_callback(
            task,
            partial(_consume_task_outcome, _seen=_seen),
        )
    with suppress(BaseException):
        asyncio.Task.cancel(task)


def _watch_pending_future(future: asyncio.Future[object], *, _seen: set[int]) -> None:
    with suppress(BaseException):
        asyncio.Future.add_done_callback(
            future,
            partial(_consume_future_outcome, _seen=_seen),
        )
    with suppress(BaseException):
        asyncio.Future.cancel(future)
