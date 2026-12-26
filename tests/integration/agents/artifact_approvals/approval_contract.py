from __future__ import annotations

import base64
import hmac
import json
import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.tools.artifact_approvals.owner import (
    ComputerArtifactApprovalOutcomeUnknown,
    ComputerArtifactApprovalOwner,
    ComputerArtifactApprovalUnavailable,
)
from branespace.app.services.agents.tools.artifact_approvals.presenter import (
    ComputerArtifactApprovalPresenter,
)
from branespace.app.services.agents.tools.execution.artifact_custody import AcquiredRunArtifact
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProofRejectedError,
)
from branespace.app.services.governance.local_access.web_shell_presenter.artifact_proof import (
    ARTIFACT_PRESENTER_PROOF_SCHEMA_ID,
    ComputerArtifactPresenterProof,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_proof import (
    ToolOperationPresenterProof,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.artifact_approvals import (
    ARTIFACT_APPROVAL_EVENT_TYPE,
    ComputerArtifactApproval,
    ComputerArtifactApprovalInvalid,
    artifact_approval_fact,
    computer_artifact_read_digest,
    replay_artifact_approval,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointConflict,
    FunctionToolWebEndpointUnavailable,
)
from tests.integration.agents.function_tools.admission import (
    test_operation_approval_store as store_fixture,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import (
    AUTHORIZATION,
    services,
)
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.support.substrate.home import sqlite_session, sqlite_storage_provider

DIGEST = "sha256:" + "a" * 64
ORIGIN = "http://127.0.0.1:8766"


class ArtifactApprovalTests:
    @classmethod
    def setUpClass(cls):
        # Migrate one blank disposable template; every scenario gets its own copy.
        cls._template_home = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._template_home.cleanup)
        home = Path(cls._template_home.name)
        store_fixture.initialize_selected_core(home)
        cls._template_database = store_fixture.database_path(home)

    def initialize_disposable(self, home):
        path = store_fixture.database_path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._template_database, path)
        return path

    def initialize_runtime(self):
        with patch.object(store_fixture, "initialize_selected_core", self.initialize_disposable):
            store_fixture.ToolOperationApprovalStoreTests.setUp(self)

        history = sqlite_session(self.connection, self.transactions).history.current()
        self.run_storage = RunStorage(
            sqlite_storage_provider(self.home, expected_history=history), history
        )

    def setUp(self):
        self.initialize_runtime()
        self.addCleanup(self.run_storage.close)
        self.now = datetime(2026, 9, 26, 10, 0, 0, tzinfo=UTC)
        self.monotonic = 10.0
        self.current = True
        self.job_id = self.prepared.payload["job_id"]
        self.run_id = self.prepared.payload["run_id"]
        self.generation, self.worker, self.challenge = (str(uuid4()) for _ in range(3))
        handoff = base64.urlsafe_b64encode(b"h" * 32).rstrip(b"=").decode()
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.generation,
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.home}",
            handoff_code=handoff,
            utc_now=lambda: self.now,
            monotonic_now=lambda: self.monotonic,
        )
        self.addCleanup(self.registry.close)
        parent = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=handoff),
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.home}",
            host_generation_id=self.generation,
        )
        self.parent_session = parent
        parent_binding = self.registry.resolve_session(
            presenter_session_id=parent.presenter_session_id,
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.home}",
            host_generation_id=self.generation,
        )
        self.session = self.registry.issue_tool_operation_session(
            parent=parent_binding,
            job_id=self.job_id,
            expires_at=(self.now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        self.key = base64.urlsafe_b64decode(self.session.presenter_session_key + "=")
        self.owner = self.make_owner()
        self.operation_id = str(uuid4())
        self.path = "/private/fixture/secret-finances.png"
        self.metadata = AcquiredRunArtifact(
            position=1,
            artifact_id=str(uuid4()),
            artifact_version_id=str(uuid4()),
            content_object_id="b" * 64,
            display_name="drawing.png",
            media_type="image/png",
            size_bytes=128,
            acquisition_operation_id=self.operation_id,
            source_binding_digest=DIGEST,
            acquisition_event_id=str(uuid4()),
            relation_id=str(uuid4()),
        )

    def storage_arguments(self):
        return dict(storage=self.run_storage, expected_history=self.run_storage.history)

    def read_approval(self, approval_id):
        with self.run_storage.read("test_approval_read") as phase:
            return phase.session.artifact_approvals.get_by_id(approval_id)

    def approval_payloads(self):
        with self.run_storage.read("test_approval_events") as phase:
            return tuple(
                json.dumps(to_json_compatible(event.payload), separators=(",", ":"))
                for event in phase.session.events.list_events_by_type(
                    event_types=(ARTIFACT_APPROVAL_EVENT_TYPE,)
                )
            )

    def make_owner(self):
        return ComputerArtifactApprovalOwner(
            **self.storage_arguments(),
            job_id=self.job_id,
            run_id=self.run_id,
            worker_generation=self.worker,
            challenge_id=self.challenge,
            host_generation_id=self.generation,
            presenters=self.registry,
            presenter_session_id=self.session.presenter_session_id,
            require_current=self.require_current,
            source_binding_digest=DIGEST,
            computer_label="Fixture laptop · ai.fixture.computer · resource-1",
            destination_model={
                "provider_plugin_id": "ai.fixture.model",
                "provider_id": "ai.fixture.model.default",
                "model_id": "vision-fixture",
                "authority_scope_schema_id": "fixture.model.v1",
                "authority_scope_digest": DIGEST,
            },
            utc_now=lambda: self.now,
            monotonic_now=lambda: self.monotonic,
        )

    def require_current(self, scope, *, phase):
        self.run_storage.require_phase(phase, scope=scope)
        if not self.current:
            raise ComputerArtifactApprovalUnavailable("fixture_currentness_lost")

    def prepare(self, stage="read"):
        digest = (
            computer_artifact_read_digest(self.operation_id, DIGEST, self.path)
            if stage == "read"
            else self.owner._disclosure_digest(self.metadata)
        )
        return self.owner.prepare(
            stage=stage,
            operation_id=self.operation_id,
            request_digest=digest,
            rendering="Exact private file review",
        )

    def test_unchanged_refresh_opens_no_writer_and_decision_rechecks_changed_facts(self):
        review = self.prepare()
        with patch.object(
            type(self.run_storage), "write", side_effect=AssertionError("refresh wrote")
        ):
            self.assertEqual(self.owner.refresh(), review.approval)
        self.current = False
        result = self.owner.decide(self.proof(review))
        self.assertEqual(result.payload["state"], "invalidated")
        self.assertEqual(self.owner._acknowledged, {})

    def test_failed_refresh_read_remains_pending_for_a_later_observation(self):
        from branespace.app.services.agents.tools.artifact_approvals.owner import (
            ComputerArtifactApprovalObservationUnavailable,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        review = self.prepare()
        with (
            patch.object(
                type(self.run_storage), "read", side_effect=CoreStorageUnavailable("fixture")
            ),
            self.assertRaises(ComputerArtifactApprovalObservationUnavailable),
        ):
            self.owner.refresh()
        self.assertFalse(self.owner._closed.is_set())
        self.assertEqual(self.owner.refresh(), review.approval)

    def test_currentness_failure_is_diagnosed_without_private_review_or_error(self):
        self.prepare()
        with (
            patch.object(
                self.owner, "_require_current", side_effect=ValueError("private-cause-canary")
            ),
            self.assertLogs(
                "branespace.app.services.agents.runs.sequential.preparation.session.diagnostics",
                level="WARNING",
            ) as captured,
        ):
            result = self.owner.refresh()
        self.assertEqual(result.payload["state"], "invalidated")
        message = captured.records[0].getMessage()
        self.assertIn(f"challenge={self.challenge} stage=artifact_approval", message)
        self.assertIn("tools.artifact_approvals.owner:", message)
        for private in ("private-cause-canary", self.path, "Exact private file review"):
            self.assertNotIn(private, message)
        self.assertIsNone(captured.records[0].exc_info)

        self.prepare()
        self.current = False
        with patch(
            "branespace.app.services.agents.runs.sequential.preparation.session.diagnostics._LOGGER.warning",
            side_effect=OSError("sink unavailable"),
        ):
            self.assertEqual(self.owner.refresh().payload["state"], "invalidated")

    def proof(self, review, decision="approve", **changes):
        target = review.approval.payload
        value = {
            "schema_id": ARTIFACT_PRESENTER_PROOF_SCHEMA_ID,
            "schema_version": 1,
            "target_kind": "computer_artifact",
            "decision": decision,
            **{
                key: target[key]
                for key in (
                    "stage",
                    "presenter_session_id",
                    "approval_id",
                    "challenge_id",
                    "canonical_request_digest",
                    "trusted_rendering_digest",
                )
            },
            "fingerprint": target["trusted_rendering_digest"].removeprefix("sha256:")[:16],
            "actor_id": self.session.actor_id,
            "authority_scope": self.session.authority_scope,
            "shell_origin": ORIGIN,
            "issued_at": target["issued_at"],
            "expires_at": target["deadline"],
            "presenter_nonce": target["nonce"],
            **changes,
        }
        preimage = (value["schema_id"] + "\0").encode() + canonical_json_bytes(value)
        return ComputerArtifactPresenterProof(
            value
            | {
                "mac": "hmac-sha256:" + hmac.digest(self.key, preimage, "sha256").hex(),
            }
        )

    def approve(self, stage="read"):
        review = self.prepare(stage)
        return self.owner.decide(self.proof(review))

    def consume_read(self, record, **changes):
        with self.run_storage.write("test_approval_consume") as phase:
            return self.owner.consume_read(
                phase.scope,
                phase=phase,
                **(
                    {
                        "approval_id": record.payload["approval_id"],
                        "operation_id": self.operation_id,
                        "path": self.path,
                    }
                    | changes
                ),
            )

    def test_read_is_one_use_and_does_not_authorize_disclosure(self):
        approved = self.approve()
        self.assertEqual(self.consume_read(approved).payload["state"], "consumed")
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.consume_read(approved)
        with (
            self.run_storage.write("test_approval_consume") as phase,
            self.assertRaises(ComputerArtifactApprovalUnavailable),
        ):
            self.owner.require_disclosure(
                phase.scope, self.metadata, approved.payload["approval_id"], phase=phase
            )

    def test_folder_derived_local_read_requires_fresh_source_and_separate_disclosure(self):
        from unittest.mock import Mock

        self.owner.folder_presenter = Mock()
        consent = SimpleNamespace(event=SimpleNamespace(id=str(uuid4())))
        self.owner.folder_presenter.folder_read_consent.return_value = consent
        approval_id = self.owner.review_read(operation_id=self.operation_id, path=self.path)
        record = self.read_approval(approval_id)
        self.assertEqual(record.payload["folder_consent_event_id"], consent.event.id)
        self.assertIsNone(record.payload["presenter_decision_proof_digest"])
        self.assertEqual(self.consume_read(record).payload["state"], "consumed")
        self.assertEqual(self.owner.folder_presenter.require_folder_read.call_count, 2)
        with (
            self.run_storage.write("fixture.disclose") as phase,
            self.assertRaises(ComputerArtifactApprovalUnavailable),
        ):
            self.owner.require_disclosure(phase.scope, self.metadata, approval_id, phase=phase)
        self.assertIsNone(self.owner._pending)

    def test_changed_path_cannot_consume_exact_read(self):
        approved = self.approve()
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.consume_read(approved, path="/private/other.png")
        self.assertEqual(self.consume_read(approved).payload["state"], "consumed")

    def test_changed_stage_cannot_reuse_even_correctly_signed_proof(self):
        review = self.prepare()
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.owner.decide(self.proof(review, stage="disclose"))
        self.assertEqual(self.owner.decide(self.proof(review)).payload["state"], "approved")

    def test_tool_proof_schema_is_not_artifact_authority(self):
        proof = self.proof(self.prepare())
        value = dict(proof.payload)
        value.pop("stage")
        value.update(
            schema_id="agent.run.web_shell_tool_operation_presenter_proof.v1",
            target_kind="tool_operation",
            expires_at=(self.now + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        tool_proof = ToolOperationPresenterProof(value)
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.owner.decide(tool_proof)

    def test_denial_never_consumes(self):
        review = self.prepare()
        record = self.owner.decide(self.proof(review, "deny"))
        self.assertEqual(record.payload["state"], "denied")
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.consume_read(record)

    def test_expiry_and_monotonic_deadline_fence_review(self):
        self.prepare()
        self.monotonic += 301
        self.assertEqual(self.owner.refresh().payload["state"], "invalidated")
        self.prepare()
        self.now += timedelta(seconds=301)
        self.assertEqual(self.owner.refresh().payload["state"], "expired")

    def test_consumption_rechecks_run_authority(self):
        record = self.approve()
        self.current = False
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.consume_read(record)
        self.assertEqual(
            self.read_approval(record.payload["approval_id"]).payload["state"], "approved"
        )

    def test_restart_can_inspect_but_cannot_consume_old_consent(self):
        record = self.approve()
        restarted = self.make_owner()
        self.assertEqual(self.read_approval(record.payload["approval_id"]), record)
        with (
            self.run_storage.write("test_approval_consume") as phase,
            self.assertRaises(ComputerArtifactApprovalUnavailable),
        ):
            restarted.consume_read(
                phase.scope,
                phase=phase,
                approval_id=record.payload["approval_id"],
                operation_id=self.operation_id,
                path=self.path,
            )

    def test_disclosure_admits_exact_version_and_revalidates_each_release(self):
        record = self.approve("disclose")
        identity = record.payload["approval_id"]
        for _ in range(2):
            with self.run_storage.write("test_approval_consume") as phase:
                result = self.owner.require_disclosure(
                    phase.scope, self.metadata, identity, phase=phase
                )
                self.assertEqual(result.payload["state"], "consumed")
        with (
            self.run_storage.write("test_approval_consume") as phase,
            self.assertRaises(ComputerArtifactApprovalUnavailable),
        ):
            self.owner.require_disclosure(
                phase.scope,
                replace(self.metadata, content_object_id="c" * 64),
                identity,
                phase=phase,
            )
        self.current = False
        with (
            self.run_storage.write("test_approval_consume") as phase,
            self.assertRaises(ComputerArtifactApprovalUnavailable),
        ):
            self.owner.require_disclosure(phase.scope, self.metadata, identity, phase=phase)

    def test_approval_events_do_not_contain_path_or_rendering(self):
        self.consume_read(self.approve())
        rows = self.approval_payloads()
        self.assertEqual(len(rows), 3)
        serialized = " ".join(rows)
        self.assertNotIn(self.path, serialized)
        self.assertNotIn("Exact private file review", serialized)
        self.assertNotIn("vision-fixture", serialized)

    def test_commit_unknown_consumes_proof_nonce_and_does_not_acknowledge_consent(self):
        review = self.prepare()
        original = RunStorage.write

        @contextmanager
        def uncertain(storage, operation):
            with original(storage, operation) as phase:
                yield phase
            if operation == "artifact_approval_decide":
                raise TransactionCommitOutcomeUnknownError("fixture lost acknowledgement")

        with (
            patch.object(RunStorage, "write", uncertain),
            self.assertRaises(ComputerArtifactApprovalOutcomeUnknown),
        ):
            self.owner.decide(self.proof(review))
        self.assertTrue(self.owner._closed.is_set())
        self.assertEqual(self.owner._acknowledged, {})
        self.assertEqual(
            self.read_approval(review.approval.payload["approval_id"]).payload["state"],
            "approved",
        )
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.owner.review_read(operation_id=self.operation_id, path=self.path)

    def test_record_rejects_invented_approved_or_mutated_identity(self):
        record = self.prepare().approval
        fact = artifact_approval_fact(None, record, now=record.payload["issued_at"])
        with self.assertRaises(ComputerArtifactApprovalInvalid):
            replay_artifact_approval(None, fact | {"schema_version": True})
        with self.assertRaises(ComputerArtifactApprovalInvalid):
            ComputerArtifactApproval(dict(record.payload) | {"state": "approved", "revision": 2})
        approved = record.transition(
            "approved", now=record.payload["issued_at"], presenter_decision_proof_digest=DIGEST
        )
        changed = ComputerArtifactApproval(
            dict(approved.payload) | {"source_binding_digest": "sha256:" + "c" * 64}
        )
        with self.assertRaises(ComputerArtifactApprovalInvalid):
            record.require_successor(changed, now=record.payload["issued_at"])

    def test_cancellation_wakes_presenter_and_records_invalidation(self):
        presenter = ComputerArtifactApprovalPresenter(owner=self.owner)
        errors = []

        def cancel():
            try:
                presenter.wait_for_approval(
                    job_id=self.job_id,
                    presenter_session_id=self.session.presenter_session_id,
                    shell_origin=ORIGIN,
                    after_revision=0,
                    wait_ms=2000,
                    command_origin="local.http",
                )
                presenter.close()
            except Exception as error:
                errors.append(error)

        thread = threading.Thread(target=cancel)
        thread.start()
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.owner.review_read(operation_id=self.operation_id, path=self.path)
        thread.join(timeout=3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        rows = self.approval_payloads()
        self.assertEqual(len(rows), 2)
        self.assertIn('"state":"invalidated"', rows[-1])

    def test_two_stage_presenter_resumes_run_and_duplicate_decision_does_not_reconsume(self):
        presenter = ComputerArtifactApprovalPresenter(owner=self.owner)
        endpoint = AppFunctionToolWebEndpoint(
            storage_provider=sqlite_storage_provider(self.home),
            app_home=self.home,
            plugin_source_roots=(),
            remote_catalog=None,
            mounted_runtime=SimpleNamespace(
                computer_resources=SimpleNamespace(host_generation_id=self.generation)
            ),
            presenter_registry=self.registry,
            shell_origin=ORIGIN,
            computer_process_gates=None,
        )
        endpoint._owner = lambda **_: SimpleNamespace(
            artifact_presentation=lambda **_: (presenter, self.owner._presenter),
        )
        client = TestClient(
            create_asgi_app(
                services=replace(
                    services(
                        None,
                        verifier=FakeAuthorityVerifier(authority_scope=f"app_home:{self.home}"),
                    ),
                    function_tool_web_endpoint=endpoint,
                )
            )
        )
        self.addCleanup(client.close)
        headers = dict(
            AUTHORIZATION,
            **{
                "Origin": ORIGIN,
                "Branespace-Presenter-Session-Id": self.parent_session.presenter_session_id,
            },
        )
        selectors = dict(
            job_id=self.job_id,
            presenter_session_id=self.session.presenter_session_id,
            shell_origin=ORIGIN,
            command_origin="local.http",
        )

        def browser():
            revision = 0
            try:
                for stage in ("read", "disclose"):
                    while True:
                        snapshot = presenter.wait_for_approval(
                            **selectors, after_revision=revision, wait_ms=2000
                        )
                        revision = snapshot.approval_revision
                        if snapshot.state == "pending":
                            break
                        if snapshot.state not in {"approved", "idle"}:
                            raise AssertionError(snapshot.state)
                    self.assertEqual(snapshot.review.approval.payload["stage"], stage)
                    inspected = client.get(
                        f"/api/v1/agent-runs/{self.job_id}/computer-artifact-approval",
                        headers=headers,
                        params={
                            "tool_presenter_session_id": self.session.presenter_session_id,
                            "after_revision": 0,
                            "wait_ms": 0,
                        },
                    )
                    self.assertEqual(inspected.status_code, 200, inspected.text)
                    self.assertEqual(inspected.json()["review"]["approval"]["stage"], stage)
                    command = dict(
                        **selectors,
                        run_id=self.run_id,
                        worker_generation=self.worker,
                        approval_id=snapshot.approval_id,
                        approval_revision=revision,
                        proof=self.proof(snapshot.review),
                        idempotency_key=str(uuid4()),
                        wait_ms=2000,
                    )
                    path = (
                        f"/api/v1/agent-runs/{self.job_id}/computer-artifact-approvals/"
                        f"{snapshot.approval_id}/decisions"
                    )
                    body = dict(
                        tool_presenter_session_id=self.session.presenter_session_id,
                        run_id=self.run_id,
                        worker_generation=self.worker,
                        approval_revision=revision,
                        wait_ms=0 if stage == "disclose" else 2000,
                        presenter_proof=to_json_compatible(command["proof"].payload),
                    )
                    signed_headers = headers | {"Idempotency-Key": command["idempotency_key"]}
                    remembered = client.post(
                        path,
                        headers=signed_headers,
                        json=body
                        | {
                            "presenter_proof": body["presenter_proof"]
                            | {"remember_scope": "profile"},
                        },
                    )
                    self.assertEqual(remembered.status_code, 422, remembered.text)
                    deadline = time.monotonic() + body["wait_ms"] / 1000
                    response = client.post(path, headers=signed_headers, json=body)
                    self.assertEqual(response.status_code, 200, response.text)
                    receipt = response.json()
                    self.assertEqual(receipt["approval_id"], snapshot.approval_id)
                    if receipt["state"] == "pending":
                        self.assertGreaterEqual(time.monotonic(), deadline)
                    if stage == "disclose" or receipt["state"] == "pending":
                        self.assertIn(receipt["state"], {"pending", "approved"})
                        observed = client.get(
                            f"/api/v1/agent-runs/{self.job_id}/computer-artifact-approval",
                            headers=headers,
                            params={
                                "tool_presenter_session_id": self.session.presenter_session_id,
                                "after_revision": revision,
                                "wait_ms": 2000,
                            },
                        )
                        self.assertEqual(observed.status_code, 200, observed.text)
                        status = observed.json()
                        self.assertEqual(
                            (status["state"], status["approval_id"]),
                            ("approved", snapshot.approval_id),
                        )
                        receipt = receipt | {
                            "state": status["state"],
                            "approval_revision": status["approval_revision"],
                        }
                    self.assertEqual(receipt["state"], "approved")
                    repeated = client.post(
                        path, headers=signed_headers, json=body | {"wait_ms": 2000}
                    )
                    self.assertEqual(repeated.status_code, 200, repeated.text)
                    self.assertEqual(repeated.json(), receipt)
                    revision = receipt["approval_revision"]
            except BaseException:
                presenter.close()
                raise

        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(browser)
            read_id = self.owner.review_read(operation_id=self.operation_id, path=self.path)
            with self.run_storage.write("test_approval_consume") as phase:
                self.owner.consume_read(
                    phase.scope,
                    phase=phase,
                    approval_id=read_id,
                    operation_id=self.operation_id,
                    path=self.path,
                )
            disclosure_id = self.owner.review_disclosure(self.metadata)
            with self.run_storage.write("test_approval_consume") as phase:
                self.owner.require_disclosure(
                    phase.scope, self.metadata, disclosure_id, phase=phase
                )
            result.result(timeout=5)
        self.assertNotEqual(read_id, disclosure_id)
        rows = self.approval_payloads()
        self.assertEqual(len(rows), 6)

    def test_consumption_uses_monotonic_expiry_even_if_wall_clock_stalls(self):
        record = self.approve()
        self.monotonic += 301
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.consume_read(record)

    def test_disclosure_consumption_rolls_back_atomically_with_custody_admission(self):
        record = self.approve("disclose")
        approval_id = record.payload["approval_id"]
        with (
            self.assertRaisesRegex(RuntimeError, "fixture admission rolled back"),
            self.run_storage.write("test_approval_consume") as phase,
        ):
            self.owner.require_disclosure(phase.scope, self.metadata, approval_id, phase=phase)
            raise RuntimeError("fixture admission rolled back")
        self.assertEqual(self.read_approval(approval_id).payload["state"], "approved")
        with self.run_storage.write("test_approval_consume") as phase:
            self.assertEqual(
                self.owner.require_disclosure(
                    phase.scope, self.metadata, approval_id, phase=phase
                ).payload["state"],
                "consumed",
            )

    def test_presenter_revocation_invalidates_pending_and_prevents_consumption(self):
        review = self.prepare()
        self.registry.retire_tool_operation_session(
            job_id=self.job_id,
            presenter_session_id=self.session.presenter_session_id,
        )
        self.assertEqual(self.owner.refresh().payload["state"], "invalidated")
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.consume_read(review.approval)

    def test_owned_absence_is_quiet_but_lost_owner_is_not_projected_as_absence(self):
        endpoint = object.__new__(AppFunctionToolWebEndpoint)
        endpoint.require_surface = lambda **surface: surface
        endpoint._artifact_presenter = lambda *_: None
        endpoint._tool_presenter = lambda *_: SimpleNamespace(
            _owner=SimpleNamespace(
                _admission=SimpleNamespace(_run_id=self.run_id, _worker_generation=self.worker),
            )
        )
        surface = dict(
            authority_scope=f"app_home:{self.home}",
            shell_origin=ORIGIN,
            presenter_session_id=self.parent_session.presenter_session_id,
        )
        query = dict(
            job_id=self.job_id,
            tool_presenter_session_id=self.session.presenter_session_id,
            after_revision=0,
            wait_ms=0,
            **surface,
        )
        result = endpoint.artifact_approval(**query)
        self.assertEqual(
            (result["state"], result["approval_revision"], result["review"]), ("idle", 0, None)
        )
        self.assertEqual(
            (result["run_id"], result["worker_generation"]), (self.run_id, self.worker)
        )
        with self.assertRaises(FunctionToolWebEndpointConflict):
            endpoint.decide_artifact(
                job_id=self.job_id,
                tool_presenter_session_id=self.session.presenter_session_id,
                approval_id=str(uuid4()),
                presenter_proof={},
                **surface,
            )
        endpoint._artifact_presenter = lambda *_: (_ for _ in ()).throw(
            FunctionToolWebEndpointUnavailable()
        )
        with self.assertRaises(FunctionToolWebEndpointUnavailable):
            endpoint.artifact_approval(**query)
