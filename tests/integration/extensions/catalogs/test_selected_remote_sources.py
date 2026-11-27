"""Metadata-only remote source lifecycle on the selected canonical store."""

import asyncio
import json
import os
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.governance.connections.remote_tools import AppRemoteToolEndpoint
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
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
from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.tools.remote.sources import REMOTE_SOURCE_EVENTS
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.remote_sources import RemoteSourcePersistenceError
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.extensions.authorization.registration_storage.fixture import (
    prepare_native_selected_store,
)
from tests.integration.extensions.catalogs.test_selected_client_selections import graph_acquisitions
from tests.integration.extensions.mcp_gateway.commands import test_http_client_selection as http
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.integration.substrate.status import test_selected_notifications as inbox
from tests.support.extensions.runtime_artifacts import PLUGIN_ID, write_plugin_release
from tests.support.substrate.database import (
    corrupt_source_participants_from_process,
    mutate_native_from_process,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

CONNECTION_TYPE = PLUGIN_ID + ".remote_source"


class SelectedRemoteSourceContract:
    dialect = "sqlite"

    def fixture_sql(self, statement):
        token = {
            "sqlite": "?",
            "postgresql": "%s",
            "mysql": "%s",
            "oracle": ":1",
            "sqlserver": "%(1)s",
        }[self.dialect]
        return statement.replace("?", token)

    def execute_fixture(self, session, statement, parameters=()):
        statement = self.fixture_sql(statement)
        if self.dialect in {"sqlite", "postgresql"}:
            session._connection.execute(statement, parameters).close()
        else:
            import_module(f"branespace.data_layer.{self.dialect}.database.statements").execute(
                session._connection, statement, parameters
            )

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
        provider, visits = self.reopen(), []

        class ObservedProvider:
            readonly_only = False

            @contextmanager
            def session(self, *, readonly=False):
                visits.append(readonly)
                if self.readonly_only and not readonly:
                    raise RuntimeError("fixture writer unavailable before entry")
                with provider.session(readonly=readonly) as session:
                    yield session

        observed = ObservedProvider()
        commands = self.command_service(storage_provider=observed)
        first = commands.create(**self.body)
        self.assertEqual(visits, [False, True])
        self.assertFalse(first.duplicate)
        self.assertEqual(self.read(first.source), first.source)
        second = self.commands.update(**(self.body | self.transition(first.source))).source
        disabled = self.commands.disable(**self.transition(second)).source
        deleted = self.commands.delete(**self.transition(disabled)).source
        self.assertEqual((deleted.revision, deleted.state), (4, "deleted"))
        visits.clear()
        repeated = commands.create(**self.body)
        self.assertEqual(visits, [False])
        self.assertTrue(repeated.duplicate)
        self.assertEqual(repeated.source, deleted)
        visits.clear()
        observed.readonly_only = True
        self.assertEqual(commands.create(**self.body), repeated)
        self.assertEqual(visits, [False, True])
        events = self.events()[len(before) :]
        self.assertEqual(tuple(e.event_type for e in events), REMOTE_SOURCE_EVENTS)
        self.assertNotIn("private-endpoint", repr(tuple(e.payload for e in events)))

    def test_prompt_source_reuses_graph_and_reads_fresh_heads_after_source_update(self):
        self.prepare()
        source = self.commands.create(**self.body).source
        provider = self.reopen()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        observed = self.enterContext(
            PreparationObservations(provider=provider, history=history, require_local=lambda: None)
        )
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        for index in range(3):
            if index == 2:
                source = self.commands.update(
                    **(
                        self.body
                        | self.transition(source)
                        | {"public_name": "Changed current source"}
                    )
                ).source
            with (
                provider.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _),
                observed.bind_session(session),
                meter.enabled(),
                meter.measure(str(index)),
            ):
                returned = session.remote_sources.get(source.source_brane_id)
                self.assertEqual(returned, source)
                object.__setattr__(returned, "state", "deleted")
                self.assertEqual(session.remote_sources.get(source.source_brane_id), source)
            heads = graph_acquisitions(
                meter, str(index), "/source/remote_current.py:", "_read_head"
            )
            graphs = graph_acquisitions(meter, str(index), "/source/remote_graph.py:", "_records")
            # A cold complete graph contains the fresh head; a later phase's
            # proven hit acquires only that same exact head witness.
            self.assertEqual(heads + graphs, 1)
            calls = graph_acquisitions(meter, str(index), "/remote_sources.py:", "_read_current")
            if index != 1 or self.dialect in {"sqlite", "postgresql"}:
                self.assertEqual(calls == 0, index == 1)
            # An adapter without an independent change proof reads again.
            # The fresh-head and corruption assertions still apply there.
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
            observed.bind_session(session),
            patch.object(
                type(session.remote_sources),
                "_read_current",
                side_effect=RemoteSourcePersistenceError,
            ),
            self.assertRaises(RemoteSourcePersistenceError),
        ):
            session.remote_sources.get(source.source_brane_id)

    def test_cold_source_graph_uses_one_complete_statement_and_substitution_falls_back(self):
        self.prepare()
        source = self.commands.create(
            **(self.body | {"public_name": 'Source "quoted" • 日本語'})
        ).source
        provider = self.reopen()
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        with provider.session(readonly=True) as session, session.read_snapshot():
            with meter.enabled(), meter.measure("set"):
                self.assertEqual(session.remote_sources.get(source.source_brane_id), source)
            self.assertEqual(
                graph_acquisitions(meter, "set", "/source/remote_graph.py:", "_records"), 1
            )
            # Replacing even a private validator must execute its ordinary path.
            # The supplied-facts entry cannot bypass a newly installed validator.
            original = type(session.remote_sources)._connection_creation
            with (
                patch.object(
                    type(session.remote_sources),
                    "_connection_creation",
                    autospec=True,
                    side_effect=original,
                ) as substituted,
                meter.enabled(),
                meter.measure("substituted"),
            ):
                self.assertEqual(session.remote_sources.get(source.source_brane_id), source)
                substituted.assert_called_once_with(session.remote_sources, source.connection_id)
            self.assertEqual(
                graph_acquisitions(meter, "substituted", "/source/remote_graph.py:", "_records"), 0
            )
            self.assertGreater(
                graph_acquisitions(meter, "substituted", "/remote_sources.py:", "_read_current"), 1
            )

    def corrupt_retained_source_graph(self, *, external, projection=False):
        self.prepare()
        source = self.commands.create(**self.body).source
        provider = self.reopen()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        observed = self.enterContext(
            PreparationObservations(provider=provider, history=history, require_local=lambda: None)
        )

        def read():
            with (
                provider.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _),
                observed.bind_session(session),
            ):
                return session.remote_sources.get(source.source_brane_id)

        self.assertEqual(read(), source)
        self.assertEqual(read(), source)
        sql = (
            "UPDATE agent_tool_remote_sources SET revision=999 WHERE source_brane_id=?"
            if projection
            else "DELETE FROM relation_participants WHERE relation_id=?"
        )
        values = (source.source_brane_id if projection else source.relation_id,)
        if external and self.dialect != "sqlite":
            mutate_native_from_process(
                self,
                provider,
                dialect=self.dialect,
                statement=self.fixture_sql(sql),
                parameters=values,
            )
        elif external:
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); "
                    "c.execute(sys.argv[2],json.loads(sys.argv[3])); c.commit(); c.close()",
                    str(database_path(self.home)),
                    sql,
                    json.dumps(values),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            with provider.session() as session, session.transaction():
                self.execute_fixture(session, sql, values)
        with self.assertRaises(RemoteSourcePersistenceError):
            read()

    def test_retained_source_refuses_replaced_registered_facet(self):
        self.prepare()
        source = self.commands.create(**self.body).source
        provider = self.reopen()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        with (
            PreparationObservations(
                provider=provider, history=history, require_local=lambda: None
            ) as observed,
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
            observed.bind_session(session),
        ):
            original = session.remote_sources
            self.assertEqual(original.get(source.source_brane_id), source)
            self.assertEqual(original.get(source.source_brane_id), source)
            nested = type(original)(session._connection, transactions=session.transactions)
            self.assertEqual(nested.get(source.source_brane_id), source)
            for replacement in (object(), nested):
                with patch.object(session, "remote_sources", replacement):
                    with self.assertRaises(TransactionScopeError):
                        original.get(source.source_brane_id)
                    if replacement is nested:
                        with self.assertRaises(TransactionScopeError):
                            nested.get(source.source_brane_id)
            self.assertEqual(original.get(source.source_brane_id), source)

    def test_same_writer_raw_source_change_cannot_reuse_phase_head(self):
        self.prepare()
        source = self.commands.create(**self.body).source
        provider = self.reopen()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        observed = self.enterContext(
            PreparationObservations(provider=provider, history=history, require_local=lambda: None)
        )
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        with (
            self.assertRaisesRegex(RuntimeError, "fixture rollback"),
            provider.phase_session(expected_history=history) as owner,
            owner.admitted_transaction() as (session, _, _),
            observed.bind_session(session),
            meter.enabled(),
            meter.measure("writer"),
        ):
            protected = fixed_writer_reads_excluded(session)
            self.assertEqual(session.remote_sources.get(source.source_brane_id), source)
            self.assertEqual(session.remote_sources.get(source.source_brane_id), source)
            self.execute_fixture(session, "UPDATE agent_tool_remote_sources SET revision=999")
            with self.assertRaises((RemoteSourcePersistenceError, TransactionScopeError)):
                session.remote_sources.get(source.source_brane_id)
            raise RuntimeError("fixture rollback")
        self.assertEqual(
            graph_acquisitions(meter, "writer", "/source/remote_current.py:", "_read_head"), 0
        )
        self.assertEqual(
            graph_acquisitions(meter, "writer", "/source/remote_graph.py:", "_records"),
            2 if protected else 3,
        )
        self.assertEqual(self.read(source), source)

    def test_writer_source_acquisition_requires_complete_exclusion(self):
        self.prepare()
        source = self.commands.create(**self.body).source
        provider = self.reopen()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        meter = PortableDriverCalls(root=REPOSITORY_ROOT)
        checked = False
        try:
            # Observe only after entry: this scenario deliberately exercises
            # an Oracle writer without a pre-existing protected prompt interval.
            with (
                provider.phase_session(expected_history=history) as owner,
                owner.admitted_transaction() as (session, _, _),
                PreparationObservations(
                    provider=provider, history=history, require_local=lambda: None
                ) as observed,
                observed.bind_session(session),
            ):
                protected = fixed_writer_reads_excluded(session)
                self.assertEqual(protected, self.dialect == "sqlite")
                with meter.enabled(), meter.measure("unprotected"):
                    self.assertEqual(session.remote_sources.get(source.source_brane_id), source)
                    self.assertEqual(session.remote_sources.get(source.source_brane_id), source)
                self.assertEqual(
                    graph_acquisitions(
                        meter, "unprotected", "/source/remote_graph.py:", "_records"
                    ),
                    1 if protected else 2,
                )
                self.assertEqual(
                    graph_acquisitions(
                        meter, "unprotected", "/source/remote_current.py:", "_read_head"
                    ),
                    0,
                )
                if protected or self.dialect == "mysql":
                    # SQLite proved writer exclusion and one retained graph.
                    # MySQL owns a repeatable-read snapshot. This test proves
                    # the fresh acquisition; separate-phase foreign tests below
                    # verify visibility after that snapshot closes.
                    checked = True
                    return
                destination = (
                    self.native_operator_destination
                    if hasattr(self, "native_operator_destination")
                    else self.destination
                )
                corrupt_source_participants_from_process(
                    self,
                    provider,
                    dialect=self.dialect,
                    destination=destination,
                    relation_id=source.relation_id,
                )
                with self.assertRaises((RemoteSourcePersistenceError, TransactionScopeError)):
                    session.remote_sources.get(source.source_brane_id)
                checked = True
        except TransactionScopeError:
            # A native owner may also reject its closing witness after the
            # deliberately concurrent commit, after the read already refused.
            if not checked:
                raise

    def test_local_graph_change_invalidates_prompt_source_provenance(self):
        self.corrupt_retained_source_graph(external=False)

    def test_foreign_process_graph_change_invalidates_prompt_source_provenance(self):
        self.corrupt_retained_source_graph(external=True)

    def test_foreign_process_source_head_change_refuses_retained_source(self):
        self.corrupt_retained_source_graph(external=True, projection=True)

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
        fixture = self

        class EarlyCommit:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    events = storage.remote_sources._events
                    append = events.append

                    def lose_acknowledgement(**values):
                        result = append(**values)
                        if values["event_type"] == REMOTE_SOURCE_EVENTS[0]:
                            # Fault injection uses the owner's exact native
                            # commit primitive, including SQLite's authorizer
                            # permit and SQL Server's explicit transaction.
                            if fixture.dialect == "sqlite":
                                storage.transactions._execute_owned_transaction("COMMIT")
                            elif fixture.dialect == "postgresql":
                                fixture.execute_fixture(storage, "COMMIT")
                            elif fixture.dialect == "sqlserver":
                                fixture.execute_fixture(storage, "COMMIT TRANSACTION")
                            else:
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
            self.execute_fixture(storage, "DELETE FROM agent_tool_remote_sources")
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
        with provider.session() as first, provider.session(readonly=True) as second:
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
            self.execute_fixture(storage, "UPDATE agent_tool_remote_sources SET revision=999")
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
    dialect = "postgresql"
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


class NativeRemoteSourceFixture:
    def setUp(self):
        prepare_native_selected_store(self)
        self.initialize()


class MySQLRemoteSourceTests(
    NativeRemoteSourceFixture, SelectedRemoteSourceContract, MySQLRestoreFixture
):
    fixture_type = MySQLRestoreFixture
    dialect = "mysql"


class OracleRemoteSourceTests(
    NativeRemoteSourceFixture, SelectedRemoteSourceContract, OracleRestoreFixture
):
    fixture_type = OracleRestoreFixture
    dialect = "oracle"


class SQLServerRemoteSourceTests(
    NativeRemoteSourceFixture, SelectedRemoteSourceContract, SQLServerRestoreFixture
):
    fixture_type = SQLServerRestoreFixture
    dialect = "sqlserver"
