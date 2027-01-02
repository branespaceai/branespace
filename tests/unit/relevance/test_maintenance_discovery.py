"""Keep restored maintenance discovery complete within its raw and effective bounds."""

from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.relevance.maintenance import authorization
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionPermissionUnavailable,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantRecord
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStoreIdentity
from tests.unit.relevance.test_host_projection_maintenance_authority import _scope


class MaintenanceDiscoveryTests(TestCase):
    def setUp(self):
        # Exercise both sentinels without constructing thousands of grants per test.
        self.enterContext(patch.object(authorization, "MAX_ACTIVATED_RELEVANCE_SOURCES", 2))
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "0" * 64)
        self.initial = CoreHistoryAdmission(identity, identity.history_id)
        self.history = CoreHistoryAdmission(
            identity,
            str(uuid4()),
            transition_event_id=str(uuid4()),
            transition_sequence=10,
            transition_digest="1" * 64,
            cutover_iat=1,
            anchor_id=str(uuid4()),
            anchor_digest="2" * 64,
        )
        self.scopes = sorted(
            (replace(_scope(), operation_route_digest=f"sha256:{i:064x}") for i in range(7)),
            key=lambda scope: scope.digest,
        )
        self.rows = tuple(
            ScopedPermissionGrantRecord(
                **asdict(scope.grant),
                authority_scope=scope.payload,
                granted_by="fixture",
                granted_at="2026-01-01T00:00:00.000Z",
            )
            for scope in self.scopes
        )
        self.grants = SimpleNamespace(
            list_current_grants=Mock(), get_current_set_with_event_revisions=Mock()
        )

    def discover(self, rows, *, initial=False):
        self.grants.list_current_grants.return_value = rows
        source = SimpleNamespace(history=self.initial if initial else self.history)
        return authorization.list_active_relevance_host_projection_maintenance_scopes(
            storage=SimpleNamespace(source=source, grants=self.grants)
        )

    def test_retained_rows_do_not_hide_late_current_rows(self):
        rows = self.rows[:6]
        reader = self.grants.get_current_set_with_event_revisions
        reader.return_value = tuple(zip(rows, (2, 4, 9, 10, 11, 12), strict=True))
        self.assertEqual(self.discover(rows), tuple(self.scopes[4:6]))
        reader.assert_called_once_with(grants=tuple(row.to_grant() for row in rows))
        self.assertEqual(self.grants.list_current_grants.call_args.kwargs["limit"], 7)
        reader.return_value = tuple(zip(rows, (2, 4, 9, 11, 12, 13), strict=True))
        with self.assertRaises(RelevanceHostProjectionPermissionUnavailable):
            self.discover(rows)

    def test_incomplete_inventories_never_return_a_prefix(self):
        for initial, limit in ((True, 3), (False, 7)):
            with self.subTest(initial=initial):
                with self.assertRaises(RelevanceHostProjectionPermissionUnavailable):
                    self.discover(self.rows[:limit], initial=initial)
                self.assertEqual(self.grants.list_current_grants.call_args.kwargs["limit"], limit)
        self.assertEqual(self.discover(self.rows[:2], initial=True), tuple(self.scopes[:2]))
        self.grants.get_current_set_with_event_revisions.assert_not_called()

    def test_inconsistent_rows_and_missing_or_changed_historical_pairs_block_all(self):
        first, second, last = self.rows[:3]
        reader = self.grants.get_current_set_with_event_revisions
        for rows in ((first, first), (second, first)):
            reader.return_value = tuple(zip(rows, (11, 10), strict=True))
            with self.assertRaises(RelevanceHostProjectionPermissionUnavailable):
                self.discover(rows)
        for suffix in (
            (),
            ((None, None),),
            ((last, True),),
            ((replace(last, granted_by="changed"), 9),),
        ):
            reader.return_value = ((first, 11), (second, 10), *suffix)
            with self.assertRaises(RelevanceHostProjectionPermissionUnavailable):
                self.discover(self.rows[:3])

    def test_scalar_store_checks_the_same_occurrences(self):
        del self.grants.get_current_set_with_event_revisions
        rows = self.rows[:3]
        reader = self.grants.get_current_with_event_revision = Mock(
            side_effect=zip(rows, (8, 10, 11), strict=True)
        )
        self.assertEqual(self.discover(rows), (self.scopes[2],))
        self.assertEqual(
            [call.kwargs for call in reader.call_args_list],
            [asdict(row.to_grant()) for row in rows],
        )
