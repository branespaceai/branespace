"""Private, bounded MCP 2026-07-28 translation. No network or authority here."""

from __future__ import annotations

import base64
import json
import math
from collections.abc import Iterable, Mapping
from uuid import uuid4

from branespace.plugin_api.contracts.agent_tools_v1 import AgentToolArgumentsSchema
from branespace.plugin_api.contracts.mcp_catalog_read_v1 import McpCatalogReadResponse
from branespace.plugin_api.contracts.mcp_tool_invoke_v1 import McpToolInvokeResponse

PROTOCOL_VERSION = "2026-07-28"
MAX_WIRE_BYTES = 1_048_576
MAX_NOTIFICATIONS = 32


class WireInvalid(ValueError):
    def __init__(self):
        super().__init__("mcp_response_invalid")


class CatalogChanged(WireInvalid):
    pass


class RemoteError:
    """A correlated remote error, with no raw message or no-effect claim."""

    __slots__ = ()


def header_name(value: str) -> str:
    raw = value.encode("utf-8", "strict")
    if not raw or len(raw) > 255:
        raise WireInvalid
    if (
        any(byte not in range(32, 127) for byte in raw)
        or value != value.strip(" \t")
        or (value.startswith("=?base64?") and value.endswith("?="))
    ):
        return "=?base64?" + base64.b64encode(raw).decode("ascii") + "?="
    return value


def request_message(method: str, params: Mapping) -> tuple[str, bytes, dict[str, str]]:
    if method not in {"tools/list", "tools/call"}:
        raise WireInvalid
    expected = {"name", "arguments"} if method == "tools/call" else set(params) & {"cursor"}
    if set(params) != expected:
        raise WireInvalid
    request_id = str(uuid4())
    body = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": dict(params)
        | {
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
                "io.modelcontextprotocol/clientInfo": {"name": "branespace", "version": "0.1.0"},
                "io.modelcontextprotocol/clientCapabilities": {},
            }
        },
    }
    headers = {"MCP-Protocol-Version": PROTOCOL_VERSION, "Mcp-Method": method}
    if method == "tools/call":
        headers["Mcp-Name"] = header_name(params["name"])
    encoded = json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(encoded) > MAX_WIRE_BYTES:
        raise WireInvalid
    return request_id, encoded, headers


def parse_json(raw: bytes):
    """Bound work before decoding; wire annotations may contain finite decimals."""
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_WIRE_BYTES:
        raise WireInvalid
    try:
        source = raw.decode("utf-8", "strict")
        _preflight(source)

        def pairs(items):
            result = {}
            for key, value in items:
                key.encode("utf-8", "strict")
                if key in result:
                    raise WireInvalid
                result[key] = value
            return result

        def integer(text):
            if text == "-0" or len(text) > 20 or not -(2**63) <= int(text) < 2**63:
                raise WireInvalid
            return int(text)

        def decimal(text):
            number = float(text)
            if not math.isfinite(number):
                raise WireInvalid
            return number

        def invalid(_):
            raise WireInvalid

        value = json.loads(
            source,
            object_pairs_hook=pairs,
            parse_int=integer,
            parse_float=decimal,
            parse_constant=invalid,
        )

        def visit(item):
            if isinstance(item, str):
                item.encode("utf-8", "strict")
            elif type(item) is dict:
                for child in item.values():
                    visit(child)
            elif type(item) is list:
                if len(item) > 256:
                    raise WireInvalid
                for child in item:
                    visit(child)

        visit(value)
        return value
    except ValueError, TypeError, OverflowError, RecursionError:
        raise WireInvalid from None


def _preflight(source):
    index, depth, nodes = 0, 0, 0
    while index < len(source):
        char = source[index]
        if char in " \t\r\n,:":
            index += 1
            continue
        if char == '"':
            index += 1
            while index < len(source) and source[index] != '"':
                index += 2 if source[index] == "\\" else 1
            index += 1
            nodes += 1
        elif char in "{[":
            depth += 1
            nodes += 1
            index += 1
        elif char in "}]":
            depth -= 1
            index += 1
        else:
            nodes += 1
            index += 1
            while index < len(source) and source[index] not in ' \t\r\n,:[{]}"':
                index += 1
        if nodes > 4096 or not 0 <= depth <= 32:
            raise WireInvalid
    if depth != 0:
        raise WireInvalid


def _correlate(message, request_id):
    if type(message) is not dict or message.get("jsonrpc") != "2.0":
        raise WireInvalid
    if "method" in message:
        if set(message) - {"jsonrpc", "method", "params"}:
            raise WireInvalid
        if message["method"] == "notifications/tools/list_changed":
            raise CatalogChanged
        if message["method"] not in {"notifications/progress", "notifications/message"}:
            raise WireInvalid
        if "params" in message and type(message["params"]) is not dict:
            raise WireInvalid
        return None
    if type(message.get("id")) is not str or message["id"] != request_id:
        raise WireInvalid
    if set(message) == {"jsonrpc", "id", "error"}:
        error = message["error"]
        if (
            type(error) is not dict
            or set(error) - {"code", "message", "data"}
            or type(error.get("code")) is not int
            or type(error.get("message")) is not str
        ):
            raise WireInvalid
        return RemoteError()
    if set(message) != {"jsonrpc", "id", "result"} or type(message["result"]) is not dict:
        raise WireInvalid
    result = message["result"]
    # The revision requires treating absent resultType as complete for compatibility.
    # MRTR and unknown extensions are unavailable; no input-response replay exists.
    if result.get("resultType", "complete") != "complete":
        raise WireInvalid
    return result


def read_response(chunks: Iterable[bytes], content_type: str, request_id: str):
    total = 0

    def bounded():
        nonlocal total
        for chunk in chunks:
            if type(chunk) is not bytes:
                raise WireInvalid
            total += len(chunk)
            if total > MAX_WIRE_BYTES:
                raise WireInvalid
            yield chunk

    if content_type == "application/json":
        result = _correlate(parse_json(b"".join(bounded())), request_id)
        if result is None:
            raise WireInvalid
        return result
    if content_type != "text/event-stream":
        raise WireInvalid
    data, notifications = [], 0
    event = ""
    for line_count, line in enumerate(_sse_lines(bounded()), 1):
        if line_count > 4096:
            raise WireInvalid
        if not line:
            if data:
                if event not in {"", "message"}:
                    raise WireInvalid
                result = _correlate(parse_json(b"\n".join(data)), request_id)
                if result is not None:
                    return result
                notifications += 1
                if notifications > MAX_NOTIFICATIONS:
                    raise WireInvalid
            data, event = [], ""
        elif line.startswith(b":"):
            continue
        else:
            field, separator, value = line.partition(b":")
            if separator and value.startswith(b" "):
                value = value[1:]
            if field == b"data":
                data.append(value)
            elif field == b"event":
                event = value.decode("utf-8", "strict")
            # id/retry/unknown fields never create resumption or another request.
    raise WireInvalid


def _sse_lines(chunks):
    pending = bytearray()
    first = True
    scanned = 0
    for chunk in chunks:
        pending.extend(chunk)
        if first:
            if len(pending) < 3:
                continue
            if pending.startswith(b"\xef\xbb\xbf"):
                del pending[:3]
            first = False
        while pending:
            ends = (pending.find(b"\n", scanned), pending.find(b"\r", scanned))
            end = min((value for value in ends if value >= 0), default=-1)
            if end < 0:
                scanned = len(pending)
                break
            if pending[end] == 13 and end == len(pending) - 1:
                scanned = end
                break
            width = 2 if pending[end : end + 2] == b"\r\n" else 1
            yield bytes(pending[:end])
            del pending[: end + width]
            scanned = 0
    if pending:
        # A final CR is a line ending; an unterminated event is not a response.
        yield bytes(pending[:-1] if pending[-1] == 13 else pending)


def catalog_page(result) -> tuple[list[dict], str | None]:
    if isinstance(result, RemoteError) or not isinstance(result.get("tools"), list):
        raise WireInvalid
    if len(result["tools"]) > 128:
        raise WireInvalid
    cursor = result.get("nextCursor")
    if cursor is not None and (
        type(cursor) is not str or not 1 <= len(cursor.encode("utf-8")) <= 4096
    ):
        raise WireInvalid
    definitions = []
    for tool in result["tools"]:
        if type(tool) is not dict or set(tool) - {
            "name",
            "title",
            "description",
            "inputSchema",
            "annotations",
            "icons",
            "_meta",
        }:
            raise WireInvalid
        schema = AgentToolArgumentsSchema(tool.get("inputSchema"))
        definitions.append(
            {
                "remote_tool_id": tool.get("name"),
                "public_name": tool.get("title", tool.get("name")),
                "public_description": tool.get("description", ""),
                "arguments_schema_canonical_json": schema.canonical_json,
                "arguments_schema_digest": schema.digest,
            }
        )
    # Validate all page definitions now, but never publish a prefix catalog.
    McpCatalogReadResponse.from_definitions(definitions)
    return definitions, cursor


def invocation_result(result, request):
    fields = {
        "schema_version": 1,
        "status": "failed",
        "dispatch_evidence": "remote_response_received",
        **{
            key: request[key]
            for key in ("remote_tool_id", "definition_digest", "request_commitment_digest")
        },
    }
    if isinstance(result, RemoteError):
        return McpToolInvokeResponse(fields | {"failure_code": "tool_rejected"}).payload
    if type(result.get("isError", False)) is not bool:
        raise WireInvalid
    if result.get("isError", False):
        return McpToolInvokeResponse(fields | {"failure_code": "tool_failed"}).payload
    content = result.get("content")
    if type(content) is not list or len(content) > 256:
        raise WireInvalid
    text, size = [], 0
    for item in content:
        if (
            type(item) is not dict
            or set(item) - {"type", "text", "annotations", "_meta"}
            or item.get("type") != "text"
            or type(item.get("text")) is not str
        ):
            raise WireInvalid
        size += len(item["text"].encode("utf-8")) + (1 if text else 0)
        if size > 65_536:
            raise WireInvalid
        text.append(item["text"])
    options = (
        {"result_json_value": result["structuredContent"]} if "structuredContent" in result else {}
    )
    return McpToolInvokeResponse.from_result(
        request, result_text="\n".join(text), **options
    ).payload
