"""Production CLI setup, controlling-terminal ceremonies, and restart inspection."""

from __future__ import annotations

import base64
import binascii
import errno
import json
import os
import pty
import select
import signal
import sys
import termios
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
    PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID,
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
    suppress_os_error,
)
from tools.four_role_acceptance_support.resource_selection import (
    has_complete_cli_resource_frame,
    safe_resource_reference_from_cli_transcript,
)
from tools.release_foundation.source_coordinates import COMPACTION_PLUGIN_ID

_PTY_INTERRUPT_GRACE_SECONDS = 45.0
_PTY_HARD_REAP_SECONDS = 10.0
_PTY_CLEANUP_POLL_SECONDS = 0.01
_PTY_PRESENTER_HANDOFF_SECONDS = 0.2
_PTY_CUSTODY_ERROR = "PTY exceptional cleanup custody failed."
_SEQUENTIAL_PACKET_INPUT_READY = (
    b"Paste the exact sequential Run challenge packet, then press Enter:"
)
_PTY_HIDDEN_LOCAL_FLAGS = termios.ICANON | termios.ECHO
for _flag_name in ("ECHONL", "ECHOE", "ECHOK", "ECHOKE", "ECHOCTL", "ECHOPRT"):
    _PTY_HIDDEN_LOCAL_FLAGS |= getattr(termios, _flag_name, 0)


@dataclass(frozen=True, slots=True)
class _PtyLeaderState:
    terminal: bool
    reaped: bool
    degraded: bool
    ownership_lost: bool
    exit_code: int | None = None


def _ollama_acceptance_connection_settings(base_url: str) -> dict[str, object]:
    return {"base_url": base_url, "temperature": 0.0}


def initialize_live_home(
    config: AcceptanceConfig,
    *,
    locked_plugins: tuple[LockedPlugin, ...],
) -> str:
    config.computer_cwd.mkdir(mode=0o700)
    run_cli(config, "home initialization", ["init", "--home", str(config.home)])
    expected = {item.plugin_id: item for item in locked_plugins}
    activation_order = (
        OLLAMA_PLUGIN_ID,
        PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID,
        config.memory_plugin_id,
        COMPUTER_PLUGIN_ID,
        COMPACTION_PLUGIN_ID,
        AGENTIC_PLUGIN_ID,
    )
    if set(activation_order) != set(expected) or len(locked_plugins) != len(activation_order):
        raise FourRoleAcceptanceError(
            "Compatibility lock plugin cardinality or identity is invalid."
        )
    for plugin_id in activation_order:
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
            canonical_json(_ollama_acceptance_connection_settings(config.ollama_base_url)),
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
    cleanup_allowed = True
    deadline = time.monotonic() + PTY_TIMEOUT_SECONDS
    try:
        os.set_blocking(master, False)
        if goal is not None:
            pty_write(master, goal.encode("utf-8") + b"\n\x04")
        while time.monotonic() < deadline:
            readable, _, _ = select.select((master,), (), (), 0.10)
            ready_count = 0
            if readable:
                _drain_pty_once(master, transcript)
                if hidden_packet is not None:
                    ready_count = _exact_pty_line_count(
                        transcript,
                        _SEQUENTIAL_PACKET_INPUT_READY,
                    )
                    if ready_count > 1:
                        raise FourRoleAcceptanceError("PTY hidden-input readiness was ambiguous.")
            leader = _observe_pty_leader(pid, allow_reap=False)
            if leader.ownership_lost or leader.reaped:
                cleanup_allowed = False
                raise FourRoleAcceptanceError(_PTY_CUSTODY_ERROR)
            if leader.degraded:
                raise FourRoleAcceptanceError(_PTY_CUSTODY_ERROR)
            if not leader.terminal:
                if hidden_packet is not None and not packet_sent and ready_count == 1:
                    _require_hidden_pty_input(master)
                    pty_write(master, canonical_json_bytes(hidden_packet) + b"\n")
                    packet_sent = True
                text = transcript.decode("utf-8", errors="replace")
                if (
                    goal is not None
                    and not resource_sent
                    and has_complete_cli_resource_frame(transcript)
                ):
                    resource_reference = safe_resource_reference_from_cli_transcript(transcript)
                    _write_after_presenter_handoff(
                        master,
                        f"select {resource_reference}\n".encode("ascii"),
                    )
                    resource_sent = True
                if not approval_sent:
                    phrase = _approval_phrase_from_pty_transcript(text)
                    if phrase is not None:
                        _write_after_presenter_handoff(
                            master,
                            phrase.encode("ascii") + b"\n",
                        )
                        approval_sent = True
            if leader.terminal:
                _drain_pty_to_eof(master, transcript)
                final_phrase = _approval_phrase_from_pty_transcript(
                    transcript.decode("utf-8", errors="replace")
                )
                if leader.exit_code != 0:
                    raise FourRoleAcceptanceError("PTY production command did not succeed.")
                if hidden_packet is not None and (
                    not packet_sent
                    or _exact_pty_line_count(transcript, _SEQUENTIAL_PACKET_INPUT_READY) != 1
                ):
                    raise FourRoleAcceptanceError("PTY hidden packet handoff did not occur.")
                if goal is not None and not resource_sent:
                    raise FourRoleAcceptanceError("PTY resource selection did not occur.")
                if not approval_sent or final_phrase is None:
                    raise FourRoleAcceptanceError("PTY approval did not occur.")
                payload = extract_schema_payload(
                    transcript,
                    schema_id=expected_schema_id,
                )
                cleanup_allowed = False
                try:
                    status = _reap_pty_leader_exact(pid)
                except BaseException:
                    raise FourRoleAcceptanceError(_PTY_CUSTODY_ERROR) from None
                if not os.WIFEXITED(status) or os.WEXITSTATUS(status) != 0:
                    raise FourRoleAcceptanceError(_PTY_CUSTODY_ERROR)
                return payload
        else:
            raise FourRoleAcceptanceError("PTY production command timed out.")
    except BaseException:
        if cleanup_allowed:
            _settle_failed_pty_process(pid=pid, master=master)
        raise
    finally:
        with suppress_os_error():
            os.close(master)


def _approval_phrase_from_pty_transcript(text: str) -> str | None:
    phrases = APPROVAL_PATTERN.findall(text)
    if not phrases:
        return None
    if len(phrases) != 1:
        raise FourRoleAcceptanceError("PTY approval phrase was ambiguous.")
    return phrases[0]


def _exact_pty_line_count(transcript: bytes | bytearray, expected: bytes) -> int:
    if type(expected) is not bytes or not expected or b"\r" in expected or b"\n" in expected:
        raise FourRoleAcceptanceError("PTY readiness marker is invalid.")
    count = 0
    for line in bytes(transcript).split(b"\n")[:-1]:
        if line.endswith(b"\r"):
            line = line[:-1]
        if line == expected:
            count += 1
    return count


def _require_hidden_pty_input(master: int) -> None:
    try:
        attributes = termios.tcgetattr(master)
        local_flags = attributes[3]
    except BaseException:
        raise FourRoleAcceptanceError("PTY hidden-input readiness was unavailable.") from None
    if type(local_flags) is not int or local_flags & _PTY_HIDDEN_LOCAL_FLAGS != 0:
        raise FourRoleAcceptanceError("PTY hidden-input readiness was unavailable.")


def _settle_failed_pty_process(*, pid: int, master: int) -> None:
    """Settle one unreaped PTY group without releasing its numeric custody early."""

    try:
        _settle_failed_pty_process_exact(pid=pid, master=master)
    except BaseException:
        raise FourRoleAcceptanceError(_PTY_CUSTODY_ERROR) from None


def _settle_failed_pty_process_exact(*, pid: int, master: int) -> None:
    state = _observe_pty_leader(pid, allow_reap=False)
    if state.ownership_lost or state.reaped:
        raise RuntimeError("PTY leader ownership was lost")

    custody_lost = state.degraded
    initially_terminal = state.terminal
    graceful_opportunity = state.terminal
    if not state.terminal and not state.degraded:
        try:
            os.killpg(pid, signal.SIGINT)
        except OSError:
            state = _observe_pty_leader(pid, allow_reap=False)
            if state.ownership_lost or state.reaped:
                raise RuntimeError("PTY leader ownership was lost") from None
            custody_lost = custody_lost or state.degraded
            if state.terminal:
                graceful_opportunity = True
            elif not state.degraded:
                try:
                    os.kill(pid, signal.SIGINT)
                except OSError:
                    state = _observe_pty_leader(pid, allow_reap=False)
                    if state.ownership_lost or state.reaped:
                        raise RuntimeError("PTY leader ownership was lost") from None
                    custody_lost = custody_lost or state.degraded
                    graceful_opportunity = state.terminal
                else:
                    graceful_opportunity = True
        else:
            graceful_opportunity = True

    if graceful_opportunity and not state.terminal and not state.degraded:
        grace_deadline = time.monotonic() + _PTY_INTERRUPT_GRACE_SECONDS
        while not state.terminal:
            if not _discard_pty_output_once(master):
                custody_lost = True
            state = _observe_pty_leader(pid, allow_reap=False)
            if state.ownership_lost or state.reaped:
                raise RuntimeError("PTY leader ownership was lost")
            custody_lost = custody_lost or state.degraded
            if state.terminal or state.degraded:
                break
            if time.monotonic() >= grace_deadline:
                break
            time.sleep(_PTY_CLEANUP_POLL_SECONDS)

    if not initially_terminal and not graceful_opportunity:
        custody_lost = True

    hard_fence_succeeded = False
    hard_fence_absent = False
    terminal_darwin_permission = False
    exact_pid_kill_needed = False
    hard_deadline = time.monotonic() + _PTY_HARD_REAP_SECONDS
    if state.ownership_lost or state.reaped:
        raise RuntimeError("PTY leader ownership was lost")
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        state = _observe_pty_leader(pid, allow_reap=False)
        if state.ownership_lost or state.reaped:
            raise RuntimeError("PTY leader ownership was lost") from None
        custody_lost = custody_lost or state.degraded
        if state.terminal and not state.degraded:
            hard_fence_absent = True
        else:
            custody_lost = True
            exact_pid_kill_needed = not state.terminal
    except PermissionError:
        state = _observe_pty_leader(pid, allow_reap=False)
        if state.ownership_lost or state.reaped:
            raise RuntimeError("PTY leader ownership was lost") from None
        custody_lost = custody_lost or state.degraded
        if state.terminal and not state.degraded and sys.platform == "darwin":
            terminal_darwin_permission = True
        else:
            custody_lost = True
            exact_pid_kill_needed = not state.terminal
    except OSError:
        custody_lost = True
        exact_pid_kill_needed = not state.terminal
    else:
        hard_fence_succeeded = True

    if exact_pid_kill_needed:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            custody_lost = True

    while not state.terminal and not state.reaped:
        if not _discard_pty_output_once(master):
            custody_lost = True
        state = _observe_pty_leader(pid, allow_reap=True)
        custody_lost = custody_lost or state.degraded or state.ownership_lost
        if state.terminal or state.reaped or state.ownership_lost:
            break
        if time.monotonic() >= hard_deadline:
            custody_lost = True
            break
        time.sleep(_PTY_CLEANUP_POLL_SECONDS)

    if state.terminal and not state.reaped:
        try:
            _reap_pty_leader_exact(pid)
        except BaseException:
            custody_lost = True
        else:
            state = _PtyLeaderState(
                terminal=True,
                reaped=True,
                degraded=state.degraded,
                ownership_lost=False,
                exit_code=state.exit_code,
            )

    if state.reaped and hard_fence_succeeded:
        try:
            while _pty_group_may_remain_after_hard_fence(pid):
                if time.monotonic() >= hard_deadline:
                    custody_lost = True
                    break
                time.sleep(_PTY_CLEANUP_POLL_SECONDS)
        except OSError:
            custody_lost = True
    elif state.reaped and (hard_fence_absent or terminal_darwin_permission):
        while not _pty_group_is_strictly_absent(pid):
            if time.monotonic() >= hard_deadline:
                custody_lost = True
                break
            time.sleep(_PTY_CLEANUP_POLL_SECONDS)
    else:
        custody_lost = True

    if custody_lost:
        raise RuntimeError("PTY custody proof failed")


def _observe_pty_leader(pid: int, *, allow_reap: bool) -> _PtyLeaderState:
    waitid_degraded = False
    while True:
        try:
            result = os.waitid(
                os.P_PID,
                pid,
                os.WEXITED | os.WNOHANG | os.WNOWAIT,
            )
        except InterruptedError:
            continue
        except AttributeError:
            waitid_degraded = True
            break
        except ChildProcessError:
            return _PtyLeaderState(False, False, False, True)
        except OSError as exc:
            if exc.errno == errno.ECHILD:
                return _PtyLeaderState(False, False, False, True)
            waitid_degraded = True
            break
        if result is None:
            return _PtyLeaderState(False, False, False, False)
        if result.si_pid != pid:
            return _PtyLeaderState(False, False, False, True)
        exit_code = result.si_status if result.si_code == getattr(os, "CLD_EXITED", 1) else None
        return _PtyLeaderState(True, False, False, False, exit_code)

    if not allow_reap:
        return _PtyLeaderState(False, False, waitid_degraded, False)

    while True:
        try:
            waited, status = os.waitpid(pid, os.WNOHANG)
        except InterruptedError:
            continue
        except ChildProcessError:
            return _PtyLeaderState(False, False, waitid_degraded, True)
        except OSError as exc:
            if exc.errno == errno.ECHILD:
                return _PtyLeaderState(False, False, waitid_degraded, True)
            return _PtyLeaderState(False, False, True, False)
        if waited == 0:
            return _PtyLeaderState(False, False, True, False)
        if waited == pid:
            exit_code = os.WEXITSTATUS(status) if os.WIFEXITED(status) else None
            return _PtyLeaderState(True, True, True, False, exit_code)
        return _PtyLeaderState(False, False, True, True)


def _reap_pty_leader_exact(pid: int) -> int:
    while True:
        try:
            waited, status = os.waitpid(pid, 0)
        except InterruptedError:
            continue
        if waited != pid:
            raise RuntimeError("PTY leader custody was lost")
        return status


def _discard_pty_output_once(master: int) -> bool:
    try:
        readable, _, _ = select.select((master,), (), (), 0)
        if readable:
            os.read(master, 65_536)
    except BlockingIOError:
        return True
    except OSError as exc:
        return exc.errno == errno.EIO
    except ValueError:
        return False
    return True


def _pty_group_may_remain_after_hard_fence(process_group_id: int) -> bool:
    try:
        os.killpg(process_group_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        if sys.platform == "darwin":
            return False
        raise
    return True


def _pty_group_is_strictly_absent(process_group_id: int) -> bool:
    try:
        os.killpg(process_group_id, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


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


def _write_after_presenter_handoff(descriptor: int, data: bytes) -> None:
    """Answer only after the trusted presenter finishes its input purge."""

    time.sleep(_PTY_PRESENTER_HANDOFF_SECONDS)
    pty_write(descriptor, data)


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
    if expected_marker is not None:
        _assert_exact_terminal_computer_stdout(output, expected_marker=expected_marker)
    return RunIdentity(job_id=job_id, run_id=run_id, move_types=expected_move_types)


def _assert_exact_terminal_computer_stdout(
    output: list[object],
    *,
    expected_marker: str,
) -> None:
    if len(output) != 1:
        raise FourRoleAcceptanceError("Recall workflow terminal output is invalid.")
    block = output[0]
    if (
        not isinstance(block, Mapping)
        or set(block) != {"type", "text"}
        or block.get("type") != "text"
        or type(block.get("text")) is not str
    ):
        raise FourRoleAcceptanceError("Recall workflow terminal output is invalid.")
    try:
        callback = json.loads(block["text"])
    except json.JSONDecodeError, RecursionError:
        raise FourRoleAcceptanceError("Recall workflow terminal output is invalid.") from None
    if (
        not isinstance(callback, Mapping)
        or block["text"] != canonical_json(callback)
        or set(callback)
        != {
            "schema_id",
            "schema_version",
            "allowance_ordinal",
            "allowance_remaining",
            "delegation_state",
            "response",
        }
        or callback.get("schema_id") != "agent.run.sequential.computer_callback_result.v1"
        or callback.get("schema_version") != 1
        or callback.get("allowance_ordinal") != 2
        or callback.get("allowance_remaining") != 0
        or callback.get("delegation_state") != "exhausted"
    ):
        raise FourRoleAcceptanceError("Recall workflow terminal output is invalid.")
    response = callback["response"]
    if (
        not isinstance(response, Mapping)
        or set(response) != {"schema_version", "outcome", "termination", "stdout", "stderr"}
        or response.get("schema_version") != 1
        or response.get("outcome") != "completed"
        or response.get("termination") != {"kind": "exit_code", "code": 0}
    ):
        raise FourRoleAcceptanceError("Recall workflow terminal output is invalid.")
    stdout = response["stdout"]
    stderr = response["stderr"]
    if not _exact_complete_stream(stderr, expected=b""):
        raise FourRoleAcceptanceError("Recall workflow terminal output is invalid.")
    if not _exact_complete_stream(stdout, expected=expected_marker.encode("utf-8")):
        raise FourRoleAcceptanceError("Recall workflow did not reproduce the retained marker.")


def _exact_complete_stream(value: object, *, expected: bytes) -> bool:
    if (
        not isinstance(value, Mapping)
        or set(value) != {"data_base64", "byte_count", "complete"}
        or type(value.get("data_base64")) is not str
        or type(value.get("byte_count")) is not int
        or value.get("complete") is not True
    ):
        return False
    try:
        decoded = base64.b64decode(value["data_base64"], validate=True)
    except binascii.Error, ValueError:
        return False
    return (
        base64.b64encode(decoded).decode("ascii") == value["data_base64"]
        and value["byte_count"] == len(decoded)
        and decoded == expected
    )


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
        or page.get("observed_total") != expected_move_count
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
