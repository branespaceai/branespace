"""Local and managed artifact HTTP authority over the shared material graph."""

from __future__ import annotations

import asyncio
import http.client
import json
import os
import socket
import ssl
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.application.managed_artifacts import ManagedArtifactApplication
from branespace.app.server.features.artifacts.composition import AppArtifactImportEndpoint
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.governance.managed_access import MANAGED_ARTIFACT_CONTRACT
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.managed import create_managed_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.artifacts.contracts import (
    ArtifactImportProjection,
    ArtifactImportRecordProjection,
)
from branespace.surfaces.http.features.artifacts.routes import (
    ARTIFACT_IMPORT_CONTENT_TYPE,
    MAX_ARTIFACT_CONTENT_BYTES,
)
from tests.integration.governance.managed_access import test_managed_http as base
from tests.support.http.fakes import StaticStatusService
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT
from tests.support.plugins.lifecycle import initialized_home

PATH = "/api/v1/artifact-imports"
AUTHORIZATION = "Bearer artifact-test"


class HttpArtifactImportTests(unittest.TestCase):
    def test_completion_failure_reports_only_safe_evidence_and_never_reimports(self):
        def fail_completion(**_kwargs):
            error = ConversationStorageError("PRIVATE_FILE_AND_AUTHORITY")
            raise CommandIdempotencyCommandError("PRIVATE_WRAPPER") from error

        with tempfile.TemporaryDirectory() as directory:
            endpoint = AppArtifactImportEndpoint(
                app_home=initialized_home(Path(directory)),
                plugin_source_roots=(Path(__file__).parents[4] / "plugins",),
            )
            client = self._client(endpoint)
            body = _envelope("PRIVATE_FILENAME.png", "image/png", b"PRIVATE_CONTENT")
            headers = _headers("private-import-key")
            with (
                patch(
                    "branespace.app.services.artifacts.http_commands.complete_command_idempotency",
                    side_effect=fail_completion,
                ),
                self.assertLogs("branespace.app.services.artifacts.http_commands") as captured,
            ):
                response = client.post(PATH, content=body, headers=headers)
            self.assertEqual(response.status_code, 503, response.text)
            self.assertIn("unknown", response.text)
            log = "\n".join(captured.output)
            self.assertIn("stage=completion", log)
            self.assertIn("database_errors=storage_unavailable", log)
            self.assertNotIn("PRIVATE", log + response.text)
            self.assertNotIn("private-import-key", log + response.text)
            duplicate = client.post(PATH, content=body, headers=headers)
            self.assertEqual(duplicate.json()["result_state"], "duplicate_in_progress")
            self.assertIsNone(duplicate.json()["artifact_id"])

    def test_broken_diagnostic_sink_preserves_uncertain_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            endpoint = AppArtifactImportEndpoint(
                app_home=initialized_home(Path(directory)),
                plugin_source_roots=(Path(__file__).parents[4] / "plugins",),
            )
            client = self._client(endpoint)
            body = _envelope("example.txt", "text/plain", b"exact artifact")
            headers = _headers("uncertain-completion")
            with (
                patch(
                    "branespace.app.services.artifacts.http_commands.complete_command_idempotency",
                    side_effect=CommandIdempotencyCommandError("completion unavailable"),
                ),
                patch(
                    "branespace.app.services.artifacts.http_commands._LOGGER.warning",
                    side_effect=RuntimeError("broken diagnostic sink"),
                ),
            ):
                response = client.post(PATH, content=body, headers=headers)
            self.assertEqual(response.status_code, 503, response.text)
            self.assertIn("unknown", response.text)
            duplicate = client.post(PATH, content=body, headers=headers)
            self.assertEqual(duplicate.json()["result_state"], "duplicate_in_progress")

    def test_real_import_with_lost_commit_acknowledgement_is_unknown_without_replay(self):
        original = SQLiteUnitOfWork.transaction
        committed_graphs = []

        @contextmanager
        def lost_graph_acknowledgement(owner, **options):
            before = owner._connection.execute(
                "SELECT count(*) FROM branes WHERE brane_type='core.artifact'"
            ).fetchone()[0]
            with original(owner, **options) as scope:
                yield scope
            after = owner._connection.execute(
                "SELECT count(*) FROM branes WHERE brane_type='core.artifact'"
            ).fetchone()[0]
            if after > before:
                committed_graphs.append(after - before)
                raise TransactionCommitOutcomeUnknownError("lost acknowledgement")

        with tempfile.TemporaryDirectory() as directory:
            endpoint = AppArtifactImportEndpoint(
                app_home=initialized_home(Path(directory)),
                plugin_source_roots=(Path(__file__).parents[4] / "plugins",),
            )
            client = self._client(endpoint)
            body = _envelope("example.txt", "text/plain", b"exact artifact")
            headers = _headers("uncertain-import")
            with patch.object(SQLiteUnitOfWork, "transaction", lost_graph_acknowledgement):
                response = client.post(PATH, content=body, headers=headers)
            self.assertEqual(response.status_code, 503, response.text)
            self.assertIn("unknown", response.text)
            duplicate = client.post(PATH, content=body, headers=headers)
            self.assertEqual(duplicate.json()["result_state"], "duplicate_in_progress")
            self.assertIsNone(duplicate.json()["artifact_id"])
            self.assertEqual(committed_graphs, [1])

    def test_authority_rejection_precedes_body_and_endpoint(self) -> None:
        endpoint = _Endpoint(_projection())

        response = self._client(endpoint).post(
            PATH,
            content=b"PRIVATE_INVALID_BODY",
            headers={"Content-Type": ARTIFACT_IMPORT_CONTENT_TYPE},
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("PRIVATE", response.text)
        self.assertEqual(endpoint.calls, [])

    def test_authority_denial_precedes_selected_provider_open(self):
        class ForbiddenProvider:
            def __bool__(self):
                return False

            def session(self, **_kwargs):
                raise AssertionError("provider must remain unopened")

        endpoint = AppArtifactImportEndpoint(
            app_home=Path("/absent-selected-home"),
            plugin_source_roots=(),
            storage_provider=ForbiddenProvider(),
        )
        reply = self._client(endpoint).post(
            PATH,
            content=b"invalid private body",
            headers={"Content-Type": ARTIFACT_IMPORT_CONTENT_TYPE},
        )
        self.assertEqual(reply.status_code, 401)

    def test_binary_envelope_is_bounded_parsed_and_forwarded(self) -> None:
        endpoint = _Endpoint(_projection())
        content = b"\x89PNG exact bytes"

        response = self._client(endpoint).post(
            PATH,
            content=_envelope("diagram.png", "image/png", content),
            headers=_headers("artifact-key-1"),
        )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            endpoint.calls,
            [
                {
                    "authority_scope": "test-scope",
                    "idempotency_key": "artifact-key-1",
                    "content": content,
                    "display_name": "diagram.png",
                    "media_type": "image/png",
                }
            ],
        )
        self.assertEqual(response.json()["artifact"]["artifact_id"], "artifact-1")

    def test_duplicate_metadata_unknown_fields_and_wrong_media_type_fail_closed(self) -> None:
        endpoint = _Endpoint(_projection())
        duplicate_metadata = b'{"display_name":"a","display_name":"b"}'
        duplicate = len(duplicate_metadata).to_bytes(4, "big") + duplicate_metadata
        unknown = json.dumps(
            {"display_name": "a.txt", "media_type": "text/plain", "private": True}
        ).encode()

        responses = (
            self._client(endpoint).post(
                PATH,
                content=duplicate,
                headers=_headers("artifact-key-2"),
            ),
            self._client(endpoint).post(
                PATH,
                content=len(unknown).to_bytes(4, "big") + unknown,
                headers=_headers("artifact-key-3"),
            ),
            self._client(endpoint).post(
                PATH,
                content=_envelope("a.txt", "text/plain", b"a"),
                headers={
                    **_headers("artifact-key-4"),
                    "Content-Type": "application/octet-stream",
                },
            ),
        )

        self.assertEqual([response.status_code for response in responses], [400, 422, 415])
        self.assertEqual(endpoint.calls, [])

    def _client(self, endpoint: _Endpoint) -> TestClient:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        return TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(status),
                    local_http_command_authority_verifier=_Verifier(),
                    artifact_import_endpoint=endpoint,
                )
            )
        )


class _Verifier:
    @property
    def authority_scope(self) -> str:
        return "test-scope"

    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        allowed = authorization_header == AUTHORIZATION
        return LocalHttpCommandAuthorityDecision(
            allowed=allowed,
            reason="allowed" if allowed else "denied",
            authority_scope="test-scope" if allowed else None,
        )

    def idempotency_key_collides_with_authority(self, *, idempotency_key: str) -> bool:
        return idempotency_key == AUTHORIZATION.removeprefix("Bearer ")


class _Endpoint:
    def __init__(self, projection: ArtifactImportProjection) -> None:
        self.projection = projection
        self.calls: list[dict[str, object]] = []

    def import_artifact(self, **kwargs: object) -> ArtifactImportProjection:
        self.calls.append(kwargs)
        return self.projection


def _headers(idempotency_key: str) -> dict[str, str]:
    return {
        "Authorization": AUTHORIZATION,
        "Idempotency-Key": idempotency_key,
        "Content-Type": ARTIFACT_IMPORT_CONTENT_TYPE,
    }


def _envelope(
    display_name: str,
    media_type: str,
    content: bytes,
) -> bytes:
    metadata = json.dumps(
        {"display_name": display_name, "media_type": media_type},
        separators=(",", ":"),
    ).encode()
    return len(metadata).to_bytes(4, "big") + metadata + content


def _projection() -> ArtifactImportProjection:
    artifact = ArtifactImportRecordProjection(
        artifact_id="artifact-1",
        version_id="version-1",
        content_object_id="a" * 64,
        content_size_bytes=16,
        artifact_version_relation_id="relation-1",
        version_content_relation_id="relation-2",
        display_name="diagram.png",
        media_type="image/png",
    )
    return ArtifactImportProjection(
        command_name="kernel.artifacts.import",
        command_origin="local.http",
        result_state="completed",
        result_reason="artifact import completed.",
        idempotency_state="reserved",
        idempotency_reason="idempotency key reserved.",
        idempotency_record_state="completed",
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        artifact_id=artifact.artifact_id,
        artifact=artifact,
    )


PREFIX = "/api/managed/v1"
CONTENT = b"Private synthetic material\x00\xff"


class ManagedArtifactContract:
    setUp = base.ManagedHttpTests.setUp
    command = base.ManagedHttpTests.command

    def mount(self, handle):
        base.ManagedHttpTests.mount(self, handle)
        self.client.close()
        self.objects = LocalObjectStore(root=self.home / "objects")
        self.artifacts = ManagedArtifactApplication(
            storage=self.provider,
            namespace=handle,
            authentication=self.application._authentication,
            objects=self.objects,
            plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
        )
        self.app = create_managed_asgi_app(
            endpoint=self.application,
            artifact_endpoint=self.artifacts,
            public_origin="http://127.0.0.1",
            allow_insecure_loopback=True,
        )
        self.client = TestClient(self.app, base_url="http://127.0.0.1")
        self.addCleanup(self.client.close)

    def headers(self, subject="alice", **changes):
        return {
            **base.ManagedHttpTests.headers(self, subject),
            "Branespace-Contract": MANAGED_ARTIFACT_CONTRACT,
            **changes,
        }

    @staticmethod
    def envelope(content=CONTENT, name="private.dat"):
        metadata = json.dumps(
            {"display_name": name, "media_type": "application/octet-stream"}
        ).encode()
        return len(metadata).to_bytes(4, "big") + metadata + content

    def upload(self, subject="alice", *, key=None, content=CONTENT, name="private.dat", **headers):
        return self.client.post(
            PREFIX + "/artifact-imports",
            headers=self.headers(
                subject,
                **{
                    "Content-Type": ARTIFACT_IMPORT_CONTENT_TYPE,
                    "Idempotency-Key": key or str(uuid4()),
                    **headers,
                },
            ),
            content=self.envelope(content, name),
        )

    def read(self, artifact, subject="alice", **headers):
        return self.client.get(
            PREFIX
            + f"/artifacts/{artifact['artifact_id']}/versions/{artifact['version_id']}/content",
            headers=self.headers(subject, **headers),
        )

    def inspect(self, key, subject="alice"):
        return self.client.post(
            PREFIX + f"/artifact-imports/{key}/inspect", headers=self.headers(subject)
        )

    def test_three_private_imports_exact_bytes_and_receipts_survive_restart(self):
        key = str(uuid4())
        records = {}
        for user in self.memberships:
            response = self.upload(user, key=key)
            self.assertEqual(response.status_code, 201, response.text)
            records[user] = response.json()["artifact"]
        self.assertEqual(len({record["artifact_id"] for record in records.values()}), 3)
        self.assertEqual(len({record["content_object_id"] for record in records.values()}), 1)
        self.handle.close()
        self.mount(self.namespace.start_service())
        for user, record in records.items():
            duplicate = self.upload(user, key=key)
            self.assertEqual(duplicate.json(), {"artifact": record, "duplicate": True})
            self.assertEqual(self.inspect(key, user).json()["artifact"], record)
            response = self.read(record, user)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.content, CONTENT)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(response.headers["content-type"], "application/octet-stream")
            self.assertIn("attachment", response.headers["content-disposition"])
            for other in self.memberships:
                if other != user:
                    with patch.object(
                        self.objects,
                        "inspect_metadata",
                        side_effect=AssertionError("foreign bytes"),
                    ):
                        self.assertEqual(self.read(record, other).status_code, 404)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            facts = repr(session.events.list_events())
        self.assertNotIn("Private synthetic material", facts)
        self.assertNotIn("private.dat", facts)

    def test_conflicting_retry_never_writes_objects_or_uses_another_principal_receipt(self):
        key = str(uuid4())
        self.assertEqual(self.upload(key=key).status_code, 201)
        self.assertEqual(self.inspect(key, "bob").json()["state"], "unresolved")
        with patch.object(self.objects, "put", side_effect=AssertionError("conflicting write")):
            self.assertEqual(self.upload(key=key, content=b"different").status_code, 409)
            self.assertEqual(self.upload(key=key, name="changed.dat").status_code, 409)

    def test_lost_commit_ack_is_inspected_without_new_import(self):
        key = str(uuid4())
        with self.provider.session() as session:
            manager_type = type(session.transactions)
        original = manager_type.transaction
        finished = 0

        @contextmanager
        def lose_ack(manager, *args, **kwargs):
            nonlocal finished
            with original(manager, *args, **kwargs) as scope:
                yield scope
            finished += 1
            if finished == 2:  # Pre-body admission followed by the actual import.
                raise TransactionCommitOutcomeUnknownError("Synthetic acknowledgement loss")

        with patch.object(manager_type, "transaction", lose_ack):
            response = self.upload(key=key)
        self.assertEqual(response.json(), {"detail": "outcome_unknown"})
        with patch.object(self.objects, "put", side_effect=AssertionError("inspection replay")):
            response = self.inspect(key)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"], "confirmed")
        self.assertEqual(self.read(response.json()["artifact"]).content, CONTENT)

    def test_membership_is_rechecked_after_upload_preflight_and_before_write(self):
        preflight = self.artifacts.check_upload

        def revoke(**authority):
            preflight(**authority)
            self.command("revoke", "alice", 1)

        with (
            patch.object(self.artifacts, "check_upload", side_effect=revoke),
            patch.object(self.objects, "put", side_effect=AssertionError("revoked write")),
        ):
            response = self.upload()
        self.assertEqual(response.status_code, 403, response.text)

    def test_revocation_and_stale_targets_precede_read_even_with_cache_headers(self):
        record = self.upload().json()["artifact"]
        self.assertEqual(self.read(record).content, CONTENT)
        with patch.object(
            self.objects, "inspect_metadata", side_effect=AssertionError("unadmitted bytes")
        ):
            for header in ("Branespace-Store", "Branespace-History"):
                self.assertEqual(self.read(record, **{header: str(uuid4())}).status_code, 409)
            self.assertEqual(
                self.read(record, **{"Branespace-Contract": "obsolete.v0"}).status_code, 426
            )
            self.command("revoke", "alice", 1)
            response = self.read(record, **{"If-None-Match": "*"})
            self.assertEqual(response.status_code, 403, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_authentication_precedes_body_and_range_or_unknown_fields_are_closed(self):
        with patch(
            "branespace.surfaces.http.features.governance.managed_access.artifact_routes.parse_artifact_import_envelope",
            side_effect=AssertionError("unauthenticated body"),
        ):
            self.assertEqual(self.upload(Authorization="Bearer invalid").status_code, 401)
        record = self.upload().json()["artifact"]
        self.assertEqual(self.read(record, Range="bytes=0-1").status_code, 422)
        self.assertEqual(self.upload(**{"Content-Encoding": "gzip"}).status_code, 415)
        self.assertEqual(self.upload(name="../private").status_code, 422)

    def test_missing_or_oversized_content_and_forged_graph_never_release_bytes(self):
        record = self.upload().json()["artifact"]
        inspect = self.objects.inspect_metadata
        with (
            patch.object(
                self.objects,
                "inspect_metadata",
                side_effect=lambda value: replace(
                    inspect(value),
                    size_bytes=MAX_ARTIFACT_CONTENT_BYTES + 1,
                ),
            ),
            patch.object(self.objects, "get_bounded", side_effect=AssertionError("oversized read")),
        ):
            self.assertEqual(self.read(record).status_code, 503)
        with self.provider.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE relations SET weight = 2 WHERE relation_type = 'core.artifact.has_content_object'"
            )
        with patch.object(
            self.objects, "inspect_metadata", side_effect=AssertionError("forged graph")
        ):
            self.assertEqual(self.read(record).status_code, 503)

    def test_draining_namespace_blocks_import_and_current_artifact_retrieval(self):
        record = self.upload().json()["artifact"]
        self.namespace.drain()
        with (
            patch.object(self.objects, "put", side_effect=AssertionError("drained write")),
            patch.object(
                self.objects, "inspect_metadata", side_effect=AssertionError("drained read")
            ),
        ):
            self.assertEqual(self.upload().status_code, 503)
            self.assertEqual(self.read(record).status_code, 503)

    def test_simultaneous_same_key_creates_one_artifact(self):
        key = str(uuid4())
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.upload, key=key)
            second = pool.submit(self.upload, key=key)
            results = [first.result(timeout=15), second.result(timeout=15)]
        self.assertEqual(sorted(result.status_code for result in results), [200, 201])
        self.assertEqual(results[0].json()["artifact"], results[1].json()["artifact"])

    def test_native_size_limit_and_missing_bytes(self):
        from branespace.kernel.domain.substrate.objects import ObjectId

        content = b"x" * MAX_ARTIFACT_CONTENT_BYTES
        response = self.upload(content=content)
        self.assertEqual(response.status_code, 201, response.text)
        record = response.json()["artifact"]
        self.assertEqual(self.read(record).content, content)
        self.assertEqual(self.upload(content=content + b"x").status_code, 413)
        self.objects.delete(ObjectId(record["content_object_id"]))
        self.assertEqual(self.read(record).status_code, 503)

    def test_failed_graph_keeps_no_import_receipt_or_canonical_artifact(self):
        key = str(uuid4())
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            before = session.events.list_events()
        with patch(
            "branespace.app.services.artifacts.private.record_resource_ownership",
            side_effect=RuntimeError("Synthetic graph rollback after object publication"),
        ):
            self.assertEqual(self.upload(key=key).status_code, 503)
        self.assertEqual(self.inspect(key).json()["state"], "unresolved")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), before)
        # An explicit later import is permitted; there was no committed graph.
        self.assertEqual(self.upload(key=key).status_code, 201)

    def test_wrong_version_and_missing_vocabulary_cannot_publish_or_read_other_bytes(self):
        owned = self.upload().json()["artifact"]
        foreign = self.upload("bob").json()["artifact"]
        with patch.object(
            self.objects, "inspect_metadata", side_effect=AssertionError("foreign version")
        ):
            self.assertEqual(
                self.read({**owned, "version_id": foreign["version_id"]}).status_code, 503
            )
        self.artifacts._roots = ()
        with patch.object(self.objects, "put", side_effect=AssertionError("undeclared import")):
            self.assertEqual(self.upload().status_code, 503)
        self.assertEqual(self.read(owned).content, CONTENT)

    def test_real_https_upload_inspect_and_private_download(self):
        from branespace.app.server.application.managed_transport import build_managed_https_server
        from tests.integration.governance.managed_access.test_native_tls import _certificate

        certificate, key_file = _certificate(self.home)
        listener = self.enterContext(socket.socket())
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        port = listener.getsockname()[1]
        app = create_managed_asgi_app(
            endpoint=self.application,
            artifact_endpoint=self.artifacts,
            public_origin=f"https://127.0.0.1:{port}",
        )
        server = build_managed_https_server(
            app=app,
            host="127.0.0.1",
            port=port,
            certificate_file=certificate,
            private_key_file=key_file,
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(5)
            self.assertFalse(thread.is_alive(), "Owned HTTPS listener did not stop")

        self.addCleanup(stop)
        deadline = time.monotonic() + 5
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(server.started)
        connection = http.client.HTTPSConnection(
            "127.0.0.1",
            port,
            context=ssl.create_default_context(cafile=str(certificate)),
            timeout=5,
        )
        self.addCleanup(connection.close)

        def exchange(method, path, *, user="alice", body=None, **extra):
            connection.request(
                method, PREFIX + path, body=body, headers=self.headers(user, **extra)
            )
            response = connection.getresponse()
            return response.status, dict(response.headers), response.read()

        status, _, body = exchange("GET", "/deployment")
        self.assertEqual(status, 200)
        self.assertIn(MANAGED_ARTIFACT_CONTRACT, json.loads(body)["supported_contracts"])
        key = str(uuid4())
        status, _, body = exchange(
            "POST",
            "/artifact-imports",
            body=self.envelope(),
            **{
                "Content-Type": ARTIFACT_IMPORT_CONTENT_TYPE,
                "Idempotency-Key": key,
            },
        )
        self.assertEqual(status, 201, body)
        artifact = json.loads(body)["artifact"]
        status, _, body = exchange("POST", f"/artifact-imports/{key}/inspect")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["artifact"], artifact)
        path = f"/artifacts/{artifact['artifact_id']}/versions/{artifact['version_id']}/content"
        status, headers, body = exchange("GET", path)
        self.assertEqual((status, body), (200, CONTENT))
        self.assertEqual(headers["cache-control"], "no-store")
        status, _, body = exchange("GET", path, user="captain")
        self.assertEqual((status, json.loads(body)), (404, {"detail": "not_found"}))
        asyncio.run(self._native_material_roundtrip(port, certificate))

    async def _native_material_roundtrip(self, port, certificate):
        from branespace.app.runtime.managed.client import (
            ManagedClientError,
            ManagedMetadataClient,
            ManagedServiceConfiguration,
        )
        from branespace.app.services.governance.managed_access.identity import (
            CompletedOidcLogin,
            VerifiedLoginIdentity,
        )

        current = int(time.time())
        config = ManagedServiceConfiguration(
            f"https://127.0.0.1:{port}",
            self.handle.stamp.store_id,
            self.handle.stamp.history_id,
            self.configuration,
            tls_ca_file=str(certificate),
        )
        login = CompletedOidcLogin(
            VerifiedLoginIdentity(
                "company", self.issuer.url, "alice", current, current, current + 300
            ),
            self.issuer.access_token(changes={"sub": "alice"}),
            current + 300,
        )
        client = ManagedMetadataClient(config, login)
        operation = str(uuid4())
        content = b"x" * MAX_ARTIFACT_CONTENT_BYTES
        result = await client.import_artifact(
            operation_id=operation,
            content=content,
            display_name="native.bin",
            media_type="application/octet-stream",
        )
        self.assertFalse(result.duplicate)
        receipt = await client.inspect_artifact_import(operation_id=operation)
        self.assertEqual(receipt.artifact, result.artifact)
        self.assertEqual(receipt.state, "confirmed")
        selectors = {
            "artifact_id": result.artifact.artifact_id,
            "version_id": result.artifact.version_id,
        }
        self.assertEqual(await client.artifact_content(**selectors), content)
        again = await client.import_artifact(
            operation_id=operation,
            content=content,
            display_name="native.bin",
            media_type="application/octet-stream",
        )
        self.assertTrue(again.duplicate)
        self.assertEqual(again.artifact, result.artifact)
        with self.assertRaises(ManagedClientError) as conflict:
            await client.import_artifact(
                operation_id=operation,
                content=b"different",
                display_name="native.bin",
                media_type=None,
            )
        self.assertEqual(conflict.exception.code, "conflict")
        self.command("revoke", "alice", self.memberships["alice"].revision)
        with self.assertRaises(ManagedClientError) as denied:
            await client.artifact_content(**selectors)
        self.assertEqual(denied.exception.code, "membership_required")
        client.sign_out()
        with self.assertRaises(ManagedClientError) as signed_out:
            await client.inspect_artifact_import(operation_id=operation)
        self.assertEqual(signed_out.exception.code, "authentication_required")


class SQLiteManagedArtifactTests(ManagedArtifactContract, unittest.TestCase):
    prepare_storage = base.ManagedHttpTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLManagedArtifactTests(ManagedArtifactContract, unittest.TestCase):
    prepare_storage = base.ManagedPostgreSQLHttpTests.prepare_storage


if __name__ == "__main__":
    unittest.main()
