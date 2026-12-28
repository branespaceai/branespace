"""Explicit metadata-only MCP client selection on either selected Core store."""

import asyncio
import json
import os
import shutil
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace as replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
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
from branespace.app.services.governance.connections import create_connection, update_connection
from branespace.app.services.governance.connections.catalog.client_options import (
    RemoteToolClientOptionsCatalog,
    RemoteToolClientOptionsConflict,
    RemoteToolClientOptionsUnavailable,
    RemoteToolClientSelectionOutcomeUnknown,
)
from branespace.kernel.domain.tools.remote.client_selections import (
    REMOTE_CLIENT_SELECTION_EVENTS,
    SavedRemoteClientSelection,
    remote_client_selection_event,
)
from branespace.kernel.ports.tools.remote_client_selections import (
    RemoteClientSelectionPersistenceError,
)
from tests.integration.extensions.mcp_gateway.commands import test_http_client_selection as http
from tests.integration.substrate.status import test_selected_notifications as inbox
from tests.support.extensions.catalog_graph import (
    commit_graph_fixture,
)
from tests.support.extensions.runtime_loading import mount_handoff
from tests.support.plugins.catalog import conformance_plugin_directory
from tools.repository.repository_paths import REPOSITORY_ROOT

OWNER = "ai.branespace.integration.mcp"


def mount_selected(case, runtime):
    mounted = mount_plugin_runtime(
        home=case.home, loading_result=runtime, source_roots=(case.root,)
    )
    with mount_handoff(mounted):
        case.addCleanup(lambda: asyncio.run(mounted.stop()))
    return mounted


def remote_client(case, endpoint):
    case.addCleanup(endpoint.close)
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
    case.addCleanup(client.close)
    return client


class SelectionAcquisitionContract:
    pass


class SelectedClientSelectionContract(SelectionAcquisitionContract):
    initialize = inbox.SelectedInboxContract.initialize
    events = inbox.SelectedInboxContract.events

    def prepare(self):
        self.root = (self.home / "plugins").resolve()
        for name in ("core.tools", "provider.mcp", "integration.mcp"):
            source = self.root / name
            original = (
                REPOSITORY_ROOT / "plugins" / name
                if name == "core.tools"
                else conformance_plugin_directory(name)
            )
            shutil.copytree(original, source)
            if name == "core.tools":
                continue
            manifest = json.loads((source / "plugin.json").read_text())
            arguments = dict(
                home=self.home,
                plugin_id=manifest["id"],
                command_origin="local.cli",
                storage_provider=self.reopen(),
            )
            install_plugin(plugin_source_roots=(self.root,), **arguments)
            enable_plugin(**arguments)
            activated = activate_plugin(plugin_source_roots=(self.root,), **arguments)
            self.assertTrue(activated.activated, activated.failure_code)
        self.runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.reopen()
        )
        self.assertEqual(
            {h.capability_name for h in self.runtime.provider_handlers},
            {"mcp.catalog.read", "mcp.tool.invoke"},
        )
        self.mounted = mount_selected(self, self.runtime)
        self.connection = create_connection(
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_type_id=OWNER + ".public",
            display_name="Synthetic MCP",
            settings={"endpoint": "https://mcp.example/synthetic"},
            secret_refs={},
            command_origin="local.cli",
            storage_provider=self.reopen(),
        )
        self.query = {
            "source_id": OWNER + ".source.public",
            "connection_id": self.connection.connection_id,
        }
        self.now = [10.0]
        self.catalog = self.new_catalog()

    def new_catalog(self, **kwargs):
        catalog = RemoteToolClientOptionsCatalog(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            monotonic=lambda: self.now[0],
            **({"storage_provider": self.reopen()} | kwargs),
        )
        self.addCleanup(catalog.close)
        return catalog

    def fault_catalog(self, provider, session):
        # Live read admission precedes the write whose failure is under test.
        return self.new_catalog(
            storage_provider=SimpleNamespace(phase_session=provider.phase_session, session=session)
        )

    def test_real_option_save_clear_and_reopen_preserve_intent_without_network(self):
        self.prepare()
        before = self.events()
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("metadata issued network request")
        ):
            body = self.review()
            saved = self.catalog.save_selection(**body)
            self.assertFalse(saved.duplicate)
            self.assertEqual(self.new_catalog().read_selection(**self.query), saved.selection)
            cleared = self._clear_selection()
            self.assertEqual(cleared.selection.payload["state"], "cleared")
            duplicate = self.new_catalog().save_selection(**body)
            self.assertTrue(duplicate.duplicate)
            self.assertEqual(duplicate.selection, cleared.selection)
        self.assertEqual(len(self.events()), len(before) + 2)

    def _clear_selection(self):
        return self.catalog.clear_selection(
            **self.query,
            expected_revision=1,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def review(self, catalog=None):
        catalog = self.catalog if catalog is None else catalog
        options = catalog.issue(**self.query)
        self.assertEqual(len(options.options), 1)
        return dict(
            self.query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
            expected_revision=0,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )

    def test_reopened_or_expired_options_cannot_create_a_choice(self):
        self.prepare()
        body = self.review()
        before = self.events()
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.new_catalog().save_selection(**body)
        self.now[0] += 61
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.catalog.save_selection(**body)
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.catalog.read_selection(**self.query))

    def test_connection_change_back_stales_options_and_clear_needs_no_runtime(self):
        self.prepare()
        body = self.review()
        self.catalog.save_selection(**body)
        fresh = self.review() | {"expected_revision": 1}
        for name in ("Changed display", "Synthetic MCP"):
            update_connection(
                home=self.home,
                plugin_source_roots=(self.root,),
                connection_id=self.connection.connection_id,
                display_name=name,
                settings={"endpoint": "https://mcp.example/synthetic"},
                secret_refs={},
                command_origin="local.cli",
                storage_provider=self.reopen(),
            )
        before = self.events()
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.catalog.save_selection(**fresh)
        self.assertEqual(self.events(), before)
        self.catalog.close()
        asyncio.run(self.mounted.stop())
        cleared = self._clear_selection()
        self.assertEqual(cleared.selection.payload["state"], "cleared")

    def test_two_independent_option_owners_share_one_revision_fence(self):
        self.prepare()
        catalogs = (self.catalog, self.new_catalog())
        bodies = tuple(self.review(catalog) for catalog in catalogs)
        barrier = threading.Barrier(2)

        def save(index):
            barrier.wait(timeout=5)
            try:
                return catalogs[index].save_selection(**bodies[index])
            except RemoteToolClientOptionsConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            outcomes = tuple(workers.map(save, (0, 1)))
        self.assertEqual(sum(value is None for value in outcomes), 1)
        self.assertEqual(self.catalog.read_selection(**self.query).payload["revision"], 1)
        self.assertEqual(
            sum(e.event_type in REMOTE_CLIENT_SELECTION_EVENTS for e in self.events()), 1
        )

    def test_unconfirmed_partial_commit_retains_reservation_without_replay(self):
        self.prepare()
        provider = self.reopen()

        fail = Mock(side_effect=RuntimeError("synthetic early commit"))

        @contextmanager
        def commit_before_receipt(*, readonly=False):
            with provider.session(readonly=readonly) as storage:
                events = storage.remote_client_selections._events
                append = events.append

                def lose_acknowledgement(**values):
                    event = append(**values)
                    if values["event_type"] == REMOTE_CLIENT_SELECTION_EVENTS[0]:
                        commit_graph_fixture(storage)
                        fail()
                    return event

                with patch.object(events, "append", lose_acknowledgement):
                    yield storage

        catalog = self.fault_catalog(provider, commit_before_receipt)
        body = self.review(catalog)
        with self.assertRaises(RemoteToolClientSelectionOutcomeUnknown):
            catalog.save_selection(**body)
        fail.assert_called_once_with()
        before = self.events()
        self.assertEqual(sum(e.event_type in REMOTE_CLIENT_SELECTION_EVENTS for e in before), 1)
        with self.assertRaises(RemoteToolClientSelectionOutcomeUnknown):
            self.new_catalog().save_selection(**body)
        self.assertEqual(self.events(), before)

    def test_late_participant_loss_rolls_back_choice_and_reservation(self):
        self.prepare()
        provider = self.reopen()

        invalidated_keys = []

        @contextmanager
        def change_participant(*, readonly=False):
            with provider.session(readonly=readonly) as storage:
                complete = storage.idempotency.complete

                def lose_participant(**values):
                    result = complete(**values)
                    storage.remote_client_selections._connection = object()
                    invalidated_keys.append(values["idempotency_key"])
                    return result

                with patch.object(storage.idempotency, "complete", lose_participant):
                    yield storage

        catalog = self.fault_catalog(provider, change_participant)
        body = self.review(catalog)
        before = self.events()
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            catalog.save_selection(**body)
        self.assertEqual(invalidated_keys, [body["idempotency_key"]])
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.catalog.read_selection(**self.query))
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            scope, _ = catalog._selection_intent(
                "select",
                "local.cli",
                {k: v for k, v in body.items() if k not in ("command_origin", "idempotency_key")},
            )
            self.assertIsNone(
                storage.idempotency.get(scope=scope, idempotency_key=body["idempotency_key"])
            )

    def test_rebuild_preserves_intent_and_forged_actor_cannot_be_replayed(self):
        self.prepare()
        selected = self.catalog.save_selection(**self.review()).selection
        before = self.events()
        with self.reopen().session() as storage, storage.transaction() as scope:
            placeholder = "%s" if hasattr(self, "destination") else "?"
            storage._connection.execute(
                "DELETE FROM relations WHERE id=" + placeholder, (selected.relation_id,)
            )
            with self.assertRaises(RemoteClientSelectionPersistenceError):
                storage.remote_client_selections.get(selected.payload["selection_id"])
            rebuilt = storage.remote_client_selections.rebuild(
                scope=scope, selection_id=selected.payload["selection_id"]
            )
            self.assertEqual(rebuilt, selected)
        self.assertEqual(self.events(), before)
        with self.reopen().session() as storage, storage.transaction():
            kind, payload = remote_client_selection_event(
                selected,
                SavedRemoteClientSelection(dict(selected.payload, state="cleared", revision=2)),
            )
            storage.events.append(
                event_type=kind,
                source="kernel.agent_tools",
                actor_id="foreign.actor",
                payload=payload,
            )
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.catalog.read_selection(**self.query)

    def test_actual_http_option_save_inspect_clear_uses_selected_storage(self):
        self.prepare()
        endpoint = AppRemoteToolEndpoint(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            storage_provider=self.reopen(),
        )
        client = remote_client(self, endpoint)
        base = "/api/v1/agent-tool-remote-sources/" + self.query["source_id"]
        query = {"connection_id": self.connection.connection_id}
        response = client.get(base + "/remote-client-options", params=query)
        self.assertEqual(response.status_code, 200, response.text)
        options = response.json()
        body = query | dict(
            remote_client_options_snapshot_id=options["remote_client_options_snapshot_id"],
            option_id=options["options"][0]["option_id"],
            expected_revision=0,
            idempotency_key=str(uuid4()),
        )
        saved = client.put(base + "/remote-client-binding", json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        read = client.get(base + "/remote-client-binding", params=query)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.json()["state"], "selected")
        cleared = client.request(
            "DELETE",
            base + "/remote-client-binding",
            json=query | dict(expected_revision=1, idempotency_key=str(uuid4())),
        )
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertEqual(cleared.json()["selection"]["state"], "cleared")


class SQLiteClientSelectionTests(SelectedClientSelectionContract, unittest.TestCase):
    dialect = "sqlite"
    setUp = inbox.SQLiteInboxTests.setUp
    reopen = inbox.SQLiteInboxTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLClientSelectionTests(SelectedClientSelectionContract, unittest.TestCase):
    dialect = "postgresql"
    setUp = inbox.PostgreSQLInboxTests.setUp

    reopen = inbox.PostgreSQLInboxTests.reopen

    def test_real_option_save_clear_and_reopen_preserve_intent_without_network(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            super().test_real_option_save_clear_and_reopen_preserve_intent_without_network()
        opened.assert_not_called()

    def test_actual_http_option_save_inspect_clear_uses_selected_storage(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            super().test_actual_http_option_save_inspect_clear_uses_selected_storage()
        opened.assert_not_called()


class _NativeClientSelectionReads(SelectionAcquisitionContract):
    initialize = SelectedClientSelectionContract.initialize
    prepare = SelectedClientSelectionContract.prepare
    new_catalog = SelectedClientSelectionContract.new_catalog
    review = SelectedClientSelectionContract.review

    def setUp(self):
        self.fixture = self.fixture_type()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.home = Path(self.enterContext(TemporaryDirectory()))
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        with self.fixture.provider().session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
        self.provider = self.fixture.provider(history)
        self.initialize()

    def reopen(self):
        return self.provider
