from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

MEMORY_GATE_A_SEMANTIC_PROTOCOL_VERSION = 1
MEMORY_GATE_A_SEMANTIC_HANDLER_SELECTOR = "memory_operation"
MEMORY_GATE_A_PROJECTION_PROFILE_TOKEN = "tests.memory_gate_a.literal_projection.v1"

_MAX_ARTIFACT_BYTES = 512 * 1024
_MAX_REQUEST_BYTES = 64 * 1024
_MAX_STDOUT_BYTES = 64 * 1024
_MAX_STDERR_BYTES = 4 * 1024
_PROCESS_TIMEOUT_SECONDS = 5.0
_HEX_DIGITS = frozenset("0123456789abcdef")


class MemoryGateASemanticProofError(RuntimeError):
    """Sanitized failure at the test-only semantic artifact boundary."""


@dataclass(frozen=True, slots=True)
class SealedMemoryGateASemanticArtifact:
    path: Path
    digest: str
    handler_selector: str
    device: int
    inode: int
    size_bytes: int

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path) or not self.path.is_absolute():
            raise ValueError("path must be an absolute Path.")
        _require_sha256(self.digest)
        _require_identifier("handler_selector", self.handler_selector)
        for field_name in ("device", "inode", "size_bytes"):
            value = getattr(self, field_name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{field_name} must be a positive integer.")


def seal_memory_gate_a_semantic_artifact(
    path: Path,
    *,
    handler_selector: str = MEMORY_GATE_A_SEMANTIC_HANDLER_SELECTOR,
) -> SealedMemoryGateASemanticArtifact:
    """Seal one regular, non-linked external semantic artifact by exact bytes."""

    normalized_path = _require_exact_regular_path(path)
    normalized_selector = _require_identifier("handler_selector", handler_selector)
    content, identity = _read_stable_artifact(normalized_path)
    return SealedMemoryGateASemanticArtifact(
        path=normalized_path,
        digest=_sha256(content),
        handler_selector=normalized_selector,
        device=identity.st_dev,
        inode=identity.st_ino,
        size_bytes=len(content),
    )


def invoke_memory_gate_a_semantic_artifact(
    artifact: SealedMemoryGateASemanticArtifact,
    request: dict[str, Any],
) -> dict[str, Any]:
    """Run one fresh Core-free subprocess from an exact artifact snapshot."""

    if type(artifact) is not SealedMemoryGateASemanticArtifact:
        raise TypeError("artifact must be an exact sealed artifact value.")
    request_bytes = canonical_memory_gate_a_json_bytes(request)
    if not request_bytes or len(request_bytes) > _MAX_REQUEST_BYTES:
        raise MemoryGateASemanticProofError("memory semantic request is invalid.")

    content, identity = _read_stable_artifact(artifact.path)
    if (
        _sha256(content) != artifact.digest
        or identity.st_dev != artifact.device
        or identity.st_ino != artifact.inode
        or len(content) != artifact.size_bytes
    ):
        raise MemoryGateASemanticProofError("memory semantic artifact changed.")

    with tempfile.TemporaryDirectory(prefix="branespace-memory-gate-a-") as temporary:
        snapshot_path = Path(temporary) / "semantic_fixture.py"
        snapshot_path.write_bytes(content)
        snapshot_path.chmod(0o400)
        stdout, stderr, returncode = _run_bounded_process(
            (
                sys.executable,
                "-I",
                "-S",
                "-B",
                str(snapshot_path),
                artifact.handler_selector,
            ),
            stdin=request_bytes + b"\n",
        )

    post_content, post_identity = _read_stable_artifact(artifact.path)
    if (
        _sha256(post_content) != artifact.digest
        or post_identity.st_dev != artifact.device
        or post_identity.st_ino != artifact.inode
        or len(post_content) != artifact.size_bytes
    ):
        raise MemoryGateASemanticProofError("memory semantic artifact changed.")
    if returncode != 0 or stderr or not stdout.endswith(b"\n"):
        raise MemoryGateASemanticProofError("memory semantic handler failed.")
    raw_output = stdout[:-1]
    if not raw_output or b"\n" in raw_output or b"\r" in raw_output:
        raise MemoryGateASemanticProofError("memory semantic result is invalid.")

    try:
        decoded = json.loads(
            raw_output.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except (MemoryGateASemanticProofError, UnicodeError, json.JSONDecodeError) as exc:
        raise MemoryGateASemanticProofError("memory semantic result is invalid.") from exc
    if type(decoded) is not dict or canonical_memory_gate_a_json_bytes(decoded) != raw_output:
        raise MemoryGateASemanticProofError("memory semantic result is invalid.")
    return decoded


def validate_memory_gate_a_projection_result(
    result: Any,
    *,
    commit_evidence: dict[str, Any],
) -> dict[str, Any]:
    """Validate fidelity to the fixture-owned, test-sealed projection contract.

    The closed field set below is the fixture's admitted proof profile, not a Core
    Memory schema or a production projection constructor.  The host only compares
    canonical references and content already present in strict commit evidence.
    """

    value = _require_exact_dict(
        result,
        frozenset({"canonical_references", "outcome", "projection_body"}),
    )
    if value["outcome"] != "projection_ready" or type(value["outcome"]) is not str:
        raise MemoryGateASemanticProofError("memory projection result is invalid.")
    evidence = _require_exact_dict(
        commit_evidence,
        frozenset(
            {
                "content_object_bytes",
                "content_object_digest",
                "content_object_id",
                "item_id",
                "literal_envelope",
                "materialization_event_id",
                "proposal_digest",
                "relation_ids",
                "request_digest",
                "scope_anchor",
                "source_anchors",
            }
        ),
    )
    relation_ids = _snapshot_exact_json(evidence["relation_ids"])
    expected_references = {
        "content_object_id": evidence["content_object_id"],
        "item_id": evidence["item_id"],
        "materialization_event_id": evidence["materialization_event_id"],
        "relation_ids": relation_ids,
    }
    expected_body = {
        "content_object_digest": evidence["content_object_digest"],
        "content_object_id": evidence["content_object_id"],
        "item_id": evidence["item_id"],
        "literal_envelope": _snapshot_exact_json(evidence["literal_envelope"]),
        "materialization_event_id": evidence["materialization_event_id"],
        "schema_version": 1,
        "scope_anchor": _snapshot_exact_json(evidence["scope_anchor"]),
        "source_anchors": _snapshot_exact_json(evidence["source_anchors"]),
    }
    references = _snapshot_exact_json(value["canonical_references"])
    body = _snapshot_exact_json(value["projection_body"])
    if references != expected_references or body != expected_body:
        raise MemoryGateASemanticProofError("memory projection result is invalid.")
    return body


def canonical_memory_gate_a_json_bytes(value: Any) -> bytes:
    snapshot = _snapshot_exact_json(value)
    try:
        return json.dumps(
            snapshot,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (UnicodeError, ValueError) as exc:
        raise MemoryGateASemanticProofError("memory semantic value is invalid.") from exc


def memory_gate_a_json_digest(value: Any) -> str:
    return _sha256(canonical_memory_gate_a_json_bytes(value))


def _run_bounded_process(
    command: tuple[str, ...],
    *,
    stdin: bytes,
) -> tuple[bytes, bytes, int]:
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
        env={"PATH": os.environ.get("PATH", "")},
    )
    assert process.stdin is not None
    assert process.stdout is not None
    assert process.stderr is not None
    stdout_result: list[bytes] = []
    stderr_result: list[bytes] = []
    overflow = threading.Event()

    def read_pipe(stream: Any, limit: int, output: list[bytes]) -> None:
        chunks: list[bytes] = []
        count = 0
        while True:
            chunk = stream.read(min(4096, limit + 1 - min(count, limit)))
            if not chunk:
                break
            chunks.append(chunk)
            count += len(chunk)
            if count > limit:
                overflow.set()
                process.kill()
                break
        output.append(b"".join(chunks))

    stdout_thread = threading.Thread(
        target=read_pipe,
        args=(process.stdout, _MAX_STDOUT_BYTES, stdout_result),
        daemon=True,
    )
    stderr_thread = threading.Thread(
        target=read_pipe,
        args=(process.stderr, _MAX_STDERR_BYTES, stderr_result),
        daemon=True,
    )
    stdout_thread.start()
    stderr_thread.start()
    try:
        process.stdin.write(stdin)
        process.stdin.close()
    except BrokenPipeError:
        pass
    try:
        returncode = process.wait(timeout=_PROCESS_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise MemoryGateASemanticProofError("memory semantic handler timed out.") from None
    finally:
        stdout_thread.join(timeout=1.0)
        stderr_thread.join(timeout=1.0)
        process.stdout.close()
        process.stderr.close()
    if overflow.is_set() or not stdout_result or not stderr_result:
        raise MemoryGateASemanticProofError("memory semantic handler output exceeded its bound.")
    return stdout_result[0], stderr_result[0], returncode


def _require_exact_regular_path(value: Path) -> Path:
    if not isinstance(value, Path) or not value.is_absolute():
        raise ValueError("semantic artifact path must be an absolute Path.")
    try:
        resolved = value.resolve(strict=True)
        metadata = value.lstat()
    except (OSError, RuntimeError) as exc:
        raise MemoryGateASemanticProofError("memory semantic artifact is unavailable.") from exc
    if (
        resolved != value
        or stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
    ):
        raise MemoryGateASemanticProofError("memory semantic artifact is unavailable.")
    return value


def _read_stable_artifact(path: Path) -> tuple[bytes, os.stat_result]:
    normalized = _require_exact_regular_path(path)
    before = normalized.stat()
    if before.st_size < 1 or before.st_size > _MAX_ARTIFACT_BYTES:
        raise MemoryGateASemanticProofError("memory semantic artifact is unavailable.")
    content = normalized.read_bytes()
    after = normalized.stat()
    identity_fields = ("st_dev", "st_ino", "st_mode", "st_nlink", "st_size", "st_mtime_ns")
    if any(getattr(before, field) != getattr(after, field) for field in identity_fields):
        raise MemoryGateASemanticProofError("memory semantic artifact changed.")
    if len(content) != after.st_size:
        raise MemoryGateASemanticProofError("memory semantic artifact changed.")
    return content, after


def _snapshot_exact_json(value: Any, *, depth: int = 0) -> Any:
    if depth > 12:
        raise MemoryGateASemanticProofError("memory semantic value is invalid.")
    if type(value) in {type(None), bool, int, str}:
        return value
    if type(value) is float:
        if value != value or value in {float("inf"), float("-inf")}:
            raise MemoryGateASemanticProofError("memory semantic value is invalid.")
        return value
    if type(value) is list:
        if len(value) > 256:
            raise MemoryGateASemanticProofError("memory semantic value is invalid.")
        return [_snapshot_exact_json(item, depth=depth + 1) for item in value]
    if type(value) is dict:
        if len(value) > 256 or not all(type(key) is str for key in value):
            raise MemoryGateASemanticProofError("memory semantic value is invalid.")
        return {key: _snapshot_exact_json(item, depth=depth + 1) for key, item in value.items()}
    raise MemoryGateASemanticProofError("memory semantic value is invalid.")


def _require_exact_dict(value: Any, keys: frozenset[str]) -> dict[str, Any]:
    if type(value) is not dict or frozenset(value) != keys:
        raise MemoryGateASemanticProofError("memory semantic value is invalid.")
    return value


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise MemoryGateASemanticProofError("memory semantic result is invalid.")
        result[key] = value
    return result


def _reject_json_constant(_value: str) -> NoReturn:
    raise MemoryGateASemanticProofError("memory semantic result is invalid.")


def _require_identifier(name: str, value: Any) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > 256
        or any(not character.isprintable() for character in value)
    ):
        raise ValueError(f"{name} must be a bounded identifier.")
    return value


def _require_sha256(value: Any) -> str:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in _HEX_DIGITS for character in value[7:])
    ):
        raise ValueError("digest must be a sha256 identity.")
    return value


def _sha256(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()
