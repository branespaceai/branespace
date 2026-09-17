"""Exact local projection preimages; construction grants no live parent authority."""

from __future__ import annotations

import hashlib
import json
import unittest
from dataclasses import replace

from branespace.kernel.domain.agent_tools.facets import AgentToolRemoteEndpointProjection
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthClientRegistration,
    OAuthClientRegistrationSelection,
    OAuthContractValidationError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._resource_bindings import (
    BINDING_FIELDS,
    ENDPOINT_FIELDS,
    INDICATOR_FIELDS,
    OAuthEndpointProjection,
    OAuthResourceEndpointBinding,
    OAuthResourceIndicator,
    oauth_endpoint_digest,
    oauth_protected_resource_digest,
    oauth_registration_issuer_digest,
)
from tests.contract.authorization.test_ceremony_records import DIGEST, OTHER, uid
from tests.contract.authorization.test_client_registrations import registration_payload
from tests.contract.authorization.test_oauth_contracts import frozen
from tests.contract.authorization.test_registration_selections import (
    oauth_source,
    selection_payload,
)


def ancestors():
    source = replace(
        oauth_source(),
        source_brane_id=uid(71),
        connection_id="conn_" + "7" * 32,
        connection_created_event_id=uid(72),
    )
    r = registration_payload(
        {
            "origin_class": "local_operator",
            "remote_source_brane_id": source.source_brane_id,
            "source_revision": source.revision,
            "source_content_digest": source.content.digest,
            "source_relation_digest": source.relation_digest,
            "command_operation_id": uid(73),
        },
        registration_id=uid(74),
    )
    r |= {
        "connection_type_id": source.content.payload["connection_type_id"],
        "connection_type_declaration_digest": source.content.payload[
            "connection_type_declaration_digest"
        ],
        "authorization_profile_digest": STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
    }
    registration = OAuthClientRegistration(r)
    selected = OAuthClientRegistrationSelection(
        selection_payload(source=source)
        | {
            "selection_id": uid(75),
            "options_snapshot_id": uid(76),
            "option_id": uid(77),
            "registration_id": registration.payload["registration_id"],
            "registration_record_digest": registration.digest,
        }
    )
    remote = AgentToolRemoteEndpointProjection(
        {
            "schema_version": 1,
            "connection_type_id": r["connection_type_id"],
            "connection_type_declaration_digest": r["connection_type_declaration_digest"],
            "endpoint_field_projection_digest": source.binding.payload[
                "endpoint_field_projection_digest"
            ],
            "transport_class": "streamable_http",
            "authentication_class": "oauth_bearer",
            "endpoint": "https://resource.example/workspace/mcp",
        }
    )
    return registration, selected, remote


def parents():
    registration, selected, remote = ancestors()
    return {
        "authorization_id": uid(78),
        "generation": 1,
        "connection_binding_digest": DIGEST,
        "indicator": OAuthResourceIndicator.from_registration(registration, selected),
        "endpoint_projection": OAuthEndpointProjection.from_remote_projection(remote),
    }


def golden():
    p = parents()
    values = {
        "indicator": p["indicator"],
        "endpoint_projection": p["endpoint_projection"],
        "binding": OAuthResourceEndpointBinding.from_parents(**p),
    }
    return {
        name: {"record": to_json_compatible(value.payload), "digest": value.digest}
        for name, value in values.items()
    } | {"issuer_digest": oauth_registration_issuer_digest("https://issuer.example/tenant")}


class OAuthResourceBindingTests(unittest.TestCase):
    def test_frozen_complete_preimages_match_independent_hashes(self):
        observed = golden()
        self.assertEqual(observed, frozen("Frozen resource and endpoint commitments"))
        for name, fields in (
            ("indicator", INDICATOR_FIELDS),
            ("endpoint_projection", ENDPOINT_FIELDS),
            ("binding", BINDING_FIELDS),
        ):
            item = observed[name]
            self.assertEqual(set(item["record"]), fields)
            encoded = json.dumps(
                {"protocol": item["record"]["schema_id"], "value": item["record"]},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
            self.assertEqual(item["digest"], "sha256:" + hashlib.sha256(encoded).hexdigest())
        _, _, remote = ancestors()
        self.assertEqual(
            observed["endpoint_projection"]["record"]["endpoint_digest"], remote.endpoint_digest
        )
        self.assertNotEqual(observed["endpoint_projection"]["digest"], remote.digest)

    def test_registration_content_and_exact_selection_are_required(self):
        registration, selected, _ = ancestors()
        original = OAuthResourceIndicator.from_registration(registration, selected)
        for change in (
            {"registration_id": uid(80)},
            {"registration_record_digest": OTHER},
            {"connection_type_id": "ai.fixture.other"},
            {"connection_type_declaration_digest": OTHER},
            {"authorization_profile_digest": OTHER},
        ):
            with self.subTest(change=change), self.assertRaises(OAuthContractValidationError):
                OAuthResourceIndicator.from_registration(
                    registration,
                    OAuthClientRegistrationSelection(to_json_compatible(selected.payload) | change),
                )
        for change in (
            {"protected_resource": "https://resource.example/different"},
            {"default_scopes": []},
            {"client_id": "replacement"},
        ):
            changed = OAuthClientRegistration(to_json_compatible(registration.payload) | change)
            with self.assertRaises(OAuthContractValidationError):
                OAuthResourceIndicator.from_registration(changed, selected)
            chosen = OAuthClientRegistrationSelection(
                to_json_compatible(selected.payload)
                | {
                    "registration_record_digest": changed.digest,
                }
            )
            self.assertNotEqual(
                original.digest, OAuthResourceIndicator.from_registration(changed, chosen).digest
            )
        changed = OAuthClientRegistrationSelection(
            to_json_compatible(selected.payload) | {"selection_id": uid(81)}
        )
        self.assertNotEqual(
            original.digest, OAuthResourceIndicator.from_registration(registration, changed).digest
        )

    def test_endpoint_correspondence_rejects_other_fields_destinations_and_authentication(self):
        _, _, remote = ancestors()
        projection = OAuthEndpointProjection.from_remote_projection(remote)
        self.assertIsNone(projection.require_remote_projection(remote))
        for change in (
            {"endpoint": "https://resource.example/workspace/other"},
            {"endpoint_field_projection_digest": OTHER},
            {"connection_type_declaration_digest": OTHER},
            {"connection_type_id": "ai.fixture.other"},
            {"authentication_class": "static_bearer"},
            {"authentication_class": "none"},
        ):
            with self.subTest(change=change), self.assertRaises(OAuthContractValidationError):
                projection.require_remote_projection(
                    AgentToolRemoteEndpointProjection(to_json_compatible(remote.payload) | change)
                )
        with self.assertRaises(OAuthContractValidationError):
            OAuthEndpointProjection.from_remote_projection(remote.payload)

    def test_same_origin_and_segment_boundary_are_checked_before_binding(self):
        p = parents()
        _, _, remote = ancestors()
        for endpoint in (
            "https://resource.example/workspace",
            "https://resource.example/workspace/",
            "https://resource.example/workspace/mcp",
            "https://resource.example/workspace/%C3%A9",
        ):
            projection = OAuthEndpointProjection.from_remote_projection(
                AgentToolRemoteEndpointProjection(
                    to_json_compatible(remote.payload) | {"endpoint": endpoint}
                )
            )
            exact = p | {"endpoint_projection": projection}
            self.assertIsNone(
                OAuthResourceEndpointBinding.from_parents(**exact).require_parents(**exact)
            )
        for endpoint in (
            "https://resource.example/workspaces",
            "https://other.example/workspace/mcp",
            "https://resource.example:8443/workspace/mcp",
            "https://resource.example/",
        ):
            projection = OAuthEndpointProjection.from_remote_projection(
                AgentToolRemoteEndpointProjection(
                    to_json_compatible(remote.payload) | {"endpoint": endpoint}
                )
            )
            with self.subTest(endpoint=endpoint), self.assertRaises(OAuthContractValidationError):
                OAuthResourceEndpointBinding.from_parents(
                    **(p | {"endpoint_projection": projection})
                )

    def test_binding_checks_each_parent_even_when_a_record_is_syntactically_valid(self):
        p = parents()
        binding = OAuthResourceEndpointBinding.from_parents(**p)
        for change in (
            {"authorization_id": uid(82)},
            {"generation": 2},
            {"connection_binding_digest": OTHER},
        ):
            with self.subTest(change=change), self.assertRaises(OAuthContractValidationError):
                binding.require_parents(**(p | change))
        for field in BINDING_FIELDS:
            if field.endswith("_digest"):
                changed = (
                    OAuthResourceEndpointBinding(
                        to_json_compatible(binding.payload) | {field: OTHER}
                    )
                    if field != "authorization_profile_digest"
                    else None
                )
                if changed is not None:
                    with self.subTest(field=field), self.assertRaises(OAuthContractValidationError):
                        changed.require_parents(**p)

    def test_closed_records_reject_coercion_bad_hashes_and_unsafe_or_noncanonical_uris(self):
        p = parents()
        values = (
            p["indicator"],
            p["endpoint_projection"],
            OAuthResourceEndpointBinding.from_parents(**p),
        )
        for value in values:
            payload = to_json_compatible(value.payload)
            for change in (
                {"schema_version": True},
                {"schema_id": "other.v1"},
                {"unexpected": "secret"},
            ):
                with (
                    self.subTest(type=type(value).__name__, change=change),
                    self.assertRaises(OAuthContractValidationError),
                ):
                    type(value)(payload | change)
            for field in payload:
                if field.endswith("_digest"):
                    with self.subTest(field=field), self.assertRaises(OAuthContractValidationError):
                        type(value)(payload | {field: "sha256:" + "G" * 64})
            with self.assertRaises(TypeError):
                value.payload["schema_version"] = 2
            payload["schema_version"] = 2
            self.assertEqual(value.payload["schema_version"], 1)
        for generation in (True, False, 0, -1, 2**63, "1"):
            with (
                self.subTest(generation=generation),
                self.assertRaises(OAuthContractValidationError),
            ):
                OAuthResourceEndpointBinding.from_parents(**(p | {"generation": generation}))
        for uri in (
            "https://RESOURCE.example/workspace",
            "https://resource.example:443/workspace",
            "https://resource.example/workspace/%2fchild",
            "https://resource.example/workspace/%2e%2e",
            "https://resource.example/workspace/%25",
            "https://resource.example/workspace?token=x",
            "https://127.0.0.1/workspace",
            "https://resource.example/workspace//child",
        ):
            for function in (
                oauth_endpoint_digest,
                oauth_protected_resource_digest,
                oauth_registration_issuer_digest,
            ):
                if function is oauth_registration_issuer_digest and uri in (
                    "https://RESOURCE.example/workspace",
                    "https://resource.example:443/workspace",
                ):
                    self.assertNotEqual(
                        function(uri), function("https://resource.example/workspace")
                    )
                    continue
                with (
                    self.subTest(uri=uri, function=function.__name__),
                    self.assertRaises(OAuthContractValidationError),
                ):
                    function(uri)
        self.assertNotEqual(
            oauth_registration_issuer_digest("https://issuer.example"),
            oauth_registration_issuer_digest("https://issuer.example/"),
        )
        endpoint = to_json_compatible(p["endpoint_projection"].payload)
        with self.assertRaises(OAuthContractValidationError):
            OAuthEndpointProjection(endpoint | {"connection_type_id": "a." + "b" * 254})
