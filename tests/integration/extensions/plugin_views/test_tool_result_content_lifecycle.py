"""Populated native snapshot inventory and deletion, independent of worker setup."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4, uuid5

from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.kernel.domain.extensions.plugin_views import (
    PLUGIN_VIEW_RESULT_BRANE_TYPE,
    PLUGIN_VIEW_RESULT_EVENT,
    PLUGIN_VIEW_RESULT_RELATION_TYPE,
    PLUGIN_VIEW_RESULT_SOURCE,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectNotFoundError
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT


class NativeResultContentContract:
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.storage = self.provider(history)

    def test_native_snapshot_inventory_and_conversation_deletion(self):
        with self.storage.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        service = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            storage_provider=self.storage,
        )
        authority = dict(command_origin="local.cli", authority_scope=f"app_home:{self.home}")
        conversation = service.create_session(
            **authority, idempotency_key="native-result"
        ).session.session_id
        invocation = str(uuid4())
        result = str(uuid5(UUID(invocation), "test.native.view"))
        content = b'{"rows":[{"value":7}]}'
        object_id = ObjectId.from_bytes(content)
        # A synthetic capture receipt isolates adapter SQL/GC from worker startup.
        # The actual typed worker path is covered by test_selected_tool_results.
        with self.storage.session() as session, session.transaction() as scope:
            event = session.events.append(
                event_type=PLUGIN_VIEW_RESULT_EVENT,
                source=PLUGIN_VIEW_RESULT_SOURCE,
                actor_id="test",
                payload=dict(
                    schema_version=1,
                    result_id=result,
                    conversation_id=conversation,
                    turn_id=str(uuid4()),
                    job_id=str(uuid4()),
                    run_id=str(uuid4()),
                    invocation_id=invocation,
                    settlement_event_id=str(uuid4()),
                    view={"view_type_id": "test.native.view"},
                    binding={},
                    content_object_id=object_id.value,
                    content_size_bytes=len(content),
                ),
            )
            session.branes.create_brane(
                brane_id=result,
                brane_type=PLUGIN_VIEW_RESULT_BRANE_TYPE,
                source_event_id=event.id,
            )
            session.branes.create_brane(
                brane_id=invocation, brane_type="test.invocation", source_event_id=event.id
            )
            session.relations.create_relation(
                relation_id=result,
                relation_type=PLUGIN_VIEW_RESULT_RELATION_TYPE,
                source_event_id=event.id,
                participants=(
                    RelationParticipant("result", RelationTargetType.BRANE, result, 1),
                    RelationParticipant("invocation", RelationTargetType.BRANE, invocation, 2),
                    RelationParticipant("conversation", RelationTargetType.BRANE, conversation, 3),
                    RelationParticipant("content", RelationTargetType.OBJECT, object_id.value, 4),
                ),
            )
            session.structured_content.publish(
                brane_id=result,
                schema_id=PLUGIN_VIEW_RESULT_BRANE_TYPE,
                content=content,
                scope=scope,
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            snapshot = SimpleNamespace(
                _connection=session._connection,
                _transactions=session.transactions,
                require_active=session._require_read_participants,
            )
            self.assertEqual(self.capture_roster(snapshot), ())
            self.assertEqual(
                session.structured_content.read(
                    brane_id=result,
                    schema_id=PLUGIN_VIEW_RESULT_BRANE_TYPE,
                    object_id=object_id,
                    max_bytes=32768,
                ),
                content,
            )
        service.archive_session(
            **authority, session_id=conversation, idempotency_key="archive-native-result"
        )
        service.delete_archived_session(
            **authority, session_id=conversation, idempotency_key="delete-native-result"
        )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.branes.get_brane(result))
            self.assertIsNone(session.relations.get_relation(result))
            self.assertEqual(session.events.get_event(event.id), event)
            with self.assertRaises(ObjectNotFoundError):
                session.structured_content.inspect_reference(
                    brane_id=result,
                    schema_id=PLUGIN_VIEW_RESULT_BRANE_TYPE,
                    object_id=object_id,
                )
            self.assertEqual(
                self.capture_roster(
                    SimpleNamespace(
                        _connection=session._connection,
                        _transactions=session.transactions,
                        require_active=session._require_read_participants,
                    )
                ),
                (),
            )


class SQLiteResultContentTests(NativeResultContentContract, unittest.TestCase):
    def setUp(self):
        native.SQLiteConversationStorageTests.setUp(self)
        self.storage = self.provider

    reopen = native.SQLiteConversationStorageTests.reopen

    def capture_roster(self, snapshot):
        from branespace.data_layer.sqlite.runtime.objects import capture_object_roster

        return capture_object_roster(snapshot)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLResultContentTests(NativeResultContentContract, unittest.TestCase):
    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.storage = self.provider

    reopen = native.PostgreSQLConversationStorageTests.reopen

    def capture_roster(self, snapshot):
        from branespace.data_layer.postgresql.database.object_manifest import capture_object_roster

        return capture_object_roster(snapshot)


class OracleResultContentTests(NativeResultContentContract, OracleRestoreFixture):
    def capture_roster(self, snapshot):
        from branespace.data_layer.oracle.runtime.objects import capture_object_roster

        return capture_object_roster(snapshot)


class MySQLResultContentTests(NativeResultContentContract, MySQLRestoreFixture):
    def capture_roster(self, snapshot):
        from branespace.data_layer.mysql.runtime.objects import capture_object_roster

        return capture_object_roster(snapshot)


class SQLServerResultContentTests(NativeResultContentContract, SQLServerRestoreFixture):
    def capture_roster(self, snapshot):
        from branespace.data_layer.sqlserver.runtime.objects import capture_object_roster

        return capture_object_roster(snapshot)
