"""Explicit metadata-only MCP client selection on either selected Core store."""

import asyncio
import json
import os
import shutil
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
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
from branespace.app.services.governance.connections import create_connection, update_connection
from branespace.app.services.governance.connections.catalog.client_options import (
    RemoteToolClientOptionsCatalog,
    RemoteToolClientOptionsConflict,
    RemoteToolClientOptionsUnavailable,
    RemoteToolClientSelectionOutcomeUnknown,
)
from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceCommands,
)
from branespace.kernel.domain.tools.remote.client_selections import (
    REMOTE_CLIENT_SELECTION_EVENT_SOURCE,
    REMOTE_CLIENT_SELECTION_EVENTS,
    SavedRemoteClientSelection,
    remote_client_selection_event,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.remote_client_selections import (
    RemoteClientSelectionPersistenceError,
)
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.extensions.mcp_gateway.commands import test_http_client_selection as http
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.integration.substrate.status import test_selected_notifications as inbox
from tests.support.plugins.catalog import conformance_plugin_directory
from tools.repository.repository_paths import REPOSITORY_ROOT

OWNER = "ai.branespace.integration.mcp"


def write_graph_fixture(storage, sql, values):
    from importlib import import_module

    dialect = type(storage.transactions).__module__.split(".")[2]
    if dialect in ("sqlite", "postgresql"):
        storage._connection.execute(
            sql.replace("?", "%s") if dialect == "postgresql" else sql, values
        ).close()
    else:
        parts = sql.split("?")
        sql = "".join(
            part
            + (
                (f":{index + 1}" if dialect == "oracle" else f"%({index + 1})s")
                if index < len(values)
                else ""
            )
            for index, part in enumerate(parts)
        )
        import_module(f"branespace.data_layer.{dialect}.database.statements").execute(
            storage._connection,
            sql,
            values,
        )


def graph_acquisitions(meter, window, source, function):
    """Count the named SQL producer; callers must not select its memo wrapper.

    Native witness queries beneath a wrapper are separate statement families.
    They remain in meter.calls and in every full timer/acceptance SQL total.
    """
    return sum(
        call["window"] == window
        and call["method"] == "execute"
        and not call["driver_internal"]
        and any(source in site and site.endswith(":" + function) for site in call["sites"])
        for call in meter.calls
    )


class SelectionAcquisitionContract:
    def acquire_selection(self, storage, identity):
        from importlib import import_module

        from branespace.data_layer.agent_custody.graph_sets.selections import (
            read_selection_snapshot,
        )

        store = storage.remote_client_selections
        module = import_module(type(store).__module__)
        return read_selection_snapshot(
            store,
            identity,
            dialect=self.dialect,
            implementations=module._GRAPH_READERS,
        )

    def test_selection_acquisition_streams_complete_history_and_graph_once(self):
        self.prepare()
        expected = self.catalog.save_selection(**self.review()).selection
        identity = expected.payload["selection_id"]
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        with (
            self.reopen().session(readonly=True) as storage,
            storage.read_snapshot(),
            meter.enabled(),
            meter.measure("small"),
        ):
            self.assertEqual(self.acquire_selection(storage, identity), expected)
            self.assertIsNone(self.acquire_selection(storage, str(uuid4())))
        with self.reopen().session() as storage, storage.transaction() as scope:
            # More than the former graph limit, with unrelated relations that
            # the original decoder must still inspect rather than omit.
            for _ in range(180):
                storage.relations.create_relation(
                    relation_id=str(uuid4()),
                    relation_type="fixture.unrelated",
                    participants=expected.relation_participants,
                    source_event_id=expected.payload["connection_event_id"],
                )
            # Fixture events are outside the measured window. SQLite also
            # crosses 512 history rows; no production read is truncated.
            for revision in range(2, 521 if self.dialect == "sqlite" else 17):
                replacement = SavedRemoteClientSelection(
                    dict(
                        expected.payload,
                        revision=revision,
                        state="selected" if revision % 2 else "cleared",
                    )
                )
                kind, payload = remote_client_selection_event(expected, replacement)
                storage.events.append(
                    event_type=kind,
                    source=REMOTE_CLIENT_SELECTION_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload=payload,
                )
                expected = replacement
            storage.remote_client_selections.rebuild(scope=scope, selection_id=identity)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            with meter.enabled(), meter.measure("large"):
                first = self.acquire_selection(storage, identity)
                second = self.acquire_selection(storage, identity)
            self.assertEqual(first, expected)
            self.assertEqual(second, expected)
            self.assertIsNot(first, second)
            self.assertEqual(storage.remote_client_selections.get(identity), expected)
            with patch.object(
                storage.remote_client_selections._events, "get_event", return_value=None
            ) as custom:
                with self.assertRaises(RemoteClientSelectionPersistenceError):
                    storage.remote_client_selections.get(identity)
                self.assertTrue(custom.called)
        self.assertTrue(meter.report()["valid"])
        for name in ("small", "large"):
            self.assertEqual(meter.report()["windows"][name]["product"]["execute"], 2)

    def test_selection_acquisition_rejects_graph_and_canonical_damage(self):
        self.prepare()
        expected = self.catalog.save_selection(**self.review()).selection
        identity = expected.payload["selection_id"]
        write = write_graph_fixture

        class RollbackFixture(Exception):
            pass

        corruptions = (
            "brane",
            "relation",
            "participant",
            "weight",
            "competing",
            "unrelated",
            "actor",
            "parent",
        )
        if self.dialect == "sqlite":
            corruptions += ("adjacency",)
        for defect in corruptions:
            with (
                self.subTest(defect=defect),
                self.assertRaises(RollbackFixture),
                self.reopen().session() as storage,
                storage.transaction(),
            ):
                if defect == "brane":
                    write(
                        storage,
                        "UPDATE branes SET brane_type='fixture.foreign' WHERE id=?",
                        (identity,),
                    )
                elif defect == "relation":
                    write(storage, "DELETE FROM relations WHERE id=?", (expected.relation_id,))
                elif defect == "participant":
                    write(
                        storage,
                        "DELETE FROM relation_participants WHERE relation_id=? AND position=2",
                        (expected.relation_id,),
                    )
                elif defect == "weight":
                    write(
                        storage, "UPDATE relations SET weight=2 WHERE id=?", (expected.relation_id,)
                    )
                elif defect == "adjacency":
                    write(
                        storage,
                        "UPDATE relation_adjacency SET peer_role='foreign' WHERE relation_id=?",
                        (expected.relation_id,),
                    )
                elif defect in ("competing", "unrelated"):
                    from branespace.kernel.domain.tools.remote.client_selections import (
                        REMOTE_CLIENT_SELECTION_RELATION,
                    )

                    relation_id = str(uuid4())
                    storage.relations.create_relation(
                        relation_id=relation_id,
                        relation_type=(
                            REMOTE_CLIENT_SELECTION_RELATION
                            if defect == "competing"
                            else "fixture.unrelated"
                        ),
                        participants=expected.relation_participants,
                        source_event_id=expected.payload["connection_event_id"],
                    )
                    if defect == "unrelated":
                        write(
                            storage,
                            "DELETE FROM relation_participants WHERE relation_id=? AND position=2",
                            (relation_id,),
                        )
                else:
                    replacement = SavedRemoteClientSelection(
                        dict(
                            expected.payload,
                            revision=2,
                            state="cleared" if defect == "actor" else "selected",
                            **({"connection_event_id": str(uuid4())} if defect == "parent" else {}),
                        )
                    )
                    kind, payload = remote_client_selection_event(expected, replacement)
                    storage.events.append(
                        event_type=kind,
                        source=REMOTE_CLIENT_SELECTION_EVENT_SOURCE,
                        actor_id="foreign.actor" if defect == "actor" else "local.node.operator",
                        payload=payload,
                    )
                with self.assertRaises((ValueError, RemoteClientSelectionPersistenceError)):
                    self.acquire_selection(storage, identity)
                # A rejected streaming decode must close its native cursor.
                self.assertGreater(storage.events.head_sequence(), 0)
                raise RollbackFixture
        self.assertEqual(self.catalog.read_selection(**self.query), expected)

    def test_owned_selection_reads_retain_only_readonly_graphs_on_mysql(self):
        self.prepare()
        expected = self.catalog.save_selection(**self.review()).selection
        identity = expected.payload["selection_id"]
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        for readonly in (True, False):
            with self.reopen().phase_session(readonly=readonly) as owner:
                phase = owner.admitted_read() if readonly else owner.admitted_transaction()
                with phase as values, meter.enabled():
                    storage = values[0]
                    previous = None
                    for index in range(2):
                        window = f"{readonly}:{index}"
                        with meter.measure(window):
                            actual = storage.remote_client_selections.get(identity)
                        self.assertEqual(actual, expected)
                        self.assertIsNot(actual, expected)
                        self.assertIsNot(actual, previous)
                        previous = actual
                        expected_reads = int(index == 0 or not readonly and self.dialect == "mysql")
                        self.assertEqual(
                            graph_acquisitions(
                                meter,
                                window,
                                "/graph_sets/selections.py:",
                                "read_selection_snapshot",
                            ),
                            expected_reads,
                        )
        self.assertTrue(meter.report()["valid"])

    def test_owned_selection_writer_refuses_same_head_projection_damage(self):
        self.prepare()
        expected = self.catalog.save_selection(**self.review()).selection
        identity = expected.payload["selection_id"]

        class RollbackFixture(Exception):
            pass

        with (
            self.assertRaises(RollbackFixture),
            self.reopen().phase_session() as owner,
            owner.admitted_transaction() as (storage, scope, _),
        ):
            checkpoint = storage.transactions.phase_checkpoint(scope)
            head = storage.events.head_sequence()
            self.assertEqual(storage.remote_client_selections.get(identity), expected)
            write_graph_fixture(
                storage,
                "DELETE FROM relation_participants WHERE relation_id=? AND position=2",
                (expected.relation_id,),
            )
            self.assertEqual(storage.events.head_sequence(), head)
            with self.assertRaises(RemoteClientSelectionPersistenceError):
                storage.remote_client_selections.get(identity)
            with self.assertRaises(TransactionScopeError):
                storage.transactions.require_phase_unchanged(scope, checkpoint)
            raise RollbackFixture
        storage.transactions.require_rolled_back(scope)
        with (
            self.reopen().phase_session(readonly=True) as owner,
            owner.admitted_read() as (storage, _),
        ):
            self.assertEqual(storage.events.head_sequence(), head)
            self.assertEqual(storage.remote_client_selections.get(identity), expected)

    def test_fresh_graph_reader_preserves_participant_and_custom_reader_checks(self):
        from importlib import import_module

        from branespace.data_layer.transactions.observations import read_graph_observation

        self.prepare()
        expected = self.catalog.save_selection(**self.review()).selection
        identity = expected.payload["selection_id"]
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        with (
            self.reopen().phase_session() as owner,
            owner.admitted_transaction() as (storage, _, _),
        ):
            store = storage.remote_client_selections
            implementations = import_module(type(store).__module__)._GRAPH_READERS

            def read():
                return read_graph_observation(
                    store,
                    identity,
                    lambda: store._get_snapshot(identity),
                    participant="remote_client_selections",
                    implementations=implementations,
                    retain_writer=False,
                )

            with meter.enabled():
                for index in range(2):
                    with meter.measure(str(index)):
                        self.assertEqual(read(), expected)
                    self.assertEqual(
                        graph_acquisitions(
                            meter,
                            str(index),
                            "/graph_sets/selections.py:",
                            "read_selection_snapshot",
                        ),
                        1,
                    )
            nested = type(store)(storage._connection, transactions=storage.transactions)
            self.assertEqual(nested.get(identity), expected)
            for replacement in (object(), nested):
                with patch.object(storage, "remote_client_selections", replacement):
                    with self.assertRaises(TransactionScopeError):
                        read()
                    if replacement is nested:
                        with self.assertRaises(TransactionScopeError):
                            nested.get(identity)
            with patch.object(store._events, "get_event", return_value=None) as custom:
                with self.assertRaises(ValueError):
                    read()
                with self.assertRaises(RemoteClientSelectionPersistenceError):
                    store.get(identity)
                self.assertTrue(custom.called)
        self.assertTrue(meter.report()["valid"])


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
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.root,), loading_result=self.runtime
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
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

    def test_real_option_save_clear_and_reopen_preserve_intent_without_network(self):
        self.prepare()
        before = self.events()
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("metadata issued network request")
        ):
            options = self.catalog.issue(**self.query)
            self.assertEqual(len(options.options), 1)
            body = dict(
                self.query,
                remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
                option_id=options.options[0].option_id,
                expected_revision=0,
                idempotency_key=str(uuid4()),
                command_origin="local.cli",
            )
            saved = self.catalog.save_selection(**body)
            self.assertFalse(saved.duplicate)
            self.assertEqual(self.new_catalog().read_selection(**self.query), saved.selection)
            cleared = self.catalog.clear_selection(
                **self.query,
                expected_revision=1,
                idempotency_key=str(uuid4()),
                command_origin="local.cli",
            )
            self.assertEqual(cleared.selection.payload["state"], "cleared")
            duplicate = self.new_catalog().save_selection(**body)
            self.assertTrue(duplicate.duplicate)
            self.assertEqual(duplicate.selection, cleared.selection)
        self.assertEqual(len(self.events()), len(before) + 2)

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
        cleared = self.catalog.clear_selection(
            **self.query,
            expected_revision=1,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        self.assertEqual(cleared.selection.payload["state"], "cleared")

    def test_custom_source_revision_invalidates_options_without_rewriting_saved_intent(self):
        self.prepare()
        sources = CustomRemoteSourceCommands(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.reopen()
        )
        request = dict(
            connection_id=self.connection.connection_id,
            public_name="Custom source",
            endpoint_setting_field="endpoint",
            authentication_class="none",
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        source = sources.create(**request).source
        self.query["source_id"] = source.source_brane_id
        body = self.review()
        saved = self.catalog.save_selection(**body)
        fresh = self.review() | {"expected_revision": 1}
        sources.update(
            **(
                request
                | {
                    "source_brane_id": source.source_brane_id,
                    "expected_revision": 1,
                    "public_name": "Changed source",
                    "idempotency_key": str(uuid4()),
                }
            )
        )
        before = self.events()
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            self.catalog.save_selection(**fresh)
        self.assertEqual(self.catalog.read_selection(**self.query), saved.selection)
        self.assertEqual(self.events(), before)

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

    def test_failed_receipt_rolls_back_choice_and_key(self):
        self.prepare()
        before = self.events()
        provider = self.reopen()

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

        catalog = self.new_catalog(storage_provider=Failure())
        body = self.review(catalog)
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            catalog.save_selection(**body)
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.catalog.read_selection(**self.query))

    def test_provider_exit_after_commit_is_unknown_and_duplicate_keeps_exact_choice(self):
        self.prepare()
        provider = self.reopen()

        class LostAcknowledgement:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    yield storage
                if not readonly:
                    raise ValueError("synthetic lost selection acknowledgement")

        catalog = self.new_catalog(storage_provider=LostAcknowledgement())
        body = self.review(catalog)
        with self.assertRaises(RemoteToolClientSelectionOutcomeUnknown):
            catalog.save_selection(**body)
        before = self.events()
        chosen = self.catalog.read_selection(**self.query)
        duplicate = self.new_catalog().save_selection(**body)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.selection, chosen)
        self.assertEqual(self.events(), before)

    def test_unconfirmed_partial_commit_retains_reservation_without_replay(self):
        self.prepare()
        provider = self.reopen()

        class EarlyCommit:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    events = storage.remote_client_selections._events
                    append = events.append

                    def lose_acknowledgement(**values):
                        event = append(**values)
                        if values["event_type"] == REMOTE_CLIENT_SELECTION_EVENTS[0]:
                            storage._connection.commit()
                            raise RuntimeError("synthetic early commit")
                        return event

                    with patch.object(events, "append", lose_acknowledgement):
                        yield storage

        catalog = self.new_catalog(storage_provider=EarlyCommit())
        body = self.review(catalog)
        with self.assertRaises(RemoteToolClientSelectionOutcomeUnknown):
            catalog.save_selection(**body)
        before = self.events()
        self.assertEqual(sum(e.event_type in REMOTE_CLIENT_SELECTION_EVENTS for e in before), 1)
        with self.assertRaises(RemoteToolClientSelectionOutcomeUnknown):
            self.new_catalog().save_selection(**body)
        self.assertEqual(self.events(), before)

    def test_late_participant_loss_rolls_back_choice_and_reservation(self):
        self.prepare()
        provider = self.reopen()

        class Failure:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    complete = storage.idempotency.complete

                    def lose_participant(**values):
                        result = complete(**values)
                        storage.remote_client_selections._connection = object()
                        return result

                    with patch.object(storage.idempotency, "complete", lose_participant):
                        yield storage

        catalog = self.new_catalog(storage_provider=Failure())
        body = self.review(catalog)
        before = self.events()
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            catalog.save_selection(**body)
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

    def test_foreign_runtime_history_cannot_issue_new_options(self):
        self.prepare()
        metadata = self.runtime._publication_metadata
        history_id = str(uuid4())
        wrong = replace(
            self.runtime,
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
        catalog = RemoteToolClientOptionsCatalog(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=mounted,
            storage_provider=self.reopen(),
        )
        self.addCleanup(catalog.close)
        before = self.events()
        with self.assertRaises(RemoteToolClientOptionsUnavailable):
            catalog.issue(**self.query)
        self.assertEqual(self.events(), before)

    def test_foreign_participant_cannot_join_option_reads_or_selection_writer(self):
        self.prepare()
        with self.reopen().session() as first, self.reopen().session() as second:
            first.remote_client_selections = second.remote_client_selections
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("foreign client selection entered snapshot")
            with self.assertRaises(TransactionScopeError), first.transaction():
                self.fail("foreign client selection entered writer")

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


class MySQLClientSelectionReadTests(_NativeClientSelectionReads, MySQLRestoreFixture):
    dialect = "mysql"
    fixture_type = MySQLRestoreFixture


class OracleClientSelectionReadTests(_NativeClientSelectionReads, OracleRestoreFixture):
    dialect = "oracle"
    fixture_type = OracleRestoreFixture


class SQLServerClientSelectionReadTests(_NativeClientSelectionReads, SQLServerRestoreFixture):
    dialect = "sqlserver"
    fixture_type = SQLServerRestoreFixture
