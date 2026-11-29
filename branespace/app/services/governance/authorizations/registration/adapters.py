"""Current OAuth metadata adapter options shared by client setup and sign-in."""

from branespace.app.services.extensions.runtime.facets.authorization_metadata import (
    AuthorizationMetadataRuntimeFacet,
    normalize_authorization_metadata,
    require_current_metadata_adapter,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthPublicMetadataDocument,
    OAuthPublicMetadataRequest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)


def current_metadata_adapters(origin, runtime, observation, *, adapter_id=None):
    source = origin.source_metadata
    adapters = runtime.authorization_metadata_adapters
    if type(adapters) is not tuple or any(
        type(f) is not AuthorizationMetadataRuntimeFacet for f in adapters
    ):
        raise ValueError("oauth_metadata_adapter_unavailable")
    statuses = observation.activation_statuses
    wanted = {
        "connection_type_owner_plugin_id": origin.connection_owner_plugin_id,
        **{
            f: source[f]
            for f in (
                "connection_type_id",
                "connection_type_declaration_digest",
                "authorization_profile_id",
                "authorization_profile_digest",
            )
        },
    }
    matching = []
    for facet in adapters:
        value = facet.descriptor.payload
        if (adapter_id is not None and value["adapter_id"] != adapter_id) or any(
            value[k] != v for k, v in wanted.items()
        ):
            continue
        actual = require_current_metadata_adapter(
            runtime,
            adapter_id=value["adapter_id"],
            descriptor_digest=facet.descriptor.digest,
            connection_type_owner_plugin_id=origin.connection_owner_plugin_id,
            connection_type_id=source["connection_type_id"],
            connection_type_declaration_digest=source["connection_type_declaration_digest"],
            profile_id=source["authorization_profile_id"],
            profile_digest=source["authorization_profile_digest"],
        )
        owners = tuple(p for p in observation.activated_plugins if p.plugin_id == facet.plugin_id)
        status = statuses.get(facet.plugin_id)
        if (
            actual is not facet
            or len(owners) != 1
            or status is None
            or owners[0].manifest_digest != facet.activated_manifest_digest
            or status.runtime_artifact_revision != facet.runtime_artifact_revision
        ):
            raise ValueError("oauth_metadata_adapter_unavailable")
        matching.append(facet)
    if not matching:
        raise ValueError("oauth_metadata_adapter_unavailable")
    return tuple(sorted(matching, key=lambda f: f.descriptor.payload["adapter_id"]))


def adapter_release(facet):
    return {
        "adapter_id": facet.descriptor.payload["adapter_id"],
        "descriptor_digest": facet.descriptor.digest,
        "activated_manifest_digest": facet.activated_manifest_digest,
        "runtime_artifact_revision": facet.runtime_artifact_revision,
    }


def client_adapter_option(facet):
    identity = adapter_release(facet)
    return {
        "adapter_id": identity["adapter_id"],
        "release_digest": value_digest(
            "connection.authorization.oauth.client_setup.adapter.v1", identity
        ),
    }


def normalize_public_document(facet, document, *, require_current):
    request = OAuthPublicMetadataRequest(
        {
            "schema_id": OAuthPublicMetadataRequest.SCHEMA_ID,
            "schema_version": 1,
            **{
                k: facet.descriptor.payload[k]
                for k in (
                    "authorization_profile_id",
                    "authorization_profile_digest",
                    "connection_type_id",
                    "connection_type_declaration_digest",
                )
            },
            "document": document.payload,
        }
    )
    return normalize_authorization_metadata(facet, request, require_current=require_current)


def validate_registration_documents(facet, setup, *, require_current):
    metadata = setup.payload["metadata"]
    documents = [
        OAuthPublicMetadataDocument(effect["public_result"]["discovery_document"])
        for effect in setup.payload["effects"][:2]
    ]
    resource, server = (
        normalize_public_document(facet, doc, require_current=require_current).payload
        for doc in documents
    )
    if (
        resource["metadata_role"] != "protected_resource"
        or server["metadata_role"] != "authorization_server"
        or resource["public_document"]["resource"] != metadata["resource"]
        or server["public_document"]["issuer"] != metadata["issuer"]
        or server["public_document"].get("registration_endpoint")
        != metadata["registration_endpoint"]
    ):
        raise ValueError("client_setup_adapter_metadata_mismatch")
