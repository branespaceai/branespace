"""Frozen OAuth package bytes and adversarial public-input conformance."""

from __future__ import annotations

import copy
import json
import unittest
from uuid import uuid4

from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.services.connections.oauth._protocol.values import (
    bounded_value,
    parse_protocol_json,
)
from branespace.plugin_api.contracts import connection_authorization_oauth_v1 as api
from tests.support.plugins.catalog import conformance_plugin_directory
from tools.repository.repository_paths import REPOSITORY_ROOT

_FROZEN_OAUTH_SECTIONS: dict[str, object] = {}
for _fixture_name in (
    "oauth_authorization_v1_frozen_packages.json",
    "oauth_authorization_v1_frozen_ceremonies.json",
):
    _FROZEN_OAUTH_SECTIONS.update(
        json.loads(
            (REPOSITORY_ROOT / "tests/fixtures/governance" / _fixture_name).read_text(
                encoding="utf-8"
            )
        )
    )


def frozen(heading):
    return copy.deepcopy(_FROZEN_OAUTH_SECTIONS[heading])


def request(kind="metadata"):
    return {
        "schema_version": 1,
        "operation_id": str(uuid4()),
        "effect_kind": kind,
        "authority_scope_digest": "sha256:" + "a" * 64,
        "operation_seal_digest": "sha256:" + "b" * 64,
        "deadline_epoch_ms": 1_900_000_000_000,
        "nonce": "c" * 64,
    }


class OAuthContractTests(unittest.TestCase):
    def test_standard_profile_freezes_the_exact_accepted_choices_without_activation(self):
        expected = frozen("Frozen standard authorization profile")
        profile = api.OAuthAuthorizationProfile(expected)
        self.assertEqual(profile, api.STANDARD_OAUTH_AUTHORIZATION_PROFILE)
        self.assertEqual(
            profile.digest,
            "sha256:df100c4409d11acd01c074b8f12bd9d2f52a360314130f7b9f63da23aecd1253",
        )
        for key, value in (
            ("schema_version", True),
            ("pkce_method", "plain"),
            ("grant_type", "client_credentials"),
            ("issuer_response_validation", "optional"),
            ("audience_mechanism", "none"),
            ("scope_derivation_policy", "remote"),
            ("callback_uri", "https://arbitrary.example/callback"),
        ):
            with self.subTest(field=key), self.assertRaises(api.OAuthContractValidationError):
                api.OAuthAuthorizationProfile(expected | {key: value})
        expected["pkce_method"] = "plain"
        self.assertEqual(profile.payload["pkce_method"], "S256")
        with self.assertRaises(TypeError):
            profile.payload["pkce_method"] = "plain"

    def test_four_public_packages_match_every_frozen_component_and_digest(self):
        packages = (
            api.OAUTH_METADATA_READ,
            api.OAUTH_BROWSER_LAUNCH,
            api.OAUTH_CODE_EXCHANGE,
            api.OAUTH_TOKEN_REFRESH,
        )
        rows = frozen("Frozen public package inventory")
        self.assertEqual(len(packages), len(rows))
        for value, expected in zip(packages, rows, strict=True):
            with self.subTest(capability=value.capability_name):
                self.assertEqual(value.package, expected["package"])
                package = parse_capability_contract_packages([value.package])[0]
                self.assertEqual(
                    capability_contract_digest(
                        steward_plugin_id=api.OAUTH_STEWARD_PLUGIN_ID, package=package
                    ),
                    expected["contract_digest"],
                )
                self.assertEqual(value.contract_digest, expected["contract_digest"])
                with self.assertRaises(TypeError):
                    value.package["capability_name"] = "arbitrary.effect"

    def test_client_setup_package_policy_and_activated_manifest_match_the_amendment(self):
        from branespace.app.runtime.oauth.client_setup_http import (
            PUBLIC_REGISTRATION_POLICY,
            PUBLIC_REGISTRATION_POLICY_DIGEST,
        )

        expected = frozen("Frozen reviewed client setup package")
        value = api.OAUTH_CLIENT_SETUP
        self.assertEqual(value.package, expected["package"])
        self.assertEqual(value.provider_id, expected["provider_id"])
        self.assertEqual(value.contract_digest, expected["contract_digest"])
        self.assertEqual(
            capability_contract_digest(
                steward_plugin_id=api.OAUTH_STEWARD_PLUGIN_ID,
                package=parse_capability_contract_packages([value.package])[0],
            ),
            expected["contract_digest"],
        )
        self.assertEqual(PUBLIC_REGISTRATION_POLICY, expected["registration_network_policy"])
        self.assertEqual(
            PUBLIC_REGISTRATION_POLICY_DIGEST, expected["registration_network_policy_digest"]
        )
        manifest = json.loads(
            (conformance_plugin_directory("core.connections") / "plugin.json").read_text()
        )
        self.assertIn(expected["package"], manifest["capabilities"]["contracts"])
        self.assertIn("connection.authorization.oauth.client_setup.v1", manifest["brane_types"])
        self.assertIn(
            "connection.authorization.oauth.client_setup.revised", manifest["event_types"]
        )

    def test_request_classes_keep_effects_distinct_and_reject_private_fields(self):
        variants = (
            (api.OAuthMetadataReadRequest, "metadata"),
            (api.OAuthBrowserLaunchRequest, "browser_launch"),
            (api.OAuthCodeExchangeRequest, "code_exchange"),
            (api.OAuthTokenRefreshRequest, "refresh"),
            (api.OAuthClientSetupRequest, "client_setup"),
        )
        for cls, kind in variants:
            valid = request(kind)
            result = cls.from_payload(valid)
            self.assertEqual(result.payload, valid)
            self.assertRegex(result.digest, r"^sha256:[0-9a-f]{64}$")
            for key, value in (
                ("schema_version", True),
                ("operation_id", "x" * 36),
                ("nonce", "C" * 64),
                ("deadline_epoch_ms", True),
                ("deadline_epoch_ms", 0),
                ("deadline_epoch_ms", 2**63),
                ("authority_scope_digest", "x" * 71),
                ("effect_kind", [kind]),
                ("token", "synthetic-private-marker"),
            ):
                with (
                    self.subTest(kind=kind, field=key),
                    self.assertRaises(api.OAuthContractValidationError) as caught,
                ):
                    cls(valid | {key: value})
                self.assertNotIn("synthetic-private-marker", str(caught.exception))
            for _, other in variants:
                if other != kind:
                    with self.assertRaises(api.OAuthContractValidationError):
                        cls(valid | {"effect_kind": other})
            valid["nonce"] = "d" * 64
            self.assertEqual(result.payload["nonce"], "c" * 64)

    def test_public_response_contains_only_exact_private_result_commitment(self):
        value = {
            "schema_version": 1,
            "operation_id": str(uuid4()),
            "outcome": "succeeded",
            "private_result_commitment_digest": "sha256:" + "1" * 64,
            "private_payload_serialized": False,
        }
        for cls in (
            api.OAuthMetadataReadResponse,
            api.OAuthBrowserLaunchResponse,
            api.OAuthCodeExchangeResponse,
            api.OAuthTokenRefreshResponse,
            api.OAuthClientSetupResponse,
        ):
            self.assertEqual(cls(value).payload, value)
            for key, invalid in (
                ("private_payload_serialized", 0),
                ("private_payload_serialized", True),
                ("outcome", "complete"),
                ("private_result_commitment_digest", None),
                ("body", "synthetic-private-marker"),
            ):
                with self.assertRaises(api.OAuthContractValidationError):
                    cls(value | {key: invalid})

    def test_endpoint_golden_vectors_and_canonicalization_are_idempotent(self):
        values = frozen("Frozen conformance vectors")
        for item in values["canonical_endpoints"] + [
            {"input": "https://example.com", "canonical": "https://example.com"},
            {
                "input": "https://example.com/a%20b/%3a",
                "canonical": "https://example.com/a%20b/%3A",
            },
        ]:
            result = api.canonical_oauth_endpoint(item["input"])
            self.assertEqual(result, item["canonical"])
            self.assertEqual(api.canonical_oauth_endpoint(result), result)
        for item in values["resource_matches"]:
            self.assertIs(
                api.oauth_resource_matches_endpoint(item["resource"], item["endpoint"]),
                item["match"],
            )
        self.assertEqual(
            api.canonical_oauth_issuer("https://EXAMPLE.com:443"), "https://EXAMPLE.com:443"
        )

    def test_ambiguous_or_unsafe_endpoints_are_rejected_without_echoing_input(self):
        values = frozen("Frozen conformance vectors")["rejected_endpoints"] + [
            "https://example.com:0443/a",
            "https://example.com:/a",
            "https://example.com:65536/a",
            "https://example.com./a",
            "https://bad_host.com/a",
            "https://2130706433/a",
            "https://0177.1/a",
            "https://0x7f000001/a",
            "https://example.com/./a",
            "https://example.com/a\\b",
            "https://example.com/a/%",
            "https://example.com/a/%5C",
            "https://example.com/a/%00",
            "https://example.com/a/%1f",
            "https://example.com/a/%7f",
            "https://example.com/a/%80",
            "https://example.com/a/%C0%AF",
            "https://example.com/a/%ED%A0%80",
            "https://example.com/a/%F4%90%80%80",
            "https://example.com/\nprivate-marker",
            "https://example.com/" + "a" * 2048,
        ]
        for value in values:
            with (
                self.subTest(value=value),
                self.assertRaises(api.OAuthContractValidationError) as caught,
            ):
                api.canonical_oauth_endpoint(value)
            self.assertNotIn(value, str(caught.exception))
        for resource, endpoint in (
            ("https://example.com/a", "https://other.example/a"),
            ("https://example.com/a", "https://example.com/a%3Fb"),
            ("https://example.com/a", "https://example.com/ab/c"),
        ):
            self.assertFalse(api.oauth_resource_matches_endpoint(resource, endpoint))

    def test_protocol_json_is_bounded_strict_immutable_and_content_free_on_error(self):
        result = parse_protocol_json(b'{"values":["{[escaped\\"}",1,true,null]}')
        self.assertEqual(result["values"], ['{[escaped"}', 1, True, None])
        with self.assertRaises(TypeError):
            result["values"] = []
        for source in (
            b'{"private":1,"private":2}',
            b'{"x":1.1}',
            b'{"x":NaN}',
            b'{"x":-0}',
            b'{"x":9223372036854775808}',
            b'{"x":"\\ud800"}',
            b"\xff",
            b'{"x":',
            b"{}" + b" " * 131072,
            b"[" * 17 + b"0" + b"]" * 17,
            b"[" + b"0," * 4096 + b"0]",
        ):
            with (
                self.subTest(source=source[:40]),
                self.assertRaises(api.OAuthContractValidationError),
            ):
                parse_protocol_json(source)
        recursive = {}
        recursive["x"] = recursive
        with self.assertRaises(api.OAuthContractValidationError):
            bounded_value(recursive)
