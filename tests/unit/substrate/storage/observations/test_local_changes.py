"""Local mutation versions across transaction publication and resource reuse."""

import unittest
from contextlib import contextmanager

from branespace.data_layer.common.transactions.connections import LocalStorageChanges


class LocalStorageChangeTests(unittest.TestCase):
    def test_raw_writer_fences_independent_owners_through_failure_and_cleanup(self):
        from uuid import uuid4

        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
            local_storage_changes,
        )
        from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
        changes = local_storage_changes(identity)
        self.assertIs(local_storage_changes(identity), changes)
        for scoped_vector_layout, retirements in ((False, 1), (True, 0)):
            with self.subTest(scoped_vector_layout=scoped_vector_layout):
                before = changes.capture(None)
                generation = changes.structure_generation
                with (
                    self.assertRaisesRegex(RuntimeError, "uncertain"),
                    fence_local_storage_mutation(
                        identity, scoped_vector_layout=scoped_vector_layout
                    ),
                ):
                    self.assertFalse(changes.current(before))
                    self.assertIsNone(local_storage_changes(identity).capture(None))
                    self.assertEqual(changes.structure_generation, generation + retirements)
                    raise RuntimeError("uncertain")
                self.assertFalse(changes.current(before))
                self.assertTrue(changes.current(changes.capture(None)))
                self.assertEqual(changes.structure_generation, generation + 2 * retirements)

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

    def test_transaction_publication_fences_reads_until_native_settlement(self):
        from types import SimpleNamespace

        from branespace.data_layer.common.transactions.connections import publishes_storage_changes

        for outcome in ("committed", "rolled_back", "unknown"):
            with self.subTest(outcome=outcome):
                changes, wakes = LocalStorageChanges(), []
                changes.subscribe(lambda wakes=wakes: wakes.append(True))
                manager = SimpleNamespace(
                    _connection=SimpleNamespace(
                        _lease=SimpleNamespace(_owner=SimpleNamespace(changes=changes))
                    )
                )

                @publishes_storage_changes
                @contextmanager
                def transaction(owner, outcome=outcome):
                    scope = SimpleNamespace(outcome="active")
                    try:
                        yield scope
                    finally:
                        scope.outcome = outcome

                before = changes.capture((("profile", "one"),))
                with transaction(manager):
                    self.assertFalse(changes.current(before))
                    self.assertIsNone(changes.capture(None))
                    self.assertEqual(wakes, [])
                self.assertEqual(changes.current(before), outcome == "rolled_back")
                self.assertEqual(len(wakes), int(outcome != "rolled_back"))

    def test_versions_fence_both_sides_of_settlement_and_preserve_unrelated_answers(self):
        changes = LocalStorageChanges()
        first = changes.capture((("profile", "one"),))
        other = changes.capture((("profile", "two"),))
        writer = changes.begin()
        self.assertIsNone(changes.capture((("profile", "one"),)))
        self.assertFalse(changes.current(first))
        changes.settle(writer, outcome="committed", dependencies=(("profile", "one"),))
        self.assertFalse(changes.current(first))
        self.assertTrue(changes.current(other))
        self.assertFalse(changes.current(other, publishing=True))
        self.assertTrue(changes.current(changes.capture((("profile", "one"),)), publishing=True))

    def test_reordered_commits_unknown_and_undeclared_mutations_are_sticky(self):
        changes = LocalStorageChanges()
        before = changes.capture((("profile", "one"),))
        first, second = changes.begin(), changes.begin()
        changes.settle(second, outcome="committed", dependencies=(("profile", "one"),))
        self.assertFalse(changes.current(before))
        changes.settle(first, outcome="committed", dependencies=())
        self.assertFalse(changes.current(before))
        for outcome, dependencies in (("committed", None), ("unknown", ())):
            current = changes.capture((("profile", "other"),))
            changes.settle(changes.begin(), outcome=outcome, dependencies=dependencies)
            self.assertFalse(changes.current(current))

    def test_noop_rollback_and_shared_clock_do_not_create_repeated_work(self):
        changes, wakes, checks = LocalStorageChanges(), [], []
        remove = changes.subscribe(lambda: wakes.append(True))
        changes.subscribe(lambda: (_ for _ in ()).throw(RuntimeError("lost wake")))
        changes.subscribe_reconciliation(checks.append)
        for outcome, changed in (("committed", False), ("rolled_back", True)):
            changes.settle(changes.begin(), outcome=outcome, changed=changed)
        self.assertEqual(wakes, [])
        changes.settle(changes.begin(), outcome="committed")
        self.assertEqual(wakes, [True])
        self.assertTrue(changes.reconcile((1, 0)))
        sequence = changes.sequence
        self.assertFalse(changes.reconcile((1, 0)))
        self.assertEqual(changes.sequence, sequence)
        self.assertEqual(checks, [True, False])
        self.assertTrue(changes.reconcile(None))
        remove()
        changes.settle(changes.begin(), outcome="committed")
        self.assertEqual(wakes, [True])
