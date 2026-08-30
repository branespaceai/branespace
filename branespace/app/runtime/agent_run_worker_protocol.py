"""Closed private launch and identity protocol for sequential agent workers."""

from __future__ import annotations

import json
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import RFC_4122, UUID

from branespace.app.runtime.agent_run_worker_recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
    rematerialize_agent_run_sequential_worker_launch_recipe,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
)

__all__: tuple[str, ...] = ()

_PROTOCOL = "branespace.private.agent_run_sequential_worker.v1"
_LAUNCH_KIND = "launch"
_HANDSHAKE_KIND = "handshake"
_CLOSE_KIND = "close"
_CLOSED_KIND = "closed"
_MAX_BOOTSTRAP_FRAME_BYTES = 65_536
_MAX_SEMANTIC_FRAME_BYTES = 4_194_304
_HANDSHAKE_MAX_WAIT_NS = 5_000_000_000
_GRACEFUL_CLOSE_SECONDS = 2.0
_TERMINATION_GRACE_SECONDS = 2.0
_MAX_APP_HOME_UTF8_BYTES = 4_096
_JSON_LOADS = json.loads
_MONOTONIC_NS = time.monotonic_ns

_LAUNCH_FIELDS = frozenset(
    (
        "activated_manifest_digest",
        "app_home",
        "contract_digest",
        "contract_id",
        "execution_profile",
        "facet_id",
        "handler_name",
        "launch_nonce",
        "parent_pid",
        "provider_id",
        "provider_plugin_id",
        "runtime_artifact_paths",
        "runtime_artifact_revision",
        "staged_module_name",
        "steward_plugin_id",
    )
)
_IDENTITY_FIELDS = frozenset((_LAUNCH_FIELDS - {"app_home"}) | {"worker_generation_id"})
_CLOSE_FIELDS = frozenset(("launch_nonce", "worker_generation_id"))


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunSequentialWorkerLaunch:
    app_home: Path
    recipe: AgentRunSequentialWorkerLaunchRecipe
    launch_nonce: str
    parent_pid: int

    def __repr__(self) -> str:
        return "<private sequential agent worker launch>"


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunSequentialWorkerIdentity:
    provider_id: str
    provider_plugin_id: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    runtime_artifact_paths: tuple[str, ...]
    steward_plugin_id: str
    contract_id: str
    contract_digest: str
    execution_profile: str
    facet_id: str
    staged_module_name: str
    handler_name: str
    launch_nonce: str
    worker_generation_id: str
    parent_pid: int

    def __repr__(self) -> str:
        return "<private sequential agent worker identity>"


def _seal_launch(
    *,
    app_home: Path,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
    launch_nonce: str,
    parent_pid: int,
) -> _AgentRunSequentialWorkerLaunch:
    exact_recipe = rematerialize_agent_run_sequential_worker_launch_recipe(recipe)
    selected_home = _require_absolute_app_home(app_home)
    return _AgentRunSequentialWorkerLaunch(
        app_home=selected_home,
        recipe=exact_recipe,
        launch_nonce=_require_canonical_uuid(launch_nonce),
        parent_pid=_require_process_id(parent_pid),
    )


def _send_launch(
    stream: socket.socket,
    launch: _AgentRunSequentialWorkerLaunch,
    *,
    deadline_monotonic_ns: int,
) -> None:
    recipe = launch.recipe
    steward_plugin_id, contract_id, contract_digest = recipe.contract_sidecar_identity
    _send_frame(
        stream,
        kind=_LAUNCH_KIND,
        body={
            "activated_manifest_digest": recipe.activated_manifest_digest,
            "app_home": str(launch.app_home),
            "contract_digest": contract_digest,
            "contract_id": contract_id,
            "execution_profile": recipe.execution_profile,
            "facet_id": recipe.facet_id,
            "handler_name": recipe.handler_name,
            "launch_nonce": launch.launch_nonce,
            "parent_pid": launch.parent_pid,
            "provider_id": recipe.provider_id,
            "provider_plugin_id": recipe.provider_plugin_id,
            "runtime_artifact_paths": list(recipe.runtime_artifact_paths),
            "runtime_artifact_revision": recipe.runtime_artifact_revision,
            "staged_module_name": recipe.staged_module_name,
            "steward_plugin_id": steward_plugin_id,
        },
        deadline_monotonic_ns=deadline_monotonic_ns,
    )


def _receive_launch(
    stream: socket.socket,
    *,
    deadline_monotonic_ns: int,
) -> _AgentRunSequentialWorkerLaunch:
    body = _receive_frame(
        stream,
        expected_kind=_LAUNCH_KIND,
        deadline_monotonic_ns=deadline_monotonic_ns,
    )
    _require_exact_fields(body, _LAUNCH_FIELDS)
    runtime_paths = body["runtime_artifact_paths"]
    if type(runtime_paths) is not list or any(type(path) is not str for path in runtime_paths):
        raise ValueError("sequential agent worker launch artifact paths are malformed.")
    recipe = AgentRunSequentialWorkerLaunchRecipe(
        provider_id=body["provider_id"],
        provider_plugin_id=body["provider_plugin_id"],
        activated_manifest_digest=body["activated_manifest_digest"],
        runtime_artifact_revision=body["runtime_artifact_revision"],
        runtime_artifact_paths=tuple(runtime_paths),
        staged_module_name=body["staged_module_name"],
        handler_name=body["handler_name"],
        execution_profile=body["execution_profile"],
    )
    if (
        body["execution_profile"] != recipe.execution_profile
        or body["facet_id"] != recipe.facet_id
        or (
            body["steward_plugin_id"],
            body["contract_id"],
            body["contract_digest"],
        )
        != recipe.contract_sidecar_identity
    ):
        raise ValueError("sequential agent worker launch identity is invalid.")
    return _seal_launch(
        app_home=_require_absolute_app_home_text(body["app_home"]),
        recipe=recipe,
        launch_nonce=body["launch_nonce"],
        parent_pid=body["parent_pid"],
    )


def _identity_for_launch(
    launch: _AgentRunSequentialWorkerLaunch,
    *,
    worker_generation_id: str,
) -> _AgentRunSequentialWorkerIdentity:
    recipe = launch.recipe
    steward_plugin_id, contract_id, contract_digest = recipe.contract_sidecar_identity
    return _AgentRunSequentialWorkerIdentity(
        provider_id=recipe.provider_id,
        provider_plugin_id=recipe.provider_plugin_id,
        activated_manifest_digest=recipe.activated_manifest_digest,
        runtime_artifact_revision=recipe.runtime_artifact_revision,
        runtime_artifact_paths=recipe.runtime_artifact_paths,
        steward_plugin_id=steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
        execution_profile=recipe.execution_profile,
        facet_id=recipe.facet_id,
        staged_module_name=recipe.staged_module_name,
        handler_name=recipe.handler_name,
        launch_nonce=launch.launch_nonce,
        worker_generation_id=_require_canonical_uuid(worker_generation_id),
        parent_pid=launch.parent_pid,
    )


def _send_handshake(
    stream: socket.socket,
    identity: _AgentRunSequentialWorkerIdentity,
    *,
    deadline_monotonic_ns: int,
) -> None:
    _send_frame(
        stream,
        kind=_HANDSHAKE_KIND,
        body=_identity_body(identity),
        deadline_monotonic_ns=deadline_monotonic_ns,
    )


def _receive_handshake(
    stream: socket.socket,
    *,
    deadline_monotonic_ns: int,
) -> _AgentRunSequentialWorkerIdentity:
    body = _receive_frame(
        stream,
        expected_kind=_HANDSHAKE_KIND,
        deadline_monotonic_ns=deadline_monotonic_ns,
    )
    _require_exact_fields(body, _IDENTITY_FIELDS)
    runtime_paths = body["runtime_artifact_paths"]
    if type(runtime_paths) is not list or any(type(path) is not str for path in runtime_paths):
        raise ValueError("sequential agent worker identity is malformed.")
    recipe = AgentRunSequentialWorkerLaunchRecipe(
        provider_id=body["provider_id"],
        provider_plugin_id=body["provider_plugin_id"],
        activated_manifest_digest=body["activated_manifest_digest"],
        runtime_artifact_revision=body["runtime_artifact_revision"],
        runtime_artifact_paths=tuple(runtime_paths),
        staged_module_name=body["staged_module_name"],
        handler_name=body["handler_name"],
        execution_profile=body["execution_profile"],
    )
    launch = _seal_launch(
        app_home=Path("/private/identity-only"),
        recipe=recipe,
        launch_nonce=body["launch_nonce"],
        parent_pid=body["parent_pid"],
    )
    expected = _identity_for_launch(
        launch,
        worker_generation_id=body["worker_generation_id"],
    )
    if (
        body["execution_profile"] != expected.execution_profile
        or body["facet_id"] != expected.facet_id
        or body["steward_plugin_id"] != expected.steward_plugin_id
        or body["contract_id"] != expected.contract_id
        or body["contract_digest"] != expected.contract_digest
    ):
        raise ValueError("sequential agent worker identity is invalid.")
    return expected


def _require_expected_identity(
    actual: _AgentRunSequentialWorkerIdentity,
    expected: _AgentRunSequentialWorkerIdentity,
) -> None:
    if type(actual) is not _AgentRunSequentialWorkerIdentity or actual != expected:
        raise ValueError("sequential agent worker handshake identity drifted.")


def _send_close(
    stream: socket.socket,
    identity: _AgentRunSequentialWorkerIdentity,
    *,
    deadline_monotonic_ns: int,
) -> None:
    _send_frame(
        stream,
        kind=_CLOSE_KIND,
        body=_close_body(identity),
        deadline_monotonic_ns=deadline_monotonic_ns,
    )


def _receive_close(
    stream: socket.socket,
    identity: _AgentRunSequentialWorkerIdentity,
    *,
    deadline_monotonic_ns: int | None,
) -> None:
    body = _receive_frame(
        stream,
        expected_kind=_CLOSE_KIND,
        deadline_monotonic_ns=deadline_monotonic_ns,
    )
    _require_close_body(body, identity)


def _send_closed(
    stream: socket.socket,
    identity: _AgentRunSequentialWorkerIdentity,
    *,
    deadline_monotonic_ns: int,
) -> None:
    _send_frame(
        stream,
        kind=_CLOSED_KIND,
        body=_close_body(identity),
        deadline_monotonic_ns=deadline_monotonic_ns,
    )


def _receive_closed(
    stream: socket.socket,
    identity: _AgentRunSequentialWorkerIdentity,
    *,
    deadline_monotonic_ns: int,
) -> None:
    body = _receive_frame(
        stream,
        expected_kind=_CLOSED_KIND,
        deadline_monotonic_ns=deadline_monotonic_ns,
    )
    _require_close_body(body, identity)


def _identity_body(identity: _AgentRunSequentialWorkerIdentity) -> dict[str, Any]:
    return {
        "activated_manifest_digest": identity.activated_manifest_digest,
        "contract_digest": identity.contract_digest,
        "contract_id": identity.contract_id,
        "execution_profile": identity.execution_profile,
        "facet_id": identity.facet_id,
        "handler_name": identity.handler_name,
        "launch_nonce": identity.launch_nonce,
        "parent_pid": identity.parent_pid,
        "provider_id": identity.provider_id,
        "provider_plugin_id": identity.provider_plugin_id,
        "runtime_artifact_paths": list(identity.runtime_artifact_paths),
        "runtime_artifact_revision": identity.runtime_artifact_revision,
        "staged_module_name": identity.staged_module_name,
        "steward_plugin_id": identity.steward_plugin_id,
        "worker_generation_id": identity.worker_generation_id,
    }


def _close_body(identity: _AgentRunSequentialWorkerIdentity) -> dict[str, Any]:
    return {
        "launch_nonce": identity.launch_nonce,
        "worker_generation_id": identity.worker_generation_id,
    }


def _require_close_body(
    body: dict[str, Any],
    identity: _AgentRunSequentialWorkerIdentity,
) -> None:
    _require_exact_fields(body, _CLOSE_FIELDS)
    if body != _close_body(identity):
        raise ValueError("sequential agent worker close identity drifted.")


def _send_frame(
    stream: socket.socket,
    *,
    kind: str,
    body: dict[str, Any],
    deadline_monotonic_ns: int | None,
    max_frame_bytes: int = _MAX_BOOTSTRAP_FRAME_BYTES,
) -> None:
    _require_frame_limit(max_frame_bytes)
    payload = canonical_json_bytes({"body": body, "kind": kind, "protocol": _PROTOCOL})
    if not payload or len(payload) > max_frame_bytes:
        raise ValueError("sequential agent worker frame is out of bounds.")
    _with_socket_timeout(
        stream,
        deadline_monotonic_ns=deadline_monotonic_ns,
        operation=lambda: stream.sendall(len(payload).to_bytes(4, "big") + payload),
    )


def _receive_frame(
    stream: socket.socket,
    *,
    expected_kind: str,
    deadline_monotonic_ns: int | None,
    max_frame_bytes: int = _MAX_BOOTSTRAP_FRAME_BYTES,
) -> dict[str, Any]:
    kind, body = _receive_any_frame(
        stream,
        allowed_kinds=frozenset((expected_kind,)),
        deadline_monotonic_ns=deadline_monotonic_ns,
        max_frame_bytes=max_frame_bytes,
    )
    if kind != expected_kind:
        raise ValueError("sequential agent worker frame kind is invalid.")
    return body


def _receive_any_frame(
    stream: socket.socket,
    *,
    allowed_kinds: frozenset[str],
    deadline_monotonic_ns: int | None,
    max_frame_bytes: int = _MAX_BOOTSTRAP_FRAME_BYTES,
) -> tuple[str, dict[str, Any]]:
    if (
        type(allowed_kinds) is not frozenset
        or not allowed_kinds
        or any(type(kind) is not str or not kind for kind in allowed_kinds)
    ):
        raise ValueError("sequential agent worker frame kinds are invalid.")
    _require_frame_limit(max_frame_bytes)
    prefix = _receive_exact(stream, 4, deadline_monotonic_ns=deadline_monotonic_ns)
    length = int.from_bytes(prefix, "big")
    if length <= 0 or length > max_frame_bytes:
        raise ValueError("sequential agent worker frame is out of bounds.")
    payload = _receive_exact(stream, length, deadline_monotonic_ns=deadline_monotonic_ns)
    try:
        envelope = _JSON_LOADS(
            payload.decode("utf-8"),
            object_pairs_hook=json_object_without_duplicate_keys,
        )
    except Exception as exc:
        raise ValueError("sequential agent worker frame is malformed.") from exc
    if (
        type(envelope) is not dict
        or set(envelope) != {"body", "kind", "protocol"}
        or envelope["protocol"] != _PROTOCOL
        or envelope["kind"] not in allowed_kinds
        or type(envelope["body"]) is not dict
        or canonical_json_bytes(envelope) != payload
    ):
        raise ValueError("sequential agent worker frame is invalid.")
    return envelope["kind"], envelope["body"]


def _require_frame_limit(value: Any) -> None:
    if type(value) is not int or value not in (
        _MAX_BOOTSTRAP_FRAME_BYTES,
        _MAX_SEMANTIC_FRAME_BYTES,
    ):
        raise ValueError("sequential agent worker frame limit is invalid.")


def _receive_exact(
    stream: socket.socket,
    count: int,
    *,
    deadline_monotonic_ns: int | None,
) -> bytes:
    chunks: list[bytes] = []
    remaining = count

    def receive() -> None:
        nonlocal remaining
        while remaining:
            chunk = stream.recv(remaining)
            if not chunk:
                raise ValueError("sequential agent worker channel closed.")
            chunks.append(chunk)
            remaining -= len(chunk)

    _with_socket_timeout(
        stream,
        deadline_monotonic_ns=deadline_monotonic_ns,
        operation=receive,
    )
    return b"".join(chunks)


def _with_socket_timeout(
    stream: socket.socket,
    *,
    deadline_monotonic_ns: int | None,
    operation: Any,
) -> None:
    previous_timeout = stream.gettimeout()
    if deadline_monotonic_ns is None:
        stream.settimeout(None)
    else:
        remaining_ns = deadline_monotonic_ns - _MONOTONIC_NS()
        if remaining_ns <= 0:
            raise TimeoutError("sequential agent worker protocol deadline elapsed.")
        stream.settimeout(remaining_ns / 1_000_000_000)
    try:
        operation()
    finally:
        stream.settimeout(previous_timeout)


def _require_exact_fields(body: dict[str, Any], fields: frozenset[str]) -> None:
    if type(body) is not dict or set(body) != fields:
        raise ValueError("sequential agent worker frame fields are invalid.")


def _require_absolute_app_home(value: Path) -> Path:
    if not isinstance(value, Path) or not value.is_absolute():
        raise ValueError("sequential agent worker app home must be an absolute Path.")
    encoded = str(value).encode("utf-8")
    if not encoded or len(encoded) > _MAX_APP_HOME_UTF8_BYTES:
        raise ValueError("sequential agent worker app home is out of bounds.")
    return value


def _require_absolute_app_home_text(value: Any) -> Path:
    if type(value) is not str:
        raise ValueError("sequential agent worker app home is malformed.")
    return _require_absolute_app_home(Path(value))


def _require_canonical_uuid(value: Any) -> str:
    if type(value) is not str:
        raise ValueError("sequential agent worker UUID is malformed.")
    try:
        parsed = UUID(value)
    except ValueError as exc:
        raise ValueError("sequential agent worker UUID is malformed.") from exc
    if parsed.variant is not RFC_4122 or str(parsed) != value:
        raise ValueError("sequential agent worker UUID is not canonical.")
    return value


def _require_process_id(value: Any) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError("sequential agent worker parent process identity is invalid.")
    return value
