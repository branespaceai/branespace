"""Authenticated HTTP four-role path with out-of-process CLI approval."""

from __future__ import annotations

import queue
import signal
import subprocess
import threading
import time
import urllib.parse
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager

from tools.four_role_acceptance_support.acceptance_lock import (
    LockedPlugin,
    LockedProviderSidecar,
)
from tools.four_role_acceptance_support.base import (
    AGENT_PROVIDER_ID,
    EXACT_EXECUTABLE,
    HTTP_TIMEOUT_SECONDS,
    INFERENCE_MODEL_ID,
    OLLAMA_INFERENCE_PROVIDER_ID,
    SERVER_LOG_LIMIT,
    SERVER_START_TIMEOUT_SECONDS,
    SERVER_STOP_TIMEOUT_SECONDS,
    WORKFLOW_MOVE_TYPES,
    AcceptanceConfig,
    FourRoleAcceptanceError,
    HttpResult,
    HttpSession,
    RunIdentity,
    available_loopback_port,
    canonical_json,
    handoff_code_from_launch_line,
    http_json,
    require_no_store,
    require_unpadded_identifier,
    required_mapping,
    sanitize_server_line,
    source_root_args,
    subprocess_env,
    suppress_timeout,
)
from tools.four_role_acceptance_support.cli import (
    assert_inspection_payload,
    assert_successful_sequential_result,
    run_pty_dialog,
)
from tools.four_role_acceptance_support.resource_selection import (
    safe_resource_reference_from_http_options,
)


class _ServerCapture:
    def __init__(self, process: subprocess.Popen[str]) -> None:
        self._process = process
        self._handoffs: queue.Queue[str | None] = queue.Queue()
        self._safe_lines: deque[str] = deque(maxlen=SERVER_LOG_LIMIT)
        self._thread = threading.Thread(target=self._drain, daemon=True)
        self._thread.start()

    def wait_for_handoff(self, *, timeout: int) -> str:
        try:
            value = self._handoffs.get(timeout=timeout)
        except queue.Empty as exc:
            raise FourRoleAcceptanceError("HTTP server handoff timed out.") from exc
        if value is None:
            raise FourRoleAcceptanceError("HTTP server exited before readiness.")
        return value

    def join(self) -> None:
        self._thread.join(timeout=1)

    def _drain(self) -> None:
        assert self._process.stdout is not None
        published = False
        for raw_line in self._process.stdout:
            line = raw_line.rstrip("\r\n")
            if line.startswith("Trusted Web Shell launch URL: "):
                try:
                    handoff = handoff_code_from_launch_line(line)
                except FourRoleAcceptanceError:
                    self._safe_lines.append("Trusted Web Shell launch URL: [invalid]")
                else:
                    self._safe_lines.append("Trusted Web Shell launch URL: [redacted]")
                    self._handoffs.put(handoff)
                    published = True
                continue
            self._safe_lines.append(sanitize_server_line(line))
        if not published:
            self._handoffs.put(None)


@contextmanager
def running_http_server(config: AcceptanceConfig) -> Iterator[HttpSession]:
    port = available_loopback_port()
    base_url = f"http://127.0.0.1:{port}"
    command = [
        str(config.python),
        "-I",
        "-B",
        "-m",
        "branespace",
        "serve",
        "--home",
        str(config.home),
        *source_root_args(config),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--shell-url",
        f"{base_url}/",
    ]
    try:
        process = subprocess.Popen(
            command,
            cwd=config.workspace,
            env=subprocess_env(),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=1,
        )
    except OSError as exc:
        raise FourRoleAcceptanceError("Branespace HTTP server could not start.") from exc
    capture = _ServerCapture(process)
    body_succeeded = False
    try:
        handoff = capture.wait_for_handoff(timeout=SERVER_START_TIMEOUT_SECONDS)
        wait_for_http_status(base_url, process=process)
        redeemed = http_json(
            "POST",
            f"{base_url}/api/v1/shell/authority-handoff",
            body={"handoff_code": handoff},
            timeout=30,
        )
        require_no_store(redeemed)
        body = required_mapping(redeemed.body, "authority handoff")
        token = body.get("authority_token")
        if (
            redeemed.status != 200
            or body.get("authorization_scheme") != "Bearer"
            or type(token) is not str
            or not token
        ):
            raise FourRoleAcceptanceError("HTTP command authority handoff failed.")
        yield HttpSession(base_url=base_url, authority_token=token, handoff_code=handoff)
        body_succeeded = True
    finally:
        stopped = stop_server(process)
        capture.join()
        if body_succeeded and not stopped:
            raise FourRoleAcceptanceError("Branespace HTTP server did not stop on SIGINT.")


def invoke_sequential_http(
    config: AcceptanceConfig,
    *,
    goal: str,
    expected_marker: str,
    idempotency_key: str,
    locked_plugins: tuple[LockedPlugin, ...],
    locked_sidecars: tuple[LockedProviderSidecar, ...],
) -> tuple[RunIdentity, tuple[str, ...]]:
    with running_http_server(config) as session:
        authority = {"Authorization": f"Bearer {session.authority_token}"}
        runtime = http_json(
            "GET",
            f"{session.base_url}/api/v1/plugins/runtime",
            headers=authority,
            timeout=120,
        )
        require_no_store(runtime)
        assert_runtime_matches_lock(
            runtime.body,
            status=runtime.status,
            locked_plugins=locked_plugins,
            locked_sidecars=locked_sidecars,
        )
        options = http_json(
            "GET",
            composition_options_url(
                session.base_url,
                agent_provider_id=AGENT_PROVIDER_ID,
                recall_provider_id=config.memory_recall_provider_id,
                observe_provider_id=config.memory_observe_provider_id,
                memory_scope_id=config.memory_scope_id,
            ),
            headers=authority,
            timeout=120,
        )
        require_no_store(options)
        resource_reference = assert_http_composition_options(
            options.body,
            status=options.status,
            expected_memory_plugin_id=config.memory_plugin_id,
            expected_recall_provider_id=config.memory_recall_provider_id,
            expected_observe_provider_id=config.memory_observe_provider_id,
            expected_memory_scope_id=config.memory_scope_id,
        )

        prepare_request = http_prepare_request(
            config,
            resource_reference=resource_reference,
            goal=goal,
        )
        challenge = http_json(
            "POST",
            f"{session.base_url}/api/v1/agent-runs/sequential/challenges",
            body=prepare_request,
            headers=authority,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        require_no_store(challenge)
        challenge_body = required_mapping(challenge.body, "HTTP challenge")
        packet = required_mapping(challenge_body.get("challenge_packet"), "challenge packet")
        challenge_token = require_unpadded_identifier(
            packet.get("challenge_token"),
            label="challenge token",
        )
        plan = required_mapping(challenge_body.get("plan"), "challenge plan")
        if (
            challenge.status != 201
            or packet.get("prepare_request") != prepare_request
            or plan.get("command_origin") != "local.http"
            or plan.get("presenter_session_id") is not None
        ):
            raise FourRoleAcceptanceError("HTTP sequential challenge was not prepared exactly.")

        approval = run_pty_dialog(
            command=[
                str(config.python),
                "-I",
                "-B",
                "-m",
                "branespace",
                "agent-runs",
                "sequential-approve",
                "--home",
                str(config.home),
            ],
            cwd=config.workspace,
            goal=None,
            hidden_packet=packet,
            expected_schema_id="agent.run.approval_decision_result.v1",
        )
        if approval.get("state") != "approved" or approval.get("challenge_id") != packet.get(
            "challenge_id"
        ):
            raise FourRoleAcceptanceError("Out-of-process CLI approval was not accepted.")

        start_headers = {**authority, "Idempotency-Key": idempotency_key}
        first = http_json(
            "POST",
            f"{session.base_url}/api/v1/agent-runs/sequential",
            body=packet,
            headers=start_headers,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        require_no_store(first)
        _require_initial_start_status(first)
        receipt = assert_successful_sequential_result(
            required_mapping(first.body, "HTTP sequential start"),
            expected_move_types=WORKFLOW_MOVE_TYPES,
            expected_marker=expected_marker,
        )

        duplicate = http_json(
            "POST",
            f"{session.base_url}/api/v1/agent-runs/sequential",
            body=packet,
            headers=start_headers,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        require_no_store(duplicate)
        duplicate_body = required_mapping(duplicate.body, "HTTP duplicate")
        if (
            duplicate.status != 200
            or duplicate_body.get("state") != "duplicate_completed"
            or duplicate_body.get("duplicate_state") != "completed"
            or duplicate_body.get("job_id") != receipt.job_id
            or duplicate_body.get("run_id") != receipt.run_id
            or duplicate_body.get("response") is not None
        ):
            raise FourRoleAcceptanceError("HTTP duplicate suppression was not exact.")

        inspection = http_json(
            "GET",
            f"{session.base_url}/api/v1/agent-runs/{receipt.job_id}",
            headers=authority,
            timeout=120,
        )
        require_no_store(inspection)
        identity = assert_inspection_payload(
            required_mapping(inspection.body, "HTTP sequential inspection"),
            receipt=receipt,
            expected_move_types=WORKFLOW_MOVE_TYPES,
        )
        return identity, (
            session.handoff_code,
            session.authority_token,
            challenge_token,
        )


def _require_initial_start_status(result: HttpResult) -> None:
    if type(result.status) is not int or not 100 <= result.status <= 599:
        raise FourRoleAcceptanceError("HTTP sequential start returned an invalid status.")
    if result.status == 200:
        return

    from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
        AgentRunSequentialCommandResultState,
    )

    state = result.body.get("state") if type(result.body) is dict else None
    public_state = (
        state
        if type(state) is str and state in AgentRunSequentialCommandResultState
        else "unreported"
    )
    raise FourRoleAcceptanceError(
        f"HTTP sequential start returned status {result.status} (state={public_state})."
    )


def assert_runtime_matches_lock(
    body_value: object,
    *,
    status: int,
    locked_plugins: tuple[LockedPlugin, ...],
    locked_sidecars: tuple[LockedProviderSidecar, ...],
) -> None:
    body = required_mapping(body_value, "plugin runtime inspection")
    if (
        status != 200
        or body.get("started") is not True
        or body.get("source_error_count") != 0
        or body.get("source_conflict_count") != 0
        or body.get("lifecycle_error") is not None
        or body.get("activation_error") is not None
        or body.get("failed_import_count") != 0
        or body.get("failed_entrypoint_count") != 0
        or body.get("failed_provider_validation_count") != 0
        or body.get("provider_contract_sidecar_omitted_count") != 0
        or body.get("activated_plugin_omitted_count") != 0
    ):
        raise FourRoleAcceptanceError("Plugin runtime inspection is not release-clean.")

    expected_plugins = {
        canonical_json(
            {
                "plugin_id": item.plugin_id,
                "manifest_digest": item.activated_manifest_digest,
                "runtime_artifact_revision": item.runtime_artifact_revision,
            }
        )
        for item in locked_plugins
    }
    actual_plugin_values = body.get("activated_plugins")
    if type(actual_plugin_values) is not list or any(
        type(item) is not dict for item in actual_plugin_values
    ):
        raise FourRoleAcceptanceError("Activated plugin inspection is invalid.")
    actual_plugins = {canonical_json(item) for item in actual_plugin_values}
    if (
        len(actual_plugins) != len(actual_plugin_values)
        or actual_plugins != expected_plugins
        or body.get("activated_plugin_count") != len(expected_plugins)
    ):
        raise FourRoleAcceptanceError("Activated plugins do not match the lock.")

    expected_sidecars = {canonical_json(item.public_mapping()) for item in locked_sidecars}
    locked_plugin_coordinates = {
        (
            item.plugin_id,
            item.activated_manifest_digest,
            item.runtime_artifact_revision,
        )
        for item in locked_plugins
    }
    sidecar_fields = {
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "steward_plugin_id",
        "contract_id",
        "contract_digest",
    }
    actual_sidecar_values = body.get("provider_contract_sidecars")
    if type(actual_sidecar_values) is not list or any(
        type(item) is not dict
        or set(item) != sidecar_fields
        or any(type(value) is not str or not value for value in item.values())
        for item in actual_sidecar_values
    ):
        raise FourRoleAcceptanceError("Provider sidecar inspection is invalid.")
    actual_sidecars = {canonical_json(item) for item in actual_sidecar_values}
    actual_sidecar_identities = {
        (
            item["provider_id"],
            item["steward_plugin_id"],
            item["contract_id"],
            item["contract_digest"],
        )
        for item in actual_sidecar_values
    }
    if (
        len(actual_sidecars) != len(actual_sidecar_values)
        or len(actual_sidecar_identities) != len(actual_sidecar_values)
        or body.get("provider_contract_sidecar_count") != len(actual_sidecar_values)
        or not expected_sidecars.issubset(actual_sidecars)
        or any(
            (
                item["provider_plugin_id"],
                item["activated_manifest_digest"],
                item["runtime_artifact_revision"],
            )
            not in locked_plugin_coordinates
            for item in actual_sidecar_values
        )
    ):
        raise FourRoleAcceptanceError("Provider sidecars do not match the lock.")


def composition_options_url(
    base_url: str,
    *,
    agent_provider_id: str,
    recall_provider_id: str,
    observe_provider_id: str,
    memory_scope_id: str,
) -> str:
    query = urllib.parse.urlencode(
        (
            ("agent_provider_id", agent_provider_id),
            ("memory_recall_provider_id", recall_provider_id),
            ("memory_observe_provider_id", observe_provider_id),
            ("memory_scope_id", memory_scope_id),
        )
    )
    return f"{base_url}/api/v1/agent-runs/sequential/composition-options?{query}"


def assert_http_composition_options(
    body_value: object,
    *,
    status: int,
    expected_memory_plugin_id: str,
    expected_recall_provider_id: str,
    expected_observe_provider_id: str,
    expected_memory_scope_id: str,
) -> str:
    body = required_mapping(body_value, "composition options")
    if (
        status != 200
        or body.get("schema_id") != "agent.run.sequential.composition_options.v2"
        or body.get("schema_version") != 2
        or body.get("agent_provider_id") != AGENT_PROVIDER_ID
    ):
        raise FourRoleAcceptanceError("HTTP composition options are invalid.")
    model_options = body.get("model_options")
    if type(model_options) is not list or not any(
        type(option) is dict
        and option.get("model_provider_id") == OLLAMA_INFERENCE_PROVIDER_ID
        and option.get("model_id") == INFERENCE_MODEL_ID
        for option in model_options
    ):
        raise FourRoleAcceptanceError("HTTP composition omitted the exact model.")
    expected_memory = {
        "memory_recall_provider_id": expected_recall_provider_id,
        "memory_observe_provider_id": expected_observe_provider_id,
        "memory_plugin_id": expected_memory_plugin_id,
        "memory_scope_id": expected_memory_scope_id,
    }
    memory_options = body.get("memory_bound_options")
    if type(memory_options) is not list or memory_options != [expected_memory]:
        raise FourRoleAcceptanceError("HTTP composition omitted the explicit Memory selection.")
    computer_options = body.get("computer_options")
    return safe_resource_reference_from_http_options(computer_options)


def http_prepare_request(
    config: AcceptanceConfig,
    *,
    resource_reference: str,
    goal: str,
) -> dict[str, object]:
    return {
        "schema_id": "agent.run.prepare_request.sequential_trusted_host.v1",
        "schema_version": 1,
        "agent_provider_id": AGENT_PROVIDER_ID,
        "model_provider_id": OLLAMA_INFERENCE_PROVIDER_ID,
        "model_id": INFERENCE_MODEL_ID,
        "presenter_session_id": None,
        "memory_mode": "bound",
        "memory_recall_provider_id": config.memory_recall_provider_id,
        "memory_observe_provider_id": config.memory_observe_provider_id,
        "memory_scope_id": config.memory_scope_id,
        "resource_reference": resource_reference,
        "computer_cwd": str(config.computer_cwd),
        "computer_predicates": [
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "run_delegated",
                "predicate_kind": "exact_executable",
                "executable": EXACT_EXECUTABLE,
            }
        ],
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "request": {
            "schema_version": 1,
            "goal": [{"type": "text", "text": goal}],
            "metadata": {},
        },
    }


def wait_for_http_status(base_url: str, *, process: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + SERVER_START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise FourRoleAcceptanceError("HTTP server exited during startup.")
        try:
            result = http_json("GET", f"{base_url}/api/v1/status", timeout=2)
        except FourRoleAcceptanceError:
            time.sleep(0.05)
            continue
        if result.status == 200:
            return
        time.sleep(0.05)
    raise FourRoleAcceptanceError("HTTP status did not become ready.")


def stop_server(process: subprocess.Popen[str]) -> bool:
    if process.poll() is not None:
        return process.returncode == 0
    process.send_signal(signal.SIGINT)
    try:
        return process.wait(timeout=SERVER_STOP_TIMEOUT_SECONDS) == 0
    except subprocess.TimeoutExpired:
        process.kill()
        with suppress_timeout():
            process.wait(timeout=5)
        return False


__all__ = (
    "assert_http_composition_options",
    "assert_runtime_matches_lock",
    "composition_options_url",
    "http_prepare_request",
    "invoke_sequential_http",
    "running_http_server",
)
