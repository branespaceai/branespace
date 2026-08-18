"""One-use canonical-byte handoffs for selected-v2 local HTTP results."""

from __future__ import annotations

import json
from contextlib import suppress
from threading import Lock
from typing import NoReturn

from branespace.app.services.agent_runs.sequential.http_command_idempotency import (
    SequentialHttpFreshRowDisposition,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_idempotency import (
    _KNOWN_FAILURE_STATES,
    SequentialHttpConstructionIdempotencyTerminalEvidence,
    sequential_http_construction_start_idempotency_scope,
)
from branespace.app.services.agent_runs.sequential.http_response_construction_release_custody import (
    _SequentialHttpResponseConstructionStartReleaseCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_thread_guard import (
    _open_sequential_response_construction_production_thread_guard,
)
from branespace.kernel.domain.agents.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
    sequential_http_construction_start_request_digest,
)
from branespace.kernel.domain.agents.sequential_response_construction_command_results import (
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    canonical_agent_run_sequential_response_construction_command_result_bytes,
    parse_agent_run_sequential_response_construction_command_result,
    revalidate_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
)

__all__: tuple[str, ...] = ()

_HANDOFF_UNAVAILABLE = "sequential_http_response_construction_handoff_unavailable"
_HANDOFF_GUARD = object()
_CONTENT_TYPE = "application/json"
_CACHE_CONTROL = "no-store"
_STATUS_BY_STATE = {
    AgentRunSequentialResponseConstructionCommandResultState.COMMAND_DENIED: 422,
    AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE: 503,
    AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED: 409,
    AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED: 410,
    AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED: 403,
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS: 202,
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED: 200,
    AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED: 200,
    AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT: 409,
    AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING: 409,
    AgentRunSequentialResponseConstructionCommandResultState.ALREADY_TERMINAL: 409,
    AgentRunSequentialResponseConstructionCommandResultState.CANCELLED: 200,
    AgentRunSequentialResponseConstructionCommandResultState.FAILED: 200,
    AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN: 503,
    AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED: 200,
    AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD: 503,
}
_METADATA_STATES = frozenset(
    {
        AgentRunSequentialResponseConstructionCommandResultState.COMMAND_DENIED,
        AgentRunSequentialResponseConstructionCommandResultState.UNAVAILABLE,
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_REQUIRED,
        AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED,
        AgentRunSequentialResponseConstructionCommandResultState.APPROVAL_DENIED,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED,
        AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED,
        AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT,
        AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING,
        AgentRunSequentialResponseConstructionCommandResultState.ALREADY_TERMINAL,
    }
)


class SequentialHttpResponseConstructionHandoffUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__(_HANDOFF_UNAVAILABLE)


class _SequentialHttpResponseConstructionTransport:
    """Exact immutable response bytes and already-validated HTTP metadata."""

    __slots__ = ("_body", "_cache_control", "_content_type", "_state", "_status_code")

    def __init__(
        self,
        *,
        state: AgentRunSequentialResponseConstructionCommandResultState,
        status_code: int,
        body: bytes,
        _guard: object,
    ) -> None:
        if _guard is not _HANDOFF_GUARD or not _transport_values_are_exact(
            state=state,
            status_code=status_code,
            body=body,
        ):
            del state, status_code, body, _guard
            raise TypeError(_HANDOFF_UNAVAILABLE) from None
        object.__setattr__(self, "_state", state)
        object.__setattr__(self, "_status_code", status_code)
        object.__setattr__(self, "_body", body)
        object.__setattr__(self, "_content_type", _CONTENT_TYPE)
        object.__setattr__(self, "_cache_control", _CACHE_CONTROL)

    @property
    def state(self) -> AgentRunSequentialResponseConstructionCommandResultState:
        return self._state

    @property
    def status_code(self) -> int:
        return self._status_code

    @property
    def body(self) -> bytes:
        return self._body

    @property
    def content_type(self) -> str:
        return self._content_type

    @property
    def cache_control(self) -> str:
        return self._cache_control

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        del self, _name, _value
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return (
            "<selected-v2 HTTP transport "
            f"state={self.state.value!r} status_code={self.status_code!r}>"
        )


class _SequentialHttpResponseConstructionHandoff:
    """Creator-thread one-use custody for one HTTP transport attempt."""

    __slots__ = (
        "_destination_take_seal",
        "_lock",
        "_publication_seal",
        "_thread_guard",
        "_transport",
    )

    def __init__(
        self,
        *,
        transport: _SequentialHttpResponseConstructionTransport,
        destination_publication_seal: object | None,
        _guard: object,
    ) -> None:
        if (
            _guard is not _HANDOFF_GUARD
            or type(transport) is not _SequentialHttpResponseConstructionTransport
        ):
            del transport, destination_publication_seal, _guard
            raise TypeError(_HANDOFF_UNAVAILABLE) from None
        self._transport = transport
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = Lock()
        self._publication_seal = (
            object() if destination_publication_seal is None else destination_publication_seal
        )
        self._destination_take_seal = (
            self._publication_seal if destination_publication_seal is None else None
        )

    def _matches_destination(
        self,
        *,
        publication_seal: object,
        command_input: object,
        identity: object,
    ) -> bool:
        """Validate exact terminal identity without exposing retained bytes."""

        from branespace.app.services.agent_runs.sequential.http_production_owner import (
            SequentialHttpConsumedRunIdentity,
        )

        try:
            self._thread_guard.require_current()
            if (
                publication_seal is not self._publication_seal
                or self._destination_take_seal is not None
                or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
                or (
                    identity is not None and type(identity) is not SequentialHttpConsumedRunIdentity
                )
            ):
                return False
            with self._lock:
                self._thread_guard.require_current()
                transport = self._transport
                if type(transport) is not _SequentialHttpResponseConstructionTransport:
                    return False
                result = parse_agent_run_sequential_response_construction_command_result(
                    json.loads(transport.body)
                )
                correlated = result.challenge_id in {
                    None,
                    command_input.challenge_id,
                } and result.invocation_id in {None, command_input.invocation_id}
                if identity is None:
                    return correlated and not result.lifecycle_present
                return (
                    correlated
                    and result.challenge_id == identity.challenge_id
                    and result.invocation_id == identity.invocation_id
                    and result.lifecycle_present
                    and result.job_id == identity.job_id
                    and result.run_id == identity.run_id
                    and result.delegation_id == identity.delegation_id
                )
        except BaseException:
            return False

    def _authorize_destination_take(self, *, publication_seal: object) -> None:
        self._thread_guard.require_current()
        with self._lock:
            self._thread_guard.require_current()
            if (
                publication_seal is not self._publication_seal
                or type(self._transport) is not _SequentialHttpResponseConstructionTransport
                or (
                    self._destination_take_seal is not None
                    and self._destination_take_seal is not publication_seal
                )
            ):
                raise RuntimeError(_HANDOFF_UNAVAILABLE) from None
            self._destination_take_seal = publication_seal

    def take(self) -> _SequentialHttpResponseConstructionTransport:
        transport = _take_attempt(self)
        del self
        if transport is None:
            raise SequentialHttpResponseConstructionHandoffUnavailable from None
        return transport

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected-v2 HTTP response handoff bytes=redacted>"


class _SequentialHttpResponseConstructionPrebuiltResult:
    """One-use exact transport built and validated before a terminal CAS."""

    __slots__ = ("_command_input", "_lock", "_result", "_transport")

    def __init__(
        self,
        *,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        result: AgentRunSequentialResponseConstructionCommandResult,
        transport: _SequentialHttpResponseConstructionTransport,
        _guard: object,
    ) -> None:
        if (
            _guard is not _HANDOFF_GUARD
            or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
            or type(result) is not AgentRunSequentialResponseConstructionCommandResult
            or type(transport) is not _SequentialHttpResponseConstructionTransport
            or transport.state is not result.state
        ):
            del command_input, result, transport, _guard
            raise TypeError(_HANDOFF_UNAVAILABLE) from None
        self._command_input = command_input
        self._result = result
        self._transport = transport
        self._lock = Lock()

    def _claim_transport(self) -> _SequentialHttpResponseConstructionTransport | None:
        with self._lock:
            transport = self._transport
            if type(transport) is not _SequentialHttpResponseConstructionTransport:
                return None
            self._transport = None
            self._command_input = None
            self._result = None
            return transport

    def _revoke(self) -> None:
        with self._lock:
            self._transport = None
            self._command_input = None
            self._result = None

    def __copy__(self) -> NoReturn:
        self._revoke()
        del self
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del _memo
        self._revoke()
        del self
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        self._revoke()
        del self
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del _protocol
        self._revoke()
        del self
        raise TypeError(_HANDOFF_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected-v2 HTTP prebuilt result bytes=redacted>"


def _build_sequential_http_response_construction_result_bytes(
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> bytes:
    canonical: bytes | None = None
    exact: AgentRunSequentialResponseConstructionCommandResult | None = None
    parsed: AgentRunSequentialResponseConstructionCommandResult | None = None
    failed = False
    try:
        exact = revalidate_agent_run_sequential_response_construction_command_result(result)
        if (
            exact.state
            is AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_FAILED
        ):
            raise ValueError
        canonical = canonical_agent_run_sequential_response_construction_command_result_bytes(exact)
        parsed = parse_agent_run_sequential_response_construction_command_result(
            json.loads(canonical)
        )
        if parsed != exact:
            raise ValueError
    except BaseException:
        failed = True
    del result
    if failed or canonical is None:
        canonical = exact = parsed = None
        raise SequentialHttpResponseConstructionHandoffUnavailable from None
    return canonical


def _prebuild_sequential_http_response_construction_result(
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> _SequentialHttpResponseConstructionPrebuiltResult:
    prebuilt: _SequentialHttpResponseConstructionPrebuiltResult | None = None
    exact_input: SequentialHttpConstructionStartIdempotencyInput | None = None
    exact_result: AgentRunSequentialResponseConstructionCommandResult | None = None
    canonical: bytes | None = None
    transport: _SequentialHttpResponseConstructionTransport | None = None
    failed = False
    try:
        exact_input = _exact_command_input(command_input)
        exact_result = revalidate_agent_run_sequential_response_construction_command_result(result)
        _require_result_correlation(command_input=exact_input, result=exact_result)
        canonical = _build_sequential_http_response_construction_result_bytes(exact_result)
        transport = _SequentialHttpResponseConstructionTransport(
            state=exact_result.state,
            status_code=_STATUS_BY_STATE[exact_result.state],
            body=canonical,
            _guard=_HANDOFF_GUARD,
        )
        prebuilt = _SequentialHttpResponseConstructionPrebuiltResult(
            command_input=exact_input,
            result=exact_result,
            transport=transport,
            _guard=_HANDOFF_GUARD,
        )
    except BaseException:
        failed = True
    del command_input, result
    if failed or prebuilt is None:
        prebuilt = exact_input = exact_result = canonical = transport = None
        raise SequentialHttpResponseConstructionHandoffUnavailable from None
    return prebuilt


def _mint_sequential_http_response_construction_metadata_handoff(
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> _SequentialHttpResponseConstructionHandoff:
    handoff: _SequentialHttpResponseConstructionHandoff | None = None
    failed = False
    try:
        handoff = _mint_correlated_handoff(
            command_input=command_input,
            result=result,
            allowed_states=_METADATA_STATES,
        )
    except BaseException:
        failed = True
    del command_input, result
    if failed or handoff is None:
        handoff = None
        raise SequentialHttpResponseConstructionHandoffUnavailable from None
    return handoff


def _mint_sequential_http_response_construction_outcome_unknown_handoff(
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    result: AgentRunSequentialResponseConstructionCommandResult,
    destination_publication_seal: object | None = None,
) -> _SequentialHttpResponseConstructionHandoff:
    handoff: _SequentialHttpResponseConstructionHandoff | None = None
    failed = False
    try:
        handoff = _mint_correlated_handoff(
            command_input=command_input,
            result=result,
            allowed_states=frozenset(
                {AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN}
            ),
            destination_publication_seal=destination_publication_seal,
        )
    except BaseException:
        failed = True
    del command_input, result
    if failed or handoff is None:
        handoff = None
        raise SequentialHttpResponseConstructionHandoffUnavailable from None
    return handoff


def _mint_sequential_http_response_construction_terminal_handoff(
    *,
    prebuilt: _SequentialHttpResponseConstructionPrebuiltResult,
    evidence: SequentialHttpConstructionIdempotencyTerminalEvidence,
    release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
    destination_publication_seal: object | None = None,
) -> _SequentialHttpResponseConstructionHandoff:
    handoff: _SequentialHttpResponseConstructionHandoff | None = None
    exact_input: SequentialHttpConstructionStartIdempotencyInput | None = None
    exact_result: AgentRunSequentialResponseConstructionCommandResult | None = None
    transport: _SequentialHttpResponseConstructionTransport | None = None
    failed = False
    try:
        if type(prebuilt) is not _SequentialHttpResponseConstructionPrebuiltResult:
            raise ValueError
        exact_input = prebuilt._command_input
        exact_result = prebuilt._result
        if (
            type(exact_input) is not SequentialHttpConstructionStartIdempotencyInput
            or type(exact_result) is not AgentRunSequentialResponseConstructionCommandResult
            or type(prebuilt._transport) is not _SequentialHttpResponseConstructionTransport
        ):
            raise ValueError
        _require_exact_terminal_evidence(
            command_input=exact_input,
            result=exact_result,
            evidence=evidence,
        )
        if (
            type(release_custody) is not _SequentialHttpResponseConstructionStartReleaseCustody
            or not release_custody._claim_terminal_handoff(evidence)
        ):
            raise ValueError
        transport = prebuilt._claim_transport()
        if transport is None:
            raise ValueError
        handoff = _new_handoff(
            transport,
            destination_publication_seal=destination_publication_seal,
        )
    except BaseException:
        failed = True
    with suppress(BaseException):
        prebuilt._revoke()
    del prebuilt, evidence, release_custody
    if failed or handoff is None:
        handoff = exact_input = exact_result = transport = None
        raise SequentialHttpResponseConstructionHandoffUnavailable from None
    exact_input = exact_result = transport = None
    return handoff


def _publish_sequential_http_response_construction_terminal_result(
    *,
    prebuilt: _SequentialHttpResponseConstructionPrebuiltResult,
    evidence: SequentialHttpConstructionIdempotencyTerminalEvidence,
    release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
    producer: object,
) -> None:
    """Publish only after exact terminal CAS/readback and lane handoff claim."""

    transport: _SequentialHttpResponseConstructionTransport | None = None
    failed = False
    try:
        if type(prebuilt) is not _SequentialHttpResponseConstructionPrebuiltResult:
            raise ValueError
        exact_input = prebuilt._command_input
        exact_result = prebuilt._result
        if (
            type(exact_input) is not SequentialHttpConstructionStartIdempotencyInput
            or type(exact_result) is not AgentRunSequentialResponseConstructionCommandResult
            or type(prebuilt._transport) is not _SequentialHttpResponseConstructionTransport
        ):
            raise ValueError
        _require_exact_terminal_evidence(
            command_input=exact_input,
            result=exact_result,
            evidence=evidence,
        )
        if (
            type(release_custody) is not _SequentialHttpResponseConstructionStartReleaseCustody
            or not release_custody._claim_terminal_handoff(evidence)
        ):
            raise ValueError
        transport = prebuilt._claim_transport()
        if type(transport) is not _SequentialHttpResponseConstructionTransport:
            raise ValueError
        from .http_response_construction_transport_destination import (
            _publish_claimed_sequential_http_response_construction_transport,
        )

        _publish_claimed_sequential_http_response_construction_transport(
            producer=producer,
            transport=transport,
        )
    except BaseException:
        failed = True
    with suppress(BaseException):
        prebuilt._revoke()
    prebuilt = evidence = release_custody = producer = transport = None  # type: ignore[assignment]
    if failed:
        raise SequentialHttpResponseConstructionHandoffUnavailable from None


def _mint_correlated_handoff(
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    result: AgentRunSequentialResponseConstructionCommandResult,
    allowed_states: frozenset[AgentRunSequentialResponseConstructionCommandResultState],
    destination_publication_seal: object | None = None,
) -> _SequentialHttpResponseConstructionHandoff:
    handoff: _SequentialHttpResponseConstructionHandoff | None = None
    exact_input: SequentialHttpConstructionStartIdempotencyInput | None = None
    exact_result: AgentRunSequentialResponseConstructionCommandResult | None = None
    transport: _SequentialHttpResponseConstructionTransport | None = None
    failed = False
    prebuilt: _SequentialHttpResponseConstructionPrebuiltResult | None = None
    try:
        exact_input = _exact_command_input(command_input)
        exact_result = revalidate_agent_run_sequential_response_construction_command_result(result)
        if exact_result.state not in allowed_states or exact_result.disclosure is not None:
            raise ValueError
        _require_result_correlation(command_input=exact_input, result=exact_result)
        prebuilt = _prebuild_sequential_http_response_construction_result(
            command_input=exact_input,
            result=exact_result,
        )
        transport = prebuilt._claim_transport()
        if transport is None:
            raise ValueError
        handoff = _new_handoff(
            transport,
            destination_publication_seal=destination_publication_seal,
        )
    except BaseException:
        failed = True
    if prebuilt is not None:
        with suppress(BaseException):
            prebuilt._revoke()
    del command_input, result, allowed_states
    if failed or handoff is None:
        handoff = exact_input = exact_result = transport = prebuilt = None
        raise SequentialHttpResponseConstructionHandoffUnavailable from None
    return handoff


def _new_handoff(
    transport: _SequentialHttpResponseConstructionTransport,
    *,
    destination_publication_seal: object | None = None,
) -> _SequentialHttpResponseConstructionHandoff:
    return _SequentialHttpResponseConstructionHandoff(
        transport=transport,
        destination_publication_seal=destination_publication_seal,
        _guard=_HANDOFF_GUARD,
    )


def _exact_command_input(
    value: SequentialHttpConstructionStartIdempotencyInput,
) -> SequentialHttpConstructionStartIdempotencyInput:
    if type(value) is not SequentialHttpConstructionStartIdempotencyInput:
        raise ValueError
    reconstructed = SequentialHttpConstructionStartIdempotencyInput(value.to_payload())
    if reconstructed != value:
        raise ValueError
    return reconstructed


def _require_result_correlation(
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    result: AgentRunSequentialResponseConstructionCommandResult,
) -> None:
    if (result.challenge_id is not None and result.challenge_id != command_input.challenge_id) or (
        result.invocation_id is not None and result.invocation_id != command_input.invocation_id
    ):
        raise ValueError


def _require_exact_terminal_evidence(
    *,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
    result: AgentRunSequentialResponseConstructionCommandResult,
    evidence: SequentialHttpConstructionIdempotencyTerminalEvidence,
) -> None:
    if (
        type(evidence) is not SequentialHttpConstructionIdempotencyTerminalEvidence
        or not evidence.finalization_proven
        or not evidence.registry_write_attempted
        or not evidence.strict_readback_attempted
        or evidence.requested_disposition is not evidence.disposition
        or type(evidence.record) is not CommandIdempotencyRecord
    ):
        raise ValueError
    record = evidence.record
    expected_scope = sequential_http_construction_start_idempotency_scope(command_input)
    expected_digest = sequential_http_construction_start_request_digest(command_input)
    if (
        record.scope != expected_scope
        or record.request_digest != expected_digest
        or record.invocation_id != command_input.invocation_id
    ):
        raise ValueError
    if evidence.disposition is SequentialHttpFreshRowDisposition.COMPLETED:
        if (
            record.state is not CommandIdempotencyRecordState.COMPLETED
            or result.state
            is not AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED
            or result.disclosure_disposition is not AgentRunSequentialDisclosureDisposition.RELEASED
            or result.disclosure is None
            or record.failure_category is not None
            or record.failure_reason is not None
        ):
            raise ValueError
        return
    if (
        evidence.disposition is not SequentialHttpFreshRowDisposition.FAILED
        or record.state is not CommandIdempotencyRecordState.FAILED
        or result.state not in _KNOWN_FAILURE_STATES
        or record.failure_reason != result.state.value
        or result.disclosure is not None
    ):
        raise ValueError


def _take_attempt(
    handoff: object,
) -> _SequentialHttpResponseConstructionTransport | None:
    try:
        if type(handoff) is not _SequentialHttpResponseConstructionHandoff:
            return None
        handoff._thread_guard.require_current()
        with handoff._lock:
            handoff._thread_guard.require_current()
            if handoff._destination_take_seal is not handoff._publication_seal:
                return None
            transport = handoff._transport
            if type(transport) is not _SequentialHttpResponseConstructionTransport:
                return None
            handoff._transport = None
            return transport
    except BaseException:
        return None


def _transport_values_are_exact(
    *,
    state: object,
    status_code: object,
    body: object,
) -> bool:
    try:
        if (
            type(state) is not AgentRunSequentialResponseConstructionCommandResultState
            or state not in _STATUS_BY_STATE
            or type(status_code) is not int
            or status_code != _STATUS_BY_STATE[state]
            or type(body) is not bytes
        ):
            return False
        parsed = parse_agent_run_sequential_response_construction_command_result(json.loads(body))
        return (
            parsed.state is state
            and canonical_agent_run_sequential_response_construction_command_result_bytes(parsed)
            == body
        )
    except BaseException:
        return False
