from __future__ import annotations

import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.app.services.governance.identity.local import (
    initialize_local_identity,
    initialize_local_identity_in_session,
    read_local_identity,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.identity import (
    LOCAL_IDENTITY_EVENT_TYPE,
    LOCAL_OPERATOR_BINDING,
    PRINCIPAL_BRANE_TYPE,
    PRIVATE_SPACE_BRANE_TYPE,
    PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
    LocalIdentityUnavailable,
)
from branespace.kernel.domain.substrate.storage import (
    CORE_STORE_BRANE_TYPE,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.support.substrate.cli import LocalCliTestCase

_AUTHORITY = "disposable-local-identity-test-authority"
_AUTH_HEADERS = {"Authorization": f"Bearer {_AUTHORITY}"}


def _initialize_fixture_identity(home):
    provider = SQLiteConversationStorageProvider(database_path(home))
    with provider.session() as session, session.transaction() as scope:
        return initialize_local_identity_in_session(session, scope=scope)


def _initialize_fixture_core(home):
    # Production initializes the selected namespace before opening an ordinary
    # session to create its local principal. Schema alone is not admission.
    identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
    SQLiteCoreStorageBootstrap(database_path(home)).initialize(identity)


class LocalIdentityIntegrationTests(LocalCliTestCase):
    def test_cli_bootstrap_is_offline_atomic_and_restart_stable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "personal"
            with patch("socket.socket.connect", side_effect=AssertionError("unexpected network")):
                self.assertEqual(self.run_cli(["init", "--home", str(home)])[0], 0)
                identity = read_local_identity(home)
                self.assertIsNotNone(identity)
                self.assertEqual(str(UUID(identity.principal_id)), identity.principal_id)
                self.assertNotEqual(identity.principal_id, identity.private_space_id)
                self.assertNotEqual(identity.principal_id, LOCAL_OPERATOR_BINDING)
                with closing(connect_database(database_path(home))) as connection:
                    events = SQLiteEventStore(connection).list_events()
                    self.assertEqual(len(events), 6)
                    self.assertEqual(events[-1].event_type, LOCAL_IDENTITY_EVENT_TYPE)
                    self.assertEqual(dict(events[-1].payload), identity.event_payload())
                    self.assertEqual(
                        {row[0] for row in connection.execute("SELECT brane_type FROM branes")},
                        {CORE_STORE_BRANE_TYPE, PRINCIPAL_BRANE_TYPE, PRIVATE_SPACE_BRANE_TYPE},
                    )
                    self.assertEqual(
                        connection.execute("SELECT relation_type FROM relations").fetchone()[0],
                        PRIVATE_SPACE_OWNERSHIP_RELATION_TYPE,
                    )
                self.assertEqual(self.run_cli(["init", "--home", str(home)])[0], 0)
                self.assertEqual(self.run_cli(["dev", "--home", str(home)])[0], 0)
                self.assertEqual(read_local_identity(home), identity)
                with closing(connect_database(database_path(home))) as connection:
                    self.assertEqual(SQLiteEventStore(connection).list_events(), events)
                other = Path(directory) / "other-personal"
                self.assertEqual(self.run_cli(["init", "--home", str(other)])[0], 0)
                self.assertNotEqual(read_local_identity(other).principal_id, identity.principal_id)

    def test_http_read_requires_authority_and_does_not_select_or_regenerate_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "personal"
            self.assertEqual(self.run_cli(["init", "--home", str(home)])[0], 0)
            identity = read_local_identity(home)
            with (
                patch("socket.socket.connect", side_effect=AssertionError("unexpected network")),
                patch(
                    "branespace.app.server.application.main._generate_http_command_authority_secret",
                    return_value=_AUTHORITY,
                ),
            ):
                for _restart in range(2):
                    client = TestClient(create_server_app(app_home=home, plugin_source_roots=()))
                    response = client.get("/api/v1/identity/local")
                    self.assertEqual(response.status_code, 401)
                    response = client.get("/api/v1/identity/local", headers=_AUTH_HEADERS)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    self.assertEqual(
                        response.json(),
                        {
                            "principal_id": identity.principal_id,
                            "private_space_id": identity.private_space_id,
                        },
                    )
                    self.assertEqual(
                        client.get(
                            "/api/v1/identity/local?principal_id=another-person",
                            headers=_AUTH_HEADERS,
                        ).status_code,
                        422,
                    )
                with closing(connect_database(database_path(home))) as connection:
                    connection.execute("DELETE FROM local_identity_bindings")
                response = client.get("/api/v1/identity/local", headers=_AUTH_HEADERS)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.headers["cache-control"], "no-store")
                with self.assertRaises(LocalIdentityUnavailable):
                    initialize_local_identity(home)

    def test_concurrent_bootstrap_commits_exactly_one_graph(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / "personal")
            _initialize_fixture_core(home)
            barrier = Barrier(4)

            def initialize(_):
                barrier.wait(timeout=5)
                return _initialize_fixture_identity(home)

            with ThreadPoolExecutor(max_workers=4) as pool:
                identities = tuple(pool.map(initialize, range(4)))
            self.assertEqual(len(set(identities)), 1)
            with closing(connect_database(database_path(home))) as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM branes").fetchone()[0], 3)
                self.assertEqual(connection.execute("SELECT count(*) FROM events").fetchone()[0], 6)
                self.assertEqual(
                    connection.execute("SELECT count(*) FROM relations").fetchone()[0], 1
                )

    def test_projection_failure_rolls_back_facts_and_retry_remains_possible(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / "personal")
            _initialize_fixture_core(home)
            with closing(connect_database(database_path(home))) as connection:
                baseline = {
                    table: tuple(tuple(row) for row in connection.execute(f"SELECT * FROM {table}"))
                    for table in ("branes", "relations", "events", "local_identity_bindings")
                }
                connection.execute("""
                    CREATE TRIGGER test_identity_failure BEFORE INSERT ON local_identity_bindings
                    BEGIN SELECT RAISE(ABORT, 'disposable projection failure'); END
                """)
            with self.assertRaises(ConversationStorageError):
                _initialize_fixture_identity(home)
            with closing(connect_database(database_path(home))) as connection:
                for table, expected in baseline.items():
                    self.assertEqual(
                        tuple(tuple(row) for row in connection.execute(f"SELECT * FROM {table}")),
                        expected,
                    )
                connection.execute("DROP TRIGGER test_identity_failure")
            _initialize_fixture_identity(home)
            with (
                SQLiteConversationStorageProvider(database_path(home)).session(
                    readonly=True
                ) as session,
                session.read_snapshot(),
            ):
                self.assertIsNotNone(session.local_identity.read())

    def test_http_inspection_never_initializes_a_schema_only_home(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / "personal")
            initialize_database(home)
            with (
                patch(
                    "branespace.app.server.application.main._generate_http_command_authority_secret",
                    return_value=_AUTHORITY,
                ),
                self.assertRaises(CoreStorageUnavailable),
            ):
                create_server_app(app_home=home, plugin_source_roots=())
            with self.assertRaises(LocalIdentityUnavailable):
                read_local_identity(home)
            with (
                self.assertRaises(ConversationStorageError),
                SQLiteConversationStorageProvider(database_path(home)).session(),
            ):
                self.fail("Schema-only storage must not expose an ordinary session.")

    def test_changed_graph_provenance_cannot_rebind_local_principal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "personal"
            self.assertEqual(self.run_cli(["init", "--home", str(home)])[0], 0)
            identity = read_local_identity(home)
            with (
                patch(
                    "branespace.app.server.application.main._generate_http_command_authority_secret",
                    return_value=_AUTHORITY,
                ),
                TestClient(create_server_app(app_home=home, plugin_source_roots=())) as client,
            ):
                with closing(connect_database(database_path(home))) as connection:
                    connection.execute(
                        "UPDATE branes SET source_event_id = ? WHERE id = ?",
                        (identity.source_event_id, identity.principal_id),
                    )
                with self.assertRaises(LocalIdentityUnavailable):
                    read_local_identity(home)
                with self.assertRaises(LocalIdentityUnavailable):
                    initialize_local_identity(home)
                response = client.get("/api/v1/identity/local", headers=_AUTH_HEADERS)
            self.assertEqual(response.status_code, 503)
            self.assertNotIn(identity.principal_id, response.text)
            with self.assertRaises(LocalIdentityUnavailable):
                create_server_app(app_home=home, plugin_source_roots=())
