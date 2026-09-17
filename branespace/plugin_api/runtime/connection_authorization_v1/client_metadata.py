"""Public native-client identity documents for MCP Client ID Metadata Documents."""

from collections.abc import Mapping, Sequence
from urllib.parse import urlsplit

from branespace.plugin_api.contracts.connection_authorization_oauth_v1._endpoints import (
    canonical_oauth_endpoint,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._values import (
    bounded_value,
    parse_protocol_json,
    text,
)

DEFAULT_CLIENT_METADATA_URI = "https://branespace.ai/oauth/client-metadata.json"


def validate_client_metadata(*, uri, callback_uri, status, body):
    if status == 404:
        return None
    if status != 200 or canonical_oauth_endpoint(uri) != uri or not urlsplit(uri).path:
        raise ValueError("oauth_client_metadata_unavailable")
    raw = parse_protocol_json(body, maximum_bytes=131072)
    if (
        not isinstance(raw, Mapping)
        or raw.get("client_id") != uri
        or any(name in raw for name in ("client_secret", "registration_access_token"))
    ):
        raise ValueError("oauth_client_metadata_invalid")
    text(raw.get("client_name"), 255)
    redirects = raw.get("redirect_uris")
    if (
        not isinstance(redirects, Sequence)
        or isinstance(redirects, str)
        or not 1 <= len(redirects) <= 32
    ):
        raise ValueError("oauth_client_metadata_invalid")
    callback = urlsplit(callback_uri)

    def matches(value):
        text(value, 2048)
        candidate = urlsplit(value)
        return value == callback_uri or (
            raw.get("application_type") == "native"
            and candidate.scheme == callback.scheme == "http"
            and candidate.hostname == callback.hostname == "127.0.0.1"
            and candidate.path == callback.path
            and not candidate.query
            and not candidate.fragment
            and candidate.username is None
            and candidate.password is None
            and candidate.port is not None
        )

    matches_callback = [matches(value) for value in redirects]
    if (
        not any(matches_callback)
        or raw.get("token_endpoint_auth_method", "none") != "none"
    ):
        raise ValueError("oauth_client_metadata_callback_or_auth_mismatch")
    for field, required in (("grant_types", "authorization_code"), ("response_types", "code")):
        values = raw.get(field, [required])
        if (
            not isinstance(values, Sequence)
            or isinstance(values, str)
            or not 1 <= len(values) <= 16
            or any(type(value) is not str for value in values)
            or len(set(values)) != len(values)
            or required not in values
        ):
            raise ValueError("oauth_client_metadata_grant_mismatch")
    return bounded_value({"client_id": uri})
