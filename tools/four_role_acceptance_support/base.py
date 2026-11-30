"""Shared closed values and content-safe transport primitives for the live gate."""

from __future__ import annotations

import hashlib
import json
import re
import socket
import sqlite3
import subprocess
import urllib.parse
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from tools.four_role_acceptance_support.http_transport import request_local_http
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_result
from tools.release_foundation.source_coordinates import CORE_STEWARD_DIRECTORIES
from tools.release_foundation.trusted_tools import trusted_git_environment

REPOSITORY_ROOT: Final = Path(__file__).resolve().parents[2]
DEFAULT_PLUGIN_REPOSITORIES_ROOT: Final = REPOSITORY_ROOT.parent / "branespace_plugins"

AGENTIC_PLUGIN_ID: Final = "ai.branespace.core.agentic_engine"
AGENT_PROVIDER_ID: Final = "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host"
MEMORY_PLUGIN_ID: Final = "ai.branespace.memory.local_vector"
MEMORY_RECALL_PROVIDER_ID: Final = f"{MEMORY_PLUGIN_ID}.recall"
MEMORY_OBSERVE_PROVIDER_ID: Final = f"{MEMORY_PLUGIN_ID}.observe"
MEMORY_REVECTORIZE_PROVIDER_ID: Final = f"{MEMORY_PLUGIN_ID}.revectorize"
COMPUTER_PLUGIN_ID: Final = "ai.branespace.provider.computer.local_macos"
COMPUTER_PROVIDER_ID: Final = f"{COMPUTER_PLUGIN_ID}.current_user"
OLLAMA_PLUGIN_ID: Final = "ai.branespace.provider.ollama"
OLLAMA_INFERENCE_PROVIDER_ID: Final = f"{OLLAMA_PLUGIN_ID}.local"
OLLAMA_EMBEDDING_PROVIDER_ID: Final = f"{OLLAMA_PLUGIN_ID}.embedding"
OLLAMA_CONNECTION_TYPE_ID: Final = f"{OLLAMA_PLUGIN_ID}.connection.runtime"
PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID: Final = "ai.branespace.provider.public_text_link_filter"
PUBLIC_TEXT_LINK_FILTER_PROVIDER_ID: Final = f"{PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID}.default"

INFERENCE_MODEL_ID: Final = "qwen3.8:27b-mlx"
INFERENCE_MODEL_DIGEST: Final = "5642e97495e1a088883805981563dcdc4a040c2f53388b7a41d1f24d3622cf7e"
SOURCE_EMBEDDING_MODEL_ID: Final = "qwen3-embedding:4b"
SOURCE_EMBEDDING_MODEL_DIGEST: Final = (
    "df5bd2e3c74cd8d069d21dc038f1b359fcdc9458fce1c99bd43c9eb1518ff907"
)
TARGET_EMBEDDING_MODEL_ID: Final = "qwen3-embedding:0.6b"
TARGET_EMBEDDING_MODEL_DIGEST: Final = (
    "ac6da0dfba84a81fdbfbaf330198c33cd77c4cdfc53e8bc50eb581914a15621d"
)
TARGET_EMBEDDING_DIMENSIONS: Final = 1_024

DEFAULT_OLLAMA_BASE_URL: Final = "http://127.0.0.1:11434"
EXACT_EXECUTABLE: Final = "/usr/bin/printf"
COMMAND_TIMEOUT_SECONDS: Final = 600
SERVER_START_TIMEOUT_SECONDS: Final = 45
SERVER_STOP_TIMEOUT_SECONDS: Final = 20
PTY_TIMEOUT_SECONDS: Final = 900
HTTP_TIMEOUT_SECONDS: Final = 900
MAX_CAPTURE_BYTES: Final = 8 * 1024 * 1024
SERVER_LOG_LIMIT: Final = 128
SHA1_PATTERN: Final = re.compile(r"[0-9a-f]{40}")
SHA256_PATTERN: Final = re.compile(r"[0-9a-f]{64}")
PREFIXED_SHA256_PATTERN: Final = re.compile(r"sha256:[0-9a-f]{64}")
UUID_PATTERN: Final = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)
APPROVAL_PATTERN: Final = re.compile(
    r'^approval_phrase = "(run [0-9a-f]{16})"\r?\n',
    re.MULTILINE,
)

CORE_PLUGIN_DIRECTORIES: Final = CORE_STEWARD_DIRECTORIES
SEED_MOVE_TYPES: Final = (
    "agent.run.memory_recall.v1",
    "agent.run.model_inference.v1",
)
WORKFLOW_MOVE_TYPES: Final = (
    "agent.run.memory_recall.v1",
    "agent.run.computer_execution.v1",
    "agent.run.model_inference.v1",
    "agent.run.computer_execution.v1",
)


class FourRoleAcceptanceError(RuntimeError):
    """A bounded failure that never includes model, Memory, or command content."""


@dataclass(frozen=True, slots=True)
class RepositoryPin:
    role: str
    repository: Path
    expected_commit: str
    source_subpath: str = "."


@dataclass(frozen=True, slots=True)
class AcceptanceConfig:
    core: RepositoryPin
    ollama_provider: RepositoryPin
    public_text_link_filter: RepositoryPin
    agentic_engine: RepositoryPin
    memory: RepositoryPin
    computer: RepositoryPin
    python: Path
    dependency_wheelhouse: Path
    ollama_base_url: str
    source_embedding_model_id: str
    source_embedding_model_digest: str
    workspace: Path
    memory_scope_id: str
    memory_plugin_id: str = MEMORY_PLUGIN_ID
    memory_recall_provider_id: str = MEMORY_RECALL_PROVIDER_ID
    memory_observe_provider_id: str = MEMORY_OBSERVE_PROVIDER_ID

    @property
    def home(self) -> Path:
        return self.workspace / "home"

    @property
    def catalog(self) -> Path:
        return self.workspace / "catalog"

    @property
    def release_catalogs(self) -> Path:
        return self.workspace / "release-catalogs"

    @property
    def computer_cwd(self) -> Path:
        return self.workspace / "computer"


@dataclass(frozen=True, slots=True, repr=False)
class ContentMarkers:
    marker: str = field(repr=False)
    fact: str = field(repr=False)
    seed_goal: str = field(repr=False)
    workflow_goal: str = field(repr=False)
    first_computer_prompt: str = field(repr=False)
    http_idempotency_key: str = field(repr=False)

    @classmethod
    def create(cls, *, computer_cwd: Path) -> ContentMarkers:
        marker = f"Cobalt Finch {uuid.uuid4().hex[:16]}"
        fact = f"My preferred form of address is {marker}."
        seed_goal = f"{fact} Please use it in future sessions until I tell you otherwise."
        recalled_value_placeholder = "THE_EXACT_RECALLED_FORM_OF_ADDRESS"
        model_computer_request = canonical_json(
            {
                "schema_id": "agentic_engine.strategy.model_computer_request.v1",
                "schema_version": 1,
                "request": {
                    "schema_version": 1,
                    "executable": EXACT_EXECUTABLE,
                    "arguments": ["%s", recalled_value_placeholder],
                    "cwd": str(computer_cwd),
                },
            }
        )
        first_prompt = (
            "Use the recalled preferred form of address from Memory. "
            "Return exactly the compact JSON object below after replacing its one "
            "placeholder string value with the exact recalled form of address. "
            "Preserve every other character and add no prose or "
            f"Markdown:\n{model_computer_request}"
        )
        workflow_goal = build_computer_model_computer_goal(
            computer_cwd=computer_cwd,
            first_computer_prompt=first_prompt,
        )
        return cls(
            marker=marker,
            fact=fact,
            seed_goal=seed_goal,
            workflow_goal=workflow_goal,
            first_computer_prompt=first_prompt,
            http_idempotency_key=f"four-role-{uuid.uuid4().hex}",
        )

    @property
    def fact_sha256(self) -> str:
        return f"sha256:{hashlib.sha256(self.fact.encode('utf-8')).hexdigest()}"


@dataclass(frozen=True, slots=True)
class CliResult:
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True, slots=True)
class HttpResult:
    status: int
    body: object
    headers: Mapping[str, str]


@dataclass(frozen=True, slots=True, repr=False)
class HttpSession:
    base_url: str
    authority_token: str = field(repr=False)
    handoff_code: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class RunIdentity:
    job_id: str
    run_id: str
    move_types: tuple[str, ...]

    @property
    def move_count(self) -> int:
        return len(self.move_types)


@dataclass(frozen=True, slots=True)
class GenerationEvidence:
    source_generation_pin: str
    source_vector_space_digest: str
    source_dimensions: int
    target_generation_pin: str
    target_vector_space_digest: str
    target_dimensions: int
    revectorization_job_id: str


@dataclass(frozen=True, slots=True)
class PluginSourceEvidence:
    plugin_id: str
    plugin_version: str
    source_manifest_sha256: str


@dataclass(frozen=True, slots=True)
class CatalogEvidence:
    combined_tree_sha256: str
    role_tree_sha256: tuple[tuple[str, str], ...]
    plugin_sources: tuple[PluginSourceEvidence, ...]

    def role_digest(self, role: str) -> str:
        matches = tuple(value for key, value in self.role_tree_sha256 if key == role)
        if len(matches) != 1:
            raise FourRoleAcceptanceError("Staged catalog role evidence is invalid.")
        return matches[0]

    def plugin_source(self, plugin_id: str) -> PluginSourceEvidence:
        matches = tuple(item for item in self.plugin_sources if item.plugin_id == plugin_id)
        if len(matches) != 1:
            raise FourRoleAcceptanceError("Staged plugin source evidence is invalid.")
        return matches[0]


@dataclass(frozen=True, slots=True)
class AcceptanceOutcome:
    compatibility_lock_sha256: str
    catalog_sha256: str
    role_catalog_sha256: tuple[tuple[str, str], ...]
    fact_sha256: str
    cli_seed: RunIdentity
    cli_recall: RunIdentity
    http_run: RunIdentity
    post_revectorization: RunIdentity
    revectorization_job_id: str
    source_vector_space_digest: str
    source_dimensions: int
    target_vector_space_digest: str
    target_dimensions: int
    sqlite_database_count: int


def build_computer_model_computer_goal(
    *,
    computer_cwd: Path,
    first_computer_prompt: str,
) -> str:
    return canonical_json(
        {
            "schema_id": "agentic_engine.strategy.computer_model_computer.v1",
            "schema_version": 1,
            "first_request": {
                "schema_version": 1,
                "executable": EXACT_EXECUTABLE,
                "arguments": ["%s", first_computer_prompt],
                "cwd": str(computer_cwd),
            },
        }
    )


def source_root_args(config: AcceptanceConfig) -> list[str]:
    return ["--plugin-source-root", str(config.catalog)]


def run_cli(
    config: AcceptanceConfig,
    label: str,
    args: list[str],
    *,
    stdin: str | None = None,
    expected_returncodes: tuple[int, ...] = (0,),
) -> CliResult:
    completed = run_process(
        [str(config.python), "-I", "-B", "-m", "branespace", *args],
        cwd=config.workspace,
        label=label,
        stdin=stdin,
        expected_returncodes=expected_returncodes,
    )
    if completed.stderr:
        raise FourRoleAcceptanceError(f"{label} wrote unexpected stderr.")
    return CliResult(completed.returncode, completed.stdout, completed.stderr)


def run_process(
    command: Sequence[str],
    *,
    cwd: Path,
    label: str,
    stdin: str | None = None,
    expected_returncodes: tuple[int, ...] = (0,),
    environment: Mapping[str, str] | None = None,
    child_umask: int | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        result = run_captured_process_result(
            tuple(command),
            cwd=cwd,
            environment=subprocess_env() if environment is None else environment,
            input_bytes=None if stdin is None else stdin.encode("utf-8"),
            timeout_seconds=COMMAND_TIMEOUT_SECONDS,
            label=label,
            maximum_stdout_bytes=MAX_CAPTURE_BYTES,
            maximum_stderr_bytes=MAX_CAPTURE_BYTES,
            child_umask=child_umask,
        )
        stdout = result.stdout.decode("utf-8")
        stderr = result.stderr.decode("utf-8")
    except (ReleaseValidationError, UnicodeError) as exc:
        raise FourRoleAcceptanceError(f"{label} could not complete.") from exc
    if result.returncode not in expected_returncodes:
        raise FourRoleAcceptanceError(f"{label} returned an unexpected exit status.")
    return subprocess.CompletedProcess(list(command), result.returncode, stdout, stderr)


def subprocess_env() -> dict[str, str]:
    environment = trusted_git_environment()
    environment["PYTHONUNBUFFERED"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def http_json(
    method: str,
    url: str,
    *,
    body: Mapping[str, object] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: int,
) -> HttpResult:
    request_headers = dict(headers or {})
    data = None
    if body is not None:
        data = canonical_json_bytes(body)
        request_headers["Content-Type"] = "application/json"
    try:
        response = request_local_http(
            method,
            url,
            body=data,
            headers=request_headers,
            timeout_seconds=timeout,
            maximum_body_bytes=MAX_CAPTURE_BYTES,
        )
    except ReleaseValidationError as exc:
        raise FourRoleAcceptanceError("A required local HTTP request failed.") from exc

    def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        decoded = json.loads(
            response.body.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
    except (UnicodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise FourRoleAcceptanceError("A local HTTP response was not valid JSON.") from exc
    return HttpResult(status=response.status, body=decoded, headers=response.headers)


def require_no_store(result: HttpResult) -> None:
    if result.headers.get("cache-control") != "no-store":
        raise FourRoleAcceptanceError("An authenticated HTTP response omitted no-store.")


def canonical_json(value: object) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise FourRoleAcceptanceError("Acceptance JSON value is invalid.") from exc


def canonical_json_bytes(value: object) -> bytes:
    return canonical_json(value).encode("utf-8")


def read_json_object(path: Path) -> dict[str, object]:
    def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        decoded = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("constant")),
        )
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise FourRoleAcceptanceError("A required JSON object could not be read.") from exc
    return required_mapping(decoded, "JSON object")


def single_json_object(value: str, *, label: str) -> dict[str, object]:
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as exc:
        raise FourRoleAcceptanceError(f"{label} was not one JSON object.") from exc
    return required_mapping(decoded, label)


def required_mapping(value: object, label: str) -> dict[str, object]:
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise FourRoleAcceptanceError(f"{label} is invalid.")
    return value


def required_uuid(value: object, *, label: str) -> str:
    if type(value) is not str or UUID_PATTERN.fullmatch(value) is None:
        raise FourRoleAcceptanceError(f"{label} identity is invalid.")
    try:
        parsed = uuid.UUID(value)
    except ValueError as exc:
        raise FourRoleAcceptanceError(f"{label} identity is invalid.") from exc
    if str(parsed) != value:
        raise FourRoleAcceptanceError(f"{label} identity is invalid.")
    return value


def require_commit(value: object) -> str:
    if type(value) is not str or SHA1_PATTERN.fullmatch(value) is None:
        raise FourRoleAcceptanceError("Repository pin must be one lowercase Git SHA-1.")
    return value


def require_sha256(value: object) -> str:
    if type(value) is not str or SHA256_PATTERN.fullmatch(value) is None:
        raise FourRoleAcceptanceError("Model digest must be one lowercase SHA-256.")
    return value


def require_prefixed_sha256(value: object, *, label: str) -> str:
    if type(value) is not str or PREFIXED_SHA256_PATTERN.fullmatch(value) is None:
        raise FourRoleAcceptanceError(f"{label} must be one prefixed lowercase SHA-256.")
    return value


def require_unpadded_identifier(value: object, *, label: str) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or any(character.isspace() for character in value)
        or len(value.encode("utf-8")) > 255
    ):
        raise FourRoleAcceptanceError(f"{label} is invalid.")
    return value


def canonical_directory(path: Path, *, label: str) -> Path:
    if path.is_symlink():
        raise FourRoleAcceptanceError(f"{label} must not be a symlink.")
    resolved = path.expanduser().resolve()
    if not resolved.is_dir():
        raise FourRoleAcceptanceError(f"{label} is unavailable.")
    return resolved


def require_loopback_root(value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise FourRoleAcceptanceError("Ollama base URL is invalid.")
    split = urllib.parse.urlsplit(value)
    try:
        port = split.port
    except ValueError as exc:
        raise FourRoleAcceptanceError("Ollama base URL is invalid.") from exc
    if (
        split.scheme != "http"
        or split.hostname not in {"127.0.0.1", "localhost", "::1"}
        or port is None
        or not 1 <= port <= 65_535
        or split.username is not None
        or split.password is not None
        or split.path not in {"", "/"}
        or split.query
        or split.fragment
    ):
        raise FourRoleAcceptanceError("Ollama base URL must be an exact loopback root.")
    return value.rstrip("/")


def available_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def handoff_code_from_launch_line(line: str) -> str:
    prefix = "Trusted Web Shell launch URL: "
    if not line.startswith(prefix):
        raise FourRoleAcceptanceError("HTTP launch handoff line is invalid.")
    split = urllib.parse.urlsplit(line.removeprefix(prefix))
    fragment = urllib.parse.parse_qs(
        split.fragment,
        keep_blank_values=True,
        strict_parsing=True,
    )
    values = fragment.get("branespace_handoff")
    if values is None or len(values) != 1:
        raise FourRoleAcceptanceError("HTTP launch handoff fragment is invalid.")
    return require_unpadded_identifier(values[0], label="handoff code")


def sanitize_server_line(line: str) -> str:
    if len(line) > 1_024:
        return "[server line exceeded safe bound]"
    return line if line.isascii() and line.isprintable() else "[server line redacted]"


def memory_database_path(home: Path) -> Path:
    return home / "data" / "plugins" / MEMORY_PLUGIN_ID / "plugin.sqlite3"


@contextmanager
def open_sqlite_read_only(path: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True, timeout=5)
    try:
        yield connection
    finally:
        connection.close()


@contextmanager
def suppress_os_error() -> Iterator[None]:
    with suppress(OSError):
        yield


@contextmanager
def suppress_process_lookup() -> Iterator[None]:
    with suppress(ProcessLookupError):
        yield


@contextmanager
def suppress_child_lookup() -> Iterator[None]:
    with suppress(ChildProcessError):
        yield


@contextmanager
def suppress_timeout() -> Iterator[None]:
    with suppress(subprocess.TimeoutExpired):
        yield


__all__ = tuple(name for name in globals() if not name.startswith("_"))
