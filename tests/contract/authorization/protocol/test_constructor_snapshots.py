"""OAuth constructors retain one detached snapshot without changing its contract."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, to_json_compatible
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization import (
    ceremony_approvals as ceremony,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization import (
    credentials as credentials,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization import (
    refresh as refresh,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    value_digest,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import DIGEST, EPOCH, uid
from tests.contract.authorization.ceremonies.test_ceremony_scope_history import ceremony_payload


def bundle_payload():
    return {
        "schema_id": credentials.BUNDLE_METADATA_SCHEMA_ID,
        "schema_version": 1,
        "authorization_id": uid(91),
        "operation_id": uid(92),
        "generation": 1,
        "bundle_revision": 2,
        "resource_indicator_digest": DIGEST,
        "granted_scopes": ["read"],
        "refresh_available": True,
        "issued_at_epoch_ms": EPOCH,
        "expires_at_epoch_ms": EPOCH + 60000,
    }


def refresh_payload():
    candidate = bundle_payload()
    value = {
        "schema_id": refresh.REFRESH_VALIDATION_SCHEMA_ID,
        "schema_version": 1,
        **{
            key: candidate[key]
            for key in ("authorization_id", "operation_id", "generation", "bundle_revision")
        },
        "candidate_metadata": candidate,
        "candidate_metadata_digest": value_digest(credentials.BUNDLE_METADATA_SCHEMA_ID, candidate),
        **{
            key: DIGEST
            for key in (
                "operation_record_digest",
                "approval_record_digest",
                "prior_pointer_digest",
                "invocation_digest",
                "dispatch_commitment_digest",
                "private_result_commitment_digest",
                "custody_reservation_digest",
                "authorization_binding_digest",
            )
        },
        "expected_authorization_revision": 2,
        "expected_credential_revision": 1,
        "lease_generation": 2,
        "credential_mutation_fence_revision": 2,
        "parent_bindings": dict.fromkeys(credentials._PARENTS, DIGEST),
        "observed_at_epoch_ms": EPOCH + 1000,
        "grant_event_revision": 1,
    }
    value["currentness_observation_digest"] = value_digest(
        refresh.REFRESH_VALIDATION_SCHEMA_ID + ".currentness", value
    )
    return value


def scopes(payload, case):
    for key in case.scope_path:
        payload = payload[key]
    return payload


class OAuthConstructorSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = [
            SimpleNamespace(
                name=f"ceremony-current-{current}",
                constructor=ceremony.OAuthCeremonyApproval,
                module=ceremony,
                payload=ceremony_payload(current=current),
                schema=ceremony.CEREMONY_APPROVAL_SCHEMA_ID,
                maximum=ceremony.CEREMONY_MAX_BYTES,
                scope_path=("parents", "requested_scopes"),
                schema_error=(OAuthContractValidationError, "oauth_discovery_approval_invalid"),
            )
            for current in (False, True)
        ] + [
            SimpleNamespace(
                name="bundle",
                constructor=credentials.OAuthCredentialBundleMetadata,
                module=credentials,
                payload=bundle_payload(),
                schema=credentials.BUNDLE_METADATA_SCHEMA_ID,
                maximum=16384,
                scope_path=("granted_scopes",),
                schema_error=(OAuthContractValidationError, "oauth_credential_publication_invalid"),
            ),
            SimpleNamespace(
                name="refresh",
                constructor=refresh.OAuthRefreshValidation,
                module=refresh,
                payload=refresh_payload(),
                schema=refresh.REFRESH_VALIDATION_SCHEMA_ID,
                maximum=32768,
                scope_path=("candidate_metadata", "granted_scopes"),
                schema_error=(ValueError, "oauth_refresh_validation_invalid"),
            ),
        ]

    def test_payload_bytes_and_digest_match_the_legacy_second_pass(self):
        for case in self.cases:
            with self.subTest(case=case.name):
                first = bounded_value(case.payload, maximum_bytes=case.maximum)
                legacy = bounded_value(dict(first), maximum_bytes=case.maximum)
                actual = case.constructor(case.payload)
                self.assertEqual(actual.payload, legacy)
                self.assertEqual(canonical_json_bytes(actual.payload), canonical_json_bytes(legacy))
                self.assertEqual(actual.digest, value_digest(case.schema, legacy))
                self.assertIsInstance(scopes(actual.payload, case), FrozenJsonArray)
                with self.assertRaises(TypeError):
                    actual.payload["schema_version"] = 2

    def test_mutating_the_input_dictionary_and_list_does_not_change_the_value(self):
        for case in self.cases:
            with self.subTest(case=case.name):
                source = to_json_compatible(case.payload)
                actual = case.constructor(source)
                expected, digest = canonical_json_bytes(actual.payload), actual.digest
                source["schema_version"] = 2
                scopes(source, case).append("write")
                self.assertEqual(canonical_json_bytes(actual.payload), expected)
                self.assertEqual(actual.digest, digest)

    def test_replacing_input_frozen_array_backing_does_not_change_the_value(self):
        for case in self.cases:
            with self.subTest(case=case.name):
                source = bounded_value(case.payload, maximum_bytes=case.maximum)
                actual = case.constructor(source)
                expected, digest = canonical_json_bytes(actual.payload), actual.digest
                self.assertIsNot(scopes(source, case), scopes(actual.payload, case))
                scopes(source, case)._values = ("write",)
                self.assertEqual(canonical_json_bytes(actual.payload), expected)
                self.assertEqual(actual.digest, digest)

    def test_digest_still_observes_replaced_backing_without_affecting_another_value(self):
        for case in self.cases:
            with self.subTest(case=case.name):
                actual, other = case.constructor(case.payload), case.constructor(case.payload)
                digest = actual.digest
                scopes(actual.payload, case)._values = ("write",)
                self.assertNotEqual(actual.digest, digest)
                self.assertEqual(actual.digest, value_digest(case.schema, actual.payload))
                self.assertEqual(other.digest, digest)

    def test_malformed_inputs_keep_their_error_types_codes_and_precedence(self):
        for case in self.cases:
            invalid_cases = (
                ([], OAuthContractValidationError, "oauth_record_invalid"),
                (case.payload | {"schema_version": True}, *case.schema_error),
                (
                    case.payload | {"schema_version": 1 << 63},
                    OAuthContractValidationError,
                    "oauth_json_invalid",
                ),
                (
                    case.payload | {"unrecognized": object()},
                    OAuthContractValidationError,
                    "oauth_json_invalid",
                ),
                (
                    case.payload | {"unrecognized": "x" * (case.maximum + 1)},
                    OAuthContractValidationError,
                    "oauth_text_invalid",
                ),
            )
            for payload, error_type, error_code in invalid_cases:
                with self.subTest(case=case.name, code=error_code):
                    with self.assertRaises(error_type) as caught:
                        case.constructor(payload)
                    self.assertIs(type(caught.exception), error_type)
                    self.assertEqual(str(caught.exception), error_code)

    def test_each_constructor_bounds_its_complete_payload_once(self):
        for case in self.cases:
            with (
                self.subTest(case=case.name),
                patch.object(case.module, "bounded_value", wraps=bounded_value) as bounded,
            ):
                case.constructor(case.payload)
                complete_passes = [
                    call
                    for call in bounded.call_args_list
                    if call.kwargs.get("maximum_bytes") == case.maximum
                ]
                self.assertEqual(len(complete_passes), 1)
