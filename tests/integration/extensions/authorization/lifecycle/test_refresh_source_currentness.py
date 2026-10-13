"""Refresh borrows loaded declarations while keeping current parents and expiry fences."""

import time
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.lifecycle import refresh as refresh_attempt
from branespace.app.services.governance.authorizations.registration import observation
from branespace.app.services.governance.connections import update_connection
from branespace.data_layer.authorization_journal.metadata_effects import (
    AuthorizationMetadataEffectStore,
)
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    SQLiteAuthorizationCeremonyStore,
)
from tests.integration.extensions.authorization.discovery import test_discovery_attempt as scenario
from tests.support.substrate.home import sqlite_storage_provider

from . import test_refresh as fixture


class OAuthRefreshSourceCurrentnessTests(scenario.OAuthDiscoveryScenario, unittest.TestCase):
    initial = fixture.OAuthRefreshTests.initial
    refresh = fixture.OAuthRefreshTests.refresh

    def test_publication_check_rejection_before_dispatch_rolls_back_dispatch_record(self):
        self._reject_final_publication_check("dispatch")

    def test_publication_check_rejection_before_commit_preserves_previous_pointer(self):
        self._reject_final_publication_check("publish_candidate")

    def _reject_final_publication_check(self, method):
        previous, vault = self.initial()
        owner = (
            AuthorizationMetadataEffectStore
            if method == "dispatch"
            else SQLiteAuthorizationCeremonyStore
        )
        original = getattr(owner, method)
        publication = self.runtime._publication_metadata
        changed = []

        def mutate(*args, **kwargs):
            result = original(*args, **kwargs)
            changed.append(True)
            object.__setattr__(self.runtime, "_publication_metadata", None)
            return result

        @contextmanager
        def restore_publication():
            try:
                yield
            finally:
                object.__setattr__(self.runtime, "_publication_metadata", publication)

        with (
            restore_publication(),
            patch.object(owner, method, mutate),
            self.network(
                (
                    {
                        "access_token": "frontier.refresh.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
        ):
            result = self.refresh(previous, vault)
        self.assertEqual(changed, [True])
        self.assertEqual(result.pointer, previous.pointer)
        if method == "dispatch":
            self.assertEqual(result.lifecycle.state, "ready")
            self.assertEqual(result.operations[-1].state.outcome, "no_effect")
            self.assertFalse(result.effects[-1].state.dispatched)
            self.assertEqual(len(self.sockets), 0)
        else:
            self.assertEqual(result.lifecycle.state, "outcome_unknown")
            self.assertTrue(result.lease.unresolved)
            self.assertEqual(result.custody[-1].state.status, "quarantined")
            self.assertEqual(result.quarantines[-1]["diagnostic_code"], "refresh_outcome_unknown")
            self.assertEqual(len(self.sockets), 1)

    def test_refresh_uses_loaded_declarations_without_repeated_filesystem_discovery(self):
        previous, vault = self.initial()
        with (
            patch.object(
                observation,
                "discover_source_plugins",
                side_effect=AssertionError("refresh rediscovered loaded declarations"),
            ) as discovery,
            self.network(
                (
                    {
                        "access_token": "mounted.refresh.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
        ):
            result = self.refresh(previous, vault)
        discovery.assert_not_called()
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(result.binding, previous.binding)
        self.assertEqual(result.pointer["bundle_revision"], previous.pointer["bundle_revision"] + 1)
        self.assertEqual(len(self.sockets), 1)

    def test_connection_changed_after_vault_read_prevents_dispatch(self):
        previous, vault = self.initial()
        original = OAuthCredentialVault.read_candidate

        def read(*args, **kwargs):
            result = original(*args, **kwargs)
            update_connection(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                plugin_source_roots=self.roots,
                connection_id=self.connection.connection_id,
                display_name="Changed during refresh",
                settings={"endpoint": "https://mcp.example/mcp"},
                secret_refs={},
                command_origin="local.cli",
            )
            return result

        with (
            patch.object(OAuthCredentialVault, "read_candidate", read),
            patch(
                "socket.getaddrinfo", side_effect=AssertionError("changed connection did DNS")
            ) as dns,
        ):
            result = self.refresh(previous, vault)
        dns.assert_not_called()
        self.assertEqual(result.pointer, previous.pointer)
        self.assertEqual(result.operations[-1].state.outcome, "no_effect")
        self.assertFalse(result.effects[-1].state.dispatched)

    def test_response_after_deadline_stays_quarantined_without_retry_or_publication(self):
        previous, vault = self.initial()
        original = refresh_attempt.OAuthTokenHttpTransport.post_once
        monotonic = time.monotonic
        offset = [0.0]

        def post(*args, **kwargs):
            response = original(*args, **kwargs)
            offset[0] = 31.0
            return response

        with (
            self.network(
                (
                    {
                        "access_token": "expired.refresh.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            patch.object(refresh_attempt.OAuthTokenHttpTransport, "post_once", post),
            patch.object(time, "monotonic", side_effect=lambda: monotonic() + offset[0]),
            self.assertLogs(
                "branespace.app.services.governance.authorizations.lifecycle.refresh_diagnostics",
                level="WARNING",
            ) as diagnostic,
        ):
            result = self.refresh(previous, vault)
        self.assertIn("phase=provider_call", diagnostic.output[0])
        self.assertIn("deadline_elapsed=True", diagnostic.output[0])
        self.assertNotIn("expired.refresh.fixture", " ".join(diagnostic.output))
        self.assertEqual(result.lifecycle.state, "outcome_unknown")
        self.assertEqual(result.pointer, previous.pointer)
        self.assertTrue(result.lease.unresolved)
        self.assertEqual(result.quarantines[-1]["diagnostic_code"], "refresh_outcome_unknown")
        self.assertIsNotNone(result.quarantines[-1]["candidate_metadata"])
        self.assertEqual(result.custody[-1].state.status, "quarantined")
        self.assertEqual(result.effects[-1].trace["diagnostic_code"], "token_provider_failed")
        self.assertEqual(len(self.sockets), 1)
