"""Fresh metadata must not turn provider consent into an accidental named ceiling."""

import unittest
from unittest.mock import patch

from branespace.app.services.governance.authorizations.lifecycle.commands import (
    authorization_status,
)
from branespace.surfaces.http.features.governance.connections.oauth_schemas import (
    OAuthAuthorizationResponse,
)
from tests.integration.extensions.authorization.discovery import test_discovery_attempt as fixture


class OAuthScopeSelectionTests(fixture.OAuthDiscoveryScenario, unittest.TestCase):
    def documents(self):
        resource, server = super().documents()
        resource["scopes_supported"] = ["account:read", "user:read"]
        server["scopes_supported"] = ["account:read", "offline_access", "user:read"]
        return resource, server

    def exchange(self, defaults):
        original = self.registration_command

        def registration():
            commands, source, arguments = original()
            arguments["fields"].update(default_scopes=defaults, allowed_scopes=defaults)
            return commands, source, arguments

        with patch.object(self, "registration_command", side_effect=registration):
            return self._exchange_case(
                {
                    "access_token": "fixture.scope-choice.access",
                    "refresh_token": "fixture.scope-choice.refresh",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "scope": " ".join(self.granted),
                },
                allow_refresh=True,
            )[0]

    @property
    def granted(self):
        return [
            "account:read",
            "offline_access",
            *[f"resource{i:03}:read" for i in range(191)],
            "user:read",
        ]

    def test_provider_choice_survives_advertised_basic_scopes_and_refresh_opt_in(self):
        result = self.exchange([])
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(list(result.approvals[-1].payload["parents"]["requested_scopes"]), [])
        self.assertEqual(list(result.binding["granted_scopes"]), self.granted)
        self.assertEqual(result.quarantines, ())
        self.assertIsNotNone(result.pointer)
        public = authorization_status(result, self.connection.connection_id)
        self.assertIsNone(public["diagnostic_code"])
        OAuthAuthorizationResponse.model_validate(public)

    def test_journal_rejects_a_false_scope_change_for_provider_chosen_permissions(self):
        from branespace.app.services.governance.authorizations.ceremony import exchange

        # A conflicting producer cannot turn an eligible unnamed grant into an
        # authoritative scope-change rejection after the exchange was dispatched.
        with patch.object(exchange, "ceremony_allows_granted_scopes", return_value=False):
            result = self.exchange([])
        self.assertEqual(result.lifecycle.state, "outcome_unknown")
        self.assertIsNone(result.pointer)
        self.assertEqual(result.quarantines[-1]["diagnostic_code"], "exchange_outcome_unknown")

    def test_named_request_still_quarantines_extra_permissions_and_exposes_closed_reason(self):
        result = self.exchange(["account:read", "user:read"])
        self.assertEqual(result.lifecycle.state, "action_required")
        self.assertIsNone(result.pointer)
        self.assertEqual(result.quarantines[-1]["diagnostic_code"], "scope_changed")
        public = authorization_status(result, self.connection.connection_id)
        self.assertEqual(public["diagnostic_code"], "scope_changed")
        OAuthAuthorizationResponse.model_validate(public)
        self.assertNotIn("candidate_metadata", public)
        self.assertNotIn("granted_scopes", public)
        ready, _ = self._exchange_case(
            {
                "access_token": "fixture.fresh.access",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "account:read user:read",
            },
            source=self.exchange_source,
            replace_existing=True,
        )
        self.assertEqual(ready.lifecycle.state, "ready")
        self.assertTrue(ready.quarantines)
        self.assertIsNone(
            authorization_status(ready, self.connection.connection_id)["diagnostic_code"]
        )


if __name__ == "__main__":
    unittest.main()
