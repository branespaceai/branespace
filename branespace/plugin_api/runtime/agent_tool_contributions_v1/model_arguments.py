"""Small lexical normalizer: preserve values, reject guesses and ambiguity."""

from __future__ import annotations

import json
import re

__all__ = ("ToolArgumentsJSONError", "normalize_tool_arguments_json")

_MAX_BYTES = 2 * 1024 * 1024
_MAX_DEPTH = 64
_MAX_NODES = 65536
_WHITESPACE = " \t\r\n"
_IDENTIFIER = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")


class ToolArgumentsJSONError(ValueError):
    """No complete unambiguous object within the requested bound; contains no input."""

    def __init__(self) -> None:
        super().__init__("tool arguments require a complete unambiguous JSON object")


class _Parser:
    def __init__(self, source: str) -> None:
        self.source = source
        self.position = 0
        self.nodes = 0
        self.parts: list[str] = []

    def peek(self) -> str:
        return self.source[self.position : self.position + 1]

    def spaces(self) -> None:
        start = self.position
        while self.peek() and self.peek() in _WHITESPACE:
            self.position += 1
        self.parts.append(self.source[start : self.position])

    def token(self, text: str) -> None:
        if not self.source.startswith(text, self.position):
            raise ToolArgumentsJSONError()
        self.parts.append(text)
        self.position += len(text)

    def node(self) -> None:
        self.nodes += 1
        if self.nodes > _MAX_NODES:
            raise ToolArgumentsJSONError()

    def string(self) -> str:
        start = self.position
        self.position += 1
        while self.position < len(self.source):
            char = self.peek()
            self.position += 1
            if char == "\\":
                self.position += 1
            elif char == '"':
                token = self.source[start : self.position]
                value = json.loads(token)
                value.encode("utf-8", errors="strict")
                self.parts.append(token)
                return value
        raise ToolArgumentsJSONError()

    def key(self) -> str:
        self.node()
        if self.peek() == '"':
            return self.string()
        match = _IDENTIFIER.match(self.source, self.position)
        if match is None:
            raise ToolArgumentsJSONError()
        self.position = match.end()
        key = match.group()
        self.parts.append(json.dumps(key))
        return key

    def value(self, depth: int) -> None:
        self.node()
        if depth > _MAX_DEPTH:
            raise ToolArgumentsJSONError()
        char = self.peek()
        if char == "{":
            self.container(depth, is_object=True)
        elif char == "[":
            self.container(depth, is_object=False)
        elif char == '"':
            self.string()
        elif char and char in "-0123456789":
            match = _NUMBER.match(self.source, self.position)
            if match is None:
                raise ToolArgumentsJSONError()
            self.parts.append(match.group())
            self.position = match.end()
        elif char == "t":
            self.token("true")
        elif char == "f":
            self.token("false")
        elif char == "n":
            self.token("null")
        else:
            raise ToolArgumentsJSONError()

    def container(self, depth: int, *, is_object: bool) -> None:
        closing = "}" if is_object else "]"
        self.token("{" if is_object else "[")
        self.spaces()
        keys: set[str] = set()
        if self.peek() == closing:
            self.token(closing)
            return
        while True:
            if is_object:
                key = self.key()
                if key in keys:
                    raise ToolArgumentsJSONError()
                keys.add(key)
                self.spaces()
                self.token(":")
                self.spaces()
            self.value(depth + 1)
            self.spaces()
            if self.peek() == closing:
                self.token(closing)
                return
            # A comma followed by an existing closing delimiter is formatting;
            # an absent delimiter or value is not evidence of what was intended.
            self.token(",")
            comma_index = len(self.parts) - 1
            self.spaces()
            if self.peek() == closing:
                self.parts[comma_index] = ""
                self.token(closing)
                return

    def object_json(self) -> str:
        self.spaces()
        if self.peek() != "{":
            raise ToolArgumentsJSONError()
        self.value(0)
        self.spaces()
        if self.position != len(self.source):
            raise ToolArgumentsJSONError()
        return "".join(self.parts)


def normalize_tool_arguments_json(raw: str, *, max_bytes: int) -> str:
    """Normalize identifier keys, trailing commas and one enclosing JSON fence.

    Only one complete object is accepted. Values, numeric/string lexemes, key
    order and internal whitespace are preserved. Duplicate keys, concatenated
    documents, truncation, comments, non-JSON literals (NaN/Infinity) and fabricated
    delimiters are rejected. Numbers stay textual, without binary floating-point
    conversion or schema admission. Size is checked before and after recovery; depth and node count
    have fixed ceilings. No content appears in exceptions or logs.
    """
    try:
        if (
            type(raw) is not str
            or type(max_bytes) is not int
            or not 0 < max_bytes <= _MAX_BYTES
            or len(raw) > max_bytes
            or len(raw.encode("utf-8", errors="strict")) > max_bytes
        ):
            raise ToolArgumentsJSONError()
        source = raw.strip(_WHITESPACE)
        if source.startswith("```"):
            prefix, separator, body = source.partition("\n")
            if not separator or prefix.rstrip("\r") not in ("```", "```json"):
                raise ToolArgumentsJSONError()
            if not body.endswith("\n```"):
                raise ToolArgumentsJSONError()
            source = body[:-4]
        result = _Parser(source).object_json()
        if len(result.encode("utf-8", errors="strict")) > max_bytes:
            raise ToolArgumentsJSONError()
        return result
    except ValueError, TypeError, UnicodeError, RecursionError:
        raise ToolArgumentsJSONError() from None
