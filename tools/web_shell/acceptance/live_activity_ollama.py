"""Bounded loopback Ollama protocol peer for live-activity qualification."""

from __future__ import annotations

import errno
import hashlib
import json
import secrets
import threading
import time
from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_MAX_INPUT_COUNT
from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.acceptance.semantic_ollama import (
    CURRENT_GOAL_MARKER,
    SEMANTIC_CONTEXT_LENGTH,
    SemanticScenario,
    generation_keys,
    semantic_model_response,
    semantic_request_role,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import (
    WebShellAcceptanceError,
    sha256_digest,
    valid_digest,
)

SCRIPTED_CONTEXT_LENGTH = 8192
MAX_REQUEST_BYTES = 1024 * 1024
MAX_SCENARIOS = 32
SCENARIO_WAIT_SECONDS = 30.0
# A real browser observes the full buffer, reloads the document and reads its
# bounded replay while the eviction response remains open. This leaves a minute
# of margin before the selected provider's 180-second generation deadline.
EVICTION_RELOAD_HOLD_SECONDS = 120.0
SHUTDOWN_SECONDS = 5.0
MIN_SCRIPTED_PORT = 49_152
MAX_SCRIPTED_PORT = 65_535
PORT_BIND_ATTEMPTS = 128


@dataclass(frozen=True, slots=True, repr=False)
class StreamScenario:
    """One fixed provider stream; response bytes stay private."""

    name: str
    chunks: tuple[bytes, ...] = field(repr=False)
    hold_after_chunks: int | None = None
    client_disconnect_allowed: bool = False
    inter_chunk_delay_seconds: float = 0.0
    hold_timeout_seconds: float = SCENARIO_WAIT_SECONDS

    def __post_init__(self) -> None:
        total = sum(len(chunk) for chunk in self.chunks)
        if (
            not self.name
            or not self.name.replace("_", "").isalnum()
            or not self.chunks
            or total > 2 * 1024 * 1024
            or any(type(chunk) is not bytes or not chunk for chunk in self.chunks)
            or type(self.inter_chunk_delay_seconds) is not float
            or not 0.0 <= self.inter_chunk_delay_seconds <= 0.05
            or type(self.hold_timeout_seconds) is not float
            or not 0.0 < self.hold_timeout_seconds <= EVICTION_RELOAD_HOLD_SECONDS
            or (
                self.hold_after_chunks is not None
                and not 1 <= self.hold_after_chunks <= len(self.chunks)
            )
        ):
            raise ValueError("live-activity stream scenario is invalid")

    def __repr__(self) -> str:
        return f"StreamScenario(name={self.name!r}, chunks=<private>)"


@dataclass(frozen=True, slots=True)
class OllamaObservation:
    generate_request_count: int
    tags_request_count: int
    show_request_count: int
    completed_scenario_count: int
    client_disconnect_count: int
    scenario_record_sha256: str


@dataclass(slots=True, repr=False)
class _ScenarioState:
    scenario: StreamScenario | SemanticScenario
    claimed_roles: set[str] = field(default_factory=set)
    delivered_roles: set[str] = field(default_factory=set)
    started: threading.Event = field(default_factory=threading.Event, repr=False)
    held: threading.Event = field(default_factory=threading.Event, repr=False)
    release: threading.Event = field(default_factory=threading.Event, repr=False)
    completed: threading.Event = field(default_factory=threading.Event, repr=False)


class _OllamaServer(ThreadingHTTPServer):
    daemon_threads: ClassVar[bool] = False
    block_on_close: ClassVar[bool] = True
    allow_reuse_address: ClassVar[bool] = False

    def __init__(
        self,
        *,
        model_id: str,
        model_digest: str,
        model_lock: Mapping[str, object] | None,
        semantic_turns: bool,
    ) -> None:
        normalized_model_id = _model_id(model_id)
        normalized_model_digest = _model_digest(model_digest)
        embedding_id, embedding_digest, dimensions = normalized_model_id, normalized_model_digest, 8
        if model_lock is not None:
            models = model_lock.get("models")
            inference = models.get("inference") if type(models) is dict else None
            embedding = models.get("embedding_source") if type(models) is dict else None
            if (
                type(inference) is not dict
                or type(embedding) is not dict
                or inference.get("model_id") != normalized_model_id
                or inference.get("manifest_sha256") != f"sha256:{normalized_model_digest}"
                or inference.get("capability_name") != "model.infer"
                or embedding.get("capability_name") != "model.embed"
                or embedding.get("provider_id") != "ai.branespace.provider.ollama.embedding"
                or type(embedding.get("manifest_sha256")) is not str
                or not embedding["manifest_sha256"].startswith("sha256:")
                or type(embedding.get("dimensions")) is not int
                or not 1 <= embedding["dimensions"] <= 8192
            ):
                raise WebShellAcceptanceError("Ollama fixture model selections are invalid")
            embedding_id = _model_id(embedding.get("model_id"))
            embedding_digest = _model_digest(embedding["manifest_sha256"][7:])
            dimensions = embedding["dimensions"]
            if embedding_id == normalized_model_id and embedding_digest != normalized_model_digest:
                raise WebShellAcceptanceError("Ollama fixture model revisions conflict")
        self.embedding_id = embedding_id
        self.embedding_dimensions = dimensions
        self.models = {normalized_model_id: normalized_model_digest, embedding_id: embedding_digest}
        start = secrets.randbelow(MAX_SCRIPTED_PORT - MIN_SCRIPTED_PORT + 1)
        for offset in range(PORT_BIND_ATTEMPTS):
            port = MIN_SCRIPTED_PORT + (
                (start + offset) % (MAX_SCRIPTED_PORT - MIN_SCRIPTED_PORT + 1)
            )
            try:
                super().__init__(("127.0.0.1", port), _OllamaHandler)
            except OSError as exc:
                if exc.errno in {errno.EADDRINUSE, errno.EADDRNOTAVAIL}:
                    continue
                raise
            break
        else:
            raise WebShellAcceptanceError("Ollama fixture listener is unavailable")
        self.model_id = normalized_model_id
        self.semantic_turns = semantic_turns
        self.lock = threading.Lock()
        self.scenarios: deque[_ScenarioState] = deque()
        self.by_name: dict[str, _ScenarioState] = {}
        self.completed_names: list[str] = []
        self.generate_request_count = 0
        self.tags_request_count = 0
        self.show_request_count = 0
        self.client_disconnect_count = 0
        self.invalid_request_count = 0
        self.unexpected_generate_count = 0

    def enqueue(self, scenario: StreamScenario | SemanticScenario) -> _ScenarioState:
        with self.lock:
            queued_count = len(self.by_name) if self.semantic_turns else len(self.scenarios)
            if (
                queued_count >= MAX_SCENARIOS
                or scenario.name in self.by_name
                or isinstance(scenario, SemanticScenario) != self.semantic_turns
            ):
                raise WebShellAcceptanceError("Ollama scenario inventory is invalid")
            state = _ScenarioState(scenario)
            if isinstance(scenario, StreamScenario):
                self.scenarios.append(state)
            elif any(s.scenario.goal == scenario.goal for s in self.by_name.values()):
                raise WebShellAcceptanceError("duplicate semantic fixture goal")
            self.by_name[scenario.name] = state
            return state

    def context_length(self, model: str) -> int:
        if self.semantic_turns and model == self.model_id:
            return SEMANTIC_CONTEXT_LENGTH
        return SCRIPTED_CONTEXT_LENGTH

    def claim_semantic_role(self, request: dict) -> tuple[_ScenarioState, str] | None:
        role = semantic_request_role(request, self.model_id)
        if role is None:
            return None
        with self.lock:
            self.generate_request_count += 1
            prompt = request["prompt"]
            if role == "agent":
                # Previous completed turns can contain another fixture goal.
                prompt = prompt.split(CURRENT_GOAL_MARKER, 1)[1]
            matches = [state for state in self.by_name.values() if state.scenario.goal in prompt]
            if len(matches) != 1 or role in matches[0].claimed_roles:
                return None
            state = matches[0]
            state.claimed_roles.add(role)
            state.started.set()
            return state, role

    def delivered_semantic_role(self, state: _ScenarioState, role: str) -> None:
        with self.lock:
            state.delivered_roles.add(role)
            if state.delivered_roles == {"agent", "memory"}:
                self.completed_names.append(state.scenario.name)
                state.completed.set()

    def take_scenario(self) -> _ScenarioState | None:
        with self.lock:
            self.generate_request_count += 1
            if not self.scenarios:
                self.unexpected_generate_count += 1
                return None
            return self.scenarios.popleft()

    def complete(self, state: _ScenarioState) -> None:
        with self.lock:
            self.completed_names.append(state.scenario.name)
        state.completed.set()

    def release_all(self) -> None:
        with self.lock:
            states = tuple(self.by_name.values())
        for state in states:
            state.release.set()


class _OllamaHandler(BaseHTTPRequestHandler):
    server: _OllamaServer

    def do_GET(self) -> None:  # noqa: N802
        if (
            self.headers.get("Content-Length") not in {None, "0"}
            or self.headers.get("Transfer-Encoding") is not None
        ):
            self._reject()
            return
        if self.path == "/api/ps":
            self._json({"models": []})
            return
        if self.path != "/api/tags":
            self._reject()
            return
        with self.server.lock:
            self.server.tags_request_count += 1
        self._json(
            {
                "models": [
                    {"name": name, "model": name, "digest": digest}
                    for name, digest in self.server.models.items()
                ]
            }
        )

    def do_POST(self) -> None:  # noqa: N802
        request = self._request_json()
        if request is None:
            return
        if self.path == "/api/show":
            model = request.get("model")
            if (
                set(request) != {"model"}
                or type(model) is not str
                or model not in self.server.models
            ):
                self._reject()
                return
            with self.server.lock:
                self.server.show_request_count += 1
            capabilities = []
            info = {
                "general.architecture": "scripted",
                "scripted.context_length": self.server.context_length(model),
            }
            if model == self.server.model_id:
                capabilities.append("completion")
            if model == self.server.embedding_id:
                capabilities.append("embedding")
                info["scripted.embedding_length"] = self.server.embedding_dimensions
            self._json({"capabilities": capabilities, "model_info": info})
            return
        if self.path == "/api/embed":
            self._embed(request)
            return
        if self.path == "/api/generate" and self.server.semantic_turns:
            selection = self.server.claim_semantic_role(request)
            if selection is None:
                self._reject()
                return
            state, role = selection
            try:
                self._json(semantic_model_response(self.server.model_id, state.scenario, role))
            except OSError:
                with self.server.lock:
                    self.server.invalid_request_count += 1
                return
            self.server.delivered_semantic_role(state, role)
            return
        if self.path != "/api/generate" or not _valid_generate_request(
            request,
            model_id=self.server.model_id,
        ):
            self._reject()
            return
        state = self.server.take_scenario()
        if state is None:
            self.send_error(503)
            return
        state.started.set()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            for index, chunk in enumerate(state.scenario.chunks, start=1):
                self.wfile.write(chunk)
                self.wfile.flush()
                if state.scenario.inter_chunk_delay_seconds > 0.0:
                    time.sleep(state.scenario.inter_chunk_delay_seconds)
                if state.scenario.hold_after_chunks == index:
                    state.held.set()
                    if not state.release.wait(state.scenario.hold_timeout_seconds):
                        with self.server.lock:
                            self.server.invalid_request_count += 1
                        return
        except OSError:
            if not state.scenario.client_disconnect_allowed:
                with self.server.lock:
                    self.server.invalid_request_count += 1
            else:
                with self.server.lock:
                    self.server.client_disconnect_count += 1
        finally:
            self.server.complete(state)

    def _embed(self, request: dict[str, object]) -> None:
        inputs = request.get("input")
        limit = self.server.context_length(self.server.embedding_id)
        if (
            set(request) != {"model", "input", "truncate", "options"}
            or request["model"] != self.server.embedding_id
            or request["truncate"] is not False
            or request["options"] != {"num_ctx": limit}
            or type(inputs) is not list
            or not 1 <= len(inputs) <= MODEL_EMBED_MAX_INPUT_COUNT
            or any(
                type(text) is not str or not text or len(text.encode("utf-8")) > limit
                for text in inputs
            )
        ):
            self._reject()
            return
        vectors = []
        for text in inputs:
            # A deterministic unit vector exercises the provider's real packing
            # contract without retaining any text or consuming a chat scenario.
            vector = [0] * self.server.embedding_dimensions
            coordinate = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:4], "big")
            vector[coordinate % len(vector)] = 1
            vectors.append(vector)
        self._json({"model": self.server.embedding_id, "embeddings": vectors})

    def _request_json(self) -> dict[str, object] | None:
        lengths = self.headers.get_all("Content-Length") or []
        raw_length = lengths[0] if len(lengths) == 1 else None
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0]
        try:
            length = int(raw_length or "")
        except ValueError:
            self._reject()
            return None
        if (
            len(lengths) != 1
            or content_type != "application/json"
            or not 1 <= length <= MAX_REQUEST_BYTES
            or self.headers.get("Transfer-Encoding") is not None
        ):
            self._reject()
            return None
        try:
            value = json.loads(
                self.rfile.read(length),
                object_pairs_hook=_unique_object,
                parse_constant=_reject_number,
            )
        except RecursionError, UnicodeDecodeError, ValueError, json.JSONDecodeError:
            self._reject()
            return None
        if type(value) is not dict:
            self._reject()
            return None
        return value

    def _json(self, value: object) -> None:
        body = canonical_json_bytes(value)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _reject(self) -> None:
        with self.server.lock:
            self.server.invalid_request_count += 1
        self.send_error(400)

    def log_message(self, _format: str, *_arguments: object) -> None:
        return


@dataclass(slots=True, repr=False)
class ScriptedOllama:
    _server: _OllamaServer = field(repr=False)
    _thread: threading.Thread = field(repr=False)
    _closed: bool = False

    @property
    def embedding_model_id(self) -> str:
        """Return the embedding identity verified against the selected lock."""
        return self._server.embedding_id

    @property
    def base_url(self) -> str:
        port = self._server.server_port
        if type(port) is not int or not MIN_SCRIPTED_PORT <= port <= MAX_SCRIPTED_PORT:
            raise WebShellAcceptanceError("Ollama fixture listener is invalid")
        return f"http://127.0.0.1:{port}"

    def enqueue(self, scenario: StreamScenario | SemanticScenario) -> None:
        self._require_open()
        self._server.enqueue(scenario)

    def wait_started(self, name: str) -> None:
        self._wait(name, "started")

    def wait_held(self, name: str) -> None:
        self._wait(name, "held")

    def wait_completed(self, name: str) -> None:
        self._wait(name, "completed")

    def release(self, name: str) -> None:
        self._require_open()
        self._state(name).release.set()

    def request_count(self) -> int:
        self._require_open()
        with self._server.lock:
            return self._server.generate_request_count

    def metadata_request_counts(self) -> tuple[int, int]:
        self._require_open()
        with self._server.lock:
            return self._server.tags_request_count, self._server.show_request_count

    def observation(self) -> OllamaObservation:
        self._require_open()
        with self._server.lock:
            if (
                self._server.invalid_request_count != 0
                or self._server.unexpected_generate_count != 0
                or self._server.scenarios
                or len(self._server.completed_names) != len(self._server.by_name)
            ):
                raise WebShellAcceptanceError("Ollama fixture did not complete exactly")
            record = tuple(self._server.completed_names)
            return OllamaObservation(
                generate_request_count=self._server.generate_request_count,
                tags_request_count=self._server.tags_request_count,
                show_request_count=self._server.show_request_count,
                completed_scenario_count=len(record),
                client_disconnect_count=self._server.client_disconnect_count,
                scenario_record_sha256=sha256_digest(canonical_json_bytes(list(record))),
            )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        failure: BaseException | None = None
        self._server.release_all()
        try:
            self._server.shutdown()
        except BaseException as exc:
            failure = exc
        try:
            self._server.server_close()
        except BaseException as exc:
            if failure is None:
                failure = exc
        self._thread.join(SHUTDOWN_SECONDS)
        if self._thread.is_alive():
            raise WebShellAcceptanceError("Ollama fixture survived cleanup")
        if failure is not None:
            if not isinstance(failure, Exception):
                raise failure
            raise WebShellAcceptanceError("Ollama fixture cleanup failed") from None

    def _wait(self, name: str, event_name: str) -> None:
        self._require_open()
        state = self._state(name)
        events = {
            "started": state.started,
            "held": state.held,
            "completed": state.completed,
        }
        event = events.get(event_name)
        if event is None or not event.wait(SCENARIO_WAIT_SECONDS):
            raise WebShellAcceptanceError("Ollama fixture scenario timed out")

    def _state(self, name: str) -> _ScenarioState:
        with self._server.lock:
            state = self._server.by_name.get(name)
        if state is None:
            raise WebShellAcceptanceError("Ollama fixture scenario is unavailable")
        return state

    def _require_open(self) -> None:
        if self._closed or not self._thread.is_alive():
            raise WebShellAcceptanceError("Ollama fixture is closed")

    def __repr__(self) -> str:
        return "ScriptedOllama(listener=<private>)"


@contextmanager
def scripted_ollama(
    *,
    model_id: str,
    model_digest: str,
    model_lock: Mapping[str, object] | None = None,
    semantic_turns: bool = False,
) -> Iterator[ScriptedOllama]:
    server = _OllamaServer(
        model_id=model_id,
        model_digest=model_digest,
        model_lock=model_lock,
        semantic_turns=semantic_turns,
    )
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        name="branespace-live-activity-ollama",
    )
    peer = ScriptedOllama(server, thread)
    try:
        thread.start()
    except BaseException:
        server.server_close()
        raise
    try:
        yield peer
    except BaseException:
        with suppress(BaseException):
            peer.close()
        raise
    else:
        peer.close()


def happy_scenario(*, model_id: str, name: str = "happy") -> StreamScenario:
    return StreamScenario(
        name=name,
        chunks=(
            _delta(model_id, "A genuine streamed "),
            _delta(model_id, "response."),
            _terminal(model_id),
        ),
        hold_after_chunks=1,
    )


def eviction_scenario(
    *,
    model_id: str,
    name: str = "eviction",
    delta_count: int = 520,
) -> StreamScenario:
    if not 513 <= delta_count <= 640:
        raise ValueError("live-activity eviction count is invalid")
    return StreamScenario(
        name=name,
        chunks=tuple(_delta(model_id, "x") for _ in range(delta_count)) + (_terminal(model_id),),
        hold_after_chunks=delta_count,
        inter_chunk_delay_seconds=0.005,
        hold_timeout_seconds=EVICTION_RELOAD_HOLD_SECONDS,
    )


def malformed_scenario(name: str = "malformed") -> StreamScenario:
    return StreamScenario(name=name, chunks=(b"{not-json}\n",))


def truncated_scenario(*, model_id: str, name: str = "truncated") -> StreamScenario:
    return StreamScenario(
        name=name,
        chunks=(_delta(model_id, "provisional only"),),
        hold_after_chunks=1,
    )


def held_terminal_scenario(*, model_id: str, name: str) -> StreamScenario:
    return StreamScenario(
        name=name,
        chunks=(_delta(model_id, "provisional only"), _terminal(model_id)),
        hold_after_chunks=1,
        client_disconnect_allowed=True,
    )


def _delta(model_id: str, text: str) -> bytes:
    return (
        canonical_json_bytes({"model": _model_id(model_id), "response": text, "done": False})
        + b"\n"
    )


def _terminal(model_id: str) -> bytes:
    return (
        canonical_json_bytes(
            {
                "model": _model_id(model_id),
                "response": "",
                "done": True,
                "done_reason": "stop",
            }
        )
        + b"\n"
    )


def _valid_generate_request(value: dict[str, object], *, model_id: str) -> bool:
    prompt = value.get("prompt")
    options = value.get("options")
    return (
        value.get("model") == model_id
        and type(prompt) is str
        and 0 < len(prompt.encode("utf-8")) <= 512 * 1024
        and value.get("stream") is True
        and value.get("think", False) is False
        and generation_keys(value) <= {"model", "prompt", "stream", "think", "options"}
        and (
            options is None
            or (
                type(options) is dict
                and set(options) <= {"num_ctx", "num_predict", "temperature", "top_p"}
                and (
                    "num_ctx" not in options
                    or type(options["num_ctx"]) is int
                    and options["num_ctx"] == SCRIPTED_CONTEXT_LENGTH
                )
            )
        )
    )


def _unique_object(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_number(_value: str) -> object:
    raise ValueError("invalid JSON number")


def locked_inference_coordinate(
    lock: Mapping[str, object], label: str, *, nonzero: bool = False
) -> tuple[str, str]:
    models = lock.get("models")
    inference = models.get("inference") if type(models) is dict else None
    if type(inference) is not dict:
        raise WebShellAcceptanceError(f"{label} locked inference model is unavailable")
    model_id = inference.get("model_id")
    digest = inference.get("manifest_sha256")
    if (
        type(model_id) is not str
        or not model_id
        or model_id != model_id.strip()
        or len(model_id.encode("utf-8")) > 255
        or not valid_digest(digest, nonzero=nonzero)
    ):
        raise WebShellAcceptanceError(f"{label} locked inference model is invalid")
    return model_id, digest[7:]


def _model_id(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or len(value.encode("utf-8")) > 255
        or any(ord(character) < 0x20 for character in value)
    ):
        raise ValueError("Ollama fixture model id is invalid")
    return value


def _model_digest(value: object) -> str:
    if (
        type(value) is not str
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ValueError("Ollama fixture model digest is invalid")
    return value


__all__ = (
    "OllamaObservation",
    "ScriptedOllama",
    "StreamScenario",
    "eviction_scenario",
    "happy_scenario",
    "held_terminal_scenario",
    "locked_inference_coordinate",
    "malformed_scenario",
    "scripted_ollama",
    "truncated_scenario",
)
