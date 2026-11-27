"""Canonical acquired snapshots remain inspectable and explicitly reusable."""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.context.artifact_graph import (
    _require_current_attachment_graph,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionNotFound,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.personal import artifacts as personal_artifacts
from branespace.app.services.agents.sessions.personal.storage import PersonalTurnAccess
from branespace.app.services.agents.sessions.projections import queries
from branespace.app.services.agents.sessions.projections.acquired_artifacts import (
    read_acquired_artifacts,
)
from branespace.app.services.agents.tools.execution.artifact_custody import (
    RunArtifactCustodyUnavailable,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnState,
    validate_agent_session_turn_attachments,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_EVENT_SOURCE,
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_INTENT_SCHEMA_ID,
    ACQUISITION_RELATION_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
    ACQUISITION_TERMINAL_SCHEMA_ID,
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
    ComputerArtifactAcquisitionIntent,
    ComputerArtifactAcquisitionTerminal,
    acquisition_relation_participants,
)
from tests.integration.agents.function_tools.execution import (
    test_artifact_custody as custody_fixture,
)
from tests.integration.agents.function_tools.execution.test_artifact_acquisition_lifecycle import (
    _metadata,
)

DIGEST = custody_fixture.DIGEST


class AcquiredArtifactProjectionTests(unittest.TestCase):
    execution_profile = OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE

    def setUp(self):
        self.fixture = custody_fixture.RunArtifactCustodyTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.home = self.fixture.home
        self.connection = self.fixture.connection
        self.runtime = SQLiteRuntimeStore(self.connection)
        job = self.runtime.create_job(job_type="fixture.acquired_projection", payload={})
        run = self.runtime.create_run(job_id=job.id)
        self.fixture.identity = replace(self.fixture.identity, job_id=job.id, run_id=run.id)
        self.record = SimpleNamespace(
            execution_profile=self.execution_profile,
            turn_id=self.fixture.identity.turn_id,
            job_id=job.id,
            run_id=run.id,
            agent_run_invocation_id=str(uuid4()),
            selection=SimpleNamespace(
                preset_id="fixture-profile",
                preset_revision=DIGEST,
                preset_display_name="Fixture",
                agent_provider_id="ai.example.agent.run",
                agent_provider_plugin_id=self.fixture.identity.actor_id,
                model_provider_id="ai.example.model.infer",
                model_provider_plugin_id="ai.example.model",
                model_id="fixture-model",
            ),
            accepted_event_sequence=1,
            attachments=(),
            state=AgentSessionTurnState.FAILED,
            conversation_id=str(uuid4()),
            revision=3,
            submitted_message_id=str(uuid4()),
            submitted_content_object_id=ObjectId.from_bytes(b"submitted").value,
            attachment_egress_confirmed=False,
            output_message_id=None,
            output_content_object_id=None,
            move_id=None,
            reason_code="fixture_failed",
            reason="Fixture failure after acquisition.",
            latest_event_sequence=2,
            created_at="2026-09-26T00:00:00.000Z",
            updated_at="2026-09-26T00:00:01.000Z",
            started_at="2026-09-26T00:00:00.000Z",
            terminal_at="2026-09-26T00:00:01.000Z",
        )
        self.connection.commit()
        storage = SQLiteConversationSession(self.connection)
        principal = require_personal_scope(storage)
        self.context = SimpleNamespace(
            session=storage,
            principal_scope=principal,
            turns=PersonalTurnAccess(
                storage.personal_turns, principal, (self.execution_profile,), None
            ),
        )
        self.service = AgentSessionService(app_home=self.home, plugin_source_roots=())

    def receipt(self, content):
        metadata = _metadata() | {
            "execution_profile": self.execution_profile,
            "invocation_id": self.record.agent_run_invocation_id,
            "agent_provider_plugin_id": self.fixture.identity.actor_id,
            "binding_digest": DIGEST,
            "role_binding_digest": DIGEST,
        }
        operation_id = str(uuid4())
        with self.fixture.transactions.transaction() as scope:
            move = self.runtime.create_move(
                run_id=self.record.run_id,
                move_type=COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
                payload=metadata,
            )
            intent = self.fixture.events.append(
                event_type=ACQUISITION_INTENT_EVENT_TYPE,
                source=ACQUISITION_EVENT_SOURCE,
                actor_id=self.fixture.identity.actor_id,
                payload=ComputerArtifactAcquisitionIntent(
                    metadata
                    | {
                        "schema_id": ACQUISITION_INTENT_SCHEMA_ID,
                        "job_id": self.record.job_id,
                        "run_id": self.record.run_id,
                        "move_id": move.id,
                        "operation_id": operation_id,
                        "source_binding_digest": DIGEST,
                        "request_commitment": DIGEST,
                        "read_approval_id": str(uuid4()),
                        "acquisition_provider_id": "ai.example.computer.acquire",
                        "acquisition_provider_plugin_id": metadata["computer_provider_plugin_id"],
                        "acquisition_contract_id": "computer.artifact.acquire.v1",
                        "acquisition_contract_digest": DIGEST,
                        "requested_max_bytes": 1024,
                    }
                ).payload,
            )
            common = (
                "invocation_id",
                "job_id",
                "run_id",
                "move_id",
                "operation_id",
                "execution_profile",
                "binding_digest",
                "source_binding_digest",
                "request_commitment",
                "read_approval_id",
                "payload_persisted",
                "response_data_persisted",
            )
            terminal = self.fixture.events.append(
                event_type=ACQUISITION_TERMINAL_EVENT_TYPE,
                source=ACQUISITION_EVENT_SOURCE,
                actor_id=self.fixture.identity.actor_id,
                payload=ComputerArtifactAcquisitionTerminal(
                    {key: intent.payload[key] for key in common}
                    | {
                        "schema_id": ACQUISITION_TERMINAL_SCHEMA_ID,
                        "schema_version": 1,
                        "intent_event_id": intent.id,
                        "state": "acquired",
                        "content_commitment": "sha256:" + ObjectId.from_bytes(content).value,
                        "content_size_bytes": len(content),
                    }
                ).payload,
            )
            relation = self.fixture.registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=ACQUISITION_RELATION_TYPE,
                participants=acquisition_relation_participants(
                    move_id=move.id, intent_event_id=intent.id, terminal_event_id=terminal.id
                ),
                actor_id=self.fixture.identity.actor_id,
            )
            self.runtime.update_move_state(move_id=move.id, state=MoveState.COMPLETED)
        return operation_id, terminal, relation

    def acquire(self, content=b"immutable snapshot"):
        operation_id, terminal, relation = self.receipt(content)
        custody = self.fixture.custody()
        artifact = self.fixture.acquire(custody, content=content, operation_id=operation_id)
        custody.close()
        return artifact, terminal, relation

    def project(self):
        return read_acquired_artifacts(
            storage=self.context.session,
            principal_scope=self.context.principal_scope,
            app_home=self.home,
            record=self.record,
        )

    def turn_view(self):
        with self.context.session.read_snapshot():
            return queries._turn_view(self.home, self.record, context=self.context)

    def test_private_owner_loss_withholds_acquired_metadata(self):
        artifact, *_ = self.acquire()
        self.connection.execute(
            "DELETE FROM resource_ownerships WHERE resource_id=?", (artifact.artifact_id,)
        )
        self.connection.commit()
        with self.assertRaises(AgentSessionUnavailable):
            self.project()

    def test_known_acquisition_is_readable_after_failed_or_unknown_turn_without_disclosure(self):
        content = b"known snapshot before later failure"
        artifact, *_ = self.acquire(content)
        for state in (AgentSessionTurnState.FAILED, AgentSessionTurnState.OUTCOME_UNKNOWN):
            with self.subTest(state=state):
                self.record.state = state
                self.assertEqual(self.project(), (artifact.attachment(),))
                view = self.turn_view()
                self.assertIsNone(view.acquired_artifacts_error)
                self.assertEqual(
                    view.acquired_artifacts[0].artifact_version_id, artifact.artifact_version_id
                )
                self.assertEqual(view.attachments, ())
                self.assertEqual(view.output_artifacts, ())
                self.assertFalse(view.attachment_egress_confirmed)
                with (
                    patch.object(personal_artifacts, "_private_turn", return_value=self.record),
                ):
                    selected = self.service.read_artifact_content(
                        session_id=self.record.conversation_id,
                        turn_id=self.record.turn_id,
                        artifact_version_id=artifact.artifact_version_id,
                    )
                    self.assertEqual(selected.content, content)
                    with self.assertRaises(AgentSessionNotFound):
                        self.service.read_artifact_content(
                            session_id=self.record.conversation_id,
                            turn_id=self.record.turn_id,
                            artifact_version_id=str(uuid4()),
                        )

    def test_denied_read_and_known_read_without_committed_import_project_nothing(self):
        custody = self.fixture.custody()
        with self.assertRaisesRegex(RunArtifactCustodyUnavailable, "acquisition_unproved"):
            custody.admit_acquired(
                content=b"denied",
                display_name="denied.png",
                media_type="image/png",
                acquisition_operation_id=str(uuid4()),
                source_binding_digest=DIGEST,
            )
        self.assertEqual(self.project(), ())
        self.receipt(b"read but import never committed")
        self.assertEqual(self.project(), ())
        view = self.turn_view()
        self.assertEqual(view.acquired_artifacts, ())
        self.assertIsNone(view.acquired_artifacts_error)

    def test_corrupted_metadata_relation_or_terminal_rejects_projection(self):
        artifact, terminal, read_relation = self.acquire()
        event = self.fixture.events.get_event(artifact.acquisition_event_id)
        # Simulate persisted corruption only in this disposable fixture database.
        self.connection.execute("DROP TRIGGER events_no_update")
        mutations = (
            (
                "metadata",
                "UPDATE events SET payload_json = ? WHERE id = ?",
                (
                    json.dumps(to_json_compatible(event.payload) | {"unexpected": "rejected"}),
                    event.id,
                ),
            ),
            (
                "boolean_schema_version",
                "UPDATE events SET payload_json = ? WHERE id = ?",
                (
                    json.dumps(to_json_compatible(event.payload) | {"schema_version": True}),
                    event.id,
                ),
            ),
            ("turn_relation", "DELETE FROM relations WHERE id = ?", (artifact.relation_id,)),
            ("read_relation", "DELETE FROM relations WHERE id = ?", (read_relation.id,)),
            (
                "terminal",
                "UPDATE events SET payload_json = ? WHERE id = ?",
                (json.dumps(dict(terminal.payload) | {"content_commitment": DIGEST}), terminal.id),
            ),
        )
        for name, statement, parameters in mutations:
            with self.subTest(corruption=name):
                self.connection.execute("SAVEPOINT corrupt_acquired_fixture")
                try:
                    self.connection.execute(statement, parameters)
                    with self.assertRaises(AgentSessionUnavailable):
                        self.project()
                finally:
                    self.connection.execute("ROLLBACK TO corrupt_acquired_fixture")
                    self.connection.execute("RELEASE corrupt_acquired_fixture")
        self.assertEqual(self.project(), (artifact.attachment(),))
        self.connection.execute(mutations[-1][1], mutations[-1][2])
        self.connection.commit()
        self.assertEqual(
            queries._read_acquired_artifacts(self.home, self.record, context=self.context),
            ((), "Acquired file metadata could not be verified."),
        )
        view = self.turn_view()
        self.assertEqual(view.acquired_artifacts, ())
        self.assertEqual(
            view.acquired_artifacts_error, "Acquired file metadata could not be verified."
        )
        with (
            patch.object(personal_artifacts, "_private_turn", return_value=self.record),
            self.assertRaises(AgentSessionUnavailable),
        ):
            self.service.read_artifact_content(
                session_id=self.record.conversation_id,
                turn_id=self.record.turn_id,
                artifact_version_id=artifact.artifact_version_id,
            )

    def test_later_explicit_attachment_uses_old_bytes_after_source_path_changes(self):
        source = self.home / "source.png"
        source.write_bytes(b"original source snapshot")
        artifact, *_ = self.acquire(source.read_bytes())
        source.write_bytes(b"replacement at the same path")
        selected = validate_agent_session_turn_attachments(
            self.project(), attachment_egress_confirmed=True
        )
        _require_current_attachment_graph(
            self.context.session, app_home=self.home, attachments=selected
        )
        workspace = AgentSessionOperationWorkspace.prepare(
            home=self.home, turn_id=str(uuid4()), attachments=selected
        )
        self.assertEqual(
            (workspace.inputs / "01-image.png").read_bytes(), b"original source snapshot"
        )
        self.assertNotEqual((workspace.inputs / "01-image.png").read_bytes(), source.read_bytes())
        self.assertEqual(selected[0].artifact_version_id, artifact.artifact_version_id)
        self.assertEqual(self.record.attachments, ())


class InstructionAcquiredArtifactProjectionTests(AcquiredArtifactProjectionTests):
    execution_profile = INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE
