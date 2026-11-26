"""Exact loopback launch URLs and one-use handoff value validation."""

from __future__ import annotations

import hmac
from urllib.parse import urlsplit
from uuid import RFC_4122, UUID

from branespace.app.services.governance.local_access.shell_authority_handoff import (
    ShellAuthorityHandoffValidationError,
    require_url_safe_handoff_code,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterBootstrap,
    WebShellPresenterValidationError,
)

SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR = (
    "shell_url must be an http or https URL with a network location."
)


SHELL_AUTHORITY_HANDOFF_CODE_ERROR = "handoff_code must be a non-empty URL-safe unpadded string."


SHELL_AUTHORITY_HANDOFF_LOOPBACK_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "::1"})


WEB_SHELL_PRESENTER_HANDOFF_CODE_ERROR = (
    "presenter_handoff_code must be canonical 32-byte base64url."
)


class ShellAuthorityHandoffLaunchUrlError(ValueError):
    pass


class ShellAuthorityHandoffCodeError(ValueError):
    pass


def shell_authority_handoff_launch_url(
    *,
    shell_url: str,
    handoff_code: str,
    presenter_handoff_code: str | None = None,
) -> str:
    _require_valid_shell_authority_handoff_shell_url(shell_url)
    validated_handoff_code = _require_valid_shell_authority_handoff_code(handoff_code)
    base_without_fragment = shell_url.partition("#")[0]
    fragment = f"branespace_handoff={validated_handoff_code}"
    if presenter_handoff_code is not None:
        exact_presenter_code = _require_valid_web_shell_presenter_handoff_code(
            presenter_handoff_code
        )
        if hmac.compare_digest(validated_handoff_code, exact_presenter_code):
            raise ShellAuthorityHandoffCodeError(WEB_SHELL_PRESENTER_HANDOFF_CODE_ERROR)
        fragment = f"{fragment}&branespace_presenter_handoff={exact_presenter_code}"
    return f"{base_without_fragment}#{fragment}"


def shell_origin_from_launch_url(shell_url: str) -> str:
    _require_valid_shell_authority_handoff_shell_url(shell_url)
    parts = urlsplit(shell_url)
    hostname = parts.hostname
    port = parts.port
    assert hostname is not None
    assert port is not None
    serialized_host = f"[{hostname}]" if hostname == "::1" else hostname
    return f"{parts.scheme.lower()}://{serialized_host}:{port}"


def _require_valid_shell_authority_handoff_code(handoff_code: str) -> str:
    if (
        not isinstance(handoff_code, str)
        or not handoff_code
        or handoff_code != handoff_code.strip()
        or any(character.isspace() for character in handoff_code)
        or _contains_c0_or_del_control_character(handoff_code)
        or "\\" in handoff_code
    ):
        raise ShellAuthorityHandoffCodeError(SHELL_AUTHORITY_HANDOFF_CODE_ERROR)
    try:
        validated_handoff_code = require_url_safe_handoff_code("handoff_code", handoff_code)
    except ShellAuthorityHandoffValidationError:
        raise ShellAuthorityHandoffCodeError(SHELL_AUTHORITY_HANDOFF_CODE_ERROR) from None
    return validated_handoff_code


def _require_valid_web_shell_presenter_handoff_code(handoff_code: str) -> str:
    try:
        return WebShellPresenterBootstrap(handoff_code=handoff_code).handoff_code
    except WebShellPresenterValidationError:
        raise ShellAuthorityHandoffCodeError(WEB_SHELL_PRESENTER_HANDOFF_CODE_ERROR) from None


def _require_valid_shell_authority_handoff_shell_url(shell_url: str) -> None:
    if (
        not isinstance(shell_url, str)
        or not shell_url
        or shell_url != shell_url.strip()
        or any(character.isspace() for character in shell_url)
        or _contains_c0_or_del_control_character(shell_url)
        or "\\" in shell_url
    ):
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    try:
        parts = urlsplit(shell_url)
        hostname = parts.hostname
        _port = parts.port
    except ValueError:
        raise ShellAuthorityHandoffLaunchUrlError(
            SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR
        ) from None
    if parts.username is not None or parts.password is not None:
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    if parts.scheme.lower() not in {"http", "https"}:
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    if not parts.netloc or not hostname:
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    if _has_explicit_empty_port(parts.netloc):
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    if _port is None or _port <= 0:
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)
    if hostname.lower() not in SHELL_AUTHORITY_HANDOFF_LOOPBACK_HOSTNAMES:
        raise ShellAuthorityHandoffLaunchUrlError(SHELL_AUTHORITY_HANDOFF_LAUNCH_URL_ERROR)


def _has_explicit_empty_port(netloc: str) -> bool:
    return netloc.rsplit("@", maxsplit=1)[-1].endswith(":")


def _contains_c0_or_del_control_character(value: str) -> bool:
    return any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)


def validate_shell_launch_identity(
    issue_initial_trusted_shell_launch, installed_runtime_installation_id, supervisor_lifetime_id
):
    if type(issue_initial_trusted_shell_launch) is not bool:
        raise ValueError("initial trusted Shell launch policy is invalid.")
    if (installed_runtime_installation_id is None) != (supervisor_lifetime_id is None):
        raise ValueError("installed runtime supervisor identity is invalid.")
    if supervisor_lifetime_id is not None:
        try:
            parsed_supervisor_lifetime_id = UUID(supervisor_lifetime_id)
        except AttributeError, TypeError, ValueError:
            raise ValueError("installed runtime supervisor identity is invalid.") from None
        if (
            str(parsed_supervisor_lifetime_id) != supervisor_lifetime_id
            or parsed_supervisor_lifetime_id.variant != RFC_4122
            or parsed_supervisor_lifetime_id.version != 4
        ):
            raise ValueError("installed runtime supervisor identity is invalid.")
