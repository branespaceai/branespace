"""Accepted OAuth contract metadata and external-authorization domain boundaries."""

from __future__ import annotations

import inspect
import json
import unittest

from tools.repository.repository_paths import REPOSITORY_ROOT

GOVERNANCE_FIXTURES = REPOSITORY_ROOT / "tests/fixtures/governance"


class AcceptedOAuthAdrTests(unittest.TestCase):
    def test_oauth_packages_are_metadata_only_fixed_effects(self) -> None:
        rows = json.loads(
            (GOVERNANCE_FIXTURES / "oauth_authorization_v1_frozen_packages.json").read_text(
                encoding="utf-8"
            )
        )["Frozen public package inventory"]
        for row in rows:
            self.assertEqual(row["steward_plugin_id"], "ai.branespace.core.connections")
            package = row["package"]
            request = package["request_schema"]["schema"]
            response = package["response_schema"]["schema"]
            self.assertEqual(
                set(request["properties"]),
                {
                    "schema_version",
                    "operation_id",
                    "effect_kind",
                    "authority_scope_digest",
                    "operation_seal_digest",
                    "deadline_epoch_ms",
                    "nonce",
                },
            )
            self.assertEqual(
                set(response["properties"]),
                {
                    "schema_version",
                    "operation_id",
                    "outcome",
                    "private_result_commitment_digest",
                    "private_payload_serialized",
                },
            )
            self.assertIs(response["properties"]["private_payload_serialized"]["const"], False)
            self.assertEqual(set(request["required"]), set(request["properties"]))
            self.assertEqual(set(response["required"]), set(response["properties"]))

    def test_authorization_replay_events_retain_the_metadata_they_introduce(self) -> None:
        from branespace.kernel.domain.external_authorizations.registrations import (
            ExternalRegistrationSlot,
        )
        from branespace.kernel.services.connections.oauth._journals.registration_events import (
            REGISTRATION_PUBLISHED_EVENT,
            publication_event,
            replay_registration_event,
            retirement_event,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAuthClientRegistration,
        )
        from tests.contract.authorization.registrations.test_client_registrations import (
            registration_payload,
        )

        saved = OAuthClientRegistration(registration_payload())
        slot = ExternalRegistrationSlot(saved.payload["slot_digest"])
        published = publication_event(slot, saved)
        current, _ = replay_registration_event(slot, REGISTRATION_PUBLISHED_EVENT, published)
        retired = retirement_event(current)
        self.assertIn("registration_record", published)
        self.assertIn("record_digest", published)
        self.assertIn("record_digest", retired)
        for path in (REPOSITORY_ROOT / "branespace/kernel/domain/external_authorizations").glob(
            "*.py"
        ):
            self.assertNotRegex(
                path.read_text(encoding="utf-8"),
                r"(?i)\b(?:oauth|pkce|browser|endpoint|token)\b",
            )

    def test_host_credential_response_policy_remains_finite_and_grants_no_authority(self) -> None:
        from branespace.kernel.domain.governance.credential_response_policy import (
            require_unreflected_credential_response,
        )

        self.assertEqual(
            set(inspect.signature(require_unreflected_credential_response).parameters),
            {"private_value", "response", "maximum_bytes"},
        )
        self.assertIsNone(
            require_unreflected_credential_response(
                private_value=b"fixture-secret", response=b"safe", maximum_bytes=4
            )
        )

        vectors = json.loads(
            (GOVERNANCE_FIXTURES / "oauth_authorization_v1_frozen_packages.json").read_text(
                encoding="utf-8"
            )
        )["Frozen conformance vectors"]
        for vector in vectors["credential_response"]:
            with self.subTest(outcome=vector["outcome"]):
                arguments = {
                    "private_value": vector["private"].encode(),
                    "response": vector["response"].encode(),
                    "maximum_bytes": 4096,
                }
                if vector["outcome"] == "clear":
                    self.assertIsNone(require_unreflected_credential_response(**arguments))
                else:
                    with self.assertRaisesRegex(ValueError, "^" + vector["outcome"] + "$"):
                        require_unreflected_credential_response(**arguments)


if __name__ == "__main__":
    unittest.main()
