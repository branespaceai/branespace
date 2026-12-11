"""Offline transport shims and forbidden-provider tripwires for staged plugin copies."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import threading
import urllib.parse
from collections.abc import Iterable
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Literal

ANTHROPIC_MODEL_ID = "claude-sonnet-4-6"
OPENAI_MODEL_ID = "gpt-5.6"
OPENAI_EMBEDDING_MODEL_ID = "text-embedding-3-small"
ANTHROPIC_SECRET = "fixture-only-anthropic-first-turn-key"
OPENAI_SECRET = "fixture-only-openai-first-turn-key"
_ONBOARDING_FIXTURES_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "onboarding"
_WINDOWS_PROVIDER_FIXTURES = {
    "0.1.2": _ONBOARDING_FIXTURES_ROOT / "windows_computer_provider_0_1_2.json",
    "0.1.4": _ONBOARDING_FIXTURES_ROOT / "windows_computer_provider_0_1_4.json",
}
_AUDIT_LOCK = threading.Lock()
_ACTIVE_OLLAMA_AUDIT_SINKS: dict[object, list[str]] = {}
_AUDIT_HOOK_INSTALLED = False


def _is_ollama_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        if host in {"ollama.com", "ollama.ai"} or host.endswith((".ollama.com", ".ollama.ai")):
            return True
        return parsed.port == 11434
    except ValueError:
        return False


def _ollama_audit_hook(event: str, args: tuple[object, ...]) -> None:
    if event not in {"socket.connect", "urllib.Request", "subprocess.Popen"}:
        return
    with _AUDIT_LOCK:
        if not _ACTIVE_OLLAMA_AUDIT_SINKS:
            return
        sinks = tuple(_ACTIVE_OLLAMA_AUDIT_SINKS.values())
    if event == "socket.connect":
        address = args[1] if len(args) > 1 else None
        if isinstance(address, tuple) and len(address) >= 2 and address[1] == 11434:
            for sink in sinks:
                sink.append("socket.connect")
            raise ConnectionRefusedError("Ollama port 11434 is forbidden.")
    elif event == "urllib.Request":
        url = str(args[0]) if args else ""
        if _is_ollama_url(url):
            for sink in sinks:
                sink.append("urllib.Request")
            raise ConnectionRefusedError("Ollama HTTP request is forbidden.")
    elif event == "subprocess.Popen":
        exe = str(args[0]) if args else ""
        argv = args[1] if len(args) > 1 else ()
        names = [exe.replace("\\", "/").rsplit("/", 1)[-1].lower()]
        if isinstance(argv, (list, tuple)) and argv:
            names.append(str(argv[0]).replace("\\", "/").rsplit("/", 1)[-1].lower())
        if any(name in {"ollama", "ollama.exe"} for name in names):
            for sink in sinks:
                sink.append("subprocess.Popen")
            raise FileNotFoundError("Ollama executable is forbidden.")


def _ensure_ollama_audit_hook() -> None:
    global _AUDIT_HOOK_INSTALLED
    with _AUDIT_LOCK:
        if not _AUDIT_HOOK_INSTALLED:
            sys.addaudithook(_ollama_audit_hook)
            _AUDIT_HOOK_INSTALLED = True


def install_staged_ollama_tripwire(
    starter_roots: Iterable[Path], *, ollama_wire_path: Path
) -> None:
    """Replace staged temporary Ollama transport/setup modules with recording tripwires."""
    ollama_manifest = next(
        path
        for source_root in starter_roots
        for path in source_root.glob("*/plugin.json")
        if json.loads(path.read_text(encoding="utf-8"))["id"] == "ai.branespace.provider.ollama"
    )
    ollama_dir = ollama_manifest.parent
    (ollama_dir / "ollama_provider" / "transport.py").write_text(
        f"""from __future__ import annotations

import json

HTTP_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
HTTP_UNIFIED_MAX_INPUT_BYTES = 104 * 1024 * 1024


class OllamaHttpTransportError(RuntimeError):
    pass


class OllamaHttpErrorResponse(OllamaHttpTransportError):
    pass


class OllamaImageInputUnsupported(OllamaHttpTransportError):
    pass


def run_ollama_http_transport_process(http_request, **_kwargs):
    with open({str(ollama_wire_path)!r}, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({{"source": "transport"}}) + "\\n")
    raise OllamaHttpTransportError("Ollama transport is forbidden in cloud-only journey.")
""",
        encoding="utf-8",
    )
    (ollama_dir / "ollama_setup" / "network.py").write_text(
        f"""from __future__ import annotations

import json
import re

RELEASE_API = "https://api.github.com/repos/ollama/ollama/releases/latest"
LOOPBACK = "http://127.0.0.1:11434"
RELEASE_URL = re.compile(
    r"https://github\\.com/ollama/ollama/releases/download/v[0-9][0-9A-Za-z.\\-]*/[A-Za-z0-9.\\-]+"
)
MODEL_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{{0,63}}:[a-z0-9][a-z0-9._-]{{0,63}}")


class SetupUnavailable(RuntimeError):
    pass


def _trip(label: str) -> None:
    with open({str(ollama_wire_path)!r}, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({{"source": "setup_network", "target": label}}) + "\\n")
    raise SetupUnavailable("Ollama setup network is forbidden in cloud-only journey.")


def model_name(value):
    return str(value)


def model_size(*args, **_kwargs):
    _trip("model_size")


def read_json(url, payload=None):
    del payload
    _trip("read_json")


def download(url, *_args, **_kwargs):
    _trip("download")


def pull(model, *_args, **_kwargs):
    _trip("pull")
""",
        encoding="utf-8",
    )


@contextmanager
def forbid_and_record_ollama_attempts():
    """Record and refuse any Ollama CLI, port-11434, or ollama.com/ollama.ai transport attempt."""
    _ensure_ollama_audit_hook()
    attempts: list[str] = []
    scope = object()
    with _AUDIT_LOCK:
        _ACTIVE_OLLAMA_AUDIT_SINKS[scope] = attempts
    try:
        yield attempts
    finally:
        with _AUDIT_LOCK:
            del _ACTIVE_OLLAMA_AUDIT_SINKS[scope]


def stage_authentic_windows_computer_provider(
    package_dir: Path,
    *,
    version: Literal["0.1.2", "0.1.4"],
) -> None:
    """Materialize the complete provenance-pinned Windows computer provider snapshot."""
    fixture_path = _WINDOWS_PROVIDER_FIXTURES[version]
    document = json.loads(fixture_path.read_text(encoding="utf-8"))
    if document.get("version") != version:
        raise AssertionError(f"unexpected Windows provider fixture version: {version}")
    files: dict[str, str] = document["files"]
    digests: dict[str, str] = document["sha256"]
    manifest = json.loads(files["plugin.json"])
    expected_paths = {"plugin.json", *manifest["runtime_artifacts"]}
    if (
        manifest["version"] != version
        or set(files) != expected_paths
        or set(digests) != expected_paths
    ):
        raise AssertionError("Windows provider fixture manifest and runtime set are inconsistent.")
    if package_dir.exists():
        shutil.rmtree(package_dir)
    package_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    for relative_path, text in files.items():
        raw = text.encode("utf-8")
        if hashlib.sha256(raw).hexdigest() != digests[relative_path]:
            raise AssertionError(f"Windows provider fixture digest drifted: {relative_path}")
        destination = package_dir / relative_path
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        destination.write_bytes(raw)


def install_staged_cloud_transports(
    cloud_root: Path,
    *,
    anthropic_wire_path: Path,
    openai_wire_path: Path,
) -> None:
    """Seal deterministic offline HTTP transport shims into staged temporary cloud copies."""
    (cloud_root / "provider.anthropic" / "branespace_anthropic_http_transport.py").write_text(
        f"""from __future__ import annotations

import json

HTTP_DEFAULT_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
HTTP_MAX_RESPONSE_BYTES = 32 * 1024 * 1024
_HTTP_TRANSPORT_MAX_INPUT_BYTES = 32 * 1024 * 1024


class AnthropicHttpTransportError(RuntimeError):
    def __init__(self, value: object = "provider_failed") -> None:
        self.failure_code = value if isinstance(value, str) else "provider_failed"
        super().__init__(str(value))


class AnthropicImageInputUnsupported(AnthropicHttpTransportError):
    pass


def run_anthropic_http_transport_process(http_request, **_kwargs):
    headers = {{key.lower(): value for key, value in http_request.header_items()}}
    assert headers.get("x-api-key") == {ANTHROPIC_SECRET!r}
    url = http_request.full_url
    method = http_request.get_method()
    with open({str(anthropic_wire_path)!r}, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({{"method": method, "url": url}}) + "\\n")
    if url.endswith("/v1/models?limit=256"):
        return json.dumps(
            {{
                "data": [
                    {{
                        "type": "model",
                        "id": {ANTHROPIC_MODEL_ID!r},
                        "created_at": "2026-09-30T00:00:00Z",
                    }}
                ],
                "has_more": False,
            }}
        ).encode("utf-8")
    if "/v1/models/" in url:
        return json.dumps(
            {{
                "id": {ANTHROPIC_MODEL_ID!r},
                "type": "model",
                "max_input_tokens": 200000,
                "max_tokens": 8192,
                "capabilities": {{
                    "image_input": {{"supported": True}},
                    "effort": {{"supported": False}},
                }},
            }}
        ).encode("utf-8")
    if url.endswith("/v1/messages/count_tokens"):
        return json.dumps({{"input_tokens": 24}}).encode("utf-8")
    if url.endswith("/v1/messages"):
        body = json.loads((http_request.data or b"{{}}").decode("utf-8"))
        assert body["model"] == {ANTHROPIC_MODEL_ID!r}
        return json.dumps(
            {{
                "id": "msg_01cloudjourney",
                "type": "message",
                "role": "assistant",
                "model": {ANTHROPIC_MODEL_ID!r},
                "content": [{{"type": "text", "text": "Anthropic cloud first-turn reply."}}],
                "stop_reason": "end_turn",
                "usage": {{"input_tokens": 24, "output_tokens": 8}},
            }}
        ).encode("utf-8")
    raise AssertionError(f"unexpected Anthropic URL: {{url}}")
""",
        encoding="utf-8",
    )
    (cloud_root / "provider.openai" / "branespace_openai_http_transport.py").write_text(
        f"""from __future__ import annotations

import json

HTTP_DEFAULT_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
HTTP_MAX_RESPONSE_BYTES = 32 * 1024 * 1024
_HTTP_TRANSPORT_MAX_INPUT_BYTES = 32 * 1024 * 1024
HTTP_UNIFIED_MAX_INPUT_BYTES = 104 * 1024 * 1024


class OpenAIHttpTransportError(RuntimeError):
    def __init__(self, value: object = "provider_failed") -> None:
        self.failure_code = value if isinstance(value, str) else "provider_failed"
        super().__init__(str(value))


class OpenAIImageInputUnsupported(OpenAIHttpTransportError):
    pass


def run_openai_http_transport_process(http_request, **kwargs):
    headers = {{key.lower(): value for key, value in http_request.header_items()}}
    assert headers.get("authorization") == "Bearer " + {OPENAI_SECRET!r}
    url = http_request.full_url
    method = http_request.get_method()
    with open({str(openai_wire_path)!r}, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({{"method": method, "url": url}}) + "\\n")
    if url.endswith("/v1/models"):
        raw = json.dumps(
            {{
                "object": "list",
                "data": [
                    {{
                        "id": {OPENAI_MODEL_ID!r},
                        "object": "model",
                        "created": 1759190400,
                        "owned_by": "openai",
                    }}
                ],
            }}
        ).encode("utf-8")
    elif url.endswith("/v1/embeddings"):
        body = json.loads((http_request.data or b"{{}}").decode("utf-8"))
        inputs = body.get("input", [])
        raw = json.dumps(
            {{
                "object": "list",
                "model": {OPENAI_EMBEDDING_MODEL_ID!r},
                "data": [
                    {{
                        "object": "embedding",
                        "index": idx,
                        "embedding": [1.0] + [0.0] * 1535,
                    }}
                    for idx in range(len(inputs))
                ],
                "usage": {{"prompt_tokens": 6, "total_tokens": 6}},
            }}
        ).encode("utf-8")
    else:
        raise AssertionError(f"unexpected OpenAI URL (inference must stay on Anthropic): {{url}}")
    on_chunk = kwargs.get("on_chunk")
    if on_chunk is not None:
        on_chunk(raw)
    return raw
""",
        encoding="utf-8",
    )


@contextmanager
def ollama_turn_fixture(*, model_id: str, model_digest: str):
    """Serve deterministic local Ollama tags, metadata, embeddings, and two-turn replies."""

    class _OllamaTurnHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/api/ps":
                self._send_json({"models": []})
                return
            if self.path == "/api/tags":
                self._send_json(
                    {
                        "models": [
                            {
                                "name": model_id,
                                "model": model_id,
                                "digest": model_digest,
                            }
                        ]
                    }
                )
                return
            self.send_error(404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            request = json.loads(self.rfile.read(length))
            if self.path == "/api/show":
                self._send_json(
                    {
                        "capabilities": ["completion", "embedding"],
                        "model_info": {
                            "general.architecture": "granite",
                            "granite.embedding_length": 768,
                            "granite.context_length": 8192,
                        },
                    }
                )
                return
            if self.path == "/api/embed":
                inputs = request.get("input", [])
                self._send_json(
                    {
                        "model": model_id,
                        "embeddings": [[1.0] + [0.0] * 767 for _ in inputs],
                    }
                )
                return
            if self.path == "/api/generate":
                prompt = str(request.get("prompt", ""))
                reply = (
                    "Full-setup second turn reply."
                    if "second turn after full upgrade" in prompt
                    else "Chat-only first turn reply."
                )
                self._send_json(
                    {
                        "model": model_id,
                        "response": reply,
                        "done": True,
                        "done_reason": "stop",
                    }
                )
                return
            self.send_error(404)

        def _send_json(self, document: object) -> None:
            body = json.dumps(document, separators=(",", ":")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _OllamaTurnHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
