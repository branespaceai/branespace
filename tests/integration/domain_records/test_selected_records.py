"""Real private Core-local record lifecycle through selected storage and HTTP."""

import asyncio
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.extensions.domain_records.composition import (
    AppDomainRecordEndpoint,
)
from branespace.app.services.extensions.domain_records import commands, queries, semantic_snapshots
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
from tests.integration.substrate.restore.contracts.record_commands import RecordWriterContract
from tests.integration.substrate.restore.contracts.record_pages import RecordPageContract
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class SelectedRecordContract(RecordWriterContract, RecordPageContract):
    arrange = sources.SelectedSourcesContract.arrange

    def prepare_record_schema(self):
        from branespace.app.runtime.plugins.sources import (
            discover_activation_manifest_candidates,
            discover_source_plugins,
        )
        from branespace.app.services.extensions.management.lifecycle.commands import (
            activation_runtime_artifact_phase_result,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.services.extensions.plugins.activation import (
            activation_candidate_for,
            manifest_contract_digest,
        )

        candidates = discover_activation_manifest_candidates(discover_source_plugins((self.root,)))
        manifest = activation_candidate_for(fixture.PLUGIN_ID, candidates).manifest
        phase = activation_runtime_artifact_phase_result(
            app_home=self.home, plugin_id=manifest.id, activation_candidates=candidates
        )
        request = RecordSchemaRequest(
            manifest.id,
            manifest.version,
            manifest_contract_digest(manifest),
            phase.runtime_artifact_revision,
            manifest.domain_record_types,
        )
        self.namespace.drain()
        with self.namespace.maintenance() as custody:
            custody.prepare_record_schema(request)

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
        self.prepare_record_schema()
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
        snapshot = semantic_snapshots.read_domain_record_semantic_snapshot(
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
            if type(session.transactions).__module__.startswith(
                "branespace.data_layer.postgresql."
            ):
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

    def prepare_record_schema(self):
        from branespace.app.services.extensions.management.lifecycle.record_preparation import (
            prepare_record_schema_under_maintenance,
        )
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance

        with personal_storage_maintenance(self.home.resolve()) as custody:
            prepare_record_schema_under_maintenance(
                home=self.home,
                plugin_id=fixture.PLUGIN_ID,
                plugin_source_roots=(self.root,),
                custody=custody,
            )

    def test_http_read_uses_native_fields_without_decoding_the_retained_document(self):
        from branespace.data_layer.sqlite.substrate.content.store import (
            SQLiteStructuredContentStore,
        )

        self.prepare()
        created, _ = self.create()
        with patch.object(
            SQLiteStructuredContentStore, "read", side_effect=AssertionError("JSON document read")
        ):
            response = self.send("read", record_id=created["record_id"])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["document"]["title"], "Private selected item")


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
            self.assertEqual(capture_object_roster(snapshot), ())
            self.assertTrue(record.content_object_id)
            self.assertTrue(
                any(name.startswith("dr_") for name, _ in snapshot.fingerprint().table_counts)
            )


class SQLiteNativeRecordFieldsTests(unittest.TestCase):
    """Internal DML checks; ordinary activation is covered by the selected contract."""

    def setUp(self):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import (
            record_schema_objects,
        )
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration

        retrieval.SQLiteSelectedRetrievalTests.setUp(self)
        with self.storage.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
            self.principal = PrincipalScope(identity.principal_id, identity.private_space_id)
        self.layout = compile_record_layout(PLUGIN, record_declaration(reference=True))
        self.target = compile_record_layout(PLUGIN, record_declaration("target"))
        with self.operator_connection() as connection:
            for layout in (self.target, self.layout):
                for obj in record_schema_objects(layout, declarations=(self.target, self.layout)):
                    connection.execute(obj.sql)

    @contextmanager
    def operator_connection(self):
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.data_layer.sqlite.database.manager import connect_existing_database

        with (
            personal_storage_maintenance(self.home.resolve()),
            closing(connect_existing_database(database_path(self.home))) as connection,
        ):
            yield connection

    def publish(self, document, *, layout=None, record=None, principal=None, fail_child=False):
        from branespace.data_layer.common.domain_record_fields.rows import (
            content_identity,
            decompose_record,
        )
        from branespace.data_layer.sqlite.extensions.domain_records import fields as native
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

        layout, principal = layout or self.layout, principal or self.principal
        with self.storage.session() as session, session.transaction() as scope:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            record_id = (
                record.record_id
                if record
                else registry.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type=layout.declaration.stable_brane_type,
                    actor_id=principal.principal_id,
                ).id
            )
            if record is None:
                record_resource_ownership(
                    registry=registry,
                    ownership=session.ownership,
                    transaction_scope=scope,
                    principal_scope=principal,
                    resource_id=record_id,
                    actor_id=principal.principal_id,
                )
            version_id = registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=layout.declaration.version_brane_type,
                actor_id=principal.principal_id,
            ).id
            session.structured_content.publish(
                brane_id=version_id,
                schema_id=layout.declaration.record_schema_id,
                scope=scope,
                content=canonical_json_bytes(
                    {"record_schema_id": layout.declaration.record_schema_id, "value": document}
                ),
            )
            event = session.events.append(
                event_type=layout.declaration.created_event_type
                if record is None
                else layout.declaration.replaced_event_type,
                actor_id=principal.principal_id,
                source="fixture.native_fields",
                payload={"record_id": record_id},
            )
            version = native.RecordVersion(
                record_id,
                1 if record is None else record.revision + 1,
                version_id,
                content_identity(layout, document),
                event.id,
            )
            store = native.SQLiteRecordFields(
                session._connection, layout=layout, principal=principal
            )
            import sqlite3

            try:
                if fail_child:
                    rows = decompose_record(layout, document)
                    corrupt = replace(
                        rows, rows=(*rows.rows[:-1], replace(rows.rows[-1], values=("x" * 90,)))
                    )
                    with patch.object(native, "decompose_record", return_value=corrupt):
                        store.publish(version, document)
                else:
                    store.publish(version, document)
            except sqlite3.IntegrityError:
                self.native_integrity_failure = True
                raise
        return version

    @contextmanager
    def native_failure(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        self.native_integrity_failure = False
        with self.assertRaises(ConversationStorageError):
            yield
        self.assertTrue(self.native_integrity_failure)

    def read(self, version, *, principal=None, layout=None):
        from branespace.data_layer.sqlite.extensions.domain_records.fields import SQLiteRecordFields

        with self.storage.session(readonly=True) as session, session.read_snapshot():
            store = SQLiteRecordFields(
                session._connection,
                layout=layout or self.layout,
                principal=principal or self.principal,
            )
            with patch(
                "json.loads", side_effect=AssertionError("Record decoded a saved JSON document")
            ):
                return store.read(version.key)

    def test_native_round_trip_preserves_values_without_json_document_reads(self):
        from tests.unit.extensions.test_native_record_fields import sample_document

        doc = sample_document()
        first = self.publish(doc)
        changed = {"label": "Changed", "detail": {}, "tags": []}
        second = self.publish(changed, record=first)
        self.assertEqual(dict(self.read(first)), doc)
        self.assertEqual(dict(self.read(second)), changed)
        self.assertFalse((self.home / "data" / "plugins").exists())

    def test_missing_child_fails_even_while_canonical_content_is_intact(self):
        from branespace.data_layer.common.domain_record_fields.layout import (
            RecordFieldsIntegrityError,
        )
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import identifier

        version = self.publish({"label": "Child", "tags": ["a", "b"]})
        array = next(field.child for field in self.layout.root.fields if field.name == "tags")
        items = array.fields[0].child
        with self.operator_connection() as connection:
            # Operator-only fault injection removes the immutability guard.
            connection.execute("DROP TRIGGER " + identifier(items.name + "_d"))
            connection.execute(
                f"DELETE FROM {identifier(items.name)} WHERE version_id=? AND i0=1",
                (version.version_id,),
            )
            self.assertIsNotNone(
                connection.execute(
                    "SELECT 1 FROM structured_content_objects WHERE object_id=?",
                    (version.content_object_id,),
                ).fetchone()
            )
        with self.assertRaises(RecordFieldsIntegrityError):
            self.read(version)

    def test_native_foreign_key_rejects_missing_or_wrong_record_type(self):
        target = self.publish({"label": "Correct"}, layout=self.target)
        own_type = self.publish({"label": "Other type"})
        good = self.publish({"label": "Linked", "target": target.record_id})
        self.assertEqual(self.read(good)["target"], target.record_id)
        for record_id in (str(uuid4()), own_type.record_id):
            with self.native_failure():
                self.publish({"label": "Invalid", "target": record_id})

    def test_private_owner_cannot_read_or_reference_another_owners_native_record(self):
        from branespace.data_layer.common.domain_record_fields.layout import (
            RecordFieldsIntegrityError,
        )

        foreign = ConversationStorageContract.provision_scope(
            SimpleNamespace(provider=self.storage)
        )
        target = self.publish({"label": "Foreign"}, layout=self.target, principal=foreign)
        with self.assertRaises(RecordFieldsIntegrityError):
            self.read(target, layout=self.target)
        with self.native_failure():
            self.publish({"label": "Cross owner", "target": target.record_id})

    def test_failed_native_child_write_rolls_back_graph_content_and_fields(self):
        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import identifier

        with self.storage.session(readonly=True) as session, session.read_snapshot():
            before = len(session.events.list_events())
        with self.native_failure():
            self.publish({"label": "Rollback", "tags": ["ok"]}, fail_child=True)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.events.list_events()), before)
            for table in self.layout.tables:
                self.assertEqual(
                    session._connection.execute(
                        f"SELECT count(*) FROM {identifier(table.name)}"
                    ).fetchone()[0],
                    0,
                )

    def test_native_scalar_bounds_reject_type_range_and_nul_length_bypasses(self):
        import sqlite3

        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import identifier

        version = self.publish({"label": "Bounds", "text": "a\x00b", "count": 1, "enabled": True})
        columns = {field.name: identifier(field.column) for field in self.layout.root.fields}
        # Isolate CHECK constraints from the independent immutability guard.
        with self.operator_connection() as connection:
            connection.execute("DROP TRIGGER " + identifier(self.layout.root.name + "_u"))
        for name, value in (
            ("text", "a\x00" + "b" * 8),
            ("count", -1),
            ("count", 1.5),
            ("enabled", 2),
        ):
            with (
                self.subTest(name=name, value=repr(value)),
                self.storage.session() as session,
                session.transaction(),
                self.assertRaises(sqlite3.IntegrityError),
            ):
                session._connection.execute(
                    f"UPDATE {identifier(self.layout.root.name)} SET {columns[name]}=? WHERE version_id=?",
                    (value, version.version_id),
                )
        self.assertEqual(self.read(version)["text"], "a\x00b")

    def test_native_versions_and_child_membership_reject_ordinary_mutation(self):
        import sqlite3

        from branespace.data_layer.sqlite.extensions.domain_records.field_schema import identifier

        document = {"label": "Immutable", "tags": ["first"]}
        version = self.publish(document)
        array = next(field.child for field in self.layout.root.fields if field.name == "tags")
        items = array.fields[0].child
        names = (self.layout.root.name + "_id", self.layout.root.name, array.name, items.name)
        with self.storage.session() as session, session.transaction():
            for name in names:
                key = "record_id" if name.endswith("_id") else "version_id"
                for command in (
                    f"UPDATE {identifier(name)} SET {key}={key}",
                    f"DELETE FROM {identifier(name)}",
                ):
                    with self.subTest(command=command), self.assertRaises(sqlite3.IntegrityError):
                        session._connection.execute(command)
            with self.assertRaises(sqlite3.IntegrityError):
                session._connection.execute(
                    f"INSERT INTO {identifier(items.name)}(version_id,i0,f0) VALUES (?,?,?)",
                    (version.version_id, 1, "uncommitted extra item"),
                )
        self.assertEqual(dict(self.read(version)), document)

    def test_field_dml_requires_the_callers_transaction(self):
        from branespace.data_layer.common.domain_record_fields.layout import (
            RecordFieldsIntegrityError,
        )
        from branespace.data_layer.sqlite.extensions.domain_records.fields import SQLiteRecordFields

        version = self.publish({"label": "Scope"})
        with self.storage.session() as session, self.assertRaises(RecordFieldsIntegrityError):
            SQLiteRecordFields(
                session._connection, layout=self.layout, principal=self.principal
            ).read(version.key)
