from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.artifacts.composition import AppArtifactImportEndpoint
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.artifacts.contracts import (
    ArtifactImportProjection,
    ArtifactImportRecordProjection,
)
from branespace.surfaces.http.features.artifacts.routes import (
    ARTIFACT_IMPORT_CONTENT_TYPE,
)
from tests.support.http.fakes import StaticStatusService
from tests.support.plugins.lifecycle import initialized_home

PATH = "/api/v1/artifact-imports"
AUTHORIZATION = "Bearer artifact-test"


class HttpArtifactImportTests(unittest.TestCase):
    def test_completion_failure_reports_only_safe_evidence_and_never_reimports(self):
        def fail_completion(**_kwargs):
            error = sqlite3.OperationalError("PRIVATE_FILE_AND_AUTHORITY")
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            try:
                raise error
            except sqlite3.Error as exc:
                raise CommandIdempotencyCommandError("PRIVATE_WRAPPER") from exc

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
            self.assertIn("database_errors=SQLITE_BUSY:5", log)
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
        class LostGraphAcknowledgement(SQLiteUnitOfWork):
            @contextmanager
            def transaction(self):
                with super().transaction() as scope:
                    yield scope
                raise TransactionCommitOutcomeUnknownError("lost acknowledgement")

        with tempfile.TemporaryDirectory() as directory:
            endpoint = AppArtifactImportEndpoint(
                app_home=initialized_home(Path(directory)),
                plugin_source_roots=(Path(__file__).parents[4] / "plugins",),
            )
            client = self._client(endpoint)
            body = _envelope("example.txt", "text/plain", b"exact artifact")
            headers = _headers("uncertain-import")
            with patch(
                "branespace.app.services.artifacts.commands.SQLiteUnitOfWork",
                LostGraphAcknowledgement,
            ):
                response = client.post(PATH, content=body, headers=headers)
            self.assertEqual(response.status_code, 503, response.text)
            self.assertIn("unknown", response.text)
            duplicate = client.post(PATH, content=body, headers=headers)
            self.assertEqual(duplicate.json()["result_state"], "duplicate_in_progress")
            self.assertIsNone(duplicate.json()["artifact_id"])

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


if __name__ == "__main__":
    unittest.main()
