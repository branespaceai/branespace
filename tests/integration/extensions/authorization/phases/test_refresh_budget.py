"""Whole application refresh budget, separate from the simulated network's audit."""

import sqlite3
import unittest
from collections import Counter
from contextlib import closing, contextmanager
from unittest.mock import patch

from tests.integration.extensions.authorization.discovery import test_discovery_attempt as scenario
from tests.integration.extensions.authorization.lifecycle import test_refresh as refresh_fixture


class OAuthRefreshBudgetTests(scenario.OAuthDiscoveryScenario, unittest.TestCase):
    initial = refresh_fixture.OAuthRefreshTests.initial
    refresh = refresh_fixture.OAuthRefreshTests.refresh

    def setUp(self):
        # Install before fixture setup, including handles retained by a mount.
        # Every callback consults the current interval; it must not retain a
        # previous interval's counter when its connection outlives that read.
        self._read_counter = None
        connect = sqlite3.connect

        def observe(statement):
            if self._read_counter is not None:
                verb = statement.lstrip().split(None, 1)[0].upper()
                self._read_counter[verb] += 1

        def opened(*args, **kwargs):
            connection = connect(*args, **kwargs)
            connection.set_trace_callback(observe)
            return connection

        self.enterContext(patch.object(sqlite3, "connect", opened))
        scenario.OAuthDiscoveryScenario.setUp(self)

    @contextmanager
    def measured(self):
        counts, harness = Counter(), Counter()
        inspect = self.inspect
        self.assertIsNone(self._read_counter)

        def audit_dispatch():
            # The fake socket asserts dispatch by replaying complete history.
            # Keep that assertion, but report its SQL separately: the production
            # socket performs no such audit. Never exclude a production frame.
            previous, self._read_counter = self._read_counter, harness
            try:
                return inspect()
            finally:
                self._read_counter = previous

        self._read_counter = counts
        try:
            with patch.object(self, "inspect", audit_dispatch):
                yield counts, harness
        finally:
            self._read_counter = None

    def test_budget_counts_preexisting_and_retained_connections_in_each_interval(self):
        before = self.enterContext(closing(sqlite3.connect(":memory:")))
        with self.measured() as (first, _):
            retained = self.enterContext(closing(sqlite3.connect(":memory:")))
            before.execute("SELECT 1").fetchone()
            retained.execute("SELECT 2").fetchone()
        with self.measured() as (second, _):
            before.execute("SELECT 3").fetchone()
            retained.execute("SELECT 4").fetchone()
        self.assertEqual((first["SELECT"], second["SELECT"]), (2, 2))

    def test_complete_refresh_has_constant_read_budget_across_successive_rotations(self):
        previous, vault = self.initial()
        reads = []
        for cycle in range(3):
            with (
                self.subTest(cycle=cycle + 1),
                self.measured() as (counts, harness),
                self.network(
                    (
                        {
                            "access_token": "disposable.budget.fixture",
                            "token_type": "Bearer",
                            "expires_in": 110,
                        },
                    )
                ),
            ):
                current = self.refresh(previous, vault)
                self.assertEqual(current.lifecycle.state, "ready")
                self.assertEqual(current.binding, previous.binding)
                self.assertEqual(
                    current.pointer["bundle_revision"], previous.pointer["bundle_revision"] + 1
                )
                actual = counts["SELECT"] + counts["WITH"]
                self.assertLessEqual(actual, 23, dict(counts))
                self.assertEqual(counts["COMMIT"], 5)
                self.assertGreater(harness["SELECT"], 0)
                reads.append(actual)
                previous = current
        self.assertEqual(len(set(reads)), 1, reads)

    def test_failed_settlement_rolls_back_publication_but_keeps_recoverable_validation(self):
        from branespace.app.services.governance.authorizations.custody.credentials import (
            OAuthCredentialVault,
        )
        from branespace.app.services.governance.authorizations.lifecycle import reconciliation
        from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
            SQLiteAuthorizationCeremonyStore,
        )

        class SimulatedProcessExit(BaseException):
            pass

        previous, vault = self.initial()
        require_published = SQLiteAuthorizationCeremonyStore._require_published

        def interrupt_new_publication(current, operation):
            if (
                operation.state.kind == "refresh"
                and current.pointer is not None
                and current.pointer["bundle_revision"] > previous.pointer["bundle_revision"]
            ):
                raise SimulatedProcessExit
            return require_published(current, operation)

        with (
            self.network(
                (
                    {
                        "access_token": "disposable.atomic.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            patch.object(
                SQLiteAuthorizationCeremonyStore,
                "_require_published",
                staticmethod(interrupt_new_publication),
            ),
            self.assertRaises(SimulatedProcessExit),
        ):
            self.refresh(previous, vault)
        interrupted = self.inspect()
        self.assertEqual(interrupted.pointer, previous.pointer)
        self.assertEqual(interrupted.lifecycle.state, "refreshing")
        self.assertEqual(interrupted.custody[-1].state.status, "written")
        self.assertEqual(len(interrupted.validations), len(previous.validations) + 1)
        operation_id = interrupted.operations[-1].record.payload["operation_id"]
        with (
            patch.object(
                reconciliation,
                "OAuthCredentialVault",
                side_effect=lambda: OAuthCredentialVault(vault),
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("recovery contacted network")),
        ):
            current = reconciliation.reconcile_oauth_operation(
                storage_provider=self._refresh_provider,
                home=self.home,
                plugin_source_roots=self.roots,
                mounted_runtime=self.commands._mounted,
                core_port=8765,
                operation_id=operation_id,
            )
        self.assertEqual(current.lifecycle.state, "ready")
        self.assertEqual(
            current.pointer["bundle_revision"], previous.pointer["bundle_revision"] + 1
        )
        self.assertEqual(self.inspect().validations, interrupted.validations)
        self.assertEqual(len(self.sockets), 1)
