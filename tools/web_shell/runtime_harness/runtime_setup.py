"""Fixed installed-CLI setup for Web Shell product-flow phases."""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from branespace.app.runtime.web_shell.control import (
    WebShellControlError,
    installed_runtime_control_path,
)
from branespace.app.services.agents.sequential_presets.managed_standard_identity import (
    standard_sequential_preset_id,
)
from branespace.app.services.extensions.registry_sources import (
    DEVELOPMENT_MODE_ENVIRONMENT_VARIABLE,
    DEVELOPMENT_REGISTRY_URL_ENVIRONMENT_VARIABLE,
    PluginRegistryRecommendationConfigurationError,
    plugin_registry_source_recommendation_from_environment,
)
from branespace.app.services.onboarding.provider_catalog import (
    RUNTIME_READINESS,
    SOURCE_READINESS,
    onboarding_foundations,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_result
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError

CLI_TIMEOUT_SECONDS = 30.0
MAX_CLI_OUTPUT_BYTES = 64 * 1024

_AGENT_PROVIDER_ID = "ai.branespace.core.agentic_engine.agent_run"
_AGENT_PLUGIN_ID = "ai.branespace.core.agentic_engine"
_OLLAMA_PROVIDER_ID = "ai.branespace.provider.ollama.local"
_OLLAMA_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
_OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
_PRESET_ID = re.compile(r"preset_[0-9a-f]{32}")
_EMBEDDING_PRESET_ID = re.compile(r"embed_preset_[0-9a-f]{32}")
_CONNECTION_STEP = re.compile(r"connection:conn_[0-9a-f]{32}")
_MEMORY_STEP = re.compile(r"memory_settings:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


def installed_workspace_directory() -> tempfile.TemporaryDirectory[str]:
    """Keep the real installed control endpoint within its native address limit."""

    temporary = tempfile.TemporaryDirectory(prefix="ws-", delete=False)
    try:
        installed_runtime_control_path(Path(temporary.name).resolve() / "home")
        return temporary
    except WebShellControlError:
        temporary.cleanup()
    # The outer gate scopes TMPDIR beneath its own private home. On Darwin that
    # parent can already exceed the native socket budget before we create a home.
    system_temp = Path("/tmp").resolve(strict=True)
    info = system_temp.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or not info.st_mode & stat.S_ISVTX:
        raise WebShellAcceptanceError("installed Web Shell requires a trusted short temporary root")
    temporary = tempfile.TemporaryDirectory(prefix="ws-", dir=system_temp, delete=False)
    try:
        installed_runtime_control_path(Path(temporary.name) / "home")
    except BaseException:
        temporary.cleanup()
        raise
    return temporary


def initialize_installed_home(
    python: Path, home: Path, *, private_root: Path, environment: Mapping[str, str]
) -> None:
    """Prepare private storage for a presenter that expects a running Core."""

    _run_cli(
        python, ("init", "--home", str(home)), private_root=private_root, environment=environment
    )


def closed_environment(
    root: Path,
    *,
    development_registry_url: str | None,
) -> dict[str, str]:
    """Construct one closed environment for an installed Web Shell launch."""

    environment = {
        "HOME": str(root),
        "PATH": "/usr/bin:/bin",
        "TMPDIR": str(root),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for name in ("LANG", "LC_ALL", "LC_CTYPE"):
        value = os.environ.get(name)
        if value:
            environment[name] = value
    if development_registry_url is not None:
        candidate = {
            DEVELOPMENT_MODE_ENVIRONMENT_VARIABLE: "1",
            DEVELOPMENT_REGISTRY_URL_ENVIRONMENT_VARIABLE: development_registry_url,
        }
        try:
            recommendation = plugin_registry_source_recommendation_from_environment(candidate)
        except PluginRegistryRecommendationConfigurationError as exc:
            raise WebShellAcceptanceError(
                "installed Web Shell development registry is invalid"
            ) from exc
        if recommendation.base_url != development_registry_url:
            raise WebShellAcceptanceError(
                "installed Web Shell development registry is not canonical"
            )
        environment.update(candidate)
    return environment


@dataclass(frozen=True, slots=True, repr=False)
class PreparedOllamaAgenticProfile:
    """Exact durable default created by the installed CLI."""

    preset_id: str = field(repr=False)
    embedding_preset_id: str = field(repr=False)
    display_name: str = field(repr=False)
    agent_provider_id: str = _AGENT_PROVIDER_ID
    agent_provider_plugin_id: str = _AGENT_PLUGIN_ID
    model_provider_id: str = _OLLAMA_PROVIDER_ID
    model_provider_plugin_id: str = _OLLAMA_PLUGIN_ID
    model_id: str = field(default="", repr=False)
    embedding_model_id: str = field(default="", repr=False)
    endpoint_kind: str = "lock_default"

    def __repr__(self) -> str:
        return "PreparedOllamaAgenticProfile(identity=<private>, model=<locked>)"


def prepare_ollama_agentic_profile(
    *,
    python: Path,
    home: Path,
    catalog_root: Path,
    private_root: Path,
    environment: Mapping[str, str],
    lock: Mapping[str, object],
    scripted_ollama_base_url: str | None = None,
) -> PreparedOllamaAgenticProfile:
    """Initialize one home and select the lock-bound local inference model."""

    model_id, embedding_model_id, locked_base_url = locked_ollama_selection(lock)
    base_url = (
        locked_base_url
        if scripted_ollama_base_url is None
        else _scripted_ollama_url(scripted_ollama_base_url)
    )
    initialize_installed_home(python, home, private_root=private_root, environment=environment)
    applied = _run_cli(
        python,
        (
            "onboarding",
            "apply",
            "--home",
            str(home),
            "--plugin-source-root",
            str(catalog_root),
            "--inference-provider",
            "ollama",
            "--inference-model",
            model_id,
            "--embedding-provider",
            "ollama",
            "--embedding-model",
            embedding_model_id,
            "--inference-setting",
            f"base_url={base_url}",
            "--embedding-setting",
            f"base_url={base_url}",
        ),
        private_root=private_root,
        environment=environment,
    )
    preset_id, embedding_preset_id = _parse_onboarding_apply(applied)
    return PreparedOllamaAgenticProfile(
        preset_id=preset_id,
        embedding_preset_id=embedding_preset_id,
        display_name=f"Ollama inference — {model_id}",
        model_id=model_id,
        embedding_model_id=embedding_model_id,
        endpoint_kind=("lock_default" if scripted_ollama_base_url is None else "scripted_loopback"),
    )


def locked_ollama_selection(lock: Mapping[str, object]) -> tuple[str, str, str]:
    """Return the two role-checked model IDs and local endpoint in the release lock."""
    models = lock.get("models")
    inference = models.get("inference") if type(models) is dict else None
    embedding = models.get("embedding_source") if type(models) is dict else None
    sidecars = lock.get("provider_sidecars")
    leaf = sidecars.get("leaf_model_infer") if type(sidecars) is dict else None
    embed = sidecars.get("model_embed") if type(sidecars) is dict else None
    ollama = lock.get("ollama")
    if (
        type(inference) is not dict
        or set(inference) != {"capability_name", "manifest_sha256", "model_id", "provider_id"}
        or inference.get("capability_name") != "model.infer"
        or inference.get("provider_id") != _OLLAMA_PROVIDER_ID
        or type(leaf) is not dict
        or leaf.get("capability_name") != "model.infer"
        or leaf.get("provider_id") != _OLLAMA_PROVIDER_ID
        or leaf.get("provider_plugin_id") != _OLLAMA_PLUGIN_ID
        or type(embedding) is not dict
        or set(embedding)
        != {
            "capability_name",
            "dimensions",
            "manifest_sha256",
            "model_id",
            "provider_id",
        }
        or embedding.get("capability_name") != "model.embed"
        or embedding.get("provider_id") != _OLLAMA_EMBEDDING_PROVIDER_ID
        or type(embed) is not dict
        or embed.get("capability_name") != "model.embed"
        or embed.get("provider_id") != _OLLAMA_EMBEDDING_PROVIDER_ID
        or embed.get("provider_plugin_id") != _OLLAMA_PLUGIN_ID
        or type(ollama) is not dict
    ):
        raise WebShellAcceptanceError("installed Web Shell Ollama profile lock is invalid")
    model_id = inference.get("model_id")
    embedding_model_id = embedding.get("model_id")
    base_url = ollama.get("base_url")
    if (
        not _model_coordinate_is_valid(model_id, inference.get("manifest_sha256"))
        or not _model_coordinate_is_valid(
            embedding_model_id,
            embedding.get("manifest_sha256"),
        )
        or base_url != "http://127.0.0.1:11434"
    ):
        raise WebShellAcceptanceError("installed Web Shell Ollama profile lock is invalid")
    return model_id, embedding_model_id, base_url


def _model_coordinate_is_valid(model_id: object, digest: object) -> bool:
    return (
        type(model_id) is str
        and bool(model_id)
        and model_id == model_id.strip()
        and len(model_id.encode("utf-8")) <= 255
        and type(digest) is str
        and re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is not None
    )


def _scripted_ollama_url(value: str) -> str:
    if type(value) is not str or value != value.strip():
        raise WebShellAcceptanceError("installed Web Shell scripted Ollama URL is invalid")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise WebShellAcceptanceError("installed Web Shell scripted Ollama URL is invalid") from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or port is None
        or not 49_152 <= port <= 65_535
        or parsed.netloc != f"127.0.0.1:{port}"
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise WebShellAcceptanceError("installed Web Shell scripted Ollama URL is invalid")
    return value


def _run_cli(
    python: Path,
    arguments: tuple[str, ...],
    *,
    private_root: Path,
    environment: Mapping[str, str],
    private_arguments: bool = False,
) -> bytes:
    command = (str(python), "-I", "-B", "-m", "branespace", *arguments)
    input_bytes = None
    if private_arguments:
        # Keep synthetic conversation text out of OS process listings while
        # running the installed package's complete, normal CLI entry point.
        program = (
            "import json,runpy,sys\n"
            "sys.argv = ['branespace', *json.load(sys.stdin)]\n"
            "runpy.run_module('branespace', run_name='__main__', alter_sys=True)\n"
        )
        command = (str(python), "-I", "-B", "-c", program)
        input_bytes = json.dumps(arguments).encode("utf-8")
    try:
        result = run_captured_process_result(
            command,
            cwd=private_root,
            environment=environment,
            timeout_seconds=CLI_TIMEOUT_SECONDS,
            label="installed Web Shell setup",
            maximum_stdout_bytes=MAX_CLI_OUTPUT_BYTES,
            maximum_stderr_bytes=MAX_CLI_OUTPUT_BYTES,
            child_umask=0o077,
            input_bytes=input_bytes,
        )
    except ReleaseValidationError as exc:
        raise WebShellAcceptanceError("installed Web Shell setup failed") from exc
    if result.returncode != 0:
        raise WebShellAcceptanceError("installed Web Shell setup failed")
    return result.stdout


def _parse_onboarding_apply(value: bytes) -> tuple[str, str]:
    try:
        text = value.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WebShellAcceptanceError("installed Web Shell setup output was invalid") from exc
    if not text.endswith("\n") or "\r" in text:
        raise WebShellAcceptanceError("installed Web Shell setup output was invalid")
    lines = text.splitlines()
    if (
        len(lines) < 10
        or lines[:2] != ["state: configured", "restart_required: yes"]
        or lines[4] != "completed_steps:"
    ):
        raise WebShellAcceptanceError("installed Web Shell onboarding result was invalid")
    preset_id = _quoted_value(lines[2], prefix="inference_preset_id: ")
    embedding_preset_id = _quoted_value(lines[3], prefix="embedding_preset_id: ")
    if not _PRESET_ID.fullmatch(preset_id) or not _EMBEDDING_PRESET_ID.fullmatch(
        embedding_preset_id
    ):
        raise WebShellAcceptanceError("installed Web Shell onboarding result was invalid")

    foundations = onboarding_foundations()
    sources = [
        item.plugin_id for item in foundations if item.readiness_requirement == SOURCE_READINESS
    ]
    active = [
        item.plugin_id for item in foundations if item.readiness_requirement != SOURCE_READINESS
    ]
    runtime = [
        item.plugin_id for item in foundations if item.readiness_requirement == RUNTIME_READINESS
    ]
    active.append(_OLLAMA_PLUGIN_ID)
    runtime.append(_OLLAMA_PLUGIN_ID)
    expected_lifecycle = (
        *(f"source:{plugin_id}" for plugin_id in sources),
        *(f"plugin:{plugin_id}:enabled" for plugin_id in active),
        *(f"plugin:{plugin_id}:activated" for plugin_id in active),
        *(f"runtime:{plugin_id}:loaded" for plugin_id in sorted(runtime)),
    )
    steps = tuple(_quoted_value(line, prefix="  - ") for line in lines[5:])
    if steps[:-5] != expected_lifecycle:
        raise WebShellAcceptanceError("installed Web Shell onboarding result was invalid")
    connection, inference, embedding, memory, sequential = steps[-5:]
    if (
        not _CONNECTION_STEP.fullmatch(connection)
        or inference != f"inference_preset:{preset_id}"
        or embedding != f"embedding_preset:{embedding_preset_id}"
        or not _MEMORY_STEP.fullmatch(memory)
        or sequential != f"sequential_preset:{standard_sequential_preset_id(preset_id)}"
    ):
        raise WebShellAcceptanceError("installed Web Shell onboarding result was invalid")
    return preset_id, embedding_preset_id


def _quoted_value(line: str, *, prefix: str) -> str:
    if line.startswith(prefix):
        raw = line[len(prefix) :]
        try:
            value = json.loads(raw)
        except ValueError, RecursionError:
            pass
        else:
            if type(value) is str and json.dumps(value) == raw:
                return value
    raise WebShellAcceptanceError("installed Web Shell onboarding result was invalid")


__all__ = (
    "PreparedOllamaAgenticProfile",
    "closed_environment",
    "initialize_installed_home",
    "installed_workspace_directory",
    "locked_ollama_selection",
    "prepare_ollama_agentic_profile",
)
