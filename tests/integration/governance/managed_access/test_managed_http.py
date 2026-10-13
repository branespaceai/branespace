"""Three private principals through the closed HTTP app and real SQLite stores.

The issuer here is the protocol fault fixture. Actual Better Auth interoperation
is exercised separately; these tests do not claim production TLS deployment.
"""

from __future__ import annotations

import os
import secrets
import tempfile
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import (
    initialize_selected_core,
    select_core_storage,
)
from branespace.app.server.application.managed import ManagedConversationApplication
from branespace.app.services.governance.identity.local import initialize_local_identity
from branespace.app.services.governance.identity.managed import run_managed_identity_command
from branespace.app.services.governance.managed_access.access_token import (
    ManagedAccessTokenVerifier,
)
from branespace.app.services.governance.managed_access.config import OidcClientConfiguration
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.runtime.namespace import SQLiteManagedNamespace
from branespace.kernel.domain.governance.managed_identity import ExternalIdentityKey
from branespace.surfaces.http.application.managed import create_managed_asgi_app
from branespace.surfaces.http.features.governance.managed_access.contracts import (
    MANAGED_CONVERSATION_CONTRACT,
)

from .issuer_fixture import ProtocolIssuer

PREFIX = "/api/managed/v1"


class ManagedHttpTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "service"
        initialize_selected_core(self.home)
        self.operator = initialize_local_identity(self.home)
        self.prepare_storage()
        self.issuer = ProtocolIssuer()
        self.addCleanup(self.issuer.close)
        self.configuration = OidcClientConfiguration(
            context_id="company",
            issuer=self.issuer.url,
            discovery_url=self.issuer.url + "/.well-known/openid-configuration",
            client_id=self.issuer.client_id,
            redirect_uri="http://127.0.0.1:31337/callback",
            signing_algorithm="ES256",
            resource=self.issuer.resource,
            allow_insecure_loopback=True,
        )
        self.memberships = {
            name: self.command("provision", name) for name in ("alice", "bob", "captain")
        }
        self.mount(self.namespace.start_service())

    def prepare_storage(self):
        self.provider = SQLiteConversationStorageProvider(database_path(self.home))
        self.operator_provider = self.provider
        self.namespace = SQLiteManagedNamespace(
            database_path(self.home),
            expected_store_id=select_core_storage(self.home).binding.store_id,
        )
        self.namespace.provision()

    def command(self, action, subject, revision=None):
        return run_managed_identity_command(
            provider=self.operator_provider,
            key=ExternalIdentityKey("company", self.issuer.url, subject),
            action=action,
            actor_id=self.operator.principal_id,
            command_origin="local.cli",
            expected_revision=revision,
        )

    def mount(self, handle):
        self.handle = handle
        self.addCleanup(handle.close)
        self.application = ManagedConversationApplication(
            storage=self.provider,
            namespace=handle,
            authentication=ManagedAccessTokenVerifier(self.configuration),
        )
        self.app = create_managed_asgi_app(
            endpoint=self.application,
            public_origin="http://127.0.0.1",
            allow_insecure_loopback=True,
        )
        self.client = TestClient(self.app, base_url="http://127.0.0.1")
        self.addCleanup(self.client.close)

    def headers(self, subject, **claims):
        return {
            "Authorization": "Bearer "
            + self.issuer.access_token(changes={"sub": subject, **claims}),
            "Branespace-Contract": MANAGED_CONVERSATION_CONTRACT,
            "Branespace-Store": self.handle.stamp.store_id,
            "Branespace-History": self.handle.stamp.history_id,
        }

    def create(self, subject, key="same-three-user-key"):
        return self.client.post(
            PREFIX + "/conversations",
            headers={**self.headers(subject), "Idempotency-Key": key},
            json={},
        )

    def test_three_users_private_ids_lists_and_receipts_survive_restart(self):
        owned = {}
        for subject in self.memberships:
            response = self.create(subject)
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            owned[subject] = response.json()["conversation"]["conversation_id"]
        self.assertEqual(len(set(owned.values())), 3)
        self.handle.close()
        self.mount(self.namespace.start_service())
        for subject, conversation_id in owned.items():
            duplicate = self.create(subject)
            self.assertEqual(duplicate.status_code, 200, duplicate.text)
            self.assertTrue(duplicate.json()["duplicate"])
            self.assertEqual(duplicate.json()["conversation"]["conversation_id"], conversation_id)
            listed = self.client.get(PREFIX + "/conversations", headers=self.headers(subject))
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(
                [row["conversation_id"] for row in listed.json()["conversations"]],
                [conversation_id],
            )
            for other, target in owned.items():
                response = self.client.get(
                    PREFIX + "/conversations/" + target, headers=self.headers(subject)
                )
                self.assertEqual(response.status_code, 200 if subject == other else 404)

    def test_deployment_is_public_bounded_and_requires_current_ready_namespace(self):
        response = self.client.get(PREFIX + "/deployment")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "store_id": self.handle.stamp.store_id,
                "history_id": self.handle.stamp.history_id,
                "supported_contracts": [MANAGED_CONVERSATION_CONTRACT],
            },
        )
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        profile = self.client.get(PREFIX + "/profile", headers=self.headers("alice"))
        self.assertEqual(profile.status_code, 200, profile.text)
        self.assertEqual(profile.json()["store_id"], self.handle.stamp.store_id)
        self.assertEqual(profile.json()["history_id"], self.handle.stamp.history_id)
        self.namespace.drain()
        response = self.client.get(PREFIX + "/deployment")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "unavailable"})

    def test_exact_target_precedes_membership_reads_and_mutations(self):
        target = self.create("alice").json()["conversation"]["conversation_id"]
        for header in ("Branespace-Store", "Branespace-History"):
            headers = {**self.headers("alice"), header: str(uuid4())}
            with patch(
                "branespace.app.services.governance.managed_access.admission.require_active_membership",
                side_effect=AssertionError("Membership must follow target validation."),
            ):
                for path in ("/profile", "/conversations", "/conversations/" + target):
                    response = self.client.get(PREFIX + path, headers=headers)
                    self.assertEqual(response.status_code, 409, response.text)
                    self.assertEqual(response.json(), {"detail": "workspace_changed"})
                response = self.client.post(
                    PREFIX + "/conversations",
                    headers={**headers, "Idempotency-Key": "wrong-target"},
                    json={},
                )
                self.assertEqual(response.status_code, 409, response.text)
            del headers[header]
            self.assertEqual(self.client.get(PREFIX + "/profile", headers=headers).status_code, 409)
        listed = self.client.get(PREFIX + "/conversations", headers=self.headers("alice"))
        self.assertEqual(len(listed.json()["conversations"]), 1)

    def test_duplicate_or_noncanonical_target_headers_fail_closed(self):
        headers = list(self.headers("alice").items())
        headers.append(("Branespace-Store", self.handle.stamp.store_id))
        self.assertEqual(self.client.get(PREFIX + "/profile", headers=headers).status_code, 409)
        for value in ("not-a-uuid", self.handle.stamp.history_id.upper()):
            response = self.client.get(
                PREFIX + "/profile",
                headers={
                    **self.headers("alice"),
                    "Branespace-History": value,
                },
            )
            self.assertEqual(response.status_code, 409)

    def test_no_first_login_enrollment_no_ambient_admin_no_scope_selector(self):
        target = self.create("alice").json()["conversation"]["conversation_id"]
        unknown = self.client.get(PREFIX + "/profile", headers=self.headers("not-enrolled"))
        self.assertEqual(unknown.status_code, 403)
        captain = self.headers("captain", roles=["admin"], email="alice@example.test")
        captain["X-Branespace-Principal"] = self.memberships["alice"].principal_scope.principal_id
        self.assertEqual(
            self.client.get(PREFIX + "/conversations/" + target, headers=captain).status_code, 404
        )
        for query in ("?principal_id=alice", "?limit=1&limit=2", "?limit=" + "9" * 5000):
            self.assertEqual(
                self.client.get(PREFIX + "/conversations" + query, headers=captain).status_code,
                422,
            )
        response = self.client.post(
            PREFIX + "/conversations",
            headers={**captain, "Idempotency-Key": "forged-owner"},
            json={"principal_id": self.memberships["alice"].principal_scope.principal_id},
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "invalid_request"})

    def test_membership_revoke_denies_next_read_and_preserves_ownership_on_reactivation(self):
        conversation = self.create("alice").json()["conversation"]["conversation_id"]
        headers = self.headers("alice")
        self.command("revoke", "alice", 1)
        for path in ("/profile", "/conversations", "/conversations/" + conversation):
            response = self.client.get(PREFIX + path, headers=headers)
            self.assertEqual(response.status_code, 403)
        self.assertEqual(self.create("alice").status_code, 403)
        self.command("activate", "alice", 2)
        response = self.client.get(PREFIX + "/conversations/" + conversation, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)

    def test_proof_expiry_and_version_checked_before_new_authority(self):
        headers = self.headers("alice")
        with patch.object(self.application, "_clock", return_value=time.time() + 301):
            self.assertEqual(self.client.get(PREFIX + "/profile", headers=headers).status_code, 401)
        headers["Branespace-Contract"] = "unadmitted.v0"
        self.assertEqual(self.client.get(PREFIX + "/profile", headers=headers).status_code, 426)
        self.assertEqual(self.client.get(PREFIX + "/profile").status_code, 401)
        self.issuer.key_failure = True
        self.assertEqual(
            self.client.get(PREFIX + "/profile", headers=self.headers("alice")).status_code, 401
        )

    def test_drain_committed_between_early_permit_and_writer_defeats_authorization(self):
        original = self.handle.admission

        @contextmanager
        def drain_after_permit(session):
            with original(session):
                self.namespace.drain()
                yield

        with patch.object(self.handle, "admission", drain_after_permit):
            response = self.client.get(PREFIX + "/profile", headers=self.headers("alice"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "unavailable"})

    def test_surface_exposes_no_local_routes_and_sanitizes_failure(self):
        for path in (
            "/api/v1/agent-sessions",
            "/api/v1/branes",
            "/api/v1/events",
            "/api/v1/relations",
            "/openapi.json",
            "/docs",
        ):
            self.assertEqual(self.client.get(path, headers=self.headers("alice")).status_code, 404)
        with patch.object(self.application, "profile", side_effect=RuntimeError("private-marker")):
            response = self.client.get(PREFIX + "/profile", headers=self.headers("alice"))
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private-marker", response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        response = self.client.get(
            PREFIX + "/profile", headers={**self.headers("alice"), "Host": "evil.example"}
        )
        self.assertEqual(response.status_code, 400)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly configured disposable PostgreSQL",
)
class ManagedPostgreSQLHttpTests(ManagedHttpTests):
    def prepare_storage(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.agents.composition.session import (
            PostgreSQLConversationProofProvider,
        )
        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLDestination,
            open_connection,
        )
        from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof
        from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace

        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        operator = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=settings["POSTGRES_DB"],
            user=settings["POSTGRES_USER"],
            namespace="http_proof_" + uuid4().hex,
            password=lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        role = "http_runtime_" + uuid4().hex
        credential = secrets.token_urlsafe(32)
        runtime = replace(operator, user=role, password=lambda: credential)
        store_id = initialize_conversation_proof(operator)
        self.operator_provider = PostgreSQLConversationProofProvider(operator, store_id)
        self.namespace = PostgreSQLManagedNamespace(operator, runtime, expected_store_id=store_id)
        self.namespace.provision()
        with open_connection(operator) as connection:
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(credential)
                )
            )
            connection.execute(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(operator.namespace), sql.Identifier(role)
                )
            )
            connection.execute(
                sql.SQL(
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {} TO {}"
                ).format(sql.Identifier(operator.namespace), sql.Identifier(role))
            )
            for table in (
                "managed_namespace_history",
                "managed_migration_steps",
                "core_storage_identity",
                "core_schema_migrations",
                "core_storage_history_receipts",
                "core_history_deletion_exclusions",
            ):
                connection.execute(
                    sql.SQL("REVOKE INSERT, UPDATE, DELETE ON {} FROM {}").format(
                        sql.Identifier(table), sql.Identifier(role)
                    )
                )

        def cleanup():
            with open_connection(operator, namespace_required=False) as connection:
                connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(operator.namespace))
                )
                connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))

        self.addCleanup(cleanup)
        self.provider = PostgreSQLConversationProofProvider(runtime, store_id)


if __name__ == "__main__":
    unittest.main()
