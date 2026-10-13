"""Metadata-only remote source lifecycle on the selected canonical store."""

import asyncio
import json
import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.governance.connections.remote_tools import AppRemoteToolEndpoint
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections import create_connection
from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceCommandError,
    CustomRemoteSourceCommands,
    CustomRemoteSourceConflict,
    CustomRemoteSourceOutcomeUnknown,
    RemoteSourceInventory,
    create_custom_remote_source,
    delete_custom_remote_source,
    disable_custom_remote_source,
    read_custom_remote_source,
    update_custom_remote_source,
)
from branespace.kernel.domain.tools.remote.sources import REMOTE_SOURCE_EVENTS
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.remote_sources import RemoteSourcePersistenceError
from tests.integration.extensions.mcp_gateway.commands import test_http_client_selection as http
from tests.integration.substrate.status import test_selected_notifications as inbox
from tests.support.extensions.runtime_artifacts import PLUGIN_ID, write_plugin_release

CONNECTION_TYPE = PLUGIN_ID + ".remote_source"


class SelectedRemoteSourceContract:
    initialize = inbox.SelectedInboxContract.initialize
    events = inbox.SelectedInboxContract.events

    def prepare(self):
        self.root = self.home / "plugins"
        path = write_plugin_release(
            self.root,
            version="0.1.0",
            artifact_contents={"runtime.py": b"def register(registrar):\n    pass\n"},
            declared_paths=("runtime.py",),
        )
        data = json.loads(path.read_text())
        data["connection_types"] = [
            {
                "id": CONNECTION_TYPE,
                "display_name": "Synthetic remote source",
                "aliases": [],
                "settings_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"endpoint": {"type": "string", "maxLength": 2048}},
                    "required": ["endpoint"],
                },
                "secret_requirements": {},
                "advertised_roles": [],
                "default_recommended": False,
            }
        ]
        data["connection_types"].append(
            data["connection_types"][0]
            | {
                "id": CONNECTION_TYPE + ".static",
                "secret_requirements": {
                    "bearer_token": {"kind": "api_key", "required": True, "display_name": "Token"}
                },
            }
        )
        path.write_text(json.dumps(data))
        arguments = dict(
            home=self.home,
            plugin_id=PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        install_plugin(plugin_source_roots=(self.root,), **arguments)
        enable_plugin(**arguments)
        self.assertTrue(activate_plugin(plugin_source_roots=(self.root,), **arguments).activated)
        self.connection = self.new_connection()
        self.commands = self.command_service()
        self.body = dict(
            connection_id=self.connection.connection_id,
            public_name="Synthetic source",
            endpoint_setting_field="endpoint",
            authentication_class="none",
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def new_connection(self, *, static=False):
        return create_connection(
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_type_id=CONNECTION_TYPE + (".static" if static else ""),
            display_name="Synthetic connection",
            settings={"endpoint": "https://mcp.example/private-endpoint"},
            secret_refs={"bearer_token": "env:SYNTHETIC_SOURCE_TOKEN_DO_NOT_READ"}
            if static
            else {},
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )

    def command_service(self, **kwargs):
        return CustomRemoteSourceCommands(
            home=self.home,
            plugin_source_roots=(self.root,),
            **({"storage_provider": self.reopen()} | kwargs),
        )

    @staticmethod
    def transition(source):
        return dict(
            source_brane_id=source.source_brane_id,
            expected_revision=source.revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def read(self, source):
        return read_custom_remote_source(
            home=self.home, source_brane_id=source.source_brane_id, storage_provider=self.reopen()
        )

    def test_public_lifecycle_reopen_and_duplicate_keep_one_canonical_source(self):
        self.prepare()
        before = self.events()
        first = self.commands.create(**self.body)
        self.assertFalse(first.duplicate)
        self.assertEqual(self.read(first.source), first.source)
        second = self.commands.update(**(self.body | self.transition(first.source))).source
        disabled = self.commands.disable(**self.transition(second)).source
        deleted = self.commands.delete(**self.transition(disabled)).source
        self.assertEqual((deleted.revision, deleted.state), (4, "deleted"))
        repeated = self.command_service().create(**self.body)
        self.assertTrue(repeated.duplicate)
        self.assertEqual(repeated.source, deleted)
        events = self.events()[len(before) :]
        self.assertEqual(tuple(e.event_type for e in events), REMOTE_SOURCE_EVENTS)
        self.assertNotIn("private-endpoint", repr(tuple(e.payload for e in events)))

    def test_provider_exit_after_commit_retains_unknown_and_deduplicates(self):
        self.prepare()
        provider = self.reopen()

        class LostAcknowledgement:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    yield storage
                if not readonly:
                    raise RuntimeError("synthetic lost provider acknowledgement")

        with self.assertRaises(CustomRemoteSourceOutcomeUnknown):
            self.command_service(storage_provider=LostAcknowledgement()).create(**self.body)
        repeated = self.command_service().create(**self.body)
        self.assertTrue(repeated.duplicate)
        self.assertEqual(repeated.source.revision, 1)
        self.assertEqual(sum(e.event_type == REMOTE_SOURCE_EVENTS[0] for e in self.events()), 1)

    def test_unconfirmed_partial_commit_retains_reservation_without_replay(self):
        self.prepare()
        provider = self.reopen()

        class EarlyCommit:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    events = storage.remote_sources._events
                    append = events.append

                    def lose_acknowledgement(**values):
                        result = append(**values)
                        if values["event_type"] == REMOTE_SOURCE_EVENTS[0]:
                            storage._connection.commit()
                            raise RuntimeError("synthetic early commit")
                        return result

                    with patch.object(events, "append", lose_acknowledgement):
                        yield storage

        with self.assertRaises(CustomRemoteSourceOutcomeUnknown):
            self.command_service(storage_provider=EarlyCommit()).create(**self.body)
        before = self.events()
        self.assertEqual(sum(e.event_type == REMOTE_SOURCE_EVENTS[0] for e in before), 1)
        with self.assertRaises(CustomRemoteSourceOutcomeUnknown):
            self.commands.create(**self.body)
        self.assertEqual(self.events(), before)

    def test_inventory_rejects_runtime_from_another_history_without_mutation(self):
        self.prepare()
        self.commands.create(**self.body)
        runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.reopen()
        )
        metadata = runtime._publication_metadata
        history_id = str(uuid4())
        wrong = replace(
            runtime,
            _publication_metadata=replace(
                metadata,
                history=replace(
                    metadata.history,
                    history_id=history_id,
                    identity=replace(metadata.history.identity, history_id=history_id),
                ),
            ),
        )
        mounted = mount_plugin_runtime(
            home=self.home, loading_result=wrong, source_roots=(self.root,)
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        inventory = RemoteSourceInventory(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=mounted,
            storage_provider=self.reopen(),
        )
        before = self.events()
        with self.assertRaises(CustomRemoteSourceCommandError):
            inventory.list()
        self.assertEqual(self.events(), before)

    def test_atomic_retargeting_keeps_initial_brane_and_rebuilds_without_new_events(self):
        self.prepare()
        source = self.commands.create(**self.body).source
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            brane = storage.branes.get_brane(source.source_brane_id)
            initial_relation = storage.relations.get_relation(source.relation_id)
        unchanged = self.commands.update(**(self.body | self.transition(source))).source
        other = self.new_connection()
        changed = self.commands.update(
            **(
                self.body
                | self.transition(unchanged)
                | {
                    "connection_id": other.connection_id,
                }
            )
        ).source
        self.assertNotEqual(source.relation_digest, changed.relation_digest)
        before = self.events()
        with self.reopen().session() as storage, storage.transaction() as scope:
            self.assertEqual(storage.branes.get_brane(source.source_brane_id), brane)
            relation = storage.relations.get_relation(source.relation_id)
            self.assertNotEqual(relation.source_event_id, initial_relation.source_event_id)
            self.assertEqual(relation.participants, changed.relation_participants)
            self.assertEqual(
                storage.relations.list_relations_for_brane(source.source_brane_id), (relation,)
            )
            storage._connection.execute("DELETE FROM agent_tool_remote_sources")
            self.assertEqual(
                storage.remote_sources.rebuild(scope=scope, source_brane_id=source.source_brane_id),
                changed,
            )
        self.assertEqual(self.read(source), changed)
        self.assertEqual(self.events(), before)

    def test_concurrent_creates_share_one_receipt_and_updates_share_one_revision(self):
        self.prepare()
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = tuple(
                workers.map(lambda _: self.command_service().create(**self.body), range(2))
            )
        self.assertEqual(sum(not r.duplicate for r in results), 1)
        self.assertEqual(results[0].source, results[1].source)
        source = results[0].source
        barrier = threading.Barrier(2)

        def update(name):
            barrier.wait(timeout=5)
            try:
                return self.command_service().update(
                    **(self.body | self.transition(source) | {"public_name": name})
                )
            except CustomRemoteSourceConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            updated = tuple(workers.map(update, ("First writer", "Second writer")))
        self.assertEqual(sum(r is None for r in updated), 1)
        self.assertEqual(self.read(source).revision, 2)

    def test_invalid_origin_key_and_stale_revision_do_not_mutate(self):
        self.prepare()
        source = self.commands.create(**self.body).source
        before = self.events()
        for changes in (
            {"public_name": "Different request"},
            {"endpoint_setting_field": "missing"},
            {"authentication_class": "oauth_bearer"},
            {"command_origin": "model"},
        ):
            with self.subTest(changes=changes), self.assertRaises(CustomRemoteSourceCommandError):
                self.commands.create(**(self.body | changes))
        with self.assertRaises(CustomRemoteSourceConflict):
            self.commands.delete(**(self.transition(source) | {"expected_revision": 2}))
        self.assertEqual(self.events(), before)

    def test_static_metadata_omits_credential_reference_and_does_not_resolve_it(self):
        self.prepare()
        connection = self.new_connection(static=True)
        before = self.events()
        with patch("os.getenv", side_effect=AssertionError("source command read environment")):
            source = self.commands.create(
                **(
                    self.body
                    | {
                        "authentication_class": "static_bearer",
                        "connection_id": connection.connection_id,
                    }
                )
            ).source
        self.assertEqual(source.content.payload["authentication_class"], "static_bearer")
        self.assertEqual(self.read(source), source)
        metadata = repr(tuple(event.payload for event in self.events()[len(before) :]))
        self.assertNotIn("SYNTHETIC_SOURCE_TOKEN", metadata)
        self.assertNotIn("private-endpoint", metadata)

    def test_caught_partial_graph_failure_leaves_outer_writer_usable(self):
        self.prepare()
        first = self.commands.create(**self.body).source
        source = replace(first, source_brane_id=str(uuid4()))
        before = self.events()
        with self.reopen().session() as storage, storage.transaction() as scope:
            with (
                patch.object(
                    storage.remote_sources._relations,
                    "create_relation",
                    side_effect=ValueError("synthetic graph failure"),
                ),
                self.assertRaises(RemoteSourcePersistenceError),
            ):
                storage.remote_sources.create(scope=scope, source=source)
            self.assertIsNone(storage.remote_sources.get(source.source_brane_id))
            self.assertIsNone(storage.branes.get_brane(source.source_brane_id))
            storage.require_participants(scope)
        self.assertEqual(self.events(), before)

    def test_duplicate_connection_creation_fact_cannot_authorize_rebuild(self):
        self.prepare()
        source = self.commands.create(**self.body).source
        with self.reopen().session() as storage, storage.transaction():
            original = storage.events.get_event(source.connection_created_event_id)
            storage.events.append(
                event_type=original.event_type,
                actor_id=original.actor_id,
                source=original.source,
                payload=original.payload,
            )
        before = self.events()
        with self.assertRaises(CustomRemoteSourceCommandError):
            self.read(source)
        with (
            self.reopen().session() as storage,
            storage.transaction() as scope,
            self.assertRaises(RemoteSourcePersistenceError),
        ):
            storage.remote_sources.rebuild(scope=scope, source_brane_id=source.source_brane_id)
        self.assertEqual(self.events(), before)

    def test_failed_receipt_rolls_back_graph_and_reservation(self):
        self.prepare()
        provider = self.reopen()
        before = self.events()

        class Failure:
            @contextmanager
            def session(self, *, readonly=False):
                with (
                    provider.session(readonly=readonly) as storage,
                    patch.object(
                        storage.idempotency,
                        "complete",
                        side_effect=ValueError("synthetic receipt failure"),
                    ),
                ):
                    yield storage

        with self.assertRaises(CustomRemoteSourceCommandError):
            self.command_service(storage_provider=Failure()).create(**self.body)
        self.assertEqual(self.events(), before)
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.remote_sources.list_page(limit=10), ())
        self.assertFalse(self.commands.create(**self.body).duplicate)

    def test_late_participant_loss_rolls_back_and_foreign_store_never_joins(self):
        self.prepare()
        before = self.events()
        provider = self.reopen()

        class Failure:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    original = storage.remote_sources.create

                    def lose_participant(**values):
                        result = original(**values)
                        storage.remote_sources._connection = object()
                        return result

                    with patch.object(storage.remote_sources, "create", lose_participant):
                        yield storage

        with self.assertRaises(CustomRemoteSourceCommandError):
            self.command_service(storage_provider=Failure()).create(**self.body)
        self.assertEqual(self.events(), before)
        with provider.session() as first, provider.session() as second:
            first.remote_sources = second.remote_sources
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("foreign source store entered snapshot")
            with self.assertRaises(TransactionScopeError), first.transaction():
                self.fail("foreign source store entered writer")

    def test_canonical_keyset_page_rejects_corrupt_projection_without_repair(self):
        self.prepare()
        sources = [
            self.commands.create(**(self.body | {"idempotency_key": str(uuid4())})).source
            for _ in range(4)
        ]
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            first = storage.remote_sources.list_page(limit=2)
            second = storage.remote_sources.list_page(
                limit=2, after_source_id=first[-1].source_brane_id
            )
            self.assertEqual(
                [s.source_brane_id for s in first + second],
                sorted(s.source_brane_id for s in sources),
            )
        before = self.events()
        with self.reopen().session() as storage, storage.transaction():
            storage._connection.execute("UPDATE agent_tool_remote_sources SET revision=999")
        with self.assertRaises(CustomRemoteSourceCommandError):
            self.read(sources[0])
        with (
            self.reopen().session(readonly=True) as storage,
            storage.read_snapshot(),
            self.assertRaises(RemoteSourcePersistenceError),
        ):
            storage.remote_sources.list_page(limit=1)
        self.assertEqual(self.events(), before)

    def test_explicit_content_commands_use_the_same_selected_writer(self):
        self.prepare()
        first = self.commands.create(**self.body).source
        common = dict(home=self.home, storage_provider=self.reopen(), command_origin="local.cli")
        content = dict(first.content.payload)
        source = create_custom_remote_source(
            **common,
            plugin_source_roots=(self.root,),
            content=content,
            connection_id=first.connection_id,
        )
        changed = update_custom_remote_source(
            **common,
            plugin_source_roots=(self.root,),
            source_brane_id=source.source_brane_id,
            expected_revision=1,
            content=content | {"public_name": "Explicit content"},
            connection_id=source.connection_id,
        )
        disabled = disable_custom_remote_source(
            **common, source_brane_id=source.source_brane_id, expected_revision=2
        )
        deleted = delete_custom_remote_source(
            **common, source_brane_id=source.source_brane_id, expected_revision=3
        )
        self.assertEqual(changed.content.payload["public_name"], "Explicit content")
        self.assertEqual((disabled.state, deleted.state), ("disabled", "deleted"))
        self.assertEqual(self.read(deleted), deleted)

    def test_actual_http_lifecycle_and_inventory_keep_captured_selection(self):
        self.prepare()
        runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.reopen()
        )
        self.assertEqual(len(runtime.plugin_results), 1)
        self.assertEqual(
            runtime.plugin_results[0].state, "loaded", runtime.plugin_results[0].detail
        )
        mounted = mount_plugin_runtime(
            home=self.home, loading_result=runtime, source_roots=(self.root,)
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        endpoint = AppRemoteToolEndpoint(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=mounted,
            storage_provider=self.reopen(),
        )
        self.addCleanup(endpoint.close)
        client = http.TestClient(
            http.create_asgi_app(
                services=http.HttpServices(
                    status_service=http.StaticStatusService(http.KernelStatus(checks=())),
                    local_http_command_authority_verifier=http.FakeAuthorityVerifier(allowed=True),
                    remote_tool_endpoint=endpoint,
                )
            ),
            headers=http.AUTHORIZATION,
        )
        self.addCleanup(client.close)
        body = {k: v for k, v in self.body.items() if k != "command_origin"}
        base = "/api/v1/agent-tool-remote-sources"
        with patch("socket.getaddrinfo", side_effect=AssertionError("source management did DNS")):
            response = client.post(base, json=body)
            self.assertEqual(response.status_code, 200, response.text)
            source = response.json()["source"]
            identity = source["source_id"]
            self.assertEqual(client.get(base + "/" + identity).json(), source)
            page = client.get(base)
            self.assertEqual(page.status_code, 200, page.text)
            self.assertEqual(page.json()["sources"], [source])
            response = client.put(
                base + "/" + identity,
                json=body
                | {
                    "public_name": "Changed source",
                    "expected_revision": 1,
                    "idempotency_key": str(uuid4()),
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            source = response.json()["source"]
            self.assertEqual(source["revision"], 2)
            self.assertEqual(client.get(base + "/" + identity).json(), source)


class SQLiteRemoteSourceTests(SelectedRemoteSourceContract, unittest.TestCase):
    setUp = inbox.SQLiteInboxTests.setUp
    reopen = inbox.SQLiteInboxTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRemoteSourceTests(SelectedRemoteSourceContract, unittest.TestCase):
    setUp = inbox.PostgreSQLInboxTests.setUp
    reopen = inbox.PostgreSQLInboxTests.reopen

    def test_public_lifecycle_reopen_and_duplicate_keep_one_canonical_source(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            super().test_public_lifecycle_reopen_and_duplicate_keep_one_canonical_source()
        opened.assert_not_called()

    def test_actual_http_lifecycle_and_inventory_keep_captured_selection(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            super().test_actual_http_lifecycle_and_inventory_keep_captured_selection()
        opened.assert_not_called()
