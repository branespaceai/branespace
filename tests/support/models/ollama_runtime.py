from __future__ import annotations

import json
import urllib.error
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tests.support.plugins.lifecycle import install_enable_activate_plugin

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_EMBEDDING_MODEL_ID = "qwen3-embedding:0.6b"
OLLAMA_EMBEDDING_DIMENSIONS = 1_024
DIGEST_A = "a" * 64


def activate_ollama_plugin(app_home: Path) -> None:
    install_enable_activate_plugin(app_home, OLLAMA_PLUGIN_ID)


def tag_model(model_id: str, digest: str) -> dict[str, object]:
    return {
        "name": model_id,
        "model": model_id,
        "modified_at": "2026-07-18T00:00:00Z",
        "size": 1,
        "digest": digest,
        "details": {},
    }


def show_model(
    *,
    capabilities: list[object],
    dimensions: int | None = None,
) -> dict[str, object]:
    architecture = "qwen3"
    model_info: dict[str, object] = {"general.architecture": architecture}
    if dimensions is not None:
        model_info[f"{architecture}.embedding_length"] = dimensions
    return {
        "capabilities": capabilities,
        "model_info": model_info,
        "details": {},
    }


class FakeHTTPResponse:
    def __init__(self, payload: Mapping[str, object]) -> None:
        self._body = json.dumps(payload, allow_nan=True).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        return False

    def read(self, amount: int = -1) -> bytes:
        return self._body if amount < 0 else self._body[:amount]


class RouteOllamaHTTP:
    def __init__(
        self,
        *,
        tags_response: Mapping[str, object] | None = None,
        show_responses: Mapping[str, Mapping[str, object]] | None = None,
        default_show_response: Mapping[str, object] | None = None,
        embed_response: Mapping[str, object] | None = None,
        maximum_show_calls: int | None = None,
    ) -> None:
        self.tags_response = tags_response or {"models": []}
        self.show_responses = dict(show_responses or {})
        self.default_show_response = default_show_response
        self.embed_response = embed_response
        self.maximum_show_calls = maximum_show_calls
        self.calls: list[dict[str, Any]] = []
        self._show_call_count = 0

    def open(self, request, *, timeout: int):
        body = None if request.data is None else json.loads(request.data.decode("utf-8"))
        call = {
            "url": request.full_url,
            "method": request.get_method(),
            "timeout": timeout,
            "body": body,
        }
        self.calls.append(call)
        if request.full_url.endswith("/tags"):
            if request.get_method() != "GET" or body is not None:
                raise AssertionError("/api/tags must use GET without a body")
            return FakeHTTPResponse(self.tags_response)
        if request.full_url.endswith("/show"):
            if request.get_method() != "POST" or type(body) is not dict:
                raise AssertionError("/api/show must use POST JSON")
            self._show_call_count += 1
            if (
                self.maximum_show_calls is not None
                and self._show_call_count > self.maximum_show_calls
            ):
                raise AssertionError("Ollama catalog inspection exceeded its bound")
            model_id = body.get("model")
            if type(model_id) is not str:
                raise AssertionError("/api/show requires an exact model id")
            response = self.show_responses.get(model_id, self.default_show_response)
            if response is None:
                raise urllib.error.HTTPError(request.full_url, 404, "missing", {}, None)
            return FakeHTTPResponse(response)
        if request.full_url.endswith("/embed"):
            if request.get_method() != "POST" or type(body) is not dict:
                raise AssertionError("/api/embed must use POST JSON")
            if self.embed_response is None:
                raise AssertionError("unexpected /api/embed call")
            return FakeHTTPResponse(self.embed_response)
        raise AssertionError(f"unexpected Ollama endpoint: {request.full_url}")
