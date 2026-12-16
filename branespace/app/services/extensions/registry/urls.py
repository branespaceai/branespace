from __future__ import annotations

import ipaddress
import re
from urllib.parse import SplitResult, urlencode, urlsplit, urlunsplit

from branespace.release_identity import REGISTRY_CORE_COMPATIBILITY

from .contracts import (
    REGISTRY_API_PATH,
    REGISTRY_CATALOG_DEFAULT_PAGE_SIZE,
    REGISTRY_CATALOG_MAX_PAGE_SIZE,
    REGISTRY_CATALOG_SNAPSHOT_PATH,
    REGISTRY_DISCOVERY_PATH,
    RegistryUrlValidationError,
    is_official_plugin_registry,
)

MAX_REGISTRY_URL_BYTES = 2_048
MAX_REGISTRY_QUERY_BYTES = 128
MAX_REGISTRY_PAGE = 10_000
_OUTER_ASCII_WHITESPACE = " \t\r\n\f\v"
_DNS_LABEL_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_ENDPOINT_PATH_PATTERN = re.compile(r"^/[A-Za-z0-9._~/-]*$")


def canonicalize_registry_base_url(
    value: str,
    *,
    allow_insecure_http: bool = False,
) -> str:
    if type(allow_insecure_http) is not bool:
        raise RegistryUrlValidationError("allow_insecure_http must be a boolean.")
    candidate, parts = _split_registry_url(value, field_name="registry base URL")
    if parts.path not in {"", "/"}:
        raise RegistryUrlValidationError("registry base URL must be an origin without a path.")
    if "?" in candidate or "#" in candidate:
        raise RegistryUrlValidationError("registry base URL must not contain a query or fragment.")
    origin = _canonical_origin(parts, allow_insecure_http=allow_insecure_http)
    if len(origin.encode("ascii")) > MAX_REGISTRY_URL_BYTES:
        raise RegistryUrlValidationError("registry base URL exceeds the supported limit.")
    return origin


def build_registry_discovery_url(base_url: str) -> str:
    origin = canonicalize_registry_base_url(
        base_url,
        allow_insecure_http=base_url.startswith("http://"),
    )
    return origin + REGISTRY_DISCOVERY_PATH


def normalize_registry_api_base_url(value: str, *, approved_base_url: str) -> str:
    return _normalize_exact_same_origin_endpoint(
        value,
        approved_base_url=approved_base_url,
        expected_path=REGISTRY_API_PATH,
        allow_one_trailing_slash=True,
        field_name="apiBaseUrl",
    )


def normalize_registry_catalog_snapshot_url(
    value: str,
    *,
    approved_base_url: str,
) -> str:
    return _normalize_exact_same_origin_endpoint(
        value,
        approved_base_url=approved_base_url,
        expected_path=REGISTRY_CATALOG_SNAPSHOT_PATH,
        allow_one_trailing_slash=False,
        field_name="catalogSnapshotUrl",
    )


def build_registry_catalog_url(
    api_base_url: str,
    *,
    q: str | None = None,
    page: int = 1,
    page_size: int = REGISTRY_CATALOG_DEFAULT_PAGE_SIZE,
    source_kind: str | None = None,
    registry_id: str | None = None,
) -> str:
    base_parts = _require_normalized_api_base_url(api_base_url)
    normalized_q = sanitize_catalog_query(q)
    normalized_page = require_catalog_page(page)
    normalized_page_size = require_catalog_page_size(page_size)
    query: list[tuple[str, str]] = []
    if normalized_q is not None:
        query.append(("q", normalized_q))
    query.extend(
        (
            ("page", str(normalized_page)),
            ("pageSize", str(normalized_page_size)),
        )
    )
    if is_official_plugin_registry(source_kind, registry_id, base_parts.geturl()):
        query.append(("coreVersion", REGISTRY_CORE_COMPATIBILITY))
    return urlunsplit(
        (
            base_parts.scheme,
            base_parts.netloc,
            REGISTRY_API_PATH + "/plugins",
            urlencode(query),
            "",
        )
    )


def sanitize_catalog_query(value: str | None) -> str | None:
    if value is None:
        return None
    if type(value) is not str:
        raise RegistryUrlValidationError("registry catalog q must be a string.")
    normalized = " ".join(value.split())
    if not normalized:
        return None
    if any(_is_forbidden_text_character(character) for character in normalized):
        raise RegistryUrlValidationError("registry catalog q contains unsafe characters.")
    if len(normalized.encode("utf-8")) > MAX_REGISTRY_QUERY_BYTES:
        raise RegistryUrlValidationError("registry catalog q exceeds the supported limit.")
    return normalized


def require_catalog_page(value: int) -> int:
    if type(value) is not int or not 1 <= value <= MAX_REGISTRY_PAGE:
        raise RegistryUrlValidationError(
            f"registry catalog page must be an integer from 1 to {MAX_REGISTRY_PAGE}."
        )
    return value


def require_catalog_page_size(value: int) -> int:
    if type(value) is not int or not 1 <= value <= REGISTRY_CATALOG_MAX_PAGE_SIZE:
        raise RegistryUrlValidationError(
            "registry catalog page_size must be an integer from 1 to "
            f"{REGISTRY_CATALOG_MAX_PAGE_SIZE}."
        )
    return value


def canonicalize_same_origin_reference_url(
    value: str,
    *,
    approved_base_url: str,
    field_name: str,
    allow_external_https: bool,
) -> str:
    candidate = _bounded_ascii_url(value, field_name=field_name)
    if candidate.startswith("/") and not candidate.startswith("//"):
        if "?" in candidate or "#" in candidate:
            path, separator, suffix = candidate.partition("?")
            if not separator:
                path, separator, suffix = candidate.partition("#")
            _require_safe_endpoint_path(path, field_name=field_name)
            if any(ord(character) <= 0x20 or ord(character) == 0x7F for character in suffix):
                raise RegistryUrlValidationError(f"{field_name} contains unsafe characters.")
            return approved_base_url + candidate
        _require_safe_endpoint_path(candidate, field_name=field_name)
        return approved_base_url + candidate

    _, parts = _split_registry_url(candidate, field_name=field_name)
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise RegistryUrlValidationError(f"{field_name} must not contain user information.")
    if parts.fragment:
        raise RegistryUrlValidationError(f"{field_name} must not contain a fragment.")
    if parts.scheme == "https" and allow_external_https:
        _canonical_origin(parts, allow_insecure_http=False)
        return candidate
    approved_parts = urlsplit(approved_base_url)
    candidate_origin = _canonical_origin(
        parts,
        allow_insecure_http=approved_parts.scheme == "http",
    )
    if candidate_origin != approved_base_url:
        raise RegistryUrlValidationError(f"{field_name} must use the approved registry origin.")
    return candidate


def _normalize_exact_same_origin_endpoint(
    value: str,
    *,
    approved_base_url: str,
    expected_path: str,
    allow_one_trailing_slash: bool,
    field_name: str,
) -> str:
    approved = canonicalize_registry_base_url(
        approved_base_url,
        allow_insecure_http=approved_base_url.startswith("http://"),
    )
    candidate, parts = _split_registry_url(value, field_name=field_name)
    if "?" in candidate or "#" in candidate:
        raise RegistryUrlValidationError(f"{field_name} must not contain a query or fragment.")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise RegistryUrlValidationError(f"{field_name} must not contain user information.")
    candidate_origin = _canonical_origin(
        parts,
        allow_insecure_http=approved.startswith("http://"),
    )
    if candidate_origin != approved:
        raise RegistryUrlValidationError(f"{field_name} must use the approved registry origin.")
    path = parts.path
    if allow_one_trailing_slash and path == expected_path + "/":
        path = expected_path
    if path != expected_path:
        raise RegistryUrlValidationError(f"{field_name} must use protocol v1 path {expected_path}.")
    _require_safe_endpoint_path(path, field_name=field_name)
    return approved + expected_path


def _require_normalized_api_base_url(value: str) -> SplitResult:
    _, parts = _split_registry_url(value, field_name="registry API base URL")
    approved = _canonical_origin(parts, allow_insecure_http=parts.scheme == "http")
    normalized = normalize_registry_api_base_url(value, approved_base_url=approved)
    return urlsplit(normalized)


def _split_registry_url(value: str, *, field_name: str) -> tuple[str, SplitResult]:
    candidate = _bounded_ascii_url(value, field_name=field_name)
    try:
        parts = urlsplit(candidate)
        _ = parts.port
    except ValueError as exc:
        raise RegistryUrlValidationError(f"{field_name} is not a valid URL.") from exc
    if not parts.scheme or not parts.netloc:
        raise RegistryUrlValidationError(f"{field_name} must be an absolute URL.")
    return candidate, parts


def _bounded_ascii_url(value: str, *, field_name: str) -> str:
    if type(value) is not str:
        raise RegistryUrlValidationError(f"{field_name} must be a string.")
    try:
        raw_encoded = value.encode("ascii")
    except UnicodeEncodeError as exc:
        raise RegistryUrlValidationError(f"{field_name} must contain only ASCII.") from exc
    if not raw_encoded or len(raw_encoded) > MAX_REGISTRY_URL_BYTES:
        raise RegistryUrlValidationError(f"{field_name} exceeds the supported limit.")
    candidate = value.strip(_OUTER_ASCII_WHITESPACE)
    if not candidate:
        raise RegistryUrlValidationError(f"{field_name} must not be empty.")
    if any(ord(character) <= 0x20 or ord(character) == 0x7F for character in candidate):
        raise RegistryUrlValidationError(f"{field_name} contains whitespace or control characters.")
    if "\\" in candidate or "\x00" in candidate:
        raise RegistryUrlValidationError(f"{field_name} contains unsafe characters.")
    return candidate


def _canonical_origin(parts: SplitResult, *, allow_insecure_http: bool) -> str:
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise RegistryUrlValidationError("registry URLs must use http or https.")
    if scheme == "http" and not allow_insecure_http:
        raise RegistryUrlValidationError(
            "registry URLs must use https unless insecure http was explicitly approved."
        )
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise RegistryUrlValidationError("registry URLs must not contain user information.")
    if parts.netloc.endswith(":"):
        raise RegistryUrlValidationError("registry URL port must not be empty.")
    hostname = parts.hostname
    if hostname is None:
        raise RegistryUrlValidationError("registry URL must contain a host.")
    host = _canonical_host(hostname)
    try:
        port = parts.port
    except ValueError as exc:
        raise RegistryUrlValidationError("registry URL port is invalid.") from exc
    if port is not None and not 1 <= port <= 65_535:
        raise RegistryUrlValidationError("registry URL port must be from 1 to 65535.")
    default_port = 443 if scheme == "https" else 80
    authority = f"[{host}]" if ":" in host else host
    if port is not None and port != default_port:
        authority += f":{port}"
    return f"{scheme}://{authority}"


def _canonical_host(hostname: str) -> str:
    if hostname.endswith("."):
        raise RegistryUrlValidationError("registry DNS host must not have a trailing dot.")
    try:
        hostname.encode("ascii")
    except UnicodeEncodeError as exc:
        raise RegistryUrlValidationError("registry host must contain only ASCII.") from exc
    lowered = hostname.lower()
    if ":" in lowered:
        try:
            parsed_ipv6 = ipaddress.IPv6Address(lowered)
        except ipaddress.AddressValueError as exc:
            raise RegistryUrlValidationError("registry IPv6 host is invalid.") from exc
        if parsed_ipv6.scope_id is not None:
            raise RegistryUrlValidationError("registry IPv6 host must not contain a scope ID.")
        return parsed_ipv6.compressed
    if re.fullmatch(r"[0-9.]+", lowered):
        try:
            parsed_ipv4 = ipaddress.IPv4Address(lowered)
        except ipaddress.AddressValueError as exc:
            raise RegistryUrlValidationError("registry IPv4 host is invalid.") from exc
        if str(parsed_ipv4) != lowered:
            raise RegistryUrlValidationError("registry IPv4 host must be canonical.")
        return lowered
    if len(lowered) > 253:
        raise RegistryUrlValidationError("registry DNS host exceeds the supported limit.")
    labels = lowered.split(".")
    if any(_DNS_LABEL_PATTERN.fullmatch(label) is None for label in labels):
        raise RegistryUrlValidationError("registry DNS host is invalid.")
    return lowered


def _require_safe_endpoint_path(path: str, *, field_name: str) -> None:
    if _ENDPOINT_PATH_PATTERN.fullmatch(path) is None:
        raise RegistryUrlValidationError(f"{field_name} path contains unsupported characters.")
    if "//" in path or any(segment in {".", ".."} for segment in path.split("/")):
        raise RegistryUrlValidationError(f"{field_name} path is not canonical.")


def _is_forbidden_text_character(character: str) -> bool:
    codepoint = ord(character)
    return codepoint <= 0x1F or 0x7F <= codepoint <= 0x9F or 0xD800 <= codepoint <= 0xDFFF
