"""Real HTTP secret commands with independent vault and selected Core persistence."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Barrier, local
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.governance.secrets.composition import AppSecretCommand
from branespace.app.services.governance.connections import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.governance.local_access.command_idempotency import (
    read_command_idempotency,
)
from branespace.app.services.governance.secrets import SecretCommandError, store_secret
from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyScope
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretVaultError,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.agents.function_tool_preparation.storage.fixture import drop_native_namespace
from tests.integration.substrate.persistence import test_conversation_storage as persistence
from tests.integration.substrate.persistence import test_runtime_storage as runtime
from tests.support.connections.fixtures import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.secrets.recording_vault import RecordingReadWriteVault

AUTHORIZATION = {"Authorization": "Bearer synthetic-local-authority"}
SECRET_REF = "os:secret-contract.synthetic"


class ObservedStorage:
    def __init__(self, provider):
        self.provider = provider
        self.active = local()
        self.fail_append = False
        self.lose_close = False
        self.reject_history = False

    @contextmanager
    def session(self, *, readonly=False):
        recorded = False
        with self.provider.session(readonly=readonly) as session:
            append = session.events.append
            require_current = session.history.require_current

            def observe(**kwargs):
                nonlocal recorded
                if kwargs.get("source") == "kernel.secrets":
                    if self.fail_append:
                        raise RuntimeError("private fault sentinel")
                    recorded = True
                return append(**kwargs)

            def admit(*args, **kwargs):
                if self.reject_history:
                    raise CoreStorageUnavailable("private history sentinel")
                return require_current(*args, **kwargs)

            self.active.count = getattr(self.active, "count", 0) + 1
            try:
                with (
                    patch.object(session.events, "append", side_effect=observe),
                    patch.object(session.history, "require_current", side_effect=admit),
                ):
                    yield session
            finally:
                self.active.count -= 1
        if recorded and self.lose_close:
            raise ConversationStorageError("private acknowledgement sentinel")


class ObservedVault(RecordingReadWriteVault):
    def __init__(self, storage):
        super().__init__()
        self.storage = storage
        self.after_write = None
        self.after_presence = None
        self.before_write = None

    def outside_database(self):
        if getattr(self.storage.active, "count", 0):
            raise AssertionError("vault operation entered with an open database session")

    def has_secret(self, ref):
        self.outside_database()
        present = super().has_secret(ref)
        if self.after_presence is not None:
            self.after_presence()
        return present

    def store_secret(self, ref, value):
        self.outside_database()
        if self.before_write is not None:
            self.before_write()
        super().store_secret(ref, value)
        if self.after_write is not None:
            self.after_write()

    def update_secret(self, ref, value):
        self.outside_database()
        if self.before_write is not None:
            self.before_write()
        super().update_secret(ref, value)
        if self.after_write is not None:
            self.after_write()

    def delete_secret(self, ref):
        self.outside_database()
        if self.before_write is not None:
            self.before_write()
        super().delete_secret(ref)
        if self.after_write is not None:
            self.after_write()


class SelectedSecretHttpContract:
    activate = runtime.RuntimeStorageContract.activate

    def arrange(self):
        self.assertTrue(self.activate(OPENAI_PLUGIN_ID, PLUGIN_SOURCE_ROOTS).activated)
        self.observed = ObservedStorage(self.provider)
        self.vault = ObservedVault(self.observed)
        self.command = AppSecretCommand(
            app_home=self.home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            storage_provider=self.observed,
            vault=self.vault,
        )
        self.services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            local_http_command_authority_verifier=FakeAuthorityVerifier(allowed=True),
            secret_command=self.command,
        )
        self.client = TestClient(create_asgi_app(services=self.services))
        self.addCleanup(self.client.close)

    def secret(self, operation, *, value="synthetic-private-value", key=None):
        body = {"secret_ref": SECRET_REF}
        if operation != "delete":
            body["secret_value"] = value
        return self.client.post(
            f"/api/v1/secrets/{operation}",
            headers=AUTHORIZATION | {"Idempotency-Key": key or operation},
            json=body,
        )

    def credential(self, value="synthetic-private-value", key="credential", client=None):
        return (self.client if client is None else client).put(
            "/api/v1/connections/default-credential",
            headers=AUTHORIZATION | {"Idempotency-Key": key},
            json={
                "connection_type_id": OPENAI_CONNECTION_TYPE_ID,
                "requirement_name": "api_key",
                "secret_value": value,
            },
        )

    def events(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return tuple(e for e in session.events.list_events() if e.source == "kernel.secrets")

    def test_explicit_store_update_delete_use_supplied_vault_and_metadata_store(self):
        for operation in ("store", "update", "delete"):
            response = self.secret(operation)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["result_state"], "completed")
            self.assertNotIn("synthetic-private-value", response.text)
        self.assertEqual(len(self.vault.store_calls), 1)
        self.assertEqual(len(self.vault.update_calls), 1)
        self.assertEqual(len(self.vault.delete_calls), 1)
        events = self.events()
        self.assertEqual(len(events), 3)
        self.assertNotIn("synthetic-private-value", repr(events))
        for operation in ("store", "update", "delete"):
            replay = self.secret(operation, value="different-private-value")
            self.assertEqual(replay.json()["result_state"], "duplicate_completed")
        self.assertEqual(len(self.events()), 3)
        self.assertEqual(len(self.vault.store_calls), 1)

    def test_default_credential_create_rotate_status_and_replay(self):
        for key, expected in (("create", "created"), ("rotate", "rotated")):
            response = self.credential(key=key)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["operation"], expected)
            self.assertTrue(response.json()["configured"])
            for private in ("synthetic-private-value", "os:", "conn_"):
                self.assertNotIn(private, response.text)
            replay = self.credential(value="different-private-value", key=key)
            self.assertEqual(replay.status_code, 503, replay.text)
            self.assertEqual(replay.json()["result_state"], "outcome_unknown")
        status = self.client.get(
            "/api/v1/connections/default-credential-status",
            headers=AUTHORIZATION,
            params={"connection_type_id": OPENAI_CONNECTION_TYPE_ID, "requirement_name": "api_key"},
        )
        self.assertEqual(status.status_code, 200, status.text)
        self.assertTrue(status.json()["configured"])
        self.assertEqual(len(self.vault.store_calls), 1)
        self.assertEqual(len(self.vault.update_calls), 1)
        self.assertEqual(len(self.events()), 2)

    def receipt(self, command, key):
        return read_command_idempotency(
            storage_provider=self.reopen(),
            scope=CommandIdempotencyScope(
                command_name=command, command_origin="local.http", authority_scope="local-node:test"
            ),
            idempotency_key=key,
        )

    def test_metadata_failure_after_vault_write_stays_unknown_without_replay(self):
        self.observed.fail_append = True
        result = self.secret("store")
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(result.json()["result_state"], "outcome_unknown")
        self.assertNotIn("private fault sentinel", result.text)
        self.assertEqual(self.events(), ())
        self.observed.fail_append = False
        retry = self.secret("store", value="different-private-value")
        self.assertEqual(retry.json()["result_state"], "duplicate_in_progress")
        self.assertEqual(len(self.vault.store_calls), 1)
        self.assertEqual(self.receipt("kernel.secrets.store", "store").state.value, "in_progress")

    def test_lost_metadata_close_preserves_committed_event_and_no_retry(self):
        self.observed.lose_close = True
        result = self.secret("store")
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(result.json()["result_state"], "outcome_unknown")
        self.assertNotIn("private acknowledgement sentinel", result.text)
        self.assertEqual(len(self.events()), 1)
        self.observed.lose_close = False
        retry = self.secret("store")
        self.assertEqual(retry.json()["result_state"], "duplicate_in_progress")
        self.assertEqual(len(self.vault.store_calls), 1)

    def test_vault_failure_after_mutation_never_becomes_known_failure(self):
        def uncertain():
            raise SecretVaultError("private vault sentinel")

        self.vault.after_write = uncertain
        result = self.secret("store")
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(result.json()["result_state"], "outcome_unknown")
        self.assertNotIn("private vault sentinel", result.text)
        self.vault.after_write = None
        self.assertEqual(self.secret("store").json()["result_state"], "duplicate_in_progress")
        self.assertEqual(len(self.vault.store_calls), 1)
        self.assertEqual(self.events(), ())

    def test_proven_vault_precondition_failure_has_no_effect(self):
        def unavailable():
            raise SecretBackendPreconditionUnavailable("private backend sentinel")

        self.vault.before_write = unavailable
        result = self.secret("store")
        self.assertEqual(result.status_code, 503, result.text)
        self.assertNotIn("private backend sentinel", result.text)
        self.assertEqual(self.vault.store_calls, [])
        self.assertEqual(self.events(), ())
        self.assertEqual(self.receipt("kernel.secrets.store", "store").state.value, "failed")

    def test_history_rejection_before_and_after_effect_cannot_publish_metadata(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        with self.assertRaises(SecretCommandError):
            store_secret(
                home=self.home,
                storage_provider=self.observed,
                expected_history=foreign,
                vault=self.vault,
                secret_ref=SECRET_REF,
                secret_value="synthetic-private-value",
                command_origin="local.http",
            )
        self.assertEqual(self.vault.store_calls, [])
        self.vault.after_write = lambda: setattr(self.observed, "reject_history", True)
        result = self.secret("store")
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(result.json()["result_state"], "outcome_unknown")
        self.assertEqual(self.events(), ())
        self.observed.reject_history = False
        self.assertEqual(self.secret("store").json()["result_state"], "duplicate_in_progress")
        self.assertEqual(len(self.vault.store_calls), 1)

    def alternate_default(self):
        record = create_connection(
            home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            display_name="Concurrent alternate",
            settings={},
            secret_refs={"api_key": "env:SYNTHETIC_ALTERNATE"},
            command_origin="local.cli",
        )
        set_global_default_connection(
            home=self.home,
            storage_provider=self.provider,
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            connection_id=record.connection_id,
            command_origin="local.cli",
        )

    def test_default_change_during_presence_check_stops_before_rotation(self):
        self.assertEqual(self.credential().status_code, 200)
        self.vault.after_presence = self.alternate_default
        result = self.credential(key="rotate")
        self.vault.after_presence = None
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(self.vault.update_calls, [])
        self.assertEqual(len(self.vault.store_calls), 1)

    def test_default_change_after_rotation_withholds_success_and_never_redirects_retry(self):
        self.assertEqual(self.credential().status_code, 200)
        self.vault.after_write = self.alternate_default
        result = self.credential(key="rotate")
        self.vault.after_write = None
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(result.json()["result_state"], "outcome_unknown")
        self.assertIsNone(result.json()["configured"])
        retry = self.credential(value="different-private-value", key="rotate")
        self.assertEqual(retry.json()["result_state"], "outcome_unknown")
        self.assertEqual(len(self.vault.update_calls), 1)
        self.assertEqual(len(self.events()), 2)

    def test_concurrent_first_credentials_do_not_replace_another_new_default(self):
        barrier = Barrier(2)

        def entered():
            barrier.wait(timeout=5)
            self.vault.after_write = None

        self.vault.after_write = entered

        def configure(i):
            with TestClient(create_asgi_app(services=self.services)) as client:
                return self.credential(key=f"create-{i}", client=client)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(configure, range(2)))
        self.assertEqual(
            sorted(r.status_code for r in responses), [200, 503], [r.text for r in responses]
        )
        self.assertEqual(
            sorted(r.json()["result_state"] for r in responses), ["completed", "outcome_unknown"]
        )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            records = session.connections.list_records()
            default = session.connections.get_global_default(OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(len(records), 1)
        self.assertEqual(default.connection_id, records[0].connection_id)
        self.assertEqual(len(self.vault._values), 1)
        self.assertEqual(len(self.vault.delete_calls), 1)
        self.assertEqual(len(self.events()), 1)


class SQLiteSelectedSecretHttpTests(SelectedSecretHttpContract, unittest.TestCase):
    def setUp(self):
        runtime.SQLiteRuntimeStorageTests.setUp(self)
        self.arrange()

    reopen = persistence.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSelectedSecretHttpTests(SelectedSecretHttpContract, unittest.TestCase):
    def setUp(self):
        persistence.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(drop_native_namespace, self.destination)
        self.arrange()

    reopen = persistence.PostgreSQLConversationStorageTests.reopen
