"""Bounded Responses SSE parsing and immediate activity batch release."""

from __future__ import annotations

import json
from collections.abc import Mapping

from branespace_openai_http_transport import HTTP_MAX_RESPONSE_BYTES as OPENAI_MAX_RESPONSE_BYTES

from .discovery import OpenAIProviderRuntimeError

_OPENAI_MAX_STREAM_EVENT_BYTES = 1024 * 1024
_ACTIVITY_TEXT_DELTA_BYTES = 8 * 1024


class _OpenAIResponsesStreamParser:
    __slots__ = (
        "_buffer",
        "_context",
        "_emit_text_deltas",
        "_max_event_bytes",
        "_response",
        "_pending_text",
        "_pending_text_bytes",
    )

    def __init__(
        self,
        context,
        *,
        max_event_bytes: int = _OPENAI_MAX_STREAM_EVENT_BYTES,
        emit_text_deltas: bool = True,
    ) -> None:
        if (
            type(max_event_bytes) is not int
            or not 1 <= max_event_bytes <= OPENAI_MAX_RESPONSE_BYTES
        ):
            raise OpenAIProviderRuntimeError("invalid provider event stream limit")
        if type(emit_text_deltas) is not bool:
            raise OpenAIProviderRuntimeError("invalid provider event stream activity mode")
        self._buffer = bytearray()
        self._context = context
        self._emit_text_deltas = emit_text_deltas
        self._max_event_bytes = max_event_bytes
        self._response: Mapping[str, object] | None = None
        self._pending_text: list[str] = []
        self._pending_text_bytes = 0

    def feed(self, chunk: bytes) -> None:
        if type(chunk) is not bytes or not chunk:
            raise OpenAIProviderRuntimeError("provider returned invalid event stream")
        self._buffer.extend(chunk)
        try:
            self._consume_events()
        finally:
            # Never wait for another network chunk to show received text. Each
            # release still passes through Core's current authority/secret checks.
            self._flush_text()

    def _consume_events(self) -> None:
        while True:
            extracted = _extract_sse_event(self._buffer)
            if extracted is None:
                pending_delimiter_bytes = _pending_sse_delimiter_prefix_bytes(self._buffer)
                if len(self._buffer) - pending_delimiter_bytes > self._max_event_bytes:
                    raise OpenAIProviderRuntimeError("provider returned invalid event stream")
                return
            if len(extracted) > self._max_event_bytes:
                raise OpenAIProviderRuntimeError("provider returned invalid event stream")
            event = _decode_sse_event(extracted)
            if event is None:
                continue
            if self._response is not None:
                raise OpenAIProviderRuntimeError("provider returned invalid event stream")
            event_type = event.get("type")
            if event_type != "response.output_text.delta":
                self._flush_text()
            if event_type == "response.output_text.delta":
                delta = event.get("delta")
                if type(delta) is not str:
                    raise OpenAIProviderRuntimeError("provider returned invalid event stream")
                if self._emit_text_deltas:
                    self._append_text(delta)
            elif event_type in ("response.completed", "response.incomplete"):
                response = event.get("response")
                if not isinstance(response, Mapping) or response.get(
                    "status"
                ) != event_type.removeprefix("response."):
                    raise OpenAIProviderRuntimeError("provider returned invalid event stream")
                self._response = dict(response)
            elif event_type in ("error", "response.failed"):
                raise OpenAIProviderRuntimeError("provider response was not successful")

    def _append_text(self, text: str) -> None:
        size = len(text.encode("utf-8"))
        if self._pending_text_bytes + size > _ACTIVITY_TEXT_DELTA_BYTES:
            self._flush_text()
        if size >= _ACTIVITY_TEXT_DELTA_BYTES:
            _emit_output_text_delta(self._context, text)
        elif text:
            self._pending_text.append(text)
            self._pending_text_bytes += size

    def _flush_text(self) -> None:
        if self._pending_text:
            text = "".join(self._pending_text)
            self._pending_text.clear()
            self._pending_text_bytes = 0
            _emit_output_text_delta(self._context, text)

    def finish(self) -> Mapping[str, object]:
        if bytes(self._buffer).strip():
            raise OpenAIProviderRuntimeError("provider returned invalid event stream")
        if self._response is None:
            raise OpenAIProviderRuntimeError("provider stream had no terminal response")
        return self._response


def _extract_sse_event(buffer: bytearray) -> bytes | None:
    separators = tuple(
        (index, separator)
        for separator in (b"\r\n\r\n", b"\n\n")
        if (index := buffer.find(separator)) >= 0
    )
    if not separators:
        return None
    index, separator = min(separators, key=lambda item: item[0])
    event = bytes(buffer[:index])
    del buffer[: index + len(separator)]
    return event


def _pending_sse_delimiter_prefix_bytes(buffer: bytearray) -> int:
    """Return trailing bytes that may complete an SSE delimiter next feed."""

    return max(
        (
            prefix_length
            for separator in (b"\r\n\r\n", b"\n\n")
            for prefix_length in range(1, len(separator))
            if buffer.endswith(separator[:prefix_length])
        ),
        default=0,
    )


def _decode_sse_event(raw_event: bytes) -> Mapping[str, object] | None:
    data_lines: list[bytes] = []
    for raw_line in raw_event.splitlines():
        if raw_line.startswith(b"data:"):
            data_lines.append(raw_line[5:].lstrip(b" "))
    if not data_lines:
        return None
    raw_data = b"\n".join(data_lines)
    if raw_data == b"[DONE]":
        return None
    try:
        decoded = json.loads(raw_data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OpenAIProviderRuntimeError("provider returned invalid event stream") from exc
    if not isinstance(decoded, Mapping):
        raise OpenAIProviderRuntimeError("provider returned invalid event stream")
    return decoded


def _emit_output_text_delta(context, text: str) -> None:
    remaining = text
    while remaining:
        encoded = remaining.encode("utf-8")
        if len(encoded) <= _ACTIVITY_TEXT_DELTA_BYTES:
            piece = remaining
            remaining = ""
        else:
            raw_piece = encoded[:_ACTIVITY_TEXT_DELTA_BYTES]
            piece = raw_piece.decode("utf-8", errors="ignore")
            if not piece:
                raise OpenAIProviderRuntimeError("provider returned invalid event stream")
            remaining = remaining[len(piece) :]
        context.emit_activity("output_text_delta", {"text": piece})
