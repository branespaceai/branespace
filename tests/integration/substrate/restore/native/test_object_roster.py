"""Actual native snapshot over canonical message/input owners; no filesystem-copy claim."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from psycopg import IntegrityError

from branespace.app.services.agents.conversations.messages.message_graph import (
    prepare_text_blocks_content,
    record_message_graph_in_current_transaction,
)
from branespace.app.services.agents.runs.managed.turns import brane_registry, node_registry
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
)
from branespace.app.services.governance.identity.managed import registry_for_session
from branespace.data_layer.postgresql.database.object_manifest import capture_object_roster
from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
    ManagedPendingInputCapture,
    input_relation_id,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PendingInput,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.governance.managed_identity import (
    ExternalIdentityKey,
    NodeAuthorityScope,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.native import fixture
from tests.support.substrate.structured_content import create_managed_command


class PostgreSQLObjectRosterTests(fixture.PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.history = self.enroll()
        self.storage = self.provider(self.history, operator=True)
        self.current_namespace = self.bound_namespace(self.history)
        with self.writer() as (session, scope):
            self.member = registry_for_session(session).provision(
                ExternalIdentityKey("work", "https://id.example.test", "roster-owner"),
                actor_id="local.node.operator",
                scope=scope,
            )
            self.conversation = self.create(session, scope, "first")
            self.other = self.create(session, scope, "second")
            self.message = self.message_graph(session, scope, self.conversation)
            self.message_graph(session, scope, self.other)
            authority = NodeAuthorityScope(
                self.identity.store_id, self.history.history_id, "work", self.member.principal_scope
            )
            node = node_registry(session).enroll(
                authority,
                credential_id=str(uuid4()),
                verifier_digest="b" * 64,
                actor_id="local.node.operator",
                scope=scope,
            )
            self.input_command = create_managed_command(session, scope)
            self.input_bytes = canonical_json_bytes(self.input_command.payload())
            self.input = PendingInput(
                str(uuid4()),
                self.conversation,
                "queue",
                1,
                "pending",
                1,
                ObjectId.from_bytes(self.input_bytes).value,
                "d" * 64,
            )
            capture = ManagedPendingInputCapture(
                self.input.input_id,
                self.conversation,
                authority,
                node.node_id,
                node.enrollment_event_id,
            )
            session.pending_inputs.create(
                self.input, capture, command=self.input_command, scope=scope
            )

    @contextmanager
    def writer(self):
        with self.storage.session() as session, session.transaction() as scope:
            yield session, scope

    def create(self, session, scope, key):
        record, _ = create_private_conversation_in_transaction(
            session=session,
            transaction_scope=scope,
            principal_scope=self.member.principal_scope,
            clock=lambda: datetime(2026, 10, 5, tzinfo=UTC),
            authority_scope="roster-test",
            idempotency_key=key,
        )
        return record.conversation_id

    def message_graph(self, session, scope, conversation):
        return record_message_graph_in_current_transaction(
            registry=brane_registry(session),
            scope=scope,
            conversation_id=conversation,
            content=prepare_text_blocks_content(("Synthetic shared message",)),
            content_store=session.structured_content,
            actor_id=self.member.principal_scope.principal_id,
        )

    def capture(self):
        departed = self.current_namespace.drain()
        with (
            self.current_namespace.capture(
                expected_history=self.history, departed=departed
            ) as lease,
            lease.snapshot() as snapshot,
        ):
            return capture_object_roster(snapshot)

    def edit_input(self, *, text=None, position=None):
        with self.writer() as (session, scope):
            current = session.pending_inputs.get(
                self.conversation, self.input.input_id, scope=scope
            )
            content_id = current.record.command_object_id
            if text is not None:
                command = replace(self.input_command, text_blocks=(text,))
                content_id = session.managed_input_content.publish(
                    brane_id=self.input.input_id, command=command, scope=scope
                ).object_id.value
            result = session.pending_inputs.update(
                replace(
                    current.record,
                    revision=current.record.revision + 1,
                    command_object_id=content_id,
                    position=position or current.record.position,
                ),
                previous=current,
                scope=scope,
            )
            return result

    def test_message_and_input_content_are_verified_without_physical_file_roster(self):
        self.assertEqual(self.capture(), ())

    def test_current_input_database_reference_cannot_be_removed(self):
        with (
            self.storage.session() as session,
            self.assertRaises(IntegrityError),
            session.transaction() as scope,
        ):
            session.structured_content.remove_references(brane_id=self.input.input_id, scope=scope)
        self.assertEqual(self.capture(), ())

    def test_missing_canonical_private_owner_denies_object_capture(self):
        with self.writer() as (session, _scope):
            session._connection.execute(
                "DELETE FROM resource_ownerships WHERE resource_id=%s", (self.conversation,)
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_projected_owner_cannot_substitute_another_canonical_source(self):
        with self.writer() as (session, _scope):
            session._connection.execute(
                "UPDATE resource_ownerships SET source_event_id="
                "(SELECT source_event_id FROM branes WHERE id=%s) "
                "WHERE resource_id=%s",
                (self.message.message_id, self.conversation),
            )
        with self.assertRaises(ResourceAuthorityError):
            self.capture()

    def test_message_content_projection_must_match_canonical_relation(self):
        with self.writer() as (session, _scope):
            session._connection.execute(
                "UPDATE relations SET weight=0.5 WHERE id=%s",
                (self.message.message_content_relation_id,),
            )
        with self.assertRaises(ResourceAuthorityError):
            self.capture()

    def test_message_private_context_cannot_be_missing(self):
        with self.writer() as (session, _scope):
            session._connection.execute(
                "DELETE FROM relations WHERE id=%s",
                (self.message.conversation_message_relation_id,),
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_live_message_cannot_lose_its_only_canonical_content_projection(self):
        with self.writer() as (session, _scope):
            session._connection.execute(
                "DELETE FROM relations WHERE id=%s", (self.message.message_content_relation_id,)
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_message_with_two_canonical_content_relations_is_unsupported(self):
        with self.writer() as (session, scope):
            brane_registry(session).create_relation_in_current_transaction(
                scope=scope,
                relation_type="core.message.has_content_object",
                participants=(
                    RelationParticipant(
                        "message", RelationTargetType.BRANE, self.message.message_id, 1
                    ),
                    RelationParticipant("content", RelationTargetType.OBJECT, "f" * 64, 2),
                ),
                actor_id=self.member.principal_scope.principal_id,
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_every_extra_object_relation_requires_a_supported_owner_contract(self):
        with self.writer() as (session, scope):
            brane_registry(session).create_relation_in_current_transaction(
                scope=scope,
                relation_type="test.unsupported.content",
                participants=(
                    RelationParticipant(
                        "conversation", RelationTargetType.BRANE, self.conversation, 1
                    ),
                    RelationParticipant("content", RelationTargetType.OBJECT, "f" * 64, 2),
                ),
                actor_id=self.member.principal_scope.principal_id,
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_known_input_projection_cannot_lose_its_content_graph(self):
        with self.writer() as (session, _scope):
            session._connection.execute(
                "DELETE FROM relations WHERE id=%s",
                (input_relation_id(self.input.input_id, "content:1"),),
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_historical_input_content_survives_edits_without_inventing_revision_links(self):
        self.edit_input(text="Edited command")
        self.edit_input(position=2)
        self.assertEqual(self.capture(), ())

    def test_missing_historical_database_body_blocks_capture_with_current_body_intact(self):
        self.edit_input(text="Edited command")
        with self.writer() as (session, _scope):
            session._connection.execute(
                "DELETE FROM structured_content_references WHERE brane_id=%s AND object_id=%s",
                (self.input.input_id, self.input.command_object_id),
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_historical_input_body_cannot_disappear_when_current_body_still_exists(self):
        self.edit_input(text="Edited command")
        with self.writer() as (session, _scope):
            session._connection.execute(
                "DELETE FROM relations WHERE id=%s",
                (input_relation_id(self.input.input_id, "content:1"),),
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_input_content_relation_parameters_are_canonical(self):
        with self.writer() as (session, _scope):
            session._connection.execute(
                "UPDATE relations SET weight=0.5 WHERE id=%s",
                (input_relation_id(self.input.input_id, "content:1"),),
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_input_content_relation_cannot_be_cloned_under_a_different_identity(self):
        with self.writer() as (session, _scope):
            relation = session.relations.get_relation(
                input_relation_id(self.input.input_id, "content:1")
            )
            session.relations.create_relation(
                relation_id=str(uuid4()),
                relation_type=relation.relation_type,
                participants=relation.participants,
                source_event_id=relation.source_event_id,
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_input_conversation_relation_is_required_before_object_custody(self):
        with self.writer() as (session, _scope):
            session._connection.execute(
                "DELETE FROM relations WHERE id=%s",
                (input_relation_id(self.input.input_id, "conversation"),),
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_reference_bound_fails_closed(self):
        with (
            patch(
                "branespace.data_layer.postgresql.database.object_manifest.MAX_OBJECT_REFERENCES", 1
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.capture()

    def test_local_actor_label_cannot_take_managed_private_content(self):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.kernel.domain.agents.sessions.pending_inputs import (
            INPUT_BRANE,
            INPUT_EVENT,
            INPUT_SOURCE,
        )

        # Append a forged local input graph under another private conversation.
        # Existing canonical events are immutable and must not be rewritten even
        # by this adversarial fixture.
        forged = replace(self.input, input_id=str(uuid4()))
        with self.writer() as (session, scope):
            initialize_local_identity_in_session(session, scope=scope)
            event = session.events.append(
                event_type=INPUT_EVENT,
                source=INPUT_SOURCE,
                actor_id="local.node.operator",
                payload=forged.payload(),
            )
            session.branes.create_brane(
                brane_id=forged.input_id, brane_type=INPUT_BRANE, source_event_id=event.id
            )
            for role, target, kind, suffix in (
                ("conversation", forged.session_id, RelationTargetType.BRANE, "conversation"),
                ("content", forged.command_object_id, RelationTargetType.OBJECT, "content:1"),
            ):
                session.relations.create_relation(
                    relation_id=input_relation_id(forged.input_id, suffix),
                    relation_type="core.conversation.pending_input." + role,
                    source_event_id=event.id,
                    participants=(
                        RelationParticipant("input", RelationTargetType.BRANE, forged.input_id, 1),
                        RelationParticipant(role, kind, target, 2),
                    ),
                )
        with self.assertRaisesRegex(CoreStorageUnavailable, "differs from the local owner"):
            self.capture()


class PostgreSQLHistoricalFieldTests(fixture.PostgreSQLRestoreFixture):
    def test_native_exact_version_foreign_key_through_selected_port(self):
        from psycopg.errors import ForeignKeyViolation

        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
        from branespace.data_layer.common.domain_record_fields.rows import content_identity
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.domain.domain_records.storage import (
            RecordSchemaRequest,
            RecordVersion,
        )
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
        from branespace.kernel.services.branes.service import BraneRegistryService
        from tests.unit.extensions.test_historical_record_references import report_declaration
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        target, report = record_declaration("target"), report_declaration()
        request = RecordSchemaRequest(PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (report, target))
        self.namespace.drain()
        with self.namespace.maintenance() as custody:
            custody.prepare_record_schema(request)
        storage = self.provider()
        with storage.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
            principal = PrincipalScope(identity.principal_id, identity.private_space_id)

        def publish(declaration, document):
            with storage.session() as session, session.transaction() as scope:
                registry = BraneRegistryService(
                    branes=session.branes,
                    relations=session.relations,
                    events=session.events,
                    transactions=session.transactions,
                )
                record = registry.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type=declaration.stable_brane_type,
                    actor_id=principal.principal_id,
                )
                record_resource_ownership(
                    registry=registry,
                    ownership=session.ownership,
                    transaction_scope=scope,
                    principal_scope=principal,
                    resource_id=record.id,
                    actor_id=principal.principal_id,
                )
                version = registry.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type=declaration.version_brane_type,
                    actor_id=principal.principal_id,
                )
                session.structured_content.publish(
                    brane_id=version.id,
                    schema_id=declaration.record_schema_id,
                    scope=scope,
                    content=canonical_json_bytes(
                        {"record_schema_id": declaration.record_schema_id, "value": document}
                    ),
                )
                event = session.events.append(
                    event_type=declaration.created_event_type,
                    actor_id=principal.principal_id,
                    source="fixture.native_history",
                    payload={"record_id": record.id},
                )
                coordinate = RecordVersion(
                    record.id,
                    1,
                    version.id,
                    content_identity(compile_record_layout(PLUGIN, declaration), document),
                    event.id,
                )
                session.record_fields.for_private_scope(principal).publish(
                    request=request,
                    record_type_id=declaration.record_type_id,
                    version=coordinate,
                    document=document,
                    scope=scope,
                )
                return coordinate

        captured = publish(target, {"label": "Native target"})
        document = {
            "label": "Report",
            "captures": [{"record_id": captured.record_id, "revision": 1}],
        }
        saved = publish(report, document)
        with storage.session(readonly=True) as session, session.read_snapshot():
            fields = session.record_fields.for_private_scope(principal)
            self.assertEqual(
                fields.resolve_version(
                    request=request,
                    record_type_id=target.record_type_id,
                    record_id=captured.record_id,
                    revision=1,
                ),
                captured,
            )
            self.assertEqual(
                dict(
                    fields.read(
                        request=request, record_type_id=report.record_type_id, version=saved.key
                    )
                ),
                document,
            )
        with self.assertRaises(ConversationStorageError) as raised:
            publish(
                report, document | {"captures": [{"record_id": captured.record_id, "revision": 2}]}
            )
        error, seen = raised.exception, set()
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            if isinstance(error, ForeignKeyViolation):
                break
            error = error.__cause__ or error.__context__
        self.assertIsInstance(error, ForeignKeyViolation)
