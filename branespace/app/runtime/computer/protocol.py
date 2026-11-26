"""Private typed supervisor protocol values and framed messages."""

from __future__ import annotations

import socket
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import RFC_4122, UUID

from branespace.app.runtime.computer.recipe import (
    ComputerSupervisorLaunchRecipe,
    rematerialize_computer_supervisor_launch_recipe,
)
from branespace.app.runtime.computer.wire import (
    _COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
    _COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES,
    _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
    _ComputerSupervisorHandshakeIdentity,
    _receive_envelope,
    _send_envelope,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
    parse_computer_execution_binding,
    revalidate_computer_execution_binding_against_mounted_resource,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
    parse_computer_execution_limits,
    revalidate_computer_execution_request_against_limits,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
    parse_computer_resource_descriptor_declaration,
    revalidate_computer_resource_descriptor_declaration,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceMountedSeal,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

_LAUNCH_FRAME_KIND = "launch"
_READY_FRAME_KIND = "ready"
_EXECUTION_REQUEST_FRAME_KIND = "execution_request"
_EXECUTION_RESPONSE_FRAME_KIND = "execution_response"
_READY_MAX_FRAME_BYTES = _COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES
COMPUTER_SUPERVISOR_HANDSHAKE_CEILING_SECONDS = (
    _COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS / 1_000_000_000
)
COMPUTER_SUPERVISOR_PROVIDER_CLEANUP_GRACE_SECONDS = 30.0
COMPUTER_SUPERVISOR_RESPONSE_IPC_MARGIN_SECONDS = 1.0
_PROVIDER_MAX_CLEANUP_NS = int(COMPUTER_SUPERVISOR_PROVIDER_CLEANUP_GRACE_SECONDS * 1_000_000_000)
_RESPONSE_IPC_MARGIN_NS = int(COMPUTER_SUPERVISOR_RESPONSE_IPC_MARGIN_SECONDS * 1_000_000_000)
_MAX_APP_HOME_UTF8_BYTES = 4_096
_MAX_ENTRYPOINT_UTF8_BYTES = 4_096
_MAX_SIGNED_64_BIT_INTEGER = (1 << 63) - 1


_LAUNCH_FIELDS = frozenset(
    (
        "activated_manifest_digest",
        "app_home",
        "binding_digest",
        "capability_name",
        "contract_digest",
        "contract_id",
        "launch_nonce",
        "provider_id",
        "provider_plugin_id",
        "resource_descriptor_revision",
        "runtime_artifact_paths",
        "runtime_artifact_revision",
        "runtime_entrypoint",
        "steward_plugin_id",
    )
)
_READY_FIELDS = frozenset(("declaration", "launch_nonce", "worker_generation_id"))
_EXECUTION_REQUEST_FIELDS = frozenset(
    (
        "binding_digest",
        "contract_id",
        "deadline_monotonic_ns",
        "launch_nonce",
        "limits",
        "operation_id",
        "request",
        "worker_generation_id",
    )
)
_EXECUTION_RESPONSE_FIELDS = frozenset(
    (
        "binding_digest",
        "contract_id",
        "launch_nonce",
        "operation_id",
        "response",
        "worker_generation_id",
    )
)


@dataclass(frozen=True, slots=True, repr=False)
class _ComputerSupervisorLaunchSpecification:
    app_home: Path
    recipe: ComputerSupervisorLaunchRecipe
    mounted_resource: ComputerResourceMountedSeal
    binding: ComputerExecutionBinding
    declaration: ComputerResourceDescriptorDeclaration
    launch_nonce: str

    def __repr__(self) -> str:
        return "<private computer supervisor launch specification>"


@dataclass(frozen=True, slots=True, repr=False)
class _ComputerSupervisorWorkerLaunch:
    app_home: Path
    recipe: ComputerSupervisorLaunchRecipe
    resource_descriptor_revision: str
    binding_digest: str
    launch_nonce: str

    def __repr__(self) -> str:
        return "<private computer supervisor worker launch>"


def _seal_launch_specification(
    *,
    app_home: Path,
    recipe: ComputerSupervisorLaunchRecipe,
    mounted_resource: ComputerResourceMountedSeal,
    binding: ComputerExecutionBinding,
    declaration: ComputerResourceDescriptorDeclaration,
    launch_nonce: str,
) -> _ComputerSupervisorLaunchSpecification:
    exact_recipe = rematerialize_computer_supervisor_launch_recipe(recipe)
    revalidate_computer_execution_binding_against_mounted_resource(
        binding,
        mounted_resource=mounted_resource,
        declaration=declaration,
    )
    exact_binding = parse_computer_execution_binding(binding.payload)
    revalidate_computer_resource_descriptor_declaration(declaration)
    exact_declaration = parse_computer_resource_descriptor_declaration(declaration.payload)
    launch_nonce = _require_canonical_uuid(launch_nonce)
    if (
        exact_binding.capability_name != COMPUTER_EXECUTE_CAPABILITY_NAME
        or exact_recipe.capability_name != exact_binding.capability_name
        or exact_recipe.provider_id != exact_binding.provider_id
        or exact_recipe.provider_plugin_id != exact_binding.provider_plugin_id
        or exact_recipe.activated_manifest_digest != exact_binding.activated_manifest_digest
        or exact_recipe.runtime_artifact_revision != exact_binding.runtime_artifact_revision
        or exact_recipe.contract_sidecar_identity
        != (
            exact_binding.runtime_sidecar_steward_plugin_id,
            exact_binding.runtime_sidecar_contract_id,
            exact_binding.runtime_sidecar_contract_digest,
        )
        or exact_recipe.contract_sidecar_identity
        != (
            exact_binding.contract_steward_plugin_id,
            exact_binding.contract_id,
            exact_binding.contract_digest,
        )
    ):
        raise ValueError("computer supervisor launch identity does not match its binding.")
    return _ComputerSupervisorLaunchSpecification(
        app_home=_require_absolute_app_home(app_home),
        recipe=exact_recipe,
        mounted_resource=mounted_resource,
        binding=exact_binding,
        declaration=exact_declaration,
        launch_nonce=launch_nonce,
    )


def _launch_body(specification: _ComputerSupervisorLaunchSpecification) -> dict[str, Any]:
    recipe = specification.recipe
    binding = specification.binding
    result = {
        "activated_manifest_digest": recipe.activated_manifest_digest,
        "app_home": str(specification.app_home),
        "binding_digest": binding.binding_digest,
        "capability_name": recipe.capability_name,
        "contract_digest": recipe.contract_digest,
        "contract_id": recipe.contract_id,
        "launch_nonce": specification.launch_nonce,
        "provider_id": recipe.provider_id,
        "provider_plugin_id": recipe.provider_plugin_id,
        "resource_descriptor_revision": binding.resource_descriptor_revision,
        "runtime_artifact_paths": list(recipe.runtime_artifact_paths),
        "runtime_artifact_revision": recipe.runtime_artifact_revision,
        "runtime_entrypoint": recipe.runtime_entrypoint,
        "steward_plugin_id": recipe.steward_plugin_id,
    }
    if recipe.artifact_acquisition_provider_id is not None:
        result["artifact_acquisition_provider_id"] = recipe.artifact_acquisition_provider_id
    if recipe.confined_posix_folder_reads:
        result["confined_posix_folder_reads"] = True
    return result


def _send_launch(
    stream: socket.socket,
    specification: _ComputerSupervisorLaunchSpecification,
    *,
    deadline_monotonic_ns: int,
    cancellation_requested: Callable[[], bool] | None = None,
) -> None:
    _send_envelope(
        stream,
        kind=_LAUNCH_FRAME_KIND,
        body=_launch_body(specification),
        maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
        cancellation_requested=cancellation_requested,
    )


def _receive_worker_launch(
    stream: socket.socket,
    *,
    deadline_monotonic_ns: int,
) -> _ComputerSupervisorWorkerLaunch:
    body = _receive_envelope(
        stream,
        expected_kind=_LAUNCH_FRAME_KIND,
        maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
    )
    _require_exact_fields(
        body,
        _LAUNCH_FIELDS
        | ({"confined_posix_folder_reads"} & body.keys())
        | (
            {"artifact_acquisition_provider_id"}
            if "artifact_acquisition_provider_id" in body
            else set()
        ),
    )
    app_home = _require_absolute_app_home_text(body["app_home"])
    if (
        "artifact_acquisition_provider_id" in body
        and type(body["artifact_acquisition_provider_id"]) is not str
    ):
        raise ValueError("computer acquisition launch identity is invalid.")
    runtime_paths = body["runtime_artifact_paths"]
    if type(runtime_paths) is not list or any(type(path) is not str for path in runtime_paths):
        raise ValueError("computer supervisor launch artifact paths are malformed.")
    recipe = ComputerSupervisorLaunchRecipe(
        provider_id=body["provider_id"],
        provider_plugin_id=body["provider_plugin_id"],
        capability_name=body["capability_name"],
        activated_manifest_digest=body["activated_manifest_digest"],
        runtime_artifact_revision=body["runtime_artifact_revision"],
        runtime_artifact_paths=tuple(runtime_paths),
        runtime_entrypoint=_require_bounded_text(
            body["runtime_entrypoint"],
            maximum_utf8_bytes=_MAX_ENTRYPOINT_UTF8_BYTES,
        ),
        steward_plugin_id=body["steward_plugin_id"],
        contract_id=body["contract_id"],
        contract_digest=body["contract_digest"],
        artifact_acquisition_provider_id=body.get("artifact_acquisition_provider_id"),
        confined_posix_folder_reads=body.get("confined_posix_folder_reads", False),
    )
    placeholder = _ComputerSupervisorHandshakeIdentity(
        provider_id=recipe.provider_id,
        provider_plugin_id=recipe.provider_plugin_id,
        capability_name=recipe.capability_name,
        activated_manifest_digest=recipe.activated_manifest_digest,
        runtime_artifact_revision=recipe.runtime_artifact_revision,
        contract_steward_plugin_id=recipe.steward_plugin_id,
        contract_id=recipe.contract_id,
        contract_digest=recipe.contract_digest,
        resource_descriptor_revision=body["resource_descriptor_revision"],
        binding_digest=body["binding_digest"],
        launch_nonce=body["launch_nonce"],
        worker_generation_id="00000000-0000-4000-8000-000000000000",
    )
    return _ComputerSupervisorWorkerLaunch(
        app_home=app_home,
        recipe=recipe,
        resource_descriptor_revision=placeholder.resource_descriptor_revision,
        binding_digest=placeholder.binding_digest,
        launch_nonce=placeholder.launch_nonce,
    )


def _handshake_identity_for_worker_launch(
    launch: _ComputerSupervisorWorkerLaunch,
    *,
    worker_generation_id: str,
) -> _ComputerSupervisorHandshakeIdentity:
    recipe = launch.recipe
    return _ComputerSupervisorHandshakeIdentity(
        provider_id=recipe.provider_id,
        provider_plugin_id=recipe.provider_plugin_id,
        capability_name=recipe.capability_name,
        activated_manifest_digest=recipe.activated_manifest_digest,
        runtime_artifact_revision=recipe.runtime_artifact_revision,
        contract_steward_plugin_id=recipe.steward_plugin_id,
        contract_id=recipe.contract_id,
        contract_digest=recipe.contract_digest,
        resource_descriptor_revision=launch.resource_descriptor_revision,
        binding_digest=launch.binding_digest,
        launch_nonce=launch.launch_nonce,
        worker_generation_id=worker_generation_id,
    )


def _handshake_identity_for_specification(
    specification: _ComputerSupervisorLaunchSpecification,
    *,
    worker_generation_id: str,
) -> _ComputerSupervisorHandshakeIdentity:
    return _handshake_identity_for_worker_launch(
        _ComputerSupervisorWorkerLaunch(
            app_home=specification.app_home,
            recipe=specification.recipe,
            resource_descriptor_revision=specification.binding.resource_descriptor_revision,
            binding_digest=specification.binding.binding_digest,
            launch_nonce=specification.launch_nonce,
        ),
        worker_generation_id=worker_generation_id,
    )


def _ready_body(
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    declaration: ComputerResourceDescriptorDeclaration,
) -> dict[str, Any]:
    declaration = parse_computer_resource_descriptor_declaration(declaration.payload)
    return {
        "declaration": to_json_compatible(declaration.payload),
        "launch_nonce": identity.launch_nonce,
        "worker_generation_id": identity.worker_generation_id,
    }


def _send_ready(
    stream: socket.socket,
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    declaration: ComputerResourceDescriptorDeclaration,
    deadline_monotonic_ns: int,
) -> None:
    _send_envelope(
        stream,
        kind=_READY_FRAME_KIND,
        body=_ready_body(identity=identity, declaration=declaration),
        maximum_frame_bytes=_READY_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
    )


def _receive_ready(
    stream: socket.socket,
    *,
    expected_identity: _ComputerSupervisorHandshakeIdentity,
    deadline_monotonic_ns: int,
    cancellation_requested: Callable[[], bool] | None = None,
) -> ComputerResourceDescriptorDeclaration:
    body = _receive_envelope(
        stream,
        expected_kind=_READY_FRAME_KIND,
        maximum_frame_bytes=_READY_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
        maximum_wait_ns=_COMPUTER_SUPERVISOR_HANDSHAKE_MAX_WAIT_NS,
        cancellation_requested=cancellation_requested,
    )
    _require_exact_fields(body, _READY_FIELDS)
    if (
        body["launch_nonce"] != expected_identity.launch_nonce
        or body["worker_generation_id"] != expected_identity.worker_generation_id
    ):
        raise ValueError("computer supervisor ready identity drifted.")
    return parse_computer_resource_descriptor_declaration(body["declaration"])


def _execution_request_body(
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    operation_id: str,
    request: ComputerExecutionRequest,
    deadline_monotonic_ns: int,
    limits: ComputerExecutionLimits,
) -> dict[str, Any]:
    return {
        "binding_digest": identity.binding_digest,
        "contract_id": identity.contract_id,
        "deadline_monotonic_ns": deadline_monotonic_ns,
        "launch_nonce": identity.launch_nonce,
        "limits": to_json_compatible(limits.payload),
        "operation_id": operation_id,
        "request": to_json_compatible(request.payload),
        "worker_generation_id": identity.worker_generation_id,
    }


def _receive_execution_request(
    stream: socket.socket,
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    expected_limits: ComputerExecutionLimits,
    deadline_monotonic_ns: int,
) -> tuple[str, ComputerExecutionRequest, int, ComputerExecutionLimits]:
    body = _receive_envelope(
        stream,
        expected_kind=_EXECUTION_REQUEST_FRAME_KIND,
        maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_REQUEST_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
    )
    return _parse_execution_request_body(body, identity=identity, expected_limits=expected_limits)


def _parse_execution_request_body(body, *, identity, expected_limits):
    _require_exact_fields(body, _EXECUTION_REQUEST_FIELDS)
    if (
        body["binding_digest"] != identity.binding_digest
        or body["contract_id"] != identity.contract_id
        or body["launch_nonce"] != identity.launch_nonce
        or body["worker_generation_id"] != identity.worker_generation_id
    ):
        raise ValueError("computer supervisor execution identity drifted.")
    operation_id = _require_canonical_uuid(body["operation_id"])
    limits = parse_computer_execution_limits(body["limits"])
    if limits != expected_limits:
        raise ValueError("computer supervisor execution limits drifted.")
    request = ComputerExecutionRequest.from_payload(
        body["request"],
        contract_id=identity.contract_id,
    )
    deadline = _require_live_operation_deadline(
        body["deadline_monotonic_ns"],
        limits=limits,
    )
    request = revalidate_computer_execution_request_against_limits(
        request,
        limits=limits,
    )
    return operation_id, request, deadline, limits


def _execution_response_body(
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    operation_id: str,
    response: ComputerExecutionResponse,
) -> dict[str, Any]:
    return {
        "binding_digest": identity.binding_digest,
        "contract_id": identity.contract_id,
        "launch_nonce": identity.launch_nonce,
        "operation_id": operation_id,
        "response": to_json_compatible(response.payload),
        "worker_generation_id": identity.worker_generation_id,
    }


def _send_execution_response(
    stream: socket.socket,
    *,
    identity: _ComputerSupervisorHandshakeIdentity,
    operation_id: str,
    response: ComputerExecutionResponse,
    limits: ComputerExecutionLimits,
    deadline_monotonic_ns: int,
) -> None:
    response = _snapshot_response(response, contract_id=identity.contract_id)
    _validate_response_against_limits(response, limits=limits)
    _send_envelope(
        stream,
        kind=_EXECUTION_RESPONSE_FRAME_KIND,
        body=_execution_response_body(
            identity=identity,
            operation_id=operation_id,
            response=response,
        ),
        maximum_frame_bytes=_COMPUTER_SUPERVISOR_EXECUTION_RESPONSE_MAX_FRAME_BYTES,
        deadline_monotonic_ns=deadline_monotonic_ns,
    )


def _parse_execution_response_body(
    body: object,
    *,
    expected_identity: _ComputerSupervisorHandshakeIdentity,
    expected_operation_id: str,
    limits: ComputerExecutionLimits,
) -> ComputerExecutionResponse:
    if type(body) is not dict:
        raise ValueError("computer supervisor response frame is malformed.")
    _require_exact_fields(body, _EXECUTION_RESPONSE_FIELDS)
    if (
        body["binding_digest"] != expected_identity.binding_digest
        or body["contract_id"] != expected_identity.contract_id
        or body["launch_nonce"] != expected_identity.launch_nonce
        or body["operation_id"] != expected_operation_id
        or body["worker_generation_id"] != expected_identity.worker_generation_id
    ):
        raise ValueError("computer supervisor response identity drifted.")
    response = ComputerExecutionResponse.from_payload(
        body["response"],
        contract_id=expected_identity.contract_id,
    )
    _validate_response_against_limits(response, limits=limits)
    return response


def _require_request_matches_specification(
    *,
    request: ComputerExecutionRequest,
    limits: ComputerExecutionLimits,
    deadline_monotonic_ns: int,
    specification: _ComputerSupervisorLaunchSpecification,
) -> ComputerExecutionRequest:
    request = revalidate_computer_execution_request_against_limits(
        request,
        limits=limits,
    )
    if (
        request.contract_id != specification.recipe.contract_id
        or limits != specification.declaration.limits
    ):
        raise ValueError("computer supervisor execution does not match its sealed identity.")
    _require_live_operation_deadline(deadline_monotonic_ns, limits=limits)
    return request


def _validate_response_against_limits(
    response: ComputerExecutionResponse,
    *,
    limits: ComputerExecutionLimits,
) -> None:
    payload = response.payload
    stdout = payload.get("stdout")
    stderr = payload.get("stderr")
    if stdout is not None and stdout["byte_count"] > limits.stdout_bytes:
        raise ValueError("computer execution response exceeds sealed stdout limit.")
    if stderr is not None and stderr["byte_count"] > limits.stderr_bytes:
        raise ValueError("computer execution response exceeds sealed stderr limit.")


def _snapshot_response(value: Any, *, contract_id: str) -> ComputerExecutionResponse:
    if type(value) is not ComputerExecutionResponse:
        raise TypeError("computer supervisor response must be a ComputerExecutionResponse.")
    snapshot = ComputerExecutionResponse.from_payload(value.payload, contract_id=contract_id)
    if snapshot != value:
        raise ValueError("computer supervisor response is invalid.")
    return snapshot


def _snapshot_limits(value: Any) -> ComputerExecutionLimits:
    if type(value) is not ComputerExecutionLimits:
        raise TypeError("computer supervisor limits must be ComputerExecutionLimits.")
    snapshot = parse_computer_execution_limits(value.payload)
    if snapshot != value:
        raise ValueError("computer supervisor limits are invalid.")
    return snapshot


def _require_live_operation_deadline(
    value: object,
    *,
    limits: ComputerExecutionLimits,
) -> int:
    now = time.monotonic_ns()
    maximum_delta = limits.deadline_milliseconds * 1_000_000
    if (
        type(value) is not int
        or value <= now
        or value > _MAX_SIGNED_64_BIT_INTEGER
        or value - now > maximum_delta
    ):
        raise ValueError("computer supervisor operation deadline is unavailable.")
    return value


def _response_transport_deadline(operation_deadline_monotonic_ns: int) -> int:
    value = operation_deadline_monotonic_ns + _PROVIDER_MAX_CLEANUP_NS + _RESPONSE_IPC_MARGIN_NS
    if value > _MAX_SIGNED_64_BIT_INTEGER:
        raise ValueError("computer supervisor response transport deadline is unavailable.")
    return value


def _require_exact_fields(value: object, expected: frozenset[str]) -> None:
    if (
        type(value) is not dict
        or len(value) != len(expected)
        or any(type(key) is not str or key not in expected for key in value)
    ):
        raise ValueError("computer supervisor private frame is malformed.")


def _require_absolute_app_home(value: Path) -> Path:
    if not isinstance(value, Path) or not value.is_absolute():
        raise ValueError("computer supervisor app home must be an absolute Path.")
    return _require_absolute_app_home_text(str(value))


def _require_absolute_app_home_text(value: object) -> Path:
    text = _require_bounded_text(value, maximum_utf8_bytes=_MAX_APP_HOME_UTF8_BYTES)
    path = Path(text)
    if not path.is_absolute():
        raise ValueError("computer supervisor app home must be absolute.")
    return path


def _require_bounded_text(value: object, *, maximum_utf8_bytes: int) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or "\x00" in value
        or len(value.encode("utf-8")) > maximum_utf8_bytes
    ):
        raise ValueError("computer supervisor private text is malformed.")
    return value


def _require_canonical_uuid(value: object) -> str:
    parsed: UUID | None = None
    if type(value) is str:
        with suppress(ValueError, AttributeError):
            parsed = UUID(value)
    if parsed is None or parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError("computer supervisor UUID is malformed.")
    return value


def _launch_specification_identity(
    specification: _ComputerSupervisorLaunchSpecification,
) -> tuple[Any, ...]:
    return (
        specification.app_home,
        specification.recipe.runtime_artifact_snapshot_identity,
        specification.recipe.provider_id,
        specification.recipe.capability_name,
        specification.recipe.activated_manifest_digest,
        specification.recipe.runtime_entrypoint,
        specification.recipe.contract_sidecar_identity,
        specification.recipe.artifact_acquisition_provider_id,
        specification.recipe.confined_posix_folder_reads,
        specification.mounted_resource,
        specification.binding.payload,
        specification.declaration.payload,
        specification.launch_nonce,
    )


def _launch_ownership_identity(
    specification: _ComputerSupervisorLaunchSpecification,
) -> tuple[Any, ...]:
    """Stable exact launch identity excluding only the per-generation nonce."""

    return _launch_specification_identity(specification)[:-1]
