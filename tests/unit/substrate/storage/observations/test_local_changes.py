"""Local mutation versions across transaction publication and resource reuse."""

import unittest


class LocalStorageChangeTests(unittest.TestCase):
    def test_native_provider_facets_share_the_selected_owners_versions(self):
        from importlib import import_module
        from types import SimpleNamespace

        for dialect, prefix, owner_module, owner_name, attribute in (
            (
                "postgresql",
                "PostgreSQL",
                "database.connection",
                "PostgreSQLConnectionOwner",
                "connection_owner",
            ),
            ("mysql", "MySQL", "transactions.connections", "MySQLRuntimeConnections", "resources"),
            (
                "sqlserver",
                "SQLServer",
                "transactions.ownership",
                "SQLServerRuntimeConnections",
                "connections",
            ),
        ):
            with self.subTest(dialect=dialect):
                base = "branespace.data_layer." + dialect + "."
                owner = getattr(import_module(base + owner_module), owner_name)(SimpleNamespace())
                self.addCleanup(owner.close)
                facets = (
                    getattr(import_module(base + path), prefix + name)(
                        destination=SimpleNamespace(),
                        expected_store_id="unopened-fixture",
                        **{attribute: owner},
                    )
                    for path, name in (
                        ("agents.composition.provider", "ConversationProofProvider"),
                        ("extensions.composition", "PluginConfigurationProofProvider"),
                    )
                )
                for facet in facets:
                    self.assertIs(facet.local_changes, owner.changes)
