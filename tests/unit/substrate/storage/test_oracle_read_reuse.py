"""Construction and abandoned cleanup keep native credentials out of effects/logs."""

import importlib.util
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleReadReuseOwnershipTests(unittest.TestCase):
    def test_constructing_and_closing_an_unused_owner_resolves_no_credentials(self):
        from branespace.data_layer.oracle.agents.composition.session import (
            OracleConversationProofProvider,
        )
        from branespace.data_layer.oracle.database.connection import OracleDestination

        secret = Mock(side_effect=AssertionError("construction may not resolve a credential"))
        with (
            patch("oracledb.connect", side_effect=AssertionError("unexpected connection")),
            patch("oracledb.create_pool", side_effect=AssertionError("unexpected pool")),
        ):
            provider = OracleConversationProofProvider(
                OracleDestination(
                    "127.0.0.1",
                    1521,
                    "synthetic",
                    "BRANE_RUNTIME",
                    "BRANE_OWNER",
                    password=secret,
                    local_tcp=True,
                ),
                "synthetic-store",
            )
            provider.close()
            provider.close()
        secret.assert_not_called()

    def test_operator_connection_cannot_enter_the_read_pool(self):
        from branespace.data_layer.oracle.database.connection import (
            OracleCleanupReceipt,
            OracleDestination,
            OracleReadConnectionPool,
            open_connection,
        )
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        secret = Mock(side_effect=AssertionError("operator credential must not be read"))
        destination = OracleDestination(
            "127.0.0.1",
            1521,
            "synthetic",
            "BRANE_OWNER",
            "BRANE_OWNER",
            password=secret,
            local_tcp=True,
        )
        owner = OracleReadConnectionPool()
        with (
            self.assertRaises(ConversationStorageError),
            open_connection(destination, read_pool=owner, cleanup_receipt=OracleCleanupReceipt()),
        ):
            self.fail("operator entered pooled runtime custody")
        owner.close()
        secret.assert_not_called()

    def test_abandoned_native_cleanup_failure_reports_no_native_error_prose(self):
        from branespace.data_layer.oracle.database import connection

        native = Mock()
        native.close.side_effect = RuntimeError("synthetic private credential and destination")
        with self.assertLogs(connection.__name__, level="WARNING") as captured:
            connection._close_orphaned_read_pool(native)
        self.assertEqual(len(captured.records), 1)
        self.assertEqual(
            captured.records[0].getMessage(),
            "Oracle idle read pool cleanup could not be confirmed.",
        )
