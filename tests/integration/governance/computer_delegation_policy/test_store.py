"""Policy custody and atomic conversion preserve authority and historical facts."""

import unittest
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.governance.computer_delegation_policy import (
    ComputerDelegationPolicyOutcomeUnknown,
    ComputerDelegationPolicyUnavailable,
    initialize_computer_delegation_policy,
    inspect_computer_delegation_policy,
    replace_computer_delegation_policy,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.computer_delegation_policy import (
    SQLiteComputerDelegationPolicyStore,
    read_computer_delegation_policy,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.settings.canonical_setting import (
    EventBackedSettingStore,
)
from branespace.data_layer.sqlite.substrate.settings.legacy_agent_run_defaults import (
    LEGACY_AGENT_RUN_DEFAULTS_COORDINATE,
)
from branespace.data_layer.sqlite.substrate.settings.response_construction_selection import (
    SQLiteResponseConstructionSelectionStore,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    MAX_EXACT_INTEGER,
    ComputerDelegationPolicy,
    ComputerDelegationPolicyDenied,
    computer_delegation_deadline,
)


class ComputerDelegationPolicyStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name)
        initialize_selected_core(self.home)
        self.connection = connect_existing_database(database_path(self.home))
        self.addCleanup(self.connection.close)

    def events(self):
        return SQLiteEventStore(self.connection).list_events_by_type(
            event_types=("kernel.setting.set",)
        )

    def legacy(self, *, operators=None, allowance=5, lifetime=420):
        return EventBackedSettingStore(
            self.connection, coordinate=LEGACY_AGENT_RUN_DEFAULTS_COORDINATE
        ).replace(
            expected_revision=None,
            value={
                "computer_allowance": allowance,
                "delegation_lifetime_seconds": lifetime,
                "response_operators": operators,
            },
            require_valid_current=lambda value: None,
        )

    def test_initial_policy_is_conservative_and_reads_or_blank_startup_write_nothing(self):
        initialize_computer_delegation_policy(
            storage_provider=select_core_storage(self.home).conversation_storage()
        )
        snapshot = inspect_computer_delegation_policy(
            storage_provider=select_core_storage(self.home).conversation_storage()
        )
        self.assertIsNone(snapshot.revision)
        self.assertEqual(snapshot.policy, ComputerDelegationPolicy(16, 1800))
        self.assertEqual(self.events(), ())
        snapshot.policy.require_permits(computer_allowance=16, delegation_lifetime_seconds=1800)
        for allowance, lifetime in ((17, 1800), (16, 1801), (True, 1), (1, 0)):
            with (
                self.subTest(allowance=allowance, lifetime=lifetime),
                self.assertRaises(ComputerDelegationPolicyDenied),
            ):
                snapshot.policy.require_permits(
                    computer_allowance=allowance, delegation_lifetime_seconds=lifetime
                )

    def test_deadline_limits_are_representational_not_operational(self):
        started = datetime(2026, 9, 22, tzinfo=UTC)
        self.assertEqual(computer_delegation_deadline(started, 7200), started + timedelta(hours=2))
        self.assertEqual(computer_delegation_deadline(started, 86_400), started + timedelta(days=1))
        for value in (True, 0, -1, 1.0, MAX_EXACT_INTEGER, MAX_EXACT_INTEGER + 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                computer_delegation_deadline(started, value)
        with self.assertRaises(ValueError):
            computer_delegation_deadline(datetime.max.replace(tzinfo=UTC), 1)
        self.assertEqual(self.events(), ())

    def test_conversion_is_atomic_idempotent_and_preserves_old_fact_and_order(self):
        operators = ["example.second", "example.first", "example.second"]
        old, old_revision = self.legacy(operators=operators)
        before = self.events()
        with self.assertRaises(ComputerDelegationPolicyUnavailable):
            inspect_computer_delegation_policy(
                storage_provider=select_core_storage(self.home).conversation_storage()
            )
        initialize_computer_delegation_policy(
            storage_provider=select_core_storage(self.home).conversation_storage()
        )
        snapshot = inspect_computer_delegation_policy(
            storage_provider=select_core_storage(self.home).conversation_storage()
        )
        self.assertGreater(snapshot.revision, old_revision)
        self.assertEqual(snapshot.policy, ComputerDelegationPolicy(5, 420))
        selection, revision = SQLiteResponseConstructionSelectionStore(
            self.connection
        ).get_current()
        self.assertGreater(revision, snapshot.revision)
        self.assertEqual(list(selection.value["operator_provider_ids"]), operators)
        self.assertEqual(self.events()[:1], before)
        legacy, _ = EventBackedSettingStore(
            self.connection, coordinate=LEGACY_AGENT_RUN_DEFAULTS_COORDINATE
        ).get_current()
        self.assertEqual(legacy, old)
        initialize_computer_delegation_policy(
            storage_provider=select_core_storage(self.home).conversation_storage()
        )
        self.assertEqual(len(self.events()), 3)

    def test_conversion_failure_rolls_back_both_destinations(self):
        self.legacy(operators=[])
        before = self.events()
        with (
            patch.object(
                SQLiteResponseConstructionSelectionStore,
                "replace_in_transaction",
                side_effect=ValueError("synthetic response write refusal"),
            ),
            self.assertRaises(ComputerDelegationPolicyUnavailable),
        ):
            initialize_computer_delegation_policy(
                storage_provider=select_core_storage(self.home).conversation_storage()
            )
        self.assertEqual(self.events(), before)
        self.assertEqual(
            SQLiteComputerDelegationPolicyStore(self.connection).get_current(), (None, None)
        )
        self.assertEqual(
            SQLiteResponseConstructionSelectionStore(self.connection).get_current(), (None, None)
        )
        with self.assertRaises(ComputerDelegationPolicyUnavailable):
            inspect_computer_delegation_policy(
                storage_provider=select_core_storage(self.home).conversation_storage()
            )

    def test_invalid_legacy_does_not_become_permissive_baseline(self):
        self.legacy(allowance=99)
        before = self.events()
        with self.assertRaises(ComputerDelegationPolicyUnavailable):
            initialize_computer_delegation_policy(
                storage_provider=select_core_storage(self.home).conversation_storage()
            )
        with self.assertRaises(ComputerDelegationPolicyUnavailable):
            inspect_computer_delegation_policy(
                storage_provider=select_core_storage(self.home).conversation_storage()
            )
        self.assertEqual(self.events(), before)

    def test_existing_policy_wins_over_legacy_and_conversion_preserves_empty_selection(self):
        saved = replace_computer_delegation_policy(
            storage_provider=select_core_storage(self.home).conversation_storage(),
            expected_revision=None,
            policy=ComputerDelegationPolicy(2, 60).value(),
            command_origin="local.http",
        )
        self.legacy(operators=[])
        initialize_computer_delegation_policy(
            storage_provider=select_core_storage(self.home).conversation_storage()
        )
        self.assertEqual(
            inspect_computer_delegation_policy(
                storage_provider=select_core_storage(self.home).conversation_storage()
            ),
            saved,
        )
        selection, _ = SQLiteResponseConstructionSelectionStore(self.connection).get_current()
        self.assertEqual(list(selection.value["operator_provider_ids"]), [])
        self.assertEqual(len(self.events()), 3)

    def test_admission_reader_observes_the_callers_transaction_and_never_mutates(self):
        with closing(connect_existing_database(database_path(self.home))) as writer:
            writer.execute("BEGIN IMMEDIATE")
            policy = ComputerDelegationPolicy(3, 120)
            SQLiteComputerDelegationPolicyStore(writer).replace_in_transaction(
                expected_revision=None,
                value=policy.value(),
                require_valid_current=lambda value: None,
            )
            self.assertEqual(read_computer_delegation_policy(writer).policy, policy)
            self.assertTrue(writer.in_transaction)
            writer.execute("ROLLBACK")
        self.assertEqual(self.events(), ())

    def test_post_commit_connection_failure_stays_unknown_and_is_inspectable(self):
        provider = select_core_storage(self.home).conversation_storage()

        class FailedAcknowledgement:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as session:
                    yield session
                raise OSError("synthetic acknowledgement failure")

        with self.assertRaises(ComputerDelegationPolicyOutcomeUnknown):
            replace_computer_delegation_policy(
                storage_provider=FailedAcknowledgement(),
                expected_revision=None,
                policy=ComputerDelegationPolicy(3, 120).value(),
                command_origin="local.http",
            )
        self.assertEqual(
            inspect_computer_delegation_policy(
                storage_provider=select_core_storage(self.home).conversation_storage()
            ).policy,
            ComputerDelegationPolicy(3, 120),
        )
        self.assertEqual(len(self.events()), 1)
