"""Public metadata stays bounded and complete before the host can select an issuer."""

from __future__ import annotations

import json

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthPublicMetadataDocument,
)

RESOURCE = "https://resource.example/workspace"
ISSUER = "https://issuer.example/tenant"
SOURCE = "https://resource.example/.well-known/oauth-protected-resource/workspace"


def resource_document(**changes):
    return {"resource": RESOURCE, "authorization_servers": [ISSUER]} | changes


def document(value=None, *, role="protected_resource", source_uri=SOURCE):
    return OAuthPublicMetadataDocument.from_bytes(
        json.dumps(resource_document() if value is None else value).encode(),
        metadata_role=role,
        source_uri=source_uri,
    )
