"""Real SQLite denial projection, bounded cold reads, backfill and rollback."""

import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
    require_recipient_current,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_EVENTS,
    catalog_dispatch_fact,
    catalog_rejected_fact,
    catalog_reservation_fact,
)
from tests.contract.tools.remote.test_catalog_operations import dispatch, reservation


class RecipientProjectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "projection.sqlite3"
        self.database = connect_database(self.path)
        self.addCleanup(self.database.close)
        run_migrations(self.database, load_migrations())
        self.events = SQLiteEventStore(self.database)
        self.reserved = reservation("oauth_bearer")
        self.binding = self.reserved.record.payload["authority_scope"][
            "authorization_binding_digest"
        ]
        self.rejected = catalog_rejected_fact(
            dispatch(self.reserved), diagnostic_code="credential_reflection_blocked"
        )

    def append(self, kind, payload):
        return self.events.append(
            event_type=kind,
            actor_id="local.node.operator",
            source="kernel.agent_tools",
            payload=payload,
        )

    def reserve(self):
        return self.append(CATALOG_EVENTS[0], catalog_reservation_fact(self.reserved.record))

    def legacy_database(self, facts):
        old = connect_database(self.path.parent / "old.sqlite3")
        self.addCleanup(old.close)
        run_migrations(old, tuple(m for m in load_migrations() if int(m.version) < 15))
        for kind, payload in facts:
            old.execute(
                "INSERT INTO events(id,event_type,actor_id,source,payload_json) VALUES(?,?,?,?,?)",
                (
                    str(uuid4()),
                    kind,
                    "local.node.operator",
                    "kernel.agent_tools",
                    json.dumps(to_json_compatible(payload)),
                ),
            )
        return old

    def test_migration_backfills_old_negative_facts_without_changing_events(self):
        old = self.legacy_database(
            (
                (CATALOG_EVENTS[0], catalog_reservation_fact(self.reserved.record)),
                (
                    CATALOG_EVENTS[1],
                    catalog_dispatch_fact(self.reserved, dispatched_at_epoch_ms=1_000_001),
                ),
                (CATALOG_EVENTS[3], self.rejected),
            )
        )
        before = SQLiteEventStore(old).list_events()
        run_migrations(old, load_migrations())
        self.assertEqual(SQLiteEventStore(old).list_events(), before)
        with self.assertRaises(OAuthResourceUseUnavailable):
            require_recipient_current(old, None, self.binding)
