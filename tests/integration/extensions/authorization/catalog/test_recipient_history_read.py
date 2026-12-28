"""Each catalog read validates recipient history once, without retaining authority."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from branespace.app.services.governance.authorizations.lifecycle import (
    readiness as resource_authorization,
)
from branespace.app.services.governance.connections.catalog import context as remote_catalog_context
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from tests.support.extensions.mcp_gateway import catalog_grant_command, fault_server, reply, tool
from tests.support.substrate.home import sqlite_storage_provider

from . import test_saved_catalog_read as saved_fixture


class RecipientHistoryReadTests(unittest.TestCase):
    setUpClass = classmethod(saved_fixture.SavedCatalogConjunctiveReadTests.setUpClass.__func__)
    setUp = saved_fixture.SavedCatalogConjunctiveReadTests.setUp
    read = saved_fixture.SavedCatalogConjunctiveReadTests.read

    def standalone(self):
        return resource_authorization.resolve_oauth_mcp_authorization(
            storage_provider=sqlite_storage_provider(self.f.home),
            home=self.f.home,
            plugin_source_roots=self.f.roots,
            mounted_runtime=self.f.commands._mounted,
            selection=self.selection,
            admission=False,
        )

    def assert_recipient_rejected_everywhere(
        self, standalone_error=AuthorizationCeremonyUnavailable
    ):
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Rejected recipient used DNS")),
            patch.object(
                self.f.vault,
                "read_secret",
                side_effect=AssertionError("Rejected recipient used vault"),
            ),
        ):
            with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                self.read(maintenance=True)
            with self.assertRaises(standalone_error):
                self.standalone()
            with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                self.f.discover()

    def test_grant_revoked_after_dispatch_marker_blocks_oauth_credential_release(self):
        release = remote_catalog_context._CatalogContext.require_oauth_access_token
        revocations = []

        def revoke_then_release(context):
            self.assertTrue(context._acknowledged)
            revocations.append(
                catalog_grant_command(
                    self.authority,
                    action="revoke",
                    authority_requirement_id=self.f.review.authority_requirement_id,
                )
            )
            return release(context)

        with (
            patch.object(
                remote_catalog_context._CatalogContext,
                "require_oauth_access_token",
                revoke_then_release,
            ),
            patch.object(
                self.f.vault,
                "read_secret",
                side_effect=AssertionError("Revoked grant opened vault"),
            ),
            fault_server(
                self.f.http, lambda body, _: reply(body, {"tools": [tool("saved")]})
            ) as requests,
        ):
            result = self.f.discover()
        self.assertNotEqual(result.status, "observed")
        self.assertEqual(len(requests), 0)
        self.assertEqual(len(revocations), 1)
        self.assertEqual(revocations[0].grant_status, "revoked")
