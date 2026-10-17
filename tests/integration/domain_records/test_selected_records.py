"""Real private Core-local record lifecycle through selected storage and HTTP."""

import asyncio
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.extensions.domain_records.composition import (
    AppDomainRecordEndpoint,
)
from branespace.app.services.extensions.domain_records import commands, queries
from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.mounted.mount import mount_plugin_runtime
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.integration.domain_records import test_domain_record_commands as fixture
from tests.integration.domain_records.test_http_domain_records import AUTHORIZATION, _route_app
from tests.integration.relevance.custody import test_selected_sources as sources
from tests.integration.relevance.runtime import test_selected_retrieval as retrieval
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class SelectedRecordContract:
    arrange = sources.SelectedSourcesContract.arrange

    def prepare(self):
        self.arrange()
        self.root = self.home / "catalog"
        fixture._write_plugin(self.root)
        path = self.root / "catalog_item" / "plugin.json"
        manifest = json.loads(path.read_text())
        manifest["entrypoints"] = {"python": "catalog_fixture:register"}
        manifest["runtime_artifacts"] = ["catalog_fixture.py"]
        (path.parent / "catalog_fixture.py").write_text("def register(context):\n    pass\n")
        path.write_text(json.dumps(manifest))
        values = dict(
            home=self.home,
            plugin_source_roots=(self.root,),
            plugin_id=fixture.PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        install_plugin(**values)
        enable_plugin(**values)
        activated = activate_plugin(**values)
        self.assertTrue(activated.activated, activated.failure_code)
        loading = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.storage
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.root,), loading_result=loading
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            (declaration,) = list_activated_domain_record_types(
                app_home=self.home, plugin_source_roots=(self.root,), storage_session=session
            )
        self.declaration = declaration
        self.record_identity = {
            "declaring_plugin_id": declaration.declaring_plugin_id,
            "record_type_id": declaration.declaration.record_type_id,
            "declaration_digest": declaration.declaration_digest,
        }
        self.endpoint = AppDomainRecordEndpoint(
            app_home=self.home, plugin_source_roots=(self.root,), mounted_runtime=self.mounted
        )
        self.client = self.enterContext(TestClient(_route_app(self.endpoint)))

    def test_real_create_and_read_are_owned_in_the_selected_database(self):
        self.prepare()
        action = str(uuid4())
        response = self.client.post(
            "/api/v1/domain-records/create",
            headers=AUTHORIZATION | {"Idempotency-Key": action},
            json=self.record_identity
            | {
                "action_id": action,
                "document": {"title": "Private selected item", "note": "Synthetic"},
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        created = response.json()
        result = self.client.post(
            "/api/v1/domain-records/read",
            headers=AUTHORIZATION,
            json=self.record_identity | {"record_id": created["record_id"]},
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["document"]["title"], "Private selected item")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNotNone(session.ownership.get_owned(created["record_id"], self.principal))
            row = session.domain_records.get(
                declaring_plugin_id=self.record_identity["declaring_plugin_id"],
                record_type_id=self.record_identity["record_type_id"],
                record_id=created["record_id"],
            )
            self.assertIsNotNone(row)
            self.assertFalse(self.objects.exists(ObjectId(row.content_object_id)))

    def send(self, operation, **values):
        action = values.get("action_id")
        return self.client.post(
            "/api/v1/domain-records/" + operation,
            headers=AUTHORIZATION | ({"Idempotency-Key": action} if action else {}),
            json=self.record_identity | values,
        )

    def create(self, title="Private selected item"):
        action = str(uuid4())
        payload = {"action_id": action, "document": {"title": title, "note": "Synthetic"}}
        response = self.send("create", **payload)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json(), payload

    def foreign_record(self, template_id):
        """Seed a second real private owner through canonical kernel writes, not HTTP authority."""
        principal = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        with self.storage.session() as session, session.transaction() as scope:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            template = session.domain_records.get(
                declaring_plugin_id=self.record_identity["declaring_plugin_id"],
                record_type_id=self.record_identity["record_type_id"],
                record_id=template_id,
            )
            root = registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=template.stable_brane_type,
                actor_id=principal.principal_id,
            )
            version = registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=template.version_brane_type,
                actor_id=principal.principal_id,
            )
            record_resource_ownership(
                registry=registry,
                ownership=session.ownership,
                transaction_scope=scope,
                principal_scope=principal,
                resource_id=root.id,
                actor_id=principal.principal_id,
            )
            document = {"title": "FOREIGN PRIVATE CONTENT", "note": "Synthetic private fixture"}
            content = commands._content_bytes(self.declaration, document)
            object_id = session.structured_content.publish(
                brane_id=version.id,
                schema_id=self.declaration.declaration.record_schema_id,
                content=content,
                scope=scope,
            ).object_id.value
            store = session.domain_records.for_private_scope(principal)
            commands._create_version_relations(
                registry,
                transaction=scope,
                activated=self.declaration,
                record_id=root.id,
                version_id=version.id,
                content_object_id=object_id,
                document=document,
                reference_targets={},
                projections=store,
                actor_id=principal.principal_id,
            )
            event = session.events.append(
                event_type=self.declaration.declaration.created_event_type,
                source=commands.DOMAIN_RECORD_EVENT_SOURCE,
                actor_id=principal.principal_id,
                payload=commands._lifecycle_payload(
                    activated=self.declaration,
                    action_id=str(uuid4()),
                    record_id=root.id,
                    revision=1,
                    version_id=version.id,
                    content_object_id=object_id,
                ),
            )
            row = replace(
                template,
                record_id=root.id,
                current_version_brane_id=version.id,
                content_object_id=object_id,
                label=document["title"],
                summary="Synthetic private fixture",
                semantic_text="FOREIGN PRIVATE CONTENT\nSynthetic private fixture",
                created_event_id=event.id,
                created_event_sequence=event.sequence,
                created_event_at=event.created_at,
                changed_event_id=event.id,
                changed_event_sequence=event.sequence,
                changed_event_at=event.created_at,
            )
            label, summary, text = commands.project_domain_record_text(
                self.declaration.declaration, document
            )
            row = store.create(replace(row, label=label, summary=summary, semantic_text=text))
            store.advance_corpus_revision(source_event_sequence=event.sequence)
            return row

    def test_http_replace_tombstone_replay_and_new_endpoint_recover_durable_state(self):
        self.prepare()
        created, initial = self.create()
        replaced = self.send(
            "replace",
            action_id=str(uuid4()),
            record_id=created["record_id"],
            expected_revision=1,
            document={"title": "Revised", "note": "Synthetic"},
        )
        self.assertEqual(replaced.status_code, 200, replaced.text)
        self.assertEqual(replaced.json()["revision"], 2)
        replay = self.send("create", **initial)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertTrue(replay.json()["replayed"])
        self.assertEqual(replay.json()["revision"], 1)
        self.assertEqual(replay.json()["record_id"], created["record_id"])
        endpoint = AppDomainRecordEndpoint(
            app_home=self.home, plugin_source_roots=(self.root,), mounted_runtime=self.mounted
        )
        self.client = self.enterContext(TestClient(_route_app(endpoint)))
        read = self.send("read", record_id=created["record_id"])
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.json()["document"]["title"], "Revised")
        action = str(uuid4())
        payload = dict(action_id=action, record_id=created["record_id"], expected_revision=2)
        tombstone = self.send("tombstone", **payload)
        self.assertEqual(tombstone.status_code, 200, tombstone.text)
        self.assertEqual(self.send("tombstone", **payload).json()["replayed"], True)
        read = self.send("read", record_id=created["record_id"])
        self.assertEqual(read.status_code, 200, read.text)
        self.assertIsNone(read.json()["document"])
        page = self.send("query", limit=1)
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(page.json()["records"], [])

    def forbid_content_read(self, version_id):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            content_type = type(session.structured_content)
        original, attempted = content_type.read, []

        def guarded(store, **kwargs):
            if kwargs.get("brane_id") == version_id:
                attempted.append(version_id)
                raise AssertionError("A private read reached another owner's document.")
            return original(store, **kwargs)

        self.enterContext(patch.object(content_type, "read", guarded))
        self.addCleanup(self.assertEqual, attempted, [])

    def assert_native_constraint_error(self, error):
        families, seen = set(), set()
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            families.add(type(error).__name__)
            error = error.__cause__ or error.__context__
        self.assertTrue(families & {"IntegrityError", "ForeignKeyViolation"}, families)

    def test_current_record_requires_its_exact_retained_content_reference(self):
        self.prepare()
        first, _ = self.create("First private record")
        second, _ = self.create("Second private record")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            options = {
                "declaring_plugin_id": self.record_identity["declaring_plugin_id"],
                "record_type_id": self.record_identity["record_type_id"],
            }
            current = session.domain_records.get(**options, record_id=first["record_id"])
            other = session.domain_records.get(**options, record_id=second["record_id"])
        revised = self.send(
            "replace",
            action_id=str(uuid4()),
            record_id=second["record_id"],
            expected_revision=1,
            document={"title": "Revised second record", "note": "Synthetic"},
        )
        self.assertEqual(revised.status_code, 200, revised.text)
        # The other retained version is no longer a current row, so its unique
        # current-version index cannot mask the content-pair foreign key check.
        for column, value in (
            ("content_object_id", "f" * 64),
            ("content_object_id", other.content_object_id),
            ("current_version_brane_id", other.current_version_brane_id),
        ):
            with self.subTest(column=column, value=value):
                with self.assertRaises(Exception) as caught:
                    self.edit_projection(
                        f"UPDATE plugin_domain_record_current SET {column}=? WHERE record_id=?",
                        (value, current.record_id),
                    )
                self.assert_native_constraint_error(caught.exception)
        with (
            self.storage.session() as session,
            self.assertRaises(Exception) as caught,
            session.transaction() as scope,
        ):
            session.structured_content.remove_references(
                brane_id=current.current_version_brane_id, scope=scope
            )
        self.assert_native_constraint_error(caught.exception)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.domain_records.get(**options, record_id=current.record_id), current
            )
            self.assertIsNotNone(
                session.structured_content.read(
                    brane_id=current.current_version_brane_id,
                    schema_id=self.declaration.declaration.record_schema_id,
                    object_id=ObjectId(current.content_object_id),
                    max_bytes=65_536,
                )
            )

    def test_foreign_records_are_excluded_before_paging_counts_and_object_access(self):
        self.prepare()
        created, _ = self.create()
        foreign = self.foreign_record(created["record_id"])
        # Native references retain the document; private reads must still exclude it.
        self.forbid_content_read(foreign.current_version_brane_id)
        response = self.send("read", record_id=foreign.record_id)
        self.assertEqual(response.status_code, 404, response.text)
        for operation, values in (
            ("replace", {"document": {"title": "Attack", "note": "Synthetic"}}),
            ("tombstone", {}),
        ):
            result = self.send(
                operation,
                action_id=str(uuid4()),
                record_id=foreign.record_id,
                expected_revision=1,
                **values,
            )
            self.assertEqual(result.status_code, 404, result.text)
            self.assertIsNone(result.json().get("revision"))
        page = self.send("query", limit=1)
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(
            [item["record_id"] for item in page.json()["records"]], [created["record_id"]]
        )
        storage = self.endpoint._storage()
        snapshot = queries.read_domain_record_semantic_snapshot(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            storage=storage,
            limit=1,
        )
        self.assertEqual([row.record_id for row in snapshot.rows], [created["record_id"]])
        from branespace.app.services.extensions.domain_records.semantic_snapshots import (
            read_domain_record_semantic_authority_snapshot,
        )

        mixed = read_domain_record_semantic_authority_snapshot(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            vault=None,
            limit=1,
        )
        self.assertEqual([row.record_id for row in mixed.rows], [created["record_id"]])
        with storage.snapshot() as session:
            store = session.domain_records
            count = store.count_active_records_for_declarations(
                declaring_plugin_id=self.record_identity["declaring_plugin_id"],
                declaration_identities=(
                    (
                        self.record_identity["record_type_id"],
                        self.record_identity["declaration_digest"],
                    ),
                ),
                expected_corpus_revision=store.corpus_revision()[0],
            )
            self.assertEqual(count, (1,))
            partition = store.list_semantic_snapshot_for_plugin(
                declaring_plugin_id=self.record_identity["declaring_plugin_id"],
                declaration_identities=(
                    (
                        self.record_identity["record_type_id"],
                        self.record_identity["declaration_digest"],
                    ),
                ),
                limit=1,
            )
            self.assertEqual([row.record_id for row in partition], [created["record_id"]])

    def test_projection_failure_rolls_back_graph_receipt_and_revision(self):
        self.prepare()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            adapter = type(session.domain_records)
            before = session.domain_records.corpus_revision()
        action = str(uuid4())
        values = dict(action_id=action, document={"title": "Rollback", "note": "Synthetic"})
        with patch.object(adapter, "create", side_effect=RuntimeError("synthetic failure")):
            result = self.send("create", **values)
        self.assertEqual(result.status_code, 503, result.text)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.domain_records.corpus_revision(), before)
            self.assertEqual(session.domain_records.list_semantic_snapshot(limit=1), ())
            self.assertFalse(
                any(
                    event.source == "kernel.domain_records"
                    for event in session.events.list_events()
                )
            )
        result = self.send("create", **values)
        self.assertEqual(result.status_code, 201, result.text)

    def test_concurrent_replacement_has_one_winner_and_one_revision_conflict(self):
        self.prepare()
        created, _ = self.create()

        def update(title):
            return self.send(
                "replace",
                action_id=str(uuid4()),
                record_id=created["record_id"],
                expected_revision=1,
                document={"title": title, "note": "Synthetic"},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(update, ("First", "Second")))
        self.assertEqual(
            sorted(r.status_code for r in responses), [200, 409], [r.text for r in responses]
        )
        read = self.send("read", record_id=created["record_id"])
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.json()["record"]["revision"], 2)

    def edit_projection(self, statement, values):
        with self.storage.session() as session, session.transaction():
            if type(session._connection).__module__.startswith("psycopg"):
                statement = statement.replace("?", "%s")
            session._connection.execute(statement, values)

    def test_forged_owner_projection_is_not_canonical_authority(self):
        self.prepare()
        created, _ = self.create()
        foreign = self.foreign_record(created["record_id"])
        self.edit_projection(
            "UPDATE resource_ownerships SET principal_id=?,private_space_id=? WHERE resource_id=?",
            (self.principal.principal_id, self.principal.private_space_id, foreign.record_id),
        )
        self.forbid_content_read(foreign.current_version_brane_id)
        for operation, values in (
            ("read", {"record_id": foreign.record_id}),
            ("query", {"limit": 1}),
        ):
            result = self.send(operation, **values)
            self.assertEqual(result.status_code, 503, result.text)
            self.assertNotIn("FOREIGN", result.text)
        from branespace.app.services.extensions.domain_records.authority import (
            DomainRecordAuthorityUnavailable,
        )

        with (
            self.assertRaises(DomainRecordAuthorityUnavailable),
            self.endpoint._storage().snapshot() as session,
        ):
            store = session.domain_records
            store.count_active_records_for_declarations(
                declaring_plugin_id=self.record_identity["declaring_plugin_id"],
                declaration_identities=(
                    (
                        self.record_identity["record_type_id"],
                        self.record_identity["declaration_digest"],
                    ),
                ),
                expected_corpus_revision=store.corpus_revision()[0],
            )

    def test_replay_cannot_follow_foreign_record_or_event_pointers(self):
        self.prepare()
        created, request = self.create()
        foreign = self.foreign_record(created["record_id"])
        for pointer in (foreign.record_id, created["record_id"]):
            self.edit_projection(
                "UPDATE command_idempotency SET invocation_id=?,trace_event_id=?,trace_event_sequence=? "
                "WHERE idempotency_key=?",
                (
                    pointer,
                    foreign.created_event_id,
                    foreign.created_event_sequence,
                    request["action_id"],
                ),
            )
            replay = self.send("create", **request)
            self.assertEqual(replay.status_code, 503, replay.text)
            self.assertNotIn(foreign.record_id, replay.text)
            self.assertNotIn("FOREIGN", replay.text)

    def test_retained_history_and_home_cannot_be_retargeted(self):
        self.prepare()
        created, _ = self.create()
        storage = self.endpoint._storage()
        from branespace.app.services.extensions.domain_records.authority import (
            DomainRecordAuthorityUnavailable,
        )

        with self.assertRaises(DomainRecordAuthorityUnavailable):
            queries.read_domain_record(
                app_home=self.home / "different-home",
                plugin_source_roots=(self.root,),
                storage=storage,
                record_id=created["record_id"],
                **self.record_identity,
            )
        history_id = str(uuid4())
        wrong = replace(
            storage.history,
            history_id=history_id,
            identity=replace(storage.history.identity, history_id=history_id),
        )
        with patch.object(storage, "history", wrong):
            response = self.send("read", record_id=created["record_id"])
            self.assertEqual(response.status_code, 503, response.text)
        self.edit_projection("DELETE FROM local_identity_bindings", ())
        response = self.send("read", record_id=created["record_id"])
        self.assertEqual(response.status_code, 503, response.text)

    def test_lost_commit_acknowledgement_preserves_the_exact_action_receipt(self):
        self.prepare()
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        storage = self.endpoint._storage()
        transaction = storage.transaction

        @contextmanager
        def committed_without_ack(session):
            with transaction(session) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("Synthetic lost acknowledgement.")

        request = dict(action_id=str(uuid4()), document={"title": "Committed", "note": "Synthetic"})
        with patch.object(storage, "transaction", committed_without_ack):
            response = self.send("create", **request)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("outcome is unknown", response.text)
        self.assertIn("Do not retry automatically", response.text)
        retry = self.send("create", **request)
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json()["result_state"], "duplicate_completed")
        self.assertTrue(retry.json()["replayed"])
        page = self.send("query", limit=10)
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(len(page.json()["records"]), 1)

    def test_http_caller_cannot_choose_record_ownership(self):
        self.prepare()
        for field in ("userId", "principal_id", "private_space_id"):
            response = self.send(
                "create",
                action_id=str(uuid4()),
                document={"title": "Rejected", "note": "Synthetic"},
                **{field: str(uuid4())},
            )
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.send("query", limit=1).json()["records"], [])

    def test_replay_receipt_cannot_change_its_command_kind(self):
        self.prepare()
        created, original = self.create()
        # Action identities are independently namespaced by command. Both of
        # these are valid operations, but one receipt cannot stand for the other.
        updated = self.send(
            "replace",
            action_id=original["action_id"],
            record_id=created["record_id"],
            expected_revision=1,
            document={"title": "Updated", "note": "Synthetic"},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        with self.endpoint._storage().snapshot() as session:
            row = session.domain_records.get(
                declaring_plugin_id=self.record_identity["declaring_plugin_id"],
                record_type_id=self.record_identity["record_type_id"],
                record_id=created["record_id"],
            )
        self.edit_projection(
            "UPDATE command_idempotency SET trace_event_id=?,trace_event_sequence=? "
            "WHERE idempotency_key=? AND command_name='domain.record.create'",
            (row.changed_event_id, row.changed_event_sequence, original["action_id"]),
        )
        replay = self.send("create", **original)
        self.assertEqual(replay.status_code, 503, replay.text)


class SQLiteSelectedRecordTests(SelectedRecordContract, unittest.TestCase):
    setUp = retrieval.SQLiteSelectedRetrievalTests.setUp


class PostgreSQLSelectedRecordTests(SelectedRecordContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))

    def test_record_object_manifest_includes_owned_content_for_native_backup(self):
        from branespace.data_layer.postgresql.database.object_manifest import capture_object_roster

        self.prepare()
        created, _ = self.create()
        with self.endpoint._storage().snapshot() as session:
            record = session.domain_records.get(
                declaring_plugin_id=self.record_identity["declaring_plugin_id"],
                record_type_id=self.record_identity["record_type_id"],
                record_id=created["record_id"],
            )
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            self.assertEqual(
                capture_object_roster(snapshot), ((record.record_id, record.content_object_id),)
            )
