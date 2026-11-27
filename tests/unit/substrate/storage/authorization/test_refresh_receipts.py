"""Exact committed event truth remains separate from current grant authority."""

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.phase import authority, queries, receipts
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from tests.unit.substrate.storage.authorization import test_phase as phase_fixture


class RefreshReceiptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        phase_fixture.PhaseRefreshAuthorityTests.setUpClass.__func__(cls)

    setUp = phase_fixture.PhaseRefreshAuthorityTests.setUp

    def rows(self, expected):
        parts = (
            authority.current_authority_query_parts(
                authority=self.scope,
                binding_digest=self.binding,
                bind=lambda key: ":" + key,
                dialect="sqlite",
            ),
            receipts.query_parts(expected, bind=lambda key: ":" + key, dialect="sqlite"),
        )
        sql, parameters = queries.statement(parts, dialect="sqlite")
        return queries.split_records(tuple(dict(row) for row in self.db.execute(sql, parameters)))

    def test_committed_receipt_is_exact_even_after_a_later_canonical_revocation(self):
        with self.fixture.transactions.transaction():
            SQLiteScopedPermissionGrantStore(self.db).revoke(
                **self.key, revoked_by="local.node.operator"
            )
            revoked = self.fixture.events.append(
                event_type=SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
                source=SCOPED_PERMISSION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=dict(self.key, authority_scope=self.scope),
            )
        records = self.rows(self.granted)
        actual = receipts.decode(records["receipt"], self.granted, event=event_from_row)
        self.assertEqual(actual, self.granted)
        self.assertNotEqual(actual, revoked)
        values = dict(
            authority=self.scope,
            binding_digest=self.binding,
            event=event_from_row,
            dialect="sqlite",
        )
        with self.assertRaises(AuthorizationCeremonyConflict):
            authority.decode_current_authority_records(records["authority"], **values)

    def test_missing_or_changed_event_cannot_acknowledge_a_commit(self):
        original = self.rows(self.granted)["receipt"]
        for field, value in (
            ("id", str(uuid4())),
            ("sequence", self.granted.sequence + 1),
            ("source", "foreign.source"),
            ("actor_id", "foreign.actor"),
        ):
            expected = replace(self.granted, **{field: value})
            with self.subTest(field=field), self.assertRaises(AuthorizationCeremonyUnavailable):
                receipts.decode(original, expected, event=event_from_row)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            receipts.decode((), self.granted, event=event_from_row)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            receipts.decode((*original, *original), self.granted, event=event_from_row)
