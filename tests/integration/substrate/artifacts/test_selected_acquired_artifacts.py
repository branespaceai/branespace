"""Selected acquisition custody, and real private SQLite transcript/HTTP reads.

The read/disclosure approvals and computer receipt are synthetic. Persistence,
artifact publication, snapshots, private graph checks and HTTP routes are real.
Native contextual execution remains gated: its tests exercise the artifact
participant directly, never fake a supported native conversation intake.
"""

import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.sessions import AgentSessionService, AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle import submission
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.personal import projections
from branespace.app.services.agents.sessions.personal.acceptance import record_queued_turn
from branespace.app.services.agents.sessions.projections.acquired_artifacts import (
    read_acquired_artifacts,
)
from branespace.app.services.agents.tools.execution.artifact_custody import (
    ARTIFACT_ACQUIRED_EVENT,
    RunArtifactCustody,
    RunArtifactCustodyIdentity,
    RunArtifactCustodyUnavailable,
)
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    AgentSessionTurnSelection,
)
from branespace.kernel.domain.substrate.message_content import message_content_bytes_from_text
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.function_tools.execution import (
    test_acquired_artifact_projection as receipt_fixture,
)
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, PATH, route_app
from tests.integration.substrate.artifacts.test_contextual_turn_storage import (
    STAMP,
    ContextualTurnContract,
)
from tests.integration.substrate.restore.native import fixture as restore_fixture
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT

DIGEST = "sha256:" + "1" * 64
ACTOR = "ai.example.agent"
PROFILE = OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE


class SelectedAcquisitionContract:
    def prepare(self):
        self.writer = self.enterContext(self.storage.session())
        (self.home / "objects").mkdir(mode=0o700, parents=True, exist_ok=True)
        self.objects = LocalObjectStore(root=self.home / "objects")
        self.registry = ContextualTurnContract.graph(self.writer)
        self.generation = str(uuid4())
        with self.writer.transaction() as scope:
            initialize_local_identity_in_session(self.writer, scope=scope)
            self.principal = require_personal_scope(self.writer)
            self.history = self.writer.history.require_current(None, scope=scope)
            job = self.writer.runtime.create_job(job_type="fixture.acquisition", payload={})
            run = self.writer.runtime.create_run(job_id=job.id)
            self.record = self.create_record(scope, job, run)
        self.identity = RunArtifactCustodyIdentity(
            turn_id=self.record.turn_id,
            job_id=job.id,
            run_id=run.id,
            worker_generation_id=self.generation,
            binding_digest=DIGEST,
            model_scope_schema_id="model.infer.tools.authority_scope.v1",
            model_scope_digest=DIGEST,
            actor_id=ACTOR,
        )
        self.reads, self.disclosures = set(), {}
        self.current = True
        self.custody = self.make_custody()

    def create_record(self, scope, job, run):
        # Isolated persistence contract; no native contextual turn is admitted.
        turn = self.registry.create_brane_in_current_transaction(
            scope=scope,
            brane_type=CORE_CONVERSATION_TURN_BRANE_TYPE,
            actor_id="local.node.operator",
        )
        return SimpleNamespace(
            turn_id=turn.id,
            job_id=job.id,
            run_id=run.id,
            agent_run_invocation_id=str(uuid4()),
            execution_profile=PROFILE,
            selection=SimpleNamespace(agent_provider_plugin_id=ACTOR),
            attachments=(),
            accepted_event_sequence=1,
        )

    def require_current(self, scope):
        self.writer.require_participants(scope)
        if not self.current:
            raise RunArtifactCustodyUnavailable("synthetic_authority_revoked")

    def require_acquisition(self, scope, operation, source, content, size):
        self.require_current(scope)
        if (operation, source, content, size) not in self.reads:
            raise RunArtifactCustodyUnavailable("synthetic_read_not_approved")

    def require_disclosure(self, scope, artifact, approval):
        self.require_current(scope)
        if self.disclosures.get(artifact.artifact_version_id) != approval:
            raise RunArtifactCustodyUnavailable("synthetic_disclosure_not_approved")

    def make_custody(self, **overrides):
        arguments = dict(
            home=self.home,
            storage=self.writer,
            expected_history=self.history,
            identity=self.identity,
            initial_artifacts=(),
            require_current=self.require_current,
            require_acquisition=self.require_acquisition,
            require_disclosure=self.require_disclosure,
            require_artifact_authority=lambda: (self.writer.ownership, self.principal),
        )
        custody = RunArtifactCustody(**(arguments | overrides))
        self.addCleanup(custody.close)
        return custody

    def acquire(self, content=b"private acquired snapshot"):
        receipt = SimpleNamespace(
            execution_profile=PROFILE,
            record=self.record,
            runtime=self.writer.runtime,
            fixture=SimpleNamespace(
                identity=self.identity,
                transactions=self.writer.transactions,
                events=self.writer.events,
                registry=self.registry,
            ),
        )
        operation, self.terminal, self.receipt_relation = (
            receipt_fixture.AcquiredArtifactProjectionTests.receipt(receipt, content)
        )
        self.reads.add((operation, DIGEST, ObjectId.from_bytes(content).value, len(content)))
        self.content = content
        self.artifact = self.custody.admit_acquired(
            content=content,
            display_name="private.txt",
            media_type="text/plain",
            acquisition_operation_id=operation,
            source_binding_digest=DIGEST,
        )
        return self.artifact

    def project(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            session.history.require_current(self.history)
            return read_acquired_artifacts(
                storage=session,
                principal_scope=self.principal,
                app_home=self.home,
                record=self.record,
            )

    def edit_projection(self, statement, values):
        with self.storage.session() as session, session.transaction():
            session._connection.execute(statement.replace("?", self.placeholder), values)

    def remove_owner(self):
        self.edit_projection(
            "DELETE FROM resource_ownerships WHERE resource_id=?",
            (self.artifact.artifact_id,),
        )

    def test_committed_owned_snapshot_reopens_without_model_disclosure(self):
        artifact = self.acquire()
        self.custody.close()
        self.assertEqual(self.project(), (artifact.attachment(),))
        self.assertEqual(self.disclosures, {})
        self.assertEqual(self.objects.get(ObjectId(artifact.content_object_id)), self.content)

    def test_owner_loss_denies_projection_before_local_object_inspection(self):
        self.acquire()
        self.remove_owner()
        with (
            patch.object(
                LocalObjectStore, "inspect_metadata", side_effect=AssertionError("unowned")
            ) as inspect,
            self.assertRaises(AgentSessionUnavailable),
        ):
            self.project()
        inspect.assert_not_called()

    def test_forged_relation_source_fails_canonical_graph_proof(self):
        self.acquire()
        self.edit_projection(
            "UPDATE relations SET source_event_id=? WHERE id=?",
            (self.artifact.acquisition_event_id, self.artifact.relation_id),
        )
        with self.assertRaises(AgentSessionUnavailable):
            self.project()

    def test_forged_relation_source_cannot_be_disclosed_to_model(self):
        artifact = self.acquire()
        approval = str(uuid4())
        self.disclosures[artifact.artifact_version_id] = approval
        self.custody.admit_disclosure(artifact.artifact_version_id, approval_id=approval)
        self.edit_projection(
            "UPDATE relations SET source_event_id=? WHERE id=?",
            (artifact.acquisition_event_id, artifact.relation_id),
        )
        with self.writer.transaction() as scope, self.assertRaises(RunArtifactCustodyUnavailable):
            self.custody.materialize_for_model(scope=scope)

    def test_exact_operation_predicates_apply_before_limit(self):
        with self.writer.transaction():
            for value in ("other", "another", 17):
                self.writer.events.append(
                    event_type="fixture.acquisition.lookup",
                    source="fixture",
                    actor_id=None,
                    payload={"run_id": self.record.run_id, "operation_id": value},
                )
            expected = self.writer.events.append(
                event_type="fixture.acquisition.lookup",
                source="fixture",
                actor_id=None,
                payload={"run_id": self.record.run_id, "operation_id": "17"},
            )
        facts = self.writer.events.list_events_for_run_by_type(
            run_id=self.record.run_id,
            event_type="fixture.acquisition.lookup",
            operation_id="17",
            limit=2,
        )
        self.assertEqual(facts, (expected,))

    def test_unapproved_acquisition_never_writes_bytes(self):
        with (
            patch.object(LocalObjectStore, "put", side_effect=AssertionError("unapproved write")),
            self.assertRaises(RunArtifactCustodyUnavailable),
        ):
            self.custody.admit_acquired(
                content=b"not approved",
                display_name="private.txt",
                media_type="text/plain",
                acquisition_operation_id=str(uuid4()),
                source_binding_digest=DIGEST,
            )

    def test_disclosure_is_separate_and_rechecks_ownership(self):
        artifact = self.acquire()
        with self.writer.transaction() as scope:
            self.assertEqual(self.custody.materialize_for_model(scope=scope), ())
        approval = str(uuid4())
        self.disclosures[artifact.artifact_version_id] = approval
        self.custody.admit_disclosure(artifact.artifact_version_id, approval_id=approval)
        with self.writer.transaction() as scope:
            self.assertEqual(len(self.custody.materialize_for_model(scope=scope)), 1)
        self.remove_owner()
        with self.writer.transaction() as scope, self.assertRaises(RunArtifactCustodyUnavailable):
            self.custody.materialize_for_model(scope=scope)

    def test_foreign_transaction_and_participant_cannot_publish(self):
        with (
            self.storage.session() as other,
            other.transaction() as scope,
            self.assertRaises(TransactionScopeError),
        ):
            self.custody.materialize_for_model(scope=scope)
        with self.storage.session() as other:
            original = self.writer.ownership
            self.writer.ownership = other.ownership
            try:
                with (
                    self.writer.transactions.transaction() as scope,
                    self.assertRaises(TransactionScopeError),
                ):
                    self.custody.materialize_for_model(scope=scope)
            finally:
                self.writer.ownership = original

    def test_lost_commit_acknowledgement_preserves_artifact_without_custody_retry(self):
        transaction = self.writer.transactions.transaction

        @contextmanager
        def lose_ack():
            with transaction() as scope:
                yield scope
            if self.writer.events.list_events_for_run_by_type(
                run_id=self.record.run_id, event_type=ARTIFACT_ACQUIRED_EVENT, limit=1
            ):
                raise TransactionCommitOutcomeUnknownError("synthetic lost acquisition ack")

        with (
            patch.object(self.writer.transactions, "transaction", lose_ack),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self.acquire()
        self.assertEqual(len(self.project()), 1)
        with self.assertRaises(RunArtifactCustodyUnavailable):
            _ = self.custody.maximum_acquisition_bytes


class SQLiteSelectedAcquisitionTests(SelectedAcquisitionContract, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()
        self.prepare()


class PostgreSQLSelectedAcquisitionTests(
    SelectedAcquisitionContract, restore_fixture.PostgreSQLRestoreFixture
):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "objects-only-home"
        self.storage = self.provider()
        self.prepare()

    def test_native_contract_never_opens_sqlite(self):
        import sqlite3

        with patch.object(sqlite3, "connect", side_effect=AssertionError("SQLite fallback")):
            self.acquire()
            self.assertEqual(len(self.project()), 1)

    def test_wrong_history_pin_cannot_reconstitute_custody(self):
        identity = replace(self.history.identity, history_id=str(uuid4()))
        foreign = replace(self.history, identity=identity, history_id=identity.history_id)
        with self.assertRaises(CoreStorageUnavailable):
            self.make_custody(expected_history=foreign)


class SQLiteAcquiredArtifactHttpTests(SQLiteSelectedAcquisitionTests):
    def create_record(self, scope, job, run):
        # Real canonical conversation and turn, with synthetic approved Run
        # binding facts; the test does not launch a contextual agent worker.
        from datetime import UTC, datetime

        from branespace.app.services.agents.sessions.lifecycle.private_storage import (
            create_owned_conversation_in_transaction,
        )

        conversation = create_owned_conversation_in_transaction(
            session=self.writer,
            transaction_scope=scope,
            principal_scope=self.principal,
            clock=lambda: datetime(2026, 10, 6, 12, tzinfo=UTC),
            authority_scope="synthetic.acquisition",
            idempotency_key=str(uuid4()),
            actor_id="local.node.operator",
            origin="local.http",
        )[0].conversation_id
        selection = AgentSessionTurnSelection(
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
            "Synthetic contextual profile",
            ACTOR,
            ACTOR,
            "ai.example.model",
            "ai.example.model",
            "synthetic",
        )
        record = record_queued_turn(
            registry=self.registry,
            transaction_scope=scope,
            events=self.writer.events,
            turns=self.writer.turns,
            session_id=conversation,
            selection=selection,
            conversation_authority_selection=selection,
            stored_input=self.objects.put(
                message_content_bytes_from_text("Acquire a private file.")
            ),
            execution_profile=PROFILE,
            origin="local.http",
            actor_id="local.node.operator",
            timestamp=STAMP,
            web_presenter_session_id=str(uuid4()),
            normalized_attachments=getattr(self, "accepted_attachments", ()),
            attachment_egress_confirmed=bool(getattr(self, "accepted_attachments", ())),
        )
        record = submission.claim_turn_in_current_transaction(
            turns=self.writer.turns,
            events=self.writer.events,
            record=record,
            generation_id=self.generation,
            timestamp=STAMP,
        )
        payload = dict(
            schema_version=1,
            turn_id=record.turn_id,
            conversation_id=conversation,
            accepted_event_id=record.accepted_event_id,
            previous_revision=record.revision,
            generation_id=self.generation,
            host_generation_id=str(uuid4()),
            execution_profile=PROFILE,
            preset_id=selection.preset_id,
            preset_revision=selection.preset_revision,
            agent_run_invocation_id=str(uuid4()),
            job_id=job.id,
            run_id=run.id,
            agent_binding_digest=DIGEST,
            initial_challenge_id=str(uuid4()),
            plan_commitment="hmac-sha256:" + "1" * 64,
        )
        event = self.writer.events.append(
            event_type=FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=payload,
        )
        return self.writer.function_tool_turns.mark_run_bound(
            scope=scope,
            expected=record,
            payload=payload,
            event_id=event.id,
            event_sequence=event.sequence,
            timestamp=STAMP,
        )

    def setUp(self):
        super().setUp()
        self.service = AgentSessionService(
            app_home=self.home, plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,)
        )

    def client(self):
        return TestClient(route_app(AppAgentSessionEndpoint(service=self.service, worker=None)))

    def paths(self):
        session = f"{PATH}/{self.record.conversation_id}"
        turn = f"{session}/turns/{self.record.turn_id}"
        return session, turn, f"{turn}/artifacts/{self.artifact.artifact_version_id}/content"

    def test_private_metadata_and_download_use_selected_reader(self):
        self.acquire()
        with self.client() as client:
            session, turn, content = self.paths()
            for path in (session, turn):
                response = client.get(path, headers=AUTHORIZATION)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn(self.artifact.artifact_version_id, response.text)
            response = client.get(content, headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.content, self.content)
            self.assertEqual(client.get(content).status_code, 401)

    def test_owner_loss_during_download_recheck_releases_no_bytes(self):
        self.acquire()
        read = LocalObjectStore.get_bounded

        def lose_owner(objects, object_id, **kwargs):
            content = read(objects, object_id, **kwargs)
            if object_id.value == self.artifact.content_object_id:
                self.remove_owner()
            return content

        with self.client() as client, patch.object(LocalObjectStore, "get_bounded", lose_owner):
            response = client.get(self.paths()[2], headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn(self.content, response.content)

    def _assert_usage_owner_loss(self, index):
        self.acquire()
        observe = projections._observe_usage

        def lose_owner(*args):
            self.remove_owner()
            return observe(*args)

        with self.client() as client, patch.object(projections, "_observe_usage", lose_owner):
            response = client.get(self.paths()[index], headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 503, response.text)
            self.assertNotIn(self.artifact.artifact_version_id, response.text)

    def test_owner_loss_during_turn_usage_enrichment_withholds_metadata(self):
        self._assert_usage_owner_loss(1)

    def test_owner_loss_during_session_usage_enrichment_withholds_metadata(self):
        self._assert_usage_owner_loss(0)

    def reuse_as_accepted_attachment(self):
        artifact = self.acquire()
        self.accepted_attachments = (artifact.attachment(),)
        with self.writer.transaction() as scope:
            job = self.writer.runtime.create_job(job_type="fixture.reuse", payload={})
            run = self.writer.runtime.create_run(job_id=job.id)
            self.record = self.create_record(scope, job, run)

    def test_later_explicit_attachment_retains_private_canonical_snapshot(self):
        self.reuse_as_accepted_attachment()
        with self.client() as client:
            response = client.get(self.paths()[1], headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["acquired_artifacts"], [])
            self.assertEqual(
                response.json()["attachments"][0]["artifact_id"], self.artifact.artifact_id
            )
            response = client.get(self.paths()[2], headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, self.content)

    def test_reused_input_owner_loss_during_turn_enrichment_withholds_metadata(self):
        self.reuse_as_accepted_attachment()
        self._assert_reused_owner_loss(1)

    def test_reused_input_owner_loss_during_session_enrichment_withholds_metadata(self):
        self.reuse_as_accepted_attachment()
        self._assert_reused_owner_loss(0)

    def _assert_reused_owner_loss(self, index):
        observe = projections._observe_usage

        def lose_owner(*args):
            self.remove_owner()
            return observe(*args)

        with self.client() as client, patch.object(projections, "_observe_usage", lose_owner):
            response = client.get(self.paths()[index], headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn(self.artifact.artifact_version_id, response.text)

    def test_foreign_turn_coordinates_cannot_reveal_artifact(self):
        self.acquire()
        with self.client() as client:
            path = self.paths()[2].replace(self.record.conversation_id, str(uuid4()))
            response = client.get(path, headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertNotIn(self.content, response.content)
