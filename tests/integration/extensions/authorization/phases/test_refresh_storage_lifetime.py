"""Selected native borrowers are absent at real OAuth transport and vault entry."""

import unittest
from contextlib import ExitStack
from unittest.mock import patch

from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.lifecycle import refresh
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from tests.integration.agents.function_tools.execution import (
    test_oauth_remote_execution as oauth_execution,
)


class OAuthRefreshStorageLifetimeTests(unittest.TestCase):
    def test_saved_profile_refresh_releases_all_selected_leases_before_external_work(self):
        owners, boundaries = [], []
        initialize = ConnectionOwner.__init__

        def observe_owner(owner, **values):
            initialize(owner, **values)
            owners.append(owner)

        def observe_effect(label, method):
            def invoke(participant, *args, **values):
                self.assertTrue(owners)
                self.assertEqual(
                    sum(owner.state().active for owner in owners),
                    0,
                    f"Native selected lease retained at {label} entry.",
                )
                boundaries.append(label)
                return method(participant, *args, **values)

            return invoke

        with ExitStack() as patches:
            patches.enter_context(patch.object(ConnectionOwner, "__init__", observe_owner))
            transport = refresh.OAuthTokenHttpTransport
            patches.enter_context(
                patch.object(
                    transport, "post_once", observe_effect("oauth_http", transport.post_once)
                )
            )
            for name in (
                "read_candidate",
                "write_candidate",
                "prove_absence",
                "delete_inventory_coordinate",
            ):
                patches.enter_context(
                    patch.object(
                        OAuthCredentialVault,
                        name,
                        observe_effect(name, getattr(OAuthCredentialVault, name)),
                    )
                )
            case = oauth_execution.OAuthRemoteToolExecutionTests(
                "test_approved_tool_refreshes_before_its_dispatch_and_preserves_saved_profile_authority"
            )
            try:
                case.test_approved_tool_refreshes_before_its_dispatch_and_preserves_saved_profile_authority()
            finally:
                case.doCleanups()
        self.assertGreaterEqual(boundaries.count("oauth_http"), 2)
        self.assertIn("read_candidate", boundaries)
        self.assertIn("write_candidate", boundaries)
        self.assertTrue(all(owner.state().active == 0 for owner in owners))
