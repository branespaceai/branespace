from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    json_object_without_duplicate_keys,
    to_json_compatible,
)

from .contracts import (
    REGISTRY_CATALOG_MAX_PAGE_SIZE,
    REGISTRY_PROTOCOL,
    REGISTRY_PROTOCOL_VERSION,
    RegistryCatalogItem,
    RegistryCatalogPage,
    RegistryCompatibility,
    RegistryDiscovery,
    RegistryProtocolValidationError,
    RegistryPublicKey,
    RegistryPublisherSummary,
)
from .urls import (
    canonicalize_registry_base_url,
    canonicalize_same_origin_reference_url,
    normalize_registry_api_base_url,
    normalize_registry_catalog_snapshot_url,
)

MAX_REGISTRY_JSON_DEPTH = 64
MAX_REGISTRY_NUMERIC_TOKEN_BYTES = 128
MAX_REGISTRY_KEYS = 16
MAX_REGISTRY_CAPABILITIES = 64
MAX_PLACEHOLDER_KEY_BYTES = 512
MAX_KEY_ENCODED_BYTES = 683
MAX_CATALOG_ARRAY_ITEMS = 32
MAX_CATALOG_TOTAL = 1_000_000_000
_REGISTRY_ID_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_KEY_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
_SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_VERSION_PATTERN = re.compile(r"^[0-9A-Za-z](?:[0-9A-Za-z._+-]{0,63})$")
_KEY_VALUE_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
_CAPABILITY_PATTERN = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
_RFC3339_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})$"
)
_RELEASE_CHANNELS = frozenset({"stable", "beta", "alpha"})
_TRUST_MODES = frozenset({"trusted-native", "sandbox-only", "backend-only"})
_VERIFICATION_VALUES = frozenset({"official", "verified", "community", "unverified"})

_DISCOVERY_REQUIRED_FIELDS = frozenset(
    {
        "protocol",
        "protocolVersion",
        "id",
        "name",
        "origin",
        "apiBaseUrl",
        "catalogSnapshotUrl",
        "publicKeys",
        "capabilities",
        "anonymousAccess",
        "generatedAt",
    }
)
_DISCOVERY_OPTIONAL_FIELDS = frozenset({"termsUrl", "privacyUrl"})
_PUBLIC_KEY_FIELDS = frozenset({"id", "algorithm", "publicKey", "status"})
_CATALOG_PAGE_FIELDS = frozenset({"items", "page", "pageSize", "total", "totalPages"})
_CATALOG_ITEM_REQUIRED_FIELDS = frozenset(
    {
        "id",
        "slug",
        "displayName",
        "summary",
        "publisher",
        "currentVersion",
        "releaseChannel",
        "trustMode",
        "verification",
        "categories",
        "tags",
        "iconUrl",
        "licenseSpdx",
        "compatibility",
        "updatedAt",
        "featured",
        "official",
    }
)
_CATALOG_ITEM_OPTIONAL_FIELDS = frozenset({"sourceRepositoryUrl", "documentationUrl"})
_PUBLISHER_REQUIRED_FIELDS = frozenset({"id", "slug", "displayName", "description", "verification"})
_PUBLISHER_OPTIONAL_FIELDS = frozenset({"websiteUrl", "sourceProfileUrl"})
_COMPATIBILITY_REQUIRED_FIELDS = frozenset({"kernel", "platforms"})
_COMPATIBILITY_OPTIONAL_FIELDS = frozenset({"frontendSdk", "backendSdk"})


def parse_bounded_json_object(raw: bytes, *, max_bytes: int) -> Mapping[str, Any]:
    if type(raw) is not bytes:
        raise RegistryProtocolValidationError("registry response body must be bytes.")
    if not raw or len(raw) > max_bytes:
        raise RegistryProtocolValidationError("registry JSON exceeds the supported byte limit.")
    try:
        text = raw.decode("utf-8")
        _require_bounded_json_nesting(text)
        value = json.loads(
            text,
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_int=_parse_bounded_json_integer,
            parse_float=_parse_bounded_json_float,
            parse_constant=_reject_json_constant,
        )
        value = to_json_compatible(value)
    except (
        UnicodeDecodeError,
        ValueError,
        RecursionError,
        JsonValueValidationError,
    ) as exc:
        raise RegistryProtocolValidationError(
            "registry response must be valid bounded JSON."
        ) from exc
    if not isinstance(value, Mapping):
        raise RegistryProtocolValidationError("registry response must be a JSON object.")
    return value


def parse_registry_discovery(
    value: Mapping[str, Any],
    *,
    approved_base_url: str,
) -> RegistryDiscovery:
    _require_exact_fields(
        value,
        required=_DISCOVERY_REQUIRED_FIELDS,
        optional=_DISCOVERY_OPTIONAL_FIELDS,
        field_name="registry discovery",
    )
    if value["protocol"] != REGISTRY_PROTOCOL:
        raise RegistryProtocolValidationError("registry protocol is unsupported.")
    if value["protocolVersion"] != REGISTRY_PROTOCOL_VERSION:
        raise RegistryProtocolValidationError("registry protocol version is unsupported.")

    base_url = canonicalize_registry_base_url(
        approved_base_url,
        allow_insecure_http=approved_base_url.strip().lower().startswith("http://"),
    )
    origin_value = _require_string(value["origin"], field_name="origin", max_bytes=2_048)
    origin = canonicalize_registry_base_url(
        origin_value,
        allow_insecure_http=base_url.startswith("http://"),
    )
    if origin != base_url:
        raise RegistryProtocolValidationError(
            "registry discovery origin does not match its source."
        )

    registry_id = _require_identifier(value["id"], field_name="id", max_bytes=255)
    name = _safe_text(value["name"], field_name="name", max_bytes=128)
    api_base_url = normalize_registry_api_base_url(
        _require_string(value["apiBaseUrl"], field_name="apiBaseUrl", max_bytes=2_048),
        approved_base_url=base_url,
    )
    catalog_snapshot_url = normalize_registry_catalog_snapshot_url(
        _require_string(
            value["catalogSnapshotUrl"],
            field_name="catalogSnapshotUrl",
            max_bytes=2_048,
        ),
        approved_base_url=base_url,
    )
    public_keys = _parse_public_keys(value["publicKeys"])
    capabilities = _parse_capabilities(value["capabilities"])
    anonymous_access = _require_bool(value["anonymousAccess"], field_name="anonymousAccess")
    terms_url = _optional_reference_url(
        value.get("termsUrl"),
        approved_base_url=base_url,
        field_name="termsUrl",
        allow_external_https=True,
    )
    privacy_url = _optional_reference_url(
        value.get("privacyUrl"),
        approved_base_url=base_url,
        field_name="privacyUrl",
        allow_external_https=True,
    )
    generated_at = _require_timestamp(value["generatedAt"], field_name="generatedAt")
    identity_digest = _registry_identity_digest(
        registry_id=registry_id,
        base_url=base_url,
        api_base_url=api_base_url,
        anonymous_access=anonymous_access,
        public_keys=public_keys,
    )
    has_placeholder = any(key.status == "prototype-placeholder" for key in public_keys)
    acquisition_ready = any(key.status == "active" for key in public_keys) and not has_placeholder
    return RegistryDiscovery(
        base_url=base_url,
        registry_id=registry_id,
        name=name,
        api_base_url=api_base_url,
        catalog_snapshot_url=catalog_snapshot_url,
        public_keys=public_keys,
        capabilities=capabilities,
        anonymous_access=anonymous_access,
        terms_url=terms_url,
        privacy_url=privacy_url,
        generated_at=generated_at,
        identity_digest=identity_digest,
        acquisition_ready=acquisition_ready,
    )


def parse_registry_catalog_page(
    value: Mapping[str, Any],
    *,
    approved_base_url: str,
    expected_page: int,
    expected_page_size: int,
) -> RegistryCatalogPage:
    _require_exact_fields(
        value,
        required=_CATALOG_PAGE_FIELDS,
        optional=frozenset(),
        field_name="registry catalog page",
    )
    page = _require_integer(value["page"], field_name="page", minimum=1, maximum=10_000)
    page_size = _require_integer(
        value["pageSize"],
        field_name="pageSize",
        minimum=1,
        maximum=REGISTRY_CATALOG_MAX_PAGE_SIZE,
    )
    if page != expected_page or page_size != expected_page_size:
        raise RegistryProtocolValidationError(
            "registry catalog pagination does not match the requested page."
        )
    total = _require_integer(
        value["total"],
        field_name="total",
        minimum=0,
        maximum=MAX_CATALOG_TOTAL,
    )
    total_pages = _require_integer(
        value["totalPages"],
        field_name="totalPages",
        minimum=1,
        maximum=MAX_CATALOG_TOTAL,
    )
    expected_total_pages = max(1, math.ceil(total / page_size))
    if total_pages != expected_total_pages:
        raise RegistryProtocolValidationError("registry catalog pagination is inconsistent.")

    raw_items = _require_sequence(value["items"], field_name="items")
    if len(raw_items) > min(REGISTRY_CATALOG_MAX_PAGE_SIZE, page_size):
        raise RegistryProtocolValidationError("registry catalog page contains too many items.")
    items = tuple(
        _parse_catalog_item(item, approved_base_url=approved_base_url) for item in raw_items
    )
    plugin_ids = tuple(item.plugin_id for item in items)
    if len(set(plugin_ids)) != len(plugin_ids):
        raise RegistryProtocolValidationError(
            "registry catalog page contains duplicate plugin ids."
        )
    return RegistryCatalogPage(
        items=items,
        page=page,
        page_size=page_size,
        total=total,
        total_pages=total_pages,
    )


def _parse_public_keys(value: Any) -> tuple[RegistryPublicKey, ...]:
    raw_keys = _require_sequence(value, field_name="publicKeys")
    if len(raw_keys) > MAX_REGISTRY_KEYS:
        raise RegistryProtocolValidationError("registry discovery contains too many public keys.")
    public_keys: list[RegistryPublicKey] = []
    for index, raw_key in enumerate(raw_keys):
        key = _require_mapping(raw_key, field_name=f"publicKeys[{index}]")
        _require_exact_fields(
            key,
            required=_PUBLIC_KEY_FIELDS,
            optional=frozenset(),
            field_name=f"publicKeys[{index}]",
        )
        key_id = _require_key_id(
            key["id"],
            field_name=f"publicKeys[{index}].id",
        )
        if key["algorithm"] != "ed25519":
            raise RegistryProtocolValidationError("registry public key algorithm is unsupported.")
        status = key["status"]
        if status not in {"prototype-placeholder", "active", "retired"}:
            raise RegistryProtocolValidationError("registry public key status is unsupported.")
        encoded_key = _require_string(
            key["publicKey"],
            field_name=f"publicKeys[{index}].publicKey",
            max_bytes=MAX_KEY_ENCODED_BYTES,
        )
        decoded_key = _decode_canonical_base64url_key(encoded_key)
        if status in {"active", "retired"} and len(decoded_key) != 32:
            raise RegistryProtocolValidationError(
                "active and retired Ed25519 public keys must contain exactly 32 bytes."
            )
        if (
            status == "prototype-placeholder"
            and not 1 <= len(decoded_key) <= MAX_PLACEHOLDER_KEY_BYTES
        ):
            raise RegistryProtocolValidationError(
                "prototype placeholder key exceeds the supported limit."
            )
        public_keys.append(
            RegistryPublicKey(
                key_id=key_id,
                algorithm="ed25519",
                encoded_public_key=encoded_key,
                fingerprint="sha256:" + hashlib.sha256(decoded_key).hexdigest(),
                status=status,
            )
        )
    key_ids = tuple(key.key_id for key in public_keys)
    if len(set(key_ids)) != len(key_ids):
        raise RegistryProtocolValidationError("registry public key ids must be unique.")
    return tuple(sorted(public_keys, key=lambda key: key.key_id))


def _parse_capabilities(value: Any) -> tuple[str, ...]:
    raw_capabilities = _require_sequence(value, field_name="capabilities")
    if len(raw_capabilities) > MAX_REGISTRY_CAPABILITIES:
        raise RegistryProtocolValidationError("registry discovery contains too many capabilities.")
    capabilities: list[str] = []
    for capability in raw_capabilities:
        normalized = _require_string(capability, field_name="capability", max_bytes=64)
        if _CAPABILITY_PATTERN.fullmatch(normalized) is None:
            raise RegistryProtocolValidationError("registry capability is invalid.")
        capabilities.append(normalized)
    if len(set(capabilities)) != len(capabilities):
        raise RegistryProtocolValidationError("registry capabilities must be unique.")
    return tuple(capabilities)


def _parse_catalog_item(value: Any, *, approved_base_url: str) -> RegistryCatalogItem:
    item = _require_mapping(value, field_name="catalog item")
    _require_exact_fields(
        item,
        required=_CATALOG_ITEM_REQUIRED_FIELDS,
        optional=_CATALOG_ITEM_OPTIONAL_FIELDS,
        field_name="catalog item",
    )
    release_channel = _require_enum(
        item["releaseChannel"],
        field_name="releaseChannel",
        supported=_RELEASE_CHANNELS,
    )
    trust_mode = _require_enum(
        item["trustMode"],
        field_name="trustMode",
        supported=_TRUST_MODES,
    )
    verification = _require_enum(
        item["verification"],
        field_name="verification",
        supported=_VERIFICATION_VALUES,
    )
    return RegistryCatalogItem(
        plugin_id=_require_identifier(item["id"], field_name="id", max_bytes=255),
        slug=_require_slug(item["slug"], field_name="slug"),
        display_name=_safe_text(item["displayName"], field_name="displayName", max_bytes=200),
        summary=_safe_text(item["summary"], field_name="summary", max_bytes=1_024),
        publisher=_parse_publisher(item["publisher"], approved_base_url=approved_base_url),
        current_version=_require_version(item["currentVersion"]),
        claimed_release_channel=release_channel,
        claimed_trust_mode=trust_mode,
        claimed_verification=verification,
        categories=_parse_text_array(
            item["categories"], field_name="categories", item_max_bytes=100
        ),
        tags=_parse_text_array(item["tags"], field_name="tags", item_max_bytes=64),
        icon_url=_required_reference_url(
            item["iconUrl"],
            approved_base_url=approved_base_url,
            field_name="iconUrl",
            allow_external_https=True,
        ),
        license_spdx=_safe_text(item["licenseSpdx"], field_name="licenseSpdx", max_bytes=128),
        source_repository_url=_optional_reference_url(
            item.get("sourceRepositoryUrl"),
            approved_base_url=approved_base_url,
            field_name="sourceRepositoryUrl",
            allow_external_https=True,
        ),
        documentation_url=_optional_reference_url(
            item.get("documentationUrl"),
            approved_base_url=approved_base_url,
            field_name="documentationUrl",
            allow_external_https=True,
        ),
        compatibility=_parse_compatibility(item["compatibility"]),
        updated_at=_require_timestamp(item["updatedAt"], field_name="updatedAt"),
        featured=_require_bool(item["featured"], field_name="featured"),
        claims_official=_require_bool(item["official"], field_name="official"),
    )


def _parse_publisher(value: Any, *, approved_base_url: str) -> RegistryPublisherSummary:
    publisher = _require_mapping(value, field_name="publisher")
    _require_exact_fields(
        publisher,
        required=_PUBLISHER_REQUIRED_FIELDS,
        optional=_PUBLISHER_OPTIONAL_FIELDS,
        field_name="publisher",
    )
    return RegistryPublisherSummary(
        publisher_id=_require_identifier(publisher["id"], field_name="publisher.id", max_bytes=255),
        slug=_require_slug(publisher["slug"], field_name="publisher.slug"),
        display_name=_safe_text(
            publisher["displayName"], field_name="publisher.displayName", max_bytes=200
        ),
        description=_safe_text(
            publisher["description"], field_name="publisher.description", max_bytes=2_048
        ),
        claimed_verification=_require_enum(
            publisher["verification"],
            field_name="publisher.verification",
            supported=_VERIFICATION_VALUES,
        ),
        website_url=_optional_reference_url(
            publisher.get("websiteUrl"),
            approved_base_url=approved_base_url,
            field_name="publisher.websiteUrl",
            allow_external_https=True,
        ),
        source_profile_url=_optional_reference_url(
            publisher.get("sourceProfileUrl"),
            approved_base_url=approved_base_url,
            field_name="publisher.sourceProfileUrl",
            allow_external_https=True,
        ),
    )


def _parse_compatibility(value: Any) -> RegistryCompatibility:
    compatibility = _require_mapping(value, field_name="compatibility")
    _require_exact_fields(
        compatibility,
        required=_COMPATIBILITY_REQUIRED_FIELDS,
        optional=_COMPATIBILITY_OPTIONAL_FIELDS,
        field_name="compatibility",
    )
    return RegistryCompatibility(
        kernel=_safe_text(
            compatibility["kernel"], field_name="compatibility.kernel", max_bytes=128
        ),
        frontend_sdk=_optional_safe_text(
            compatibility.get("frontendSdk"),
            field_name="compatibility.frontendSdk",
            max_bytes=128,
        ),
        backend_sdk=_optional_safe_text(
            compatibility.get("backendSdk"),
            field_name="compatibility.backendSdk",
            max_bytes=128,
        ),
        platforms=_parse_text_array(
            compatibility["platforms"],
            field_name="compatibility.platforms",
            item_max_bytes=64,
            max_items=16,
        ),
    )


def _registry_identity_digest(
    *,
    registry_id: str,
    base_url: str,
    api_base_url: str,
    anonymous_access: bool,
    public_keys: tuple[RegistryPublicKey, ...],
) -> str:
    key_entries = sorted(
        (
            {
                "key_id": key.key_id,
                "algorithm": key.algorithm,
                "fingerprint": key.fingerprint,
                "status": key.status,
            }
            for key in public_keys
        ),
        key=lambda item: (item["key_id"], item["fingerprint"]),
    )
    envelope = {
        "protocol": REGISTRY_PROTOCOL,
        "protocol_version": REGISTRY_PROTOCOL_VERSION,
        "registry_id": registry_id,
        "base_url": base_url,
        "api_base_url": api_base_url,
        "anonymous_access": anonymous_access,
        "trusted_keys": key_entries,
    }
    canonical = json.dumps(
        envelope,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def _decode_canonical_base64url_key(value: str) -> bytes:
    if _KEY_VALUE_PATTERN.fullmatch(value) is None:
        raise RegistryProtocolValidationError(
            "registry public key must be canonical unpadded base64url."
        )
    try:
        decoded = base64.b64decode(
            value + "=" * (-len(value) % 4),
            altchars=b"-_",
            validate=True,
        )
    except (binascii.Error, ValueError) as exc:
        raise RegistryProtocolValidationError(
            "registry public key must be canonical unpadded base64url."
        ) from exc
    canonical = base64.urlsafe_b64encode(decoded).decode("ascii").rstrip("=")
    if not decoded or canonical != value:
        raise RegistryProtocolValidationError(
            "registry public key must be canonical unpadded base64url."
        )
    return decoded


def _require_bounded_json_nesting(text: str) -> None:
    depth = 0
    in_string = False
    escaped = False
    for character in text:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character in "[{":
            depth += 1
            if depth > MAX_REGISTRY_JSON_DEPTH:
                raise ValueError("registry JSON nesting exceeds the supported limit.")
        elif character in "]}":
            depth -= 1
            if depth < 0:
                raise ValueError("registry JSON nesting is invalid.")
    if depth != 0 or in_string:
        raise ValueError("registry JSON nesting is invalid.")


def _parse_bounded_json_integer(token: str) -> int:
    _require_bounded_numeric_token(token)
    return int(token)


def _parse_bounded_json_float(token: str) -> float:
    _require_bounded_numeric_token(token)
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("registry JSON numbers must be finite.")
    return value


def _require_bounded_numeric_token(token: str) -> None:
    if len(token.encode("ascii")) > MAX_REGISTRY_NUMERIC_TOKEN_BYTES:
        raise ValueError("registry JSON numeric token exceeds the supported limit.")


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"registry JSON constant is unsupported: {token}.")


def _require_exact_fields(
    value: Mapping[str, Any],
    *,
    required: frozenset[str],
    optional: frozenset[str],
    field_name: str,
) -> None:
    fields = set(value)
    missing = required - fields
    unknown = fields - required - optional
    if missing:
        raise RegistryProtocolValidationError(f"{field_name} is missing required fields.")
    if unknown:
        raise RegistryProtocolValidationError(f"{field_name} contains unknown fields.")


def _require_mapping(value: Any, *, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise RegistryProtocolValidationError(f"{field_name} must be an object.")
    return value


def _require_sequence(value: Any, *, field_name: str) -> Sequence[Any]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        raise RegistryProtocolValidationError(f"{field_name} must be an array.")
    return value


def _require_string(value: Any, *, field_name: str, max_bytes: int) -> str:
    if type(value) is not str or not value:
        raise RegistryProtocolValidationError(f"{field_name} must be a bounded non-empty string.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise RegistryProtocolValidationError(f"{field_name} contains invalid Unicode.") from exc
    if len(encoded) > max_bytes:
        raise RegistryProtocolValidationError(f"{field_name} must be a bounded non-empty string.")
    return value


def _safe_text(value: Any, *, field_name: str, max_bytes: int) -> str:
    raw = _require_string(value, field_name=field_name, max_bytes=max_bytes)
    normalized = unicodedata.normalize("NFC", " ".join(raw.split()))
    if not normalized or len(normalized.encode("utf-8")) > max_bytes:
        raise RegistryProtocolValidationError(f"{field_name} must contain bounded text.")
    if any(unicodedata.category(character).startswith("C") for character in normalized):
        raise RegistryProtocolValidationError(f"{field_name} contains unsafe characters.")
    return normalized


def _optional_safe_text(value: Any, *, field_name: str, max_bytes: int) -> str | None:
    if value is None:
        return None
    return _safe_text(value, field_name=field_name, max_bytes=max_bytes)


def _require_identifier(value: Any, *, field_name: str, max_bytes: int) -> str:
    identifier = _require_string(value, field_name=field_name, max_bytes=max_bytes)
    try:
        identifier.encode("ascii")
    except UnicodeEncodeError as exc:
        raise RegistryProtocolValidationError(f"{field_name} must contain only ASCII.") from exc
    if _REGISTRY_ID_PATTERN.fullmatch(identifier) is None:
        raise RegistryProtocolValidationError(f"{field_name} is not a canonical identifier.")
    return identifier


def _require_slug(value: Any, *, field_name: str) -> str:
    slug = _require_string(value, field_name=field_name, max_bytes=128)
    if _SLUG_PATTERN.fullmatch(slug) is None:
        raise RegistryProtocolValidationError(f"{field_name} is not a canonical slug.")
    return slug


def _require_key_id(value: Any, *, field_name: str) -> str:
    key_id = _require_string(value, field_name=field_name, max_bytes=128)
    try:
        key_id.encode("ascii")
    except UnicodeEncodeError as exc:
        raise RegistryProtocolValidationError(f"{field_name} must contain only ASCII.") from exc
    if _KEY_ID_PATTERN.fullmatch(key_id) is None:
        raise RegistryProtocolValidationError(f"{field_name} is not a canonical key id.")
    return key_id


def _require_version(value: Any) -> str:
    version = _require_string(value, field_name="currentVersion", max_bytes=64)
    if _VERSION_PATTERN.fullmatch(version) is None:
        raise RegistryProtocolValidationError("currentVersion is invalid.")
    return version


def _require_enum(value: Any, *, field_name: str, supported: frozenset[str]) -> str:
    if type(value) is not str or value not in supported:
        raise RegistryProtocolValidationError(f"{field_name} is unsupported.")
    return value


def _require_bool(value: Any, *, field_name: str) -> bool:
    if type(value) is not bool:
        raise RegistryProtocolValidationError(f"{field_name} must be a boolean.")
    return value


def _require_integer(
    value: Any,
    *,
    field_name: str,
    minimum: int,
    maximum: int,
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise RegistryProtocolValidationError(f"{field_name} is outside the supported range.")
    return value


def _require_timestamp(value: Any, *, field_name: str) -> str:
    timestamp = _require_string(value, field_name=field_name, max_bytes=64)
    if _RFC3339_PATTERN.fullmatch(timestamp) is None:
        raise RegistryProtocolValidationError(f"{field_name} must be an RFC 3339 timestamp.")
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RegistryProtocolValidationError(
            f"{field_name} must be an RFC 3339 timestamp."
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RegistryProtocolValidationError(f"{field_name} must include a UTC offset.")
    return timestamp


def _parse_text_array(
    value: Any,
    *,
    field_name: str,
    item_max_bytes: int,
    max_items: int = MAX_CATALOG_ARRAY_ITEMS,
) -> tuple[str, ...]:
    raw_items = _require_sequence(value, field_name=field_name)
    if len(raw_items) > max_items:
        raise RegistryProtocolValidationError(f"{field_name} contains too many items.")
    items = tuple(
        _safe_text(item, field_name=f"{field_name} item", max_bytes=item_max_bytes)
        for item in raw_items
    )
    if len(set(items)) != len(items):
        raise RegistryProtocolValidationError(f"{field_name} must contain unique items.")
    return items


def _required_reference_url(
    value: Any,
    *,
    approved_base_url: str,
    field_name: str,
    allow_external_https: bool,
) -> str:
    return canonicalize_same_origin_reference_url(
        _require_string(value, field_name=field_name, max_bytes=2_048),
        approved_base_url=approved_base_url,
        field_name=field_name,
        allow_external_https=allow_external_https,
    )


def _optional_reference_url(
    value: Any,
    *,
    approved_base_url: str,
    field_name: str,
    allow_external_https: bool,
) -> str | None:
    if value is None:
        return None
    return _required_reference_url(
        value,
        approved_base_url=approved_base_url,
        field_name=field_name,
        allow_external_https=allow_external_https,
    )
