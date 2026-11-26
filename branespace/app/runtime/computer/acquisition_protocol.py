"""Private one-operation acquisition frames; ordinary execution stays unchanged."""

from __future__ import annotations

from contextlib import suppress
from select import select
from time import monotonic_ns

from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
    COMPUTER_ARTIFACT_ACQUISITION_MAX_DEADLINE_NS,
    ComputerArtifactAcquisitionRequest,
    ComputerArtifactAcquisitionResponse,
    require_acquisition_maximum_bytes,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

from .protocol import (
    _EXECUTION_REQUEST_FRAME_KIND,
    _parse_execution_request_body,
    _require_canonical_uuid,
    _require_exact_fields,
    _require_live_operation_deadline,
    _response_transport_deadline,
)
from .wire import (
    _COMPUTER_SUPERVISOR_ACQUISITION_RESPONSE_MAX_FRAME_BYTES,
    _COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
    _COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS,
    _COMPUTER_SUPERVISOR_POLL_QUANTUM_NS,
    _decode_canonical_object,
    _receive_envelope,
    _receive_frame_bytes,
    _send_envelope,
)

ACQUISITION_REQUEST_KIND = "artifact_acquisition_request"
ACQUISITION_RESPONSE_KIND = "artifact_acquisition_response"
_IDENTITY_FIELDS = frozenset(
    {
        "binding_digest",
        "launch_nonce",
        "worker_generation_id",
        "operation_id",
        "acquisition_provider_id",
        "acquisition_contract_id",
        "acquisition_contract_digest",
    }
)


def acquisition_identity(identity, *, operation_id, acquisition_provider_id):
    if type(acquisition_provider_id) is not str or not acquisition_provider_id:
        raise ValueError("computer artifact acquisition is unavailable.")
    return {
        "binding_digest": identity.binding_digest,
        "launch_nonce": identity.launch_nonce,
        "worker_generation_id": identity.worker_generation_id,
        "operation_id": _require_canonical_uuid(operation_id),
        "acquisition_provider_id": acquisition_provider_id,
        "acquisition_contract_id": COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
        "acquisition_contract_digest": COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
    }


def acquisition_request_body(
    identity,
    *,
    operation_id,
    acquisition_provider_id,
    request,
    maximum_bytes,
    deadline_monotonic_ns,
):
    if type(request) is not ComputerArtifactAcquisitionRequest:
        raise TypeError("computer artifact acquisition request is invalid.")
    return acquisition_identity(
        identity,
        operation_id=operation_id,
        acquisition_provider_id=acquisition_provider_id,
    ) | {
        "request": to_json_compatible(ComputerArtifactAcquisitionRequest(request.payload).payload),
        "maximum_bytes": require_acquisition_maximum_bytes(maximum_bytes),
        "deadline_monotonic_ns": deadline_monotonic_ns,
    }


def receive_computer_operation(stream, *, identity, limits, recipe):
    # The parent-liveness monitor shuts down this socket if the parent goes away.
    # Start the frame deadline on input so an idle, frozen worker can serve its operation.
    select((stream,), (), ())
    envelope = _decode_canonical_object(
        _receive_frame_bytes(
            stream,
            maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
            deadline_monotonic_ns=monotonic_ns() + _COMPUTER_SUPERVISOR_FRAME_MAX_WAIT_NS,
        )
    )
    _require_exact_fields(envelope, frozenset({"kind", "body"}))
    kind, body = envelope["kind"], envelope["body"]
    if kind == _EXECUTION_REQUEST_FRAME_KIND:
        return _parse_execution_request_body(body, identity=identity, expected_limits=limits)
    if kind != ACQUISITION_REQUEST_KIND or recipe.artifact_acquisition_provider_id is None:
        raise ValueError("computer operation is unavailable.")
    _require_exact_fields(
        body, _IDENTITY_FIELDS | {"request", "maximum_bytes", "deadline_monotonic_ns"}
    )
    operation_id = _require_canonical_uuid(body["operation_id"])
    expected = acquisition_identity(
        identity,
        operation_id=operation_id,
        acquisition_provider_id=recipe.artifact_acquisition_provider_id,
    )
    if any(body[key] != value for key, value in expected.items()):
        raise ValueError("computer acquisition identity drifted.")
    deadline = _require_acquisition_deadline(body["deadline_monotonic_ns"], limits=limits)
    return (
        operation_id,
        ComputerArtifactAcquisitionRequest(body["request"]),
        deadline,
        require_acquisition_maximum_bytes(body["maximum_bytes"]),
    )


def parse_acquisition_response(
    body, *, identity, operation_id, acquisition_provider_id, maximum_bytes
):
    _require_exact_fields(body, _IDENTITY_FIELDS | {"response"})
    expected = acquisition_identity(
        identity, operation_id=operation_id, acquisition_provider_id=acquisition_provider_id
    )
    if any(body[key] != value for key, value in expected.items()):
        raise ValueError("computer acquisition response identity drifted.")
    response = ComputerArtifactAcquisitionResponse(body["response"])
    response.require_maximum_bytes(maximum_bytes)
    return response


def send_acquisition_response(
    stream,
    *,
    identity,
    operation_id,
    acquisition_provider_id,
    response,
    maximum_bytes,
    deadline_monotonic_ns,
):
    if type(response) is not ComputerArtifactAcquisitionResponse:
        raise TypeError("computer acquisition response is invalid.")
    exact = ComputerArtifactAcquisitionResponse(response.payload)
    exact.require_maximum_bytes(maximum_bytes)
    _send_envelope(
        stream,
        kind=ACQUISITION_RESPONSE_KIND,
        body=acquisition_identity(
            identity, operation_id=operation_id, acquisition_provider_id=acquisition_provider_id
        )
        | {
            "response": to_json_compatible(exact.payload),
        },
        maximum_frame_bytes=_COMPUTER_SUPERVISOR_ACQUISITION_RESPONSE_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
    )


def invoke_acquisition(
    lease, *, request, maximum_bytes, deadline_monotonic_ns, cancellation_requested=None
):
    from .proxy import (
        ComputerProviderSupervisorOutcomeUnknownError,
        ComputerProviderSupervisorUnavailableError,
    )

    proxy = lease._proxy
    if not proxy._is_creator_process():
        proxy._invalidate_after_fork_without_locks()
        raise ComputerProviderSupervisorUnavailableError()
    with lease._lock:
        if lease._state != "frozen":
            raise ComputerProviderSupervisorOutcomeUnknownError()
        object.__setattr__(lease, "_state", "consumed")
    failed = False
    body = received = response = None
    try:
        selected = proxy._specification.recipe.artifact_acquisition_provider_id
        if selected is None:
            raise ComputerProviderSupervisorUnavailableError()
        _require_acquisition_deadline(
            deadline_monotonic_ns, limits=proxy._specification.declaration.limits
        )
        body = acquisition_request_body(
            proxy._identity,
            operation_id=lease._operation_id,
            acquisition_provider_id=selected,
            request=request,
            maximum_bytes=maximum_bytes,
            deadline_monotonic_ns=deadline_monotonic_ns,
        )
        with proxy._lock:
            alive = proxy._custody.observe_nohang().is_observed_alive
            if proxy._state != "frozen" or not alive or not lease._owns_proxy(proxy):
                raise ComputerProviderSupervisorUnavailableError()
            object.__setattr__(proxy, "_state", "dispatched")

        next_turn_check_ns = 0

        def closing(*, final=False):
            nonlocal next_turn_check_ns
            if proxy._close_requested.is_set():
                return True
            # An artifact frame may arrive in hundreds of small socket reads.
            # Poll the durable turn on the transport clock and at completion.
            if cancellation_requested is not None and (
                final or monotonic_ns() >= next_turn_check_ns
            ):
                if cancellation_requested():
                    lease.request_cancellation(lease._operation_id)
                next_turn_check_ns = monotonic_ns() + _COMPUTER_SUPERVISOR_POLL_QUANTUM_NS
            return proxy._close_requested.is_set()

        _send_envelope(
            proxy._control,
            kind=ACQUISITION_REQUEST_KIND,
            body=body,
            maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
            deadline_monotonic_ns=deadline_monotonic_ns,
            cancellation_requested=closing,
        )
        received = _receive_envelope(
            proxy._control,
            expected_kind=ACQUISITION_RESPONSE_KIND,
            maximum_frame_bytes=_COMPUTER_SUPERVISOR_ACQUISITION_RESPONSE_MAX_FRAME_BYTES,
            deadline_monotonic_ns=_response_transport_deadline(deadline_monotonic_ns),
            cancellation_requested=closing,
        )
        response = parse_acquisition_response(
            received,
            identity=proxy._identity,
            operation_id=lease._operation_id,
            acquisition_provider_id=selected,
            maximum_bytes=maximum_bytes,
        )
        if closing(final=True) or not proxy._verify_clean_response_completion():
            raise ComputerProviderSupervisorOutcomeUnknownError()
    except BaseException:
        failed = True
    finally:
        body = received = request = None
        maximum_bytes = deadline_monotonic_ns = 0
        cancellation_requested = None
        if failed:
            response = None
            with suppress(BaseException):
                proxy.close()
    # Raise outside the handler so private transport/content failures are not retained.
    if failed or response is None:
        raise ComputerProviderSupervisorOutcomeUnknownError() from None
    return response


def _require_acquisition_deadline(value, *, limits):
    deadline = _require_live_operation_deadline(value, limits=limits)
    if deadline > monotonic_ns() + COMPUTER_ARTIFACT_ACQUISITION_MAX_DEADLINE_NS:
        raise ValueError("computer acquisition deadline is invalid.")
    return deadline
