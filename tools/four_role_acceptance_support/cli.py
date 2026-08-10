"""Production CLI setup, controlling-terminal ceremonies, and restart inspection."""

from __future__ import annotations

import errno
import json
import os
import pty
import select
import signal
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from tools.four_role_acceptance_support.acceptance_lock import LockedPlugin
from tools.four_role_acceptance_support.base import (
    AGENT_PROVIDER_ID,
    AGENTIC_PLUGIN_ID,
    APPROVAL_PATTERN,
    COMPUTER_PLUGIN_ID,
    EXACT_EXECUTABLE,
    INFERENCE_MODEL_ID,
    MAX_CAPTURE_BYTES,
    MEMORY_REVECTORIZE_PROVIDER_ID,
    OLLAMA_CONNECTION_TYPE_ID,
    OLLAMA_EMBEDDING_PROVIDER_ID,
    OLLAMA_INFERENCE_PROVIDER_ID,
    OLLAMA_PLUGIN_ID,
    PTY_TIMEOUT_SECONDS,
    TARGET_EMBEDDING_MODEL_ID,
    AcceptanceConfig,
    FourRoleAcceptanceError,
    RunIdentity,
    canonical_json,
    canonical_json_bytes,
    required_mapping,
    required_uuid,
    run_cli,
    single_json_object,
    source_root_args,
    subprocess_env,
    suppress_child_lookup,
    suppress_os_error,
    suppress_process_lookup,
)
from tools.four_role_acceptance_support.resource_selection import (
    has_complete_cli_resource_frame,
    safe_resource_reference_from_cli_transcript,
)


def initialize_live_home(
    config: AcceptanceConfig,
    *,
    locked_plugins: tuple[LockedPlugin, ...],
) -> str:
    config.computer_cwd.mkdir(mode=0o700)
    run_cli(config, "home initialization", ["init", "--home", str(config.home)])
    expected = {item.plugin_id: item for item in locked_plugins}
    if len(expected) != 4:
        raise FourRoleAcceptanceError("Compatibility lock plugin cardinality is invalid.")
    for plugin_id in (
        OLLAMA_PLUGIN_ID,
        config.memory_plugin_id,
        COMPUTER_PLUGIN_ID,
        AGENTIC_PLUGIN_ID,
    ):
        run_cli(
            config,
            f"install {plugin_id}",
            [
                "plugins",
                "install",
                plugin_id,
                "--home",
                str(config.home),
                *source_root_args(config),
            ],
        )
        run_cli(
            config,
            f"enable {plugin_id}",
            ["plugins", "enable", plugin_id, "--home", str(config.home)],
        )
        activation = run_cli(
            config,
            f"activate {plugin_id}",
            [
                "plugins",
                "activate",
                plugin_id,
                "--home",
                str(config.home),
                *source_root_args(config),
            ],
        )
        assert_activation_matches_lock(activation.stdout, expected=expected[plugin_id])

    run_cli(
        config,
        "Ollama connection onboarding",
        [
            "connections",
            "onboard",
            "--home",
            str(config.home),
            *source_root_args(config),
            "--connection-type-id",
            OLLAMA_CONNECTION_TYPE_ID,
            "--display-name",
            "Local Ollama four-role acceptance",
            "--settings-json",
            canonical_json({"base_url": config.ollama_base_url}),
            "--secret-refs-json",
            "{}",
            "--set-default",
        ],
    )
    grant_model_inference(config, caller_plugin_id=AGENTIC_PLUGIN_ID)
    grant_model_inference(config, caller_plugin_id=config.memory_plugin_id)
    grant_model_embedding(config, model_id=config.source_embedding_model_id)
    grant_model_embedding(config, model_id=TARGET_EMBEDDING_MODEL_ID)
    return replace_memory_settings(
        config,
        embedding_model_id=config.source_embedding_model_id,
        expected_revision=None,
    )


def assert_activation_matches_lock(value: str, *, expected: LockedPlugin) -> None:
    required_lines = {
        f"Activated plugin: {expected.plugin_id}",
        f"version: {expected.plugin_version}",
        "activated: yes",
        "runtime_loaded: no",
        f"manifest_digest: {expected.activated_manifest_digest}",
        f"runtime_artifact_revision: {expected.runtime_artifact_revision}",
    }
    lines = set(value.splitlines())
    if not required_lines.issubset(lines) or any(
        line.startswith(("failure_code:", "failure_detail:")) for line in lines
    ):
        raise FourRoleAcceptanceError("Plugin activation does not match the lock.")


def grant_model_inference(config: AcceptanceConfig, *, caller_plugin_id: str) -> None:
    run_cli(
        config,
        "model inference authority grant",
        [
            "model-inference",
            "authority",
            "grant",
            "--home",
            str(config.home),
            *source_root_args(config),
            "--caller-plugin-id",
            caller_plugin_id,
            "--provider-id",
            OLLAMA_INFERENCE_PROVIDER_ID,
            "--model-id",
            INFERENCE_MODEL_ID,
        ],
    )


def grant_model_embedding(config: AcceptanceConfig, *, model_id: str) -> None:
    run_cli(
        config,
        "model embedding authority grant",
        [
            "model-embedding",
            "authority",
            "grant",
            "--home",
            str(config.home),
            *source_root_args(config),
            "--caller-plugin-id",
            config.memory_plugin_id,
            "--provider-id",
            OLLAMA_EMBEDDING_PROVIDER_ID,
            "--model-id",
            model_id,
        ],
    )


def replace_memory_settings(
    config: AcceptanceConfig,
    *,
    embedding_model_id: str,
    expected_revision: str | None,
) -> str:
    revision_args = (
        ["--expect-absent"]
        if expected_revision is None
        else ["--expected-revision", expected_revision]
    )
    settings = {
        "retention_target": {
            "provider_id": OLLAMA_INFERENCE_PROVIDER_ID,
            "model_id": INFERENCE_MODEL_ID,
        },
        "embedding_target": {
            "provider_id": OLLAMA_EMBEDDING_PROVIDER_ID,
            "model_id": embedding_model_id,
        },
    }
    result = run_cli(
        config,
        "Memory settings replacement",
        [
            "plugin-settings",
            "replace",
            config.memory_plugin_id,
            "--home",
            str(config.home),
            *source_root_args(config),
            "--settings-json-stdin",
            *revision_args,
        ],
        stdin=canonical_json(settings),
    )
    payload = single_json_object(result.stdout, label="Memory settings result")
    if payload.get("plugin_id") != config.memory_plugin_id or payload.get("settings") != settings:
        raise FourRoleAcceptanceError("Memory settings readback does not match.")
    revision = payload.get("revision")
    if type(revision) is not str or not revision or revision != revision.strip():
        raise FourRoleAcceptanceError("Memory settings revision is invalid.")
    return revision


def sequential_cli_command(config: AcceptanceConfig) -> list[str]:
    return [
        str(config.python),
        "-I",
        "-B",
        "-m",
        "branespace",
        "agent-runs",
        "sequential-invoke",
        "--home",
        str(config.home),
        *source_root_args(config),
        "--agent-provider-id",
        AGENT_PROVIDER_ID,
        "--model-provider-id",
        OLLAMA_INFERENCE_PROVIDER_ID,
        "--model-id",
        INFERENCE_MODEL_ID,
        "--memory-mode",
        "bound",
        "--memory-recall-provider-id",
        config.memory_recall_provider_id,
        "--memory-observe-provider-id",
        config.memory_observe_provider_id,
        "--memory-scope-id",
        config.memory_scope_id,
        "--computer-cwd",
        str(config.computer_cwd),
        "--exact-executable",
        EXACT_EXECUTABLE,
        "run_delegated",
        "--computer-allowance",
        "2",
        "--delegation-lifetime-seconds",
        "600",
    ]


def invoke_sequential_cli(
    config: AcceptanceConfig,
    *,
    goal: str,
    expected_move_types: tuple[str, ...],
    expected_marker: str | None,
) -> RunIdentity:
    payload = run_pty_dialog(
        command=sequential_cli_command(config),
        cwd=config.workspace,
        goal=goal,
        hidden_packet=None,
        expected_schema_id="agent.run.sequential.command_result.v1",
    )
    return assert_successful_sequential_result(
        payload,
        expected_move_types=expected_move_types,
        expected_marker=expected_marker,
    )


def run_pty_dialog(
    *,
    command: Sequence[str],
    cwd: Path,
    goal: str | None,
    hidden_packet: Mapping[str, object] | None,
    expected_schema_id: str,
) -> dict[str, object]:
    if (goal is None) == (hidden_packet is None):
        raise FourRoleAcceptanceError("PTY dialog input mode is invalid.")
    pid, master = pty.fork()
    if pid == 0:  # pragma: no cover - opt-in native live gate
        try:
            os.chdir(cwd)
            os.execve(command[0], list(command), subprocess_env())
        except BaseException:
            os._exit(127)

    transcript = bytearray()
    resource_sent = False
    approval_sent = False
    packet_sent = False
    process_status: int | None = None
    deadline = time.monotonic() + PTY_TIMEOUT_SECONDS
    try:
        os.set_blocking(master, False)
        if goal is not None:
            pty_write(master, goal.encode("utf-8") + b"\n\x04")
        while time.monotonic() < deadline:
            if hidden_packet is not None and not packet_sent:
                time.sleep(0.10)
                pty_write(master, canonical_json_bytes(hidden_packet) + b"\n")
                packet_sent = True
            readable, _, _ = select.select((master,), (), (), 0.10)
            if readable:
                _drain_pty_once(master, transcript)
                text = transcript.decode("utf-8", errors="replace")
                if (
                    goal is not None
                    and not resource_sent
                    and has_complete_cli_resource_frame(transcript)
                ):
                    resource_reference = safe_resource_reference_from_cli_transcript(transcript)
                    pty_write(master, f"select {resource_reference}\n".encode("ascii"))
                    resource_sent = True
                if not approval_sent:
                    phrase = _approval_phrase_from_pty_transcript(text)
                    if phrase is not None:
                        pty_write(master, phrase.encode("ascii") + b"\n")
                        approval_sent = True
            waited, status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                process_status = status
                _drain_pty_to_eof(master, transcript)
                break
        else:
            raise FourRoleAcceptanceError("PTY production command timed out.")
    except BaseException:
        with suppress_process_lookup():
            os.kill(pid, signal.SIGKILL)
        with suppress_child_lookup():
            os.waitpid(pid, 0)
        raise
    finally:
        with suppress_os_error():
            os.close(master)

    final_phrase = _approval_phrase_from_pty_transcript(
        transcript.decode("utf-8", errors="replace")
    )
    if (
        process_status is None
        or not os.WIFEXITED(process_status)
        or os.WEXITSTATUS(process_status) != 0
    ):
        raise FourRoleAcceptanceError("PTY production command did not succeed.")
    if goal is not None and not resource_sent:
        raise FourRoleAcceptanceError("PTY resource selection did not occur.")
    if not approval_sent or final_phrase is None:
        raise FourRoleAcceptanceError("PTY approval did not occur.")
    return extract_schema_payload(transcript, schema_id=expected_schema_id)


def _approval_phrase_from_pty_transcript(text: str) -> str | None:
    phrases = APPROVAL_PATTERN.findall(text)
    if not phrases:
        return None
    if len(phrases) != 1:
        raise FourRoleAcceptanceError("PTY approval phrase was ambiguous.")
    return phrases[0]


def _drain_pty_once(master: int, transcript: bytearray) -> None:
    try:
        chunk = os.read(master, 65_536)
    except OSError as exc:
        if exc.errno == errno.EIO:
            return
        raise
    if chunk:
        transcript.extend(chunk)
    if len(transcript) > MAX_CAPTURE_BYTES:
        raise FourRoleAcceptanceError("PTY output exceeded its acceptance bound.")


def _drain_pty_to_eof(master: int, transcript: bytearray) -> None:
    while True:
        readable, _, _ = select.select((master,), (), (), 0)
        if not readable:
            return
        before = len(transcript)
        _drain_pty_once(master, transcript)
        if len(transcript) == before:
            return


def pty_write(descriptor: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        try:
            written = os.write(descriptor, view)
        except BlockingIOError:
            select.select((), (descriptor,), (), 0.10)
            continue
        if written <= 0:
            raise FourRoleAcceptanceError("PTY input could not be delivered.")
        view = view[written:]


def extract_schema_payload(
    transcript: bytes | bytearray,
    *,
    schema_id: str,
) -> dict[str, object]:
    matches: list[dict[str, object]] = []
    for raw_line in bytes(transcript).splitlines():
        try:
            decoded = json.loads(raw_line.decode("utf-8"))
        except UnicodeDecodeError, json.JSONDecodeError:
            continue
        if type(decoded) is dict and decoded.get("schema_id") == schema_id:
            matches.append(decoded)
    if len(matches) != 1:
        raise FourRoleAcceptanceError("PTY result payload was missing or ambiguous.")
    return matches[0]


def assert_successful_sequential_result(
    payload: Mapping[str, object],
    *,
    expected_move_types: tuple[str, ...],
    expected_marker: str | None,
) -> RunIdentity:
    expected_move_count = len(expected_move_types)
    response = required_mapping(payload.get("response"), "sequential response")
    if (
        payload.get("schema_id") != "agent.run.sequential.command_result.v1"
        or payload.get("schema_version") != 1
        or payload.get("state") != "succeeded"
        or payload.get("lifecycle_present") is not True
        or payload.get("reason_code") is not None
        or payload.get("observation_lane_state") != "succeeded"
        or response.get("move_count") != expected_move_count
    ):
        raise FourRoleAcceptanceError("Sequential production Run did not succeed exactly.")
    job_id = required_uuid(payload.get("job_id"), label="sequential Job")
    run_id = required_uuid(payload.get("run_id"), label="sequential Run")
    if response.get("job_id") != job_id or response.get("run_id") != run_id:
        raise FourRoleAcceptanceError("Sequential response lifecycle identity changed.")
    output = response.get("output")
    if type(output) is not list or not output:
        raise FourRoleAcceptanceError("Sequential response output is invalid.")
    if expected_marker is not None and expected_marker not in canonical_json(output):
        raise FourRoleAcceptanceError("Recall workflow did not reproduce the retained marker.")
    return RunIdentity(job_id=job_id, run_id=run_id, move_types=expected_move_types)


def inspect_sequential_cli(config: AcceptanceConfig, identity: RunIdentity) -> None:
    result = run_cli(
        config,
        "fresh sequential inspection",
        [
            "agent-runs",
            "inspect",
            identity.job_id,
            "--home",
            str(config.home),
            "--after-sequence",
            "0",
            "--page-limit",
            "256",
        ],
    )
    assert_inspection_payload(
        single_json_object(result.stdout, label="sequential inspection"),
        expected_job_id=identity.job_id,
        expected_move_types=identity.move_types,
    )


def assert_inspection_payload(
    payload: Mapping[str, object],
    *,
    expected_job_id: str,
    expected_move_types: tuple[str, ...],
) -> None:
    record = required_mapping(payload.get("record"), "sequential inspection record")
    expected_move_count = len(expected_move_types)
    page = required_mapping(record.get("move_page"), "sequential inspection move page")
    items = page.get("items")
    if type(items) is not list or any(type(item) is not dict for item in items):
        raise FourRoleAcceptanceError("Fresh sequential inspection Moves are invalid.")
    actual_moves = tuple((item.get("move_type"), item.get("state")) for item in items)
    if (
        payload.get("schema_id") != "agent.run.sequential.inspection.v1"
        or payload.get("classification") != "completed"
        or payload.get("reason_code") is not None
        or record.get("job_id") != expected_job_id
        or record.get("move_count") != expected_move_count
        or record.get("completed_move_count") != expected_move_count
        or actual_moves != tuple((move_type, "completed") for move_type in expected_move_types)
    ):
        raise FourRoleAcceptanceError("Fresh sequential inspection is not coherent.")


def start_revectorization(
    config: AcceptanceConfig,
    *,
    source_settings_revision: str,
) -> tuple[str, str]:
    target_revision = replace_memory_settings(
        config,
        embedding_model_id=TARGET_EMBEDDING_MODEL_ID,
        expected_revision=source_settings_revision,
    )
    result = run_cli(
        config,
        "Memory revectorization",
        [
            "memory",
            "revectorize",
            "start",
            "--home",
            str(config.home),
            *source_root_args(config),
            "--memory-provider-id",
            MEMORY_REVECTORIZE_PROVIDER_ID,
            "--memory-scope-id",
            config.memory_scope_id,
            "--expected-settings-revision",
            target_revision,
        ],
    )
    if (
        "Memory revectorization status: found" not in result.stdout
        or "job_state: completed" not in result.stdout
        or f"target_embedding_model_id: {TARGET_EMBEDDING_MODEL_ID}" not in result.stdout
    ):
        raise FourRoleAcceptanceError("Memory revectorization did not complete.")
    job_ids = {
        value
        for line in result.stdout.splitlines()
        if line.startswith("job_id: ")
        for value in (line.removeprefix("job_id: "),)
        if value != "none"
    }
    if len(job_ids) != 1:
        raise FourRoleAcceptanceError("Memory revectorization Job identity is ambiguous.")
    return required_uuid(job_ids.pop(), label="Memory revectorization Job"), target_revision


__all__ = (
    "assert_inspection_payload",
    "assert_successful_sequential_result",
    "extract_schema_payload",
    "initialize_live_home",
    "inspect_sequential_cli",
    "invoke_sequential_cli",
    "replace_memory_settings",
    "run_pty_dialog",
    "sequential_cli_command",
    "start_revectorization",
)
