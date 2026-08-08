"""Bounded loopback Ollama and authenticated client capture for lock creation."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from tools.four_role_acceptance_support.base import (
    DEFAULT_OLLAMA_BASE_URL,
    INFERENCE_MODEL_DIGEST,
    INFERENCE_MODEL_ID,
    SOURCE_EMBEDDING_MODEL_DIGEST,
    SOURCE_EMBEDDING_MODEL_ID,
    TARGET_EMBEDDING_DIMENSIONS,
    TARGET_EMBEDDING_MODEL_DIGEST,
    TARGET_EMBEDDING_MODEL_ID,
)
from tools.release_foundation.loopback_http import request_loopback_json
from tools.release_foundation.process import run_captured_process_bytes
from tools.release_foundation.trusted_tools import sanitized_release_environment
from tools.release_support.identity import ReleaseValidationError

OLLAMA_EXECUTABLE = Path("/Applications/Ollama.app/Contents/Resources/ollama")
OLLAMA_CANDIDATES = (
    OLLAMA_EXECUTABLE,
    Path("/opt/homebrew/bin/ollama"),
    Path("/usr/local/bin/ollama"),
)
MAX_EXECUTABLE_BYTES = 512 * 1024 * 1024
MAX_HTTP_BYTES = 8 * 1024 * 1024
MAX_MODEL_INVENTORY = 4096
VERSION_PATTERN = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}")
SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class OllamaCapture:
    ollama: dict[str, object]
    models: dict[str, object]
    currentness: dict[str, object]


@dataclass(frozen=True, slots=True)
class _ExecutableCapture:
    path: Path
    digest: str
    identity: tuple[int, ...]


def capture_ollama(
    *,
    base_url: str,
    inference_model_id: str,
    embedding_source_model_id: str,
    embedding_target_model_id: str,
) -> OllamaCapture:
    """Capture exact executable, server, inventory, capabilities, and dimensions."""

    _require_fixed_inputs(
        base_url=base_url,
        inference_model_id=inference_model_id,
        source_model_id=embedding_source_model_id,
        target_model_id=embedding_target_model_id,
    )
    executable_before = _capture_client_executable()
    client_version = _client_version(executable_before.path)
    version_value, version_digest = _request_json(base_url, "/api/version")
    server_version = _required_version(version_value, "version", label="Ollama server")
    tags_value, tags_digest = _request_json(base_url, "/api/tags")
    inventory = _model_inventory(tags_value)
    inference, inference_show_digest = _capture_model(
        base_url,
        inventory=inventory,
        model_id=inference_model_id,
        capability="completion",
        expected_digest=f"sha256:{INFERENCE_MODEL_DIGEST}",
        dimensions_required=False,
    )
    source, source_show_digest = _capture_model(
        base_url,
        inventory=inventory,
        model_id=embedding_source_model_id,
        capability="embedding",
        expected_digest=f"sha256:{SOURCE_EMBEDDING_MODEL_DIGEST}",
        dimensions_required=True,
    )
    target, target_show_digest = _capture_model(
        base_url,
        inventory=inventory,
        model_id=embedding_target_model_id,
        capability="embedding",
        expected_digest=f"sha256:{TARGET_EMBEDDING_MODEL_DIGEST}",
        dimensions_required=True,
    )
    if target["dimensions"] != TARGET_EMBEDDING_DIMENSIONS:
        raise ReleaseValidationError("Ollama target embedding dimensions are not qualified")
    executable_after = _capture_client_executable()
    if executable_after != executable_before:
        raise ReleaseValidationError("the Ollama client executable changed during capture")
    models = {
        "inference": {
            "provider_id": "ai.branespace.provider.ollama.local",
            "capability_name": "model.infer",
            **inference,
        },
        "embedding_source": {
            "provider_id": "ai.branespace.provider.ollama.embedding",
            "capability_name": "model.embed",
            **source,
        },
        "embedding_target": {
            "provider_id": "ai.branespace.provider.ollama.embedding",
            "capability_name": "model.embed",
            **target,
        },
    }
    return OllamaCapture(
        ollama={
            "base_url": base_url,
            "client_executable_path": executable_before.path.as_posix(),
            "client_executable_sha256": executable_before.digest,
            "client_version": client_version,
            "server_version": server_version,
        },
        models=models,
        currentness={
            "executable_identity": list(executable_before.identity),
            "version_response_sha256": version_digest,
            "tags_response_sha256": tags_digest,
            "show_response_sha256": {
                "inference": inference_show_digest,
                "embedding_source": source_show_digest,
                "embedding_target": target_show_digest,
            },
        },
    )


def _capture_model(
    base_url: str,
    *,
    inventory: tuple[dict[str, object], ...],
    model_id: str,
    capability: str,
    expected_digest: str,
    dimensions_required: bool,
) -> tuple[dict[str, object], str]:
    matches = tuple(item for item in inventory if model_id in {item["name"], item["model"]})
    if len(matches) != 1 or matches[0]["name"] != model_id or matches[0]["model"] != model_id:
        raise ReleaseValidationError("a selected Ollama model is absent or ambiguous")
    digest = matches[0]["digest"]
    if digest != expected_digest:
        raise ReleaseValidationError("a selected Ollama model digest is not qualified")
    show, show_digest = _request_json(
        base_url,
        "/api/show",
        payload={"model": model_id, "verbose": False},
    )
    if type(show) is not dict:
        raise ReleaseValidationError("Ollama model metadata is not an object")
    capabilities = show.get("capabilities")
    if (
        type(capabilities) is not list
        or any(type(value) is not str for value in capabilities)
        or len(capabilities) != len(set(capabilities))
        or capability not in capabilities
    ):
        raise ReleaseValidationError("a selected Ollama model lacks its required capability")
    result: dict[str, object] = {"model_id": model_id, "manifest_sha256": digest}
    if dimensions_required:
        result["dimensions"] = _embedding_dimensions(show)
    return result, show_digest


def _model_inventory(value: object) -> tuple[dict[str, object], ...]:
    if type(value) is not dict or set(value) != {"models"}:
        raise ReleaseValidationError("Ollama model inventory has an invalid envelope")
    models = value["models"]
    if type(models) is not list or not 0 <= len(models) <= MAX_MODEL_INVENTORY:
        raise ReleaseValidationError("Ollama model inventory is invalid")
    normalized: list[dict[str, object]] = []
    seen_names: set[str] = set()
    for item in models:
        if type(item) is not dict:
            raise ReleaseValidationError("Ollama model inventory contains an invalid item")
        name = item.get("name")
        model = item.get("model")
        digest = item.get("digest")
        if (
            type(name) is not str
            or type(model) is not str
            or type(digest) is not str
            or not name
            or name in seen_names
            or SHA256_PATTERN.fullmatch(digest) is None
        ):
            raise ReleaseValidationError("Ollama model inventory identity is invalid")
        seen_names.add(name)
        normalized.append({"name": name, "model": model, "digest": digest})
    return tuple(normalized)


def _embedding_dimensions(show: dict[str, object]) -> int:
    model_info = show.get("model_info")
    if type(model_info) is not dict:
        raise ReleaseValidationError("Ollama embedding metadata has no model_info")
    matches = tuple(
        value
        for key, value in model_info.items()
        if type(key) is str and key.endswith(".embedding_length")
    )
    if len(matches) != 1 or type(matches[0]) is not int or not 1 <= matches[0] <= 1_048_576:
        raise ReleaseValidationError("Ollama embedding dimensions are absent or ambiguous")
    return matches[0]


def _capture_client_executable() -> _ExecutableCapture:
    resolved_candidates: set[Path] = set()
    for candidate in OLLAMA_CANDIDATES:
        if candidate.exists() or candidate.is_symlink():
            try:
                resolved_candidates.add(candidate.resolve(strict=True))
            except OSError as exc:
                raise ReleaseValidationError("an Ollama client candidate is unavailable") from exc
    if resolved_candidates != {OLLAMA_EXECUTABLE}:
        raise ReleaseValidationError(
            "the qualified Ollama client executable is absent or ambiguous"
        )
    descriptor = -1
    try:
        named_before = OLLAMA_EXECUTABLE.lstat()
        descriptor = os.open(
            OLLAMA_EXECUTABLE,
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or stat.S_IMODE(before.st_mode) & 0o022
            or not os.access(OLLAMA_EXECUTABLE, os.X_OK)
            or before.st_nlink != 1
            or not 0 < before.st_size <= MAX_EXECUTABLE_BYTES
        ):
            raise ReleaseValidationError("the Ollama client executable identity is unsafe")
        digest = hashlib.sha256()
        total = 0
        while chunk := os.read(descriptor, 1024 * 1024):
            digest.update(chunk)
            total += len(chunk)
        after = os.fstat(descriptor)
        named_after = OLLAMA_EXECUTABLE.lstat()
        if (
            total != before.st_size
            or _file_identity(named_before) != _file_identity(before)
            or _file_identity(after) != _file_identity(before)
            or _file_identity(named_after) != _file_identity(before)
            or stat.S_ISLNK(named_before.st_mode)
        ):
            raise ReleaseValidationError("the Ollama client executable changed while read")
        return _ExecutableCapture(
            OLLAMA_EXECUTABLE,
            f"sha256:{digest.hexdigest()}",
            _file_identity(after),
        )
    except OSError as exc:
        raise ReleaseValidationError("the Ollama client executable is unavailable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _client_version(executable: Path) -> str:
    with tempfile.TemporaryDirectory(prefix="branespace-ollama-client-home-") as temporary:
        home = Path(temporary).resolve(strict=True)
        os.chmod(home, 0o700)
        private_tmp = home / "tmp"
        cache = home / "cache"
        config = home / "config"
        data = home / "data"
        for directory in (private_tmp, cache, config, data):
            directory.mkdir(mode=0o700)
        environment = sanitized_release_environment()
        environment.update(
            {
                "HOME": str(home),
                "TMPDIR": str(private_tmp),
                "XDG_CACHE_HOME": str(cache),
                "XDG_CONFIG_HOME": str(config),
                "XDG_DATA_HOME": str(data),
            }
        )
        output = run_captured_process_bytes(
            (str(executable), "--version"),
            cwd=executable.parent,
            environment=environment,
            timeout_seconds=15,
            label="Ollama client version inspection",
            maximum_bytes=64 * 1024,
            capture_stderr=True,
        )
    try:
        text = output.decode("utf-8")
    except UnicodeError as exc:
        raise ReleaseValidationError("Ollama client version output is invalid") from exc
    versions = set(
        re.findall(
            r"(?:client version is|ollama version is) ([0-9A-Za-z][0-9A-Za-z.+_-]*)",
            text,
        )
    )
    if len(versions) != 1:
        raise ReleaseValidationError("Ollama client version output is ambiguous")
    return next(iter(versions))


def _request_json(
    base_url: str,
    endpoint: str,
    *,
    payload: dict[str, object] | None = None,
) -> tuple[object, str]:
    capture = request_loopback_json(
        base_url,
        endpoint,
        payload=payload,
        timeout_seconds=30,
        maximum_bytes=MAX_HTTP_BYTES,
    )
    return capture.value, capture.raw_sha256


def _require_fixed_inputs(
    *,
    base_url: str,
    inference_model_id: str,
    source_model_id: str,
    target_model_id: str,
) -> None:
    if base_url != DEFAULT_OLLAMA_BASE_URL:
        raise ReleaseValidationError("Ollama lock creation permits only the exact loopback root")
    if (
        inference_model_id,
        source_model_id,
        target_model_id,
    ) != (INFERENCE_MODEL_ID, SOURCE_EMBEDDING_MODEL_ID, TARGET_EMBEDDING_MODEL_ID):
        raise ReleaseValidationError("Ollama model IDs differ from the schema-fixed profile")
    if len({inference_model_id, source_model_id, target_model_id}) != 3:
        raise ReleaseValidationError("Ollama selected model IDs are not unique")


def _required_version(value: object, key: str, *, label: str) -> str:
    if type(value) is not dict or set(value) != {key}:
        raise ReleaseValidationError(f"{label} version response is invalid")
    version = value[key]
    if type(version) is not str or VERSION_PATTERN.fullmatch(version) is None:
        raise ReleaseValidationError(f"{label} version is invalid")
    return version


def _file_identity(status: os.stat_result) -> tuple[int, ...]:
    return (
        status.st_dev,
        status.st_ino,
        status.st_mode,
        status.st_uid,
        status.st_gid,
        status.st_nlink,
        status.st_size,
        status.st_mtime_ns,
        status.st_ctime_ns,
    )


__all__ = ("OllamaCapture", "capture_ollama")
