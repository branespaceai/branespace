"""Policy custody and atomic conversion preserve authority and historical facts."""

import unittest
from datetime import UTC, datetime, timedelta
from tempfile import TemporaryDirectory

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.computer_delegation_policy import (
    ComputerDelegationPolicyUnavailable,
    initialize_computer_delegation_policy,
    inspect_computer_delegation_policy,
    replace_computer_delegation_policy,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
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
    computer_delegation_deadline,
)
from tests.support.substrate.home import initialized_home


class ComputerDelegationPolicyStoreTests(unittest.TestCase):
    def setUp(self):
        self.home = initialized_home(self.enterContext(TemporaryDirectory()))
        self.connection = connect_existing_database(database_path(self.home))
        self.addCleanup(self.connection.close)

    def reopen(self):
        return self.enterContext(select_core_storage(self.home)).conversation_storage()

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

    def test_invalid_legacy_does_not_become_permissive_baseline(self):
        self.legacy(allowance=99)
        before = self.events()
        with self.assertRaises(ComputerDelegationPolicyUnavailable):
            initialize_computer_delegation_policy(storage_provider=self.reopen())
        with self.assertRaises(ComputerDelegationPolicyUnavailable):
            inspect_computer_delegation_policy(storage_provider=self.reopen())
        self.assertEqual(self.events(), before)

    def test_existing_policy_wins_over_legacy_and_conversion_preserves_empty_selection(self):
        saved = replace_computer_delegation_policy(
            storage_provider=self.reopen(),
            expected_revision=None,
            policy=ComputerDelegationPolicy(2, 60).value(),
            command_origin="local.http",
        )
        self.legacy(operators=[])
        initialize_computer_delegation_policy(storage_provider=self.reopen())
        self.assertEqual(
            inspect_computer_delegation_policy(storage_provider=self.reopen()),
            saved,
        )
        selection, _ = SQLiteResponseConstructionSelectionStore(self.connection).get_current()
        self.assertEqual(list(selection.value["operator_provider_ids"]), [])
        self.assertEqual(len(self.events()), 3)
