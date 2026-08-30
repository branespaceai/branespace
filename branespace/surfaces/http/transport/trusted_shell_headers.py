from __future__ import annotations

from typing import NoReturn
from urllib.parse import urlsplit
from uuid import RFC_4122, UUID

from fastapi import HTTPException

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def require_shell_origin(
    value: list[str] | None,
    *,
    required: bool,
) -> str | None:
    if value is None and not required:
        return None
    if type(value) is not list or len(value) != 1 or type(value[0]) is not str:
        _raise_http_error(401, "Exactly one trusted Web Shell Origin header is required.")
    candidate = value[0]
    try:
        parsed = urlsplit(candidate)
        hostname = parsed.hostname
        port = parsed.port
        encoded = candidate.encode("utf-8")
    except UnicodeEncodeError, ValueError:
        _raise_http_error(401, "Exactly one trusted Web Shell Origin header is required.")
    serialized_host = f"[{hostname}]" if hostname == "::1" else hostname
    if (
        not candidate
        or len(encoded) > 255
        or candidate != candidate.strip()
        or any(character.isspace() for character in candidate)
        or "\x00" in candidate
        or parsed.scheme not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
        or hostname not in _LOOPBACK_HOSTS
        or port is None
        or not 1 <= port <= 65_535
        or parsed.path
        or parsed.query
        or parsed.fragment
        or candidate != f"{parsed.scheme}://{serialized_host}:{port}"
    ):
        _raise_http_error(401, "Exactly one trusted Web Shell Origin header is required.")
    return candidate


def require_exact_presenter_session_id(value: list[str] | None) -> str:
    if type(value) is not list or len(value) != 1 or type(value[0]) is not str:
        _raise_http_error(
            422,
            "Exactly one Branespace-Presenter-Session-Id header is required.",
        )
    candidate = value[0]
    try:
        parsed = UUID(candidate)
    except ValueError:
        _raise_http_error(422, "presenter_session_id must be a canonical UUID.")
    if parsed.variant != RFC_4122 or str(parsed) != candidate:
        _raise_http_error(422, "presenter_session_id must be a canonical UUID.")
    return candidate


def _raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=_NO_STORE_HEADERS,
    )


__all__ = ("require_exact_presenter_session_id", "require_shell_origin")
