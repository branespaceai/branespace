from __future__ import annotations

import unittest
from dataclasses import dataclass
from dataclasses import replace as dataclass_replace
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.inspection import (
    SequentialRunComputerOperationInspector,
)
from branespace.data_layer.sqlite.agents.delegations import (
    SQLiteSequentialRunComputerExecutionStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.computer_executions import SQLiteComputerExecutionStore
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SequentialRunDelegation,
    SequentialRunDelegationScope,
    SequentialRunDelegationState,
    clear_sequential_run_delegation_active_operation,
    new_active_sequential_run_delegation,
    reserve_sequential_run_delegation_operation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
    SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_LIMITS_SCHEMA_ID,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    SequentialRunComputerExecutionIntent,
    SequentialRunComputerLimits,
    SequentialRunComputerOperationRecord,
    SequentialRunComputerPolicy,
    build_sequential_run_computer_execution_intent,
    build_sequential_run_computer_execution_terminal,
    create_intent_sequential_run_computer_operation,
    seal_sequential_run_computer_policy,
    sequential_run_computer_execution_relation_participants,
    sequential_run_computer_operation_request_commitment,
    terminalize_sequential_run_computer_operation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    MODEL_INFER_CONTRACT_DIGEST,
    AgentRunSequentialRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
    sequential_agent_run_job_metadata,
    sequential_computer_binding_digest,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
    JobState,
    RunState,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationState,
    ComputerExecutionPersistenceError,
)
from tests.support.agents.sequential.operation_inspection import (
    assert_private_operation_inspection,
)
from tests.support.agents.storage_inspection.computer import (
    SQLiteSequentialRunComputerOperationInspectionSnapshotReader,
)
from tests.support.computer.persistence.sqlite import (
    ONE_MINUTE_LATER,
    _ComputerExecutionSQLiteFixtureMixin,
    _prepared_challenge,
    _uuid,
)

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)
_PRINCIPAL_DIGEST = "sha256:" + ("3" * 64)
_MANIFEST_DIGEST = "sha256:" + ("4" * 64)
_ARTIFACT_REVISION = "sha256:" + ("5" * 64)
_DESCRIPTOR_DIGEST = "sha256:" + ("6" * 64)
_INTENT_AT = "2026-07-26T12:00:03Z"
_TERMINAL_AT = "2026-07-26T12:00:04Z"


@dataclass(frozen=True, slots=True)
class _SequentialFixture:
    active: SequentialRunDelegation
    operation_id: str
    move_id: str
    agent_binding_digest: str
    binding: dict[str, object]
    policy: SequentialRunComputerPolicy
    limits: SequentialRunComputerLimits


@dataclass(frozen=True, slots=True)
class _RecordedIntent:
    delegation: SequentialRunDelegation
    intent: SequentialRunComputerExecutionIntent
    intent_event_id: str
    operation: SequentialRunComputerOperationRecord


class _SequentialRunComputerOperationSQLiteFixture(
    _ComputerExecutionSQLiteFixtureMixin,
):
    def setUp(self) -> None:
        super().setUp()
        self.delegations = SQLiteSequentialRunDelegationStore(
            self.connection,
            transactions=self.transactions,
        )
        self.run_operations = SQLiteSequentialRunComputerExecutionStore(
            self.connection,
            transactions=self.transactions,
        )

    def _assert_operation_round_trips_terminalizes_and_releases_for_direct_use(self) -> None:
        direct = self._approve(
            self._prepare(
                _prepared_challenge(
                    901,
                    physical_resource_lock_id="shared-run-first-resource",
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id=direct.physical_resource_lock_id,
            identity=810,
        )
        recorded = self._record_run_intent(fixture)
        self._reopen_database()

        self.assertEqual(
            self.run_operations.get_operation(recorded.operation.operation_id),
            recorded.operation,
        )
        reservation = self.run_operations.get_physical_resource_reservation(
            direct.physical_resource_lock_id
        )
        self.assertIsNotNone(reservation)
        assert reservation is not None
        self.assertEqual(
            reservation.operation_schema_id,
            "computer.execute.operation_record.run_delegated.v1",
        )
        self.assertIn(
            direct.physical_resource_lock_id,
            self.store.list_quarantining_physical_resource_lock_ids(),
        )
        candidate = _prepared_challenge(
            903,
            physical_resource_lock_id="shared-run-first-resource",
        )
        self.assertEqual(
            candidate.physical_resource_lock_id,
            direct.physical_resource_lock_id,
        )
        self.assertEqual(
            self._prepare_result(candidate).state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )

        with self.assertRaises(ComputerExecutionPersistenceError):
            self._record_intent(
                direct,
                authority_id=_uuid(901_001),
                operation_id=_uuid(901_002),
                recorded_at=ONE_MINUTE_LATER,
            )

        terminal = self._terminalize_run_operation(recorded)
        self.assertEqual(self.run_operations.get_operation(terminal.operation_id), terminal)
        self.assertIsNone(
            self.run_operations.get_physical_resource_reservation(direct.physical_resource_lock_id)
        )
        self.assertNotIn(
            direct.physical_resource_lock_id,
            self.store.list_quarantining_physical_resource_lock_ids(),
        )

        _, _, direct_operation, _ = self._record_intent(
            direct,
            authority_id=_uuid(901_001),
            operation_id=_uuid(901_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        reservation = self.run_operations.get_physical_resource_reservation(
            direct.physical_resource_lock_id
        )
        self.assertIsNotNone(reservation)
        assert reservation is not None
        self.assertEqual(reservation.operation_id, direct_operation.operation_id)
        self.assertEqual(
            reservation.operation_schema_id,
            "computer.execute.operation_record.v1",
        )

    def _assert_private_operation_inspection_classifies_live_unknown_invalid_and_missing(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("d" * 64),
            identity=811,
        )
        recorded = self._record_run_intent(fixture)
        assert_private_operation_inspection(
            case=self,
            app_home=self.app_home,
            connection=self.connection,
            operation=recorded.operation,
            missing_operation_id=_uuid(811_999),
        )

    def _job_created_event_row(self, *, job_id: str):
        rows = self.connection.execute(
            """
            SELECT id, actor_id, payload_json
            FROM events
            WHERE event_type = ?
              AND source = ?
              AND json_extract(payload_json, '$.job_id') = ?
            """,
            (JOB_CREATED_EVENT_TYPE, RUNTIME_EVENT_SOURCE, job_id),
        ).fetchall()
        self.assertEqual(len(rows), 1)
        return rows[0]

    def _assert_private_operation_inspection_rejects_move_lifecycle_corruption(self) -> None:
        for offset, corruption in enumerate(("deleted", "forged", "reordered")):
            with self.subTest(corruption=corruption):
                fixture = self._initialize_sequential_fixture(
                    physical_resource_lock_id="sha256:" + (f"{offset + 1:x}" * 64),
                    identity=812 + (offset * 10),
                )
                recorded = self._record_run_intent(fixture)
                rows = self.connection.execute(
                    """
                    SELECT sequence, id, event_type
                    FROM events
                    WHERE event_type IN (?, ?)
                      AND json_extract(payload_json, '$.move_id') = ?
                    ORDER BY sequence
                    """,
                    (
                        MOVE_CREATED_EVENT_TYPE,
                        MOVE_STATE_CHANGED_EVENT_TYPE,
                        fixture.move_id,
                    ),
                ).fetchall()
                self.assertEqual(len(rows), 2)
                # Simulate an already corrupt database, past native mutation
                # guards, so the independent inspector must still reject it.
                self.connection.commit()
                self.connection.execute("PRAGMA foreign_keys = OFF")
                self.connection.execute("DROP TRIGGER IF EXISTS events_no_update")
                self.connection.execute("DROP TRIGGER IF EXISTS events_no_delete")
                if corruption == "deleted":
                    self.connection.execute("DELETE FROM events WHERE id = ?", (rows[0]["id"],))
                elif corruption == "forged":
                    self.connection.execute(
                        "UPDATE events SET actor_id = 'plugin.agent.forged' WHERE id = ?",
                        (rows[0]["id"],),
                    )
                else:
                    temporary = self.connection.execute(
                        "SELECT MAX(sequence) + 100 FROM events"
                    ).fetchone()[0]
                    self.connection.execute(
                        "UPDATE events SET sequence = ? WHERE id = ?",
                        (temporary, rows[0]["id"]),
                    )
                    self.connection.execute(
                        "UPDATE events SET sequence = ? WHERE id = ?",
                        (rows[0]["sequence"], rows[1]["id"]),
                    )
                    self.connection.execute(
                        "UPDATE events SET sequence = ? WHERE id = ?",
                        (rows[1]["sequence"], rows[0]["id"]),
                    )
                self.connection.commit()
                self.connection.execute("PRAGMA foreign_keys = ON")

                invalid = SequentialRunComputerOperationInspector(
                    SQLiteSequentialRunComputerOperationInspectionSnapshotReader(
                        app_home=self.app_home
                    )
                ).inspect(operation_id=recorded.operation.operation_id)
                self.assertEqual(
                    (invalid.validation_state, invalid.reason_code, invalid.record),
                    ("invalid", "structural_invalid", None),
                )

    def _assert_private_operation_inspection_rejects_immutable_scope_copy_mismatch(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("4" * 64),
            identity=845,
        )
        recorded = self._record_run_intent(fixture)
        snapshot = SQLiteSequentialRunComputerOperationInspectionSnapshotReader(
            app_home=self.app_home
        ).read_sequential_run_computer_operation_inspection_snapshot(
            operation_id=recorded.operation.operation_id
        )
        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        assert snapshot.job is not None
        assert snapshot.move is not None
        assert snapshot.delegation is not None

        scope_payload = dict(snapshot.delegation.scope.payload)
        scope_payload["command_origin"] = "local.http"
        scope = SequentialRunDelegationScope(scope_payload)
        digest = scope.digest
        operation = SequentialRunComputerOperationRecord(
            {**snapshot.operation.payload, "delegation_scope_digest": digest}
        )
        job = dataclass_replace(
            snapshot.job,
            payload={**snapshot.job.payload, "delegation_scope_digest": digest},
        )
        move = dataclass_replace(
            snapshot.move,
            payload={**snapshot.move.payload, "delegation_scope_digest": digest},
        )
        events = tuple(
            dataclass_replace(
                event,
                payload={**event.payload, "delegation_scope_digest": digest},
            )
            for event in snapshot.events
        )
        lifecycle = tuple(
            dataclass_replace(
                event,
                payload={**event.payload, "payload": dict(move.payload)},
            )
            if event.event_type == MOVE_CREATED_EVENT_TYPE
            else event
            for event in snapshot.move_lifecycle_events
        )
        contradictory = dataclass_replace(
            snapshot,
            operation=operation,
            job=job,
            move=move,
            delegation=dataclass_replace(
                snapshot.delegation,
                scope=scope,
                delegation_scope_digest=digest,
            ),
            active_operation=operation,
            events=events,
            move_lifecycle_events=lifecycle,
        )
        invalid = SequentialRunComputerOperationInspector(
            _FixedOperationSnapshotReader(contradictory)
        ).inspect(operation_id=operation.operation_id)
        self.assertEqual(
            (invalid.validation_state, invalid.reason_code, invalid.record),
            ("invalid", "structural_invalid", None),
        )

    def _assert_private_operation_inspection_rejects_terminal_root_with_open_delegation(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("5" * 64),
            identity=855,
        )
        recorded = self._record_run_intent(fixture)
        terminal = self._terminalize_run_operation(recorded)
        reader = SQLiteSequentialRunComputerOperationInspectionSnapshotReader(
            app_home=self.app_home
        )
        snapshot = reader.read_sequential_run_computer_operation_inspection_snapshot(
            operation_id=terminal.operation_id
        )
        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        assert snapshot.job is not None
        assert snapshot.run is not None
        valid = SequentialRunComputerOperationInspector(
            _FixedOperationSnapshotReader(snapshot)
        ).inspect(operation_id=terminal.operation_id)
        self.assertEqual((valid.validation_state, valid.reason_code), ("valid", None))

        contradictory = dataclass_replace(
            snapshot,
            job=dataclass_replace(snapshot.job, state=JobState.COMPLETED),
            run=dataclass_replace(snapshot.run, state=RunState.COMPLETED),
        )
        invalid = SequentialRunComputerOperationInspector(
            _FixedOperationSnapshotReader(contradictory)
        ).inspect(operation_id=terminal.operation_id)
        self.assertEqual(
            (invalid.validation_state, invalid.reason_code, invalid.record),
            ("invalid", "structural_invalid", None),
        )

    def _initialize_sequential_fixture(
        self,
        *,
        physical_resource_lock_id: str,
        identity: int,
    ) -> _SequentialFixture:
        limits = _limits()
        policy = _policy(limits)
        binding = _binding(
            physical_resource_lock_id=physical_resource_lock_id,
            policy=policy,
            limits=limits,
        )
        agent_binding = _agent_binding(computer_binding=binding)
        delegation_id = _uuid(identity + 1)
        invocation_id = _uuid(identity + 2)
        job_id = _uuid(identity + 3)
        run_id = _uuid(identity + 4)
        operation_id = _uuid(identity + 5)
        move_id = _uuid(identity + 6)
        scope = SequentialRunDelegationScope(
            {
                "schema_id": "computer.execute.run_delegation_scope.v1",
                "schema_version": 1,
                "delegation_id": delegation_id,
                "actor_id": SEQUENTIAL_RUN_ACTOR_ID,
                "command_origin": "local.cli",
                "authority_scope": "app_home:/tmp/brane",
                "challenge_id": _uuid(identity),
                "invocation_id": invocation_id,
                "job_id": job_id,
                "run_id": run_id,
                "execution_profile": (
                    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
                ),
                "agent_binding_digest": agent_binding.digest,
                "computer_binding_digest": sequential_computer_binding_digest(binding),
                "physical_resource_lock_id": physical_resource_lock_id,
                "principal_digest": _PRINCIPAL_DIGEST,
                "policy_digest": policy.digest,
                "limits_digest": limits.digest,
                "predicate_count": 1,
                "plan_commitment": _PLAN_COMMITMENT,
                "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
                "allowance_total": 2,
                "concurrency": 1,
                "issued_at": "2026-07-26T12:00:00Z",
                "approved_at": "2026-07-26T12:00:01Z",
                "consumed_at": "2026-07-26T12:00:02Z",
                "expires_at": "2026-07-26T12:10:02Z",
            }
        )
        active = new_active_sequential_run_delegation(scope)
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
        authority_scope = sequential_agent_run_authority_scope(
            initiator=initiator,
            binding=agent_binding,
            plan_commitment=_PLAN_COMMITMENT,
        )
        job_payload = sequential_agent_run_job_metadata(
            invocation_id=invocation_id,
            initiator=initiator,
            binding=agent_binding,
            authority_scope=authority_scope,
            delegation_id=delegation_id,
            delegation_scope_digest=active.delegation_scope_digest,
            plan_commitment=_PLAN_COMMITMENT,
        )
        with self.transactions.transaction() as transaction_scope:
            self.connection.execute(
                """
                INSERT INTO jobs (id, job_type, state, payload_json)
                VALUES (?, 'agent.run.v1', 'running', ?)
                """,
                (job_id, encode_canonical_json(job_payload)),
            )
            self.events.append(
                event_type=JOB_CREATED_EVENT_TYPE,
                actor_id=initiator.actor_id,
                source=RUNTIME_EVENT_SOURCE,
                payload={
                    "job_id": job_id,
                    "job_type": "agent.run.v1",
                    "state": "queued",
                    "payload": dict(job_payload),
                },
            )
            self.connection.execute(
                "INSERT INTO runs (id, job_id, state) VALUES (?, ?, 'running')",
                (run_id, job_id),
            )
            self.delegations.create(
                scope=transaction_scope,
                delegation=active,
            )
        return _SequentialFixture(
            active=active,
            operation_id=operation_id,
            move_id=move_id,
            agent_binding_digest=agent_binding.digest,
            binding=binding,
            policy=policy,
            limits=limits,
        )

    def _record_run_intent(
        self,
        fixture: _SequentialFixture,
        *,
        actor_id: str | None = "plugin.agent.example",
    ) -> _RecordedIntent:
        with self.transactions.transaction() as transaction_scope:
            reserved = reserve_sequential_run_delegation_operation(
                fixture.active,
                expected_revision=fixture.active.revision,
                operation_id=fixture.operation_id,
                transitioned_at=_INTENT_AT,
            )
            self.delegations.compare_and_set(
                scope=transaction_scope,
                expected_revision=fixture.active.revision,
                expected_state=SequentialRunDelegationState.ACTIVE,
                replacement=reserved,
            )
            job = SQLiteRuntimeStore(self.connection).get_job(fixture.active.scope.job_id)
            assert job is not None
            job_metadata = job.payload
            move_metadata = {
                "schema_id": "agent.run.sequential.move_metadata.v1",
                "schema_version": 1,
                "invocation_id": job_metadata["invocation_id"],
                "agent_provider_id": job_metadata["agent_provider_id"],
                "agent_provider_plugin_id": job_metadata["agent_provider_plugin_id"],
                "execution_profile": job_metadata["execution_profile"],
                "binding_digest": job_metadata["binding_digest"],
                "authority_scope_schema_id": job_metadata["authority_scope_schema_id"],
                "authority_scope_digest": job_metadata["authority_scope_digest"],
                "delegation_id": reserved.delegation_id,
                "delegation_scope_digest": reserved.delegation_scope_digest,
                "delegation_revision_at_admission": reserved.revision,
                "move_role": "computer_execution",
                "role_binding_digest": sequential_computer_binding_digest(fixture.binding),
                "computer_provider_id": fixture.binding["provider_id"],
                "computer_provider_plugin_id": fixture.binding["provider_plugin_id"],
                "resource_reference": fixture.binding["resource_reference"],
                "allowance_ordinal": reserved.allowance_reserved,
                "payload_persisted": False,
                "response_data_persisted": False,
            }
            self.connection.execute(
                """
                INSERT INTO moves (
                    id, run_id, sequence, move_type, state, payload_json
                ) VALUES (?, ?, 1, 'agent.run.computer_execution.v1', 'pending', ?)
                """,
                (
                    fixture.move_id,
                    fixture.active.scope.run_id,
                    encode_canonical_json(move_metadata),
                ),
            )
            self.connection.execute(
                "UPDATE moves SET state = 'running' WHERE id = ?",
                (fixture.move_id,),
            )
            lifecycle_actor = job_metadata["agent_provider_plugin_id"]
            self.events.append(
                event_type=MOVE_CREATED_EVENT_TYPE,
                actor_id=lifecycle_actor,
                source=RUNTIME_EVENT_SOURCE,
                payload={
                    "move_id": fixture.move_id,
                    "run_id": fixture.active.scope.run_id,
                    "sequence": 1,
                    "move_type": "agent.run.computer_execution.v1",
                    "state": "pending",
                    "payload": move_metadata,
                },
            )
            self.events.append(
                event_type=MOVE_STATE_CHANGED_EVENT_TYPE,
                actor_id=lifecycle_actor,
                source=RUNTIME_EVENT_SOURCE,
                payload={
                    "move_id": fixture.move_id,
                    "run_id": fixture.active.scope.run_id,
                    "from_state": "pending",
                    "to_state": "running",
                },
            )
            request = _request()
            intent = build_sequential_run_computer_execution_intent(
                delegation=reserved,
                operation_id=fixture.operation_id,
                invocation_id=fixture.active.scope.invocation_id,
                job_id=fixture.active.scope.job_id,
                run_id=fixture.active.scope.run_id,
                move_id=fixture.move_id,
                move_sequence=1,
                agent_binding_digest=fixture.agent_binding_digest,
                binding=fixture.binding,
                policy=fixture.policy,
                limits=fixture.limits,
                operation_request_commitment=(
                    sequential_run_computer_operation_request_commitment(
                        challenge_token=_TOKEN,
                        operation_id=fixture.operation_id,
                        delegation_id=fixture.active.delegation_id,
                        allowance_ordinal=1,
                        request=request,
                    )
                ),
                recorded_at=_INTENT_AT,
            )
            intent_event = self.events.append(
                event_type=SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
                actor_id=actor_id,
                source=SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
                payload=intent.payload,
            )
            operation = create_intent_sequential_run_computer_operation(
                intent=intent,
                intent_event_id=intent_event.id,
            )
            persisted = self.run_operations.create_intent_operation(
                scope=transaction_scope,
                operation=operation,
            )
        return _RecordedIntent(
            delegation=reserved,
            intent=intent,
            intent_event_id=intent_event.id,
            operation=persisted,
        )

    def _terminalize_run_operation(
        self,
        recorded: _RecordedIntent,
        *,
        actor_id: str | None = "plugin.agent.example",
    ) -> SequentialRunComputerOperationRecord:
        response = ComputerExecutionResponse.from_payload(
            {
                "schema_version": 1,
                "outcome": "completed",
                "termination": {"kind": "exit_code", "code": 0},
                "stdout": {"data_base64": "", "byte_count": 0, "complete": True},
                "stderr": {"data_base64": "", "byte_count": 0, "complete": True},
            },
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        terminal = build_sequential_run_computer_execution_terminal(
            intent=recorded.intent,
            intent_event_id=recorded.intent_event_id,
            response=response,
            recorded_at=_TERMINAL_AT,
        )
        with self.transactions.transaction() as transaction_scope:
            terminal_event = self.events.append(
                event_type=SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
                actor_id=actor_id,
                source=SEQUENTIAL_RUN_COMPUTER_EVENT_SOURCE,
                payload=terminal.payload,
            )
            replacement = terminalize_sequential_run_computer_operation(
                recorded.operation,
                terminal=terminal,
                terminal_event_id=terminal_event.id,
            )
            persisted = self.run_operations.terminalize_operation(
                scope=transaction_scope,
                expected=recorded.operation,
                replacement=replacement,
            )
            SQLiteRelationStore(self.connection).create_relation(
                relation_id=str(uuid4()),
                relation_type=SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
                participants=sequential_run_computer_execution_relation_participants(
                    move_id=recorded.operation.payload["move_id"],
                    intent_event_id=recorded.intent_event_id,
                    terminal_event_id=terminal_event.id,
                ),
                source_event_id=terminal_event.id,
            )
            self.connection.execute(
                "UPDATE moves SET state = 'completed' WHERE id = ?",
                (recorded.operation.payload["move_id"],),
            )
            job = SQLiteRuntimeStore(self.connection).get_job(recorded.operation.payload["job_id"])
            assert job is not None
            self.events.append(
                event_type=MOVE_STATE_CHANGED_EVENT_TYPE,
                actor_id=job.payload["agent_provider_plugin_id"],
                source=RUNTIME_EVENT_SOURCE,
                payload={
                    "move_id": recorded.operation.payload["move_id"],
                    "run_id": recorded.operation.payload["run_id"],
                    "from_state": "running",
                    "to_state": "completed",
                },
            )
            cleared = clear_sequential_run_delegation_active_operation(
                recorded.delegation,
                expected_revision=recorded.delegation.revision,
                operation_id=recorded.operation.operation_id,
                transitioned_at=_TERMINAL_AT,
            )
            self.delegations.compare_and_set(
                scope=transaction_scope,
                expected_revision=recorded.delegation.revision,
                expected_state=recorded.delegation.state,
                replacement=cleared,
            )
            return persisted

    def _reopen_database(self) -> None:
        self.connection.close()
        self.connection = connect_existing_database(database_path(self.app_home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLiteComputerExecutionStore(
            self.connection,
            transactions=self.transactions,
        )
        self.events = SQLiteEventStore(self.connection)
        self.delegations = SQLiteSequentialRunDelegationStore(
            self.connection,
            transactions=self.transactions,
        )
        self.run_operations = SQLiteSequentialRunComputerExecutionStore(
            self.connection,
            transactions=self.transactions,
        )


class SequentialRunComputerOperationSQLiteProjectionTests(
    _SequentialRunComputerOperationSQLiteFixture,
    unittest.TestCase,
):
    def test_operation_round_trips_terminalizes_and_releases_for_direct_use(self) -> None:
        self._assert_operation_round_trips_terminalizes_and_releases_for_direct_use()

    def test_private_operation_inspection_classifies_live_unknown_invalid_and_missing(
        self,
    ) -> None:
        self._assert_private_operation_inspection_classifies_live_unknown_invalid_and_missing()

    def test_private_operation_inspection_rejects_move_lifecycle_corruption(self) -> None:
        self._assert_private_operation_inspection_rejects_move_lifecycle_corruption()

    def test_private_operation_inspection_rejects_immutable_scope_copy_mismatch(
        self,
    ) -> None:
        self._assert_private_operation_inspection_rejects_immutable_scope_copy_mismatch()

    def test_private_operation_inspection_rejects_terminal_root_with_open_delegation(
        self,
    ) -> None:
        self._assert_private_operation_inspection_rejects_terminal_root_with_open_delegation()


def _limits() -> SequentialRunComputerLimits:
    return SequentialRunComputerLimits(
        {
            "schema_id": SEQUENTIAL_RUN_COMPUTER_LIMITS_SCHEMA_ID,
            "schema_version": 1,
            "deadline_milliseconds": 30_000,
            "stdout_bytes": 1024,
            "stderr_bytes": 1024,
            "argument_count": 8,
            "argument_bytes": 128,
            "aggregate_argument_bytes": 1024,
            "command_line_limit": None,
            "command_line_unit": "none",
            "concurrency": 1,
        }
    )


def _policy(limits: SequentialRunComputerLimits) -> SequentialRunComputerPolicy:
    return seal_sequential_run_computer_policy(
        presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
        approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
        limits=limits,
        predicate_count=1,
        computer_allowance=2,
        delegation_lifetime_seconds=600,
    )


def _binding(
    *,
    physical_resource_lock_id: str,
    policy: SequentialRunComputerPolicy,
    limits: SequentialRunComputerLimits,
) -> dict[str, object]:
    return {
        "schema_id": "computer.execute.binding.trusted_host.run_delegated.v1",
        "schema_version": 1,
        "profile_id": "computer.execute.run_delegated.agent_sequential.v1",
        "capability_name": "computer.execute",
        "host_generation_id": _uuid(830_001),
        "provider_id": "computer.example",
        "provider_plugin_id": "plugin.computer.example",
        "activated_manifest_digest": _MANIFEST_DIGEST,
        "runtime_artifact_revision": _ARTIFACT_REVISION,
        "contract_steward_plugin_id": "ai.branespace.core.computer_resources",
        "contract_id": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        "contract_digest": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        "runtime_sidecar_steward_plugin_id": "ai.branespace.core.computer_resources",
        "runtime_sidecar_contract_id": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        "runtime_sidecar_contract_digest": (
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
        ),
        "resource_reference": _uuid(830_002),
        "provider_resource_id": "local-machine",
        "resource_descriptor_revision": "descriptor-v1",
        "resource_descriptor_digest": _DESCRIPTOR_DIGEST,
        "physical_resource_lock_id": physical_resource_lock_id,
        "platform_family": "posix",
        "principal_class": "current_user",
        "principal_digest": _PRINCIPAL_DIGEST,
        "trust_class": "trusted_host",
        "containment": "none",
        "policy_digest": policy.digest,
        "limits_digest": limits.digest,
    }


def _agent_binding(
    *,
    computer_binding: dict[str, object],
) -> SequentialAgentRunBinding:
    requirement = AgentRunSequentialRuntimeRequirementDescriptor(
        provider_id="agent.example",
        provider_plugin_id="plugin.agent.example",
        execution_profile=(AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE),
    )
    return SequentialAgentRunBinding(
        {
            "schema_id": "agent.run.sequential.binding.v1",
            "schema_version": 1,
            "execution_profile": (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
            ),
            "capability_name": "agent.run",
            "host_generation_id": computer_binding["host_generation_id"],
            "agent_provider_id": "agent.example",
            "agent_provider_plugin_id": "plugin.agent.example",
            "agent_manifest_digest": _MANIFEST_DIGEST,
            "agent_runtime_artifact_revision": _ARTIFACT_REVISION,
            "agent_contract_steward_plugin_id": "ai.branespace.core.agent_runtime",
            "agent_contract_id": (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
            ),
            "agent_contract_digest": AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_CONTRACT_DIGEST,
            "agent_runtime_sidecar_steward_plugin_id": ("ai.branespace.core.agent_runtime"),
            "agent_runtime_sidecar_contract_id": (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
            ),
            "agent_runtime_sidecar_contract_digest": (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_CONTRACT_DIGEST
            ),
            "agent_worker_handler_facet_id": "agent.run.worker_handler.sequential.v1",
            "agent_settings_revision": None,
            "model_provider_id": "model.example",
            "model_provider_plugin_id": "plugin.model.example",
            "model_id": "model.example.default",
            "model_manifest_digest": _DESCRIPTOR_DIGEST,
            "model_runtime_artifact_revision": _ARTIFACT_REVISION,
            "model_contract_steward_plugin_id": "ai.branespace.core.models",
            "model_contract_id": "model.infer.v1",
            "model_contract_digest": MODEL_INFER_CONTRACT_DIGEST,
            "model_runtime_sidecar_steward_plugin_id": "ai.branespace.core.models",
            "model_runtime_sidecar_contract_id": "model.infer.v1",
            "model_runtime_sidecar_contract_digest": MODEL_INFER_CONTRACT_DIGEST,
            "model_authority_scope_schema_id": "model.infer.authority_scope.v1",
            "model_authority_scope_digest": _DESCRIPTOR_DIGEST,
            "memory_mode": "disabled",
            "memory_plugin_id": None,
            "memory_scope_id": None,
            "memory_scope_digest": None,
            "memory_recall_provider_id": None,
            "memory_recall_binding_digest": None,
            "memory_recall_authority_scope_digest": None,
            "memory_observe_provider_id": None,
            "memory_observe_binding_digest": None,
            "memory_observe_authority_scope_digest": None,
            "memory_recipient_id": None,
            "memory_downstream_flow_id": None,
            "memory_policy_id": None,
            "memory_limits_id": None,
            "memory_recall_dependency_id": None,
            "memory_observe_dependency_id": None,
            "image_generation_binding": None,
            "web_search_binding": None,
            "computer_binding": computer_binding,
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "runtime_requirement_digest": requirement.digest,
        }
    )


def _request() -> ComputerExecutionRequest:
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": "/bin/printf",
            "arguments": ["%s", "hello"],
            "cwd": "/tmp",
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


class _FixedOperationSnapshotReader:
    def __init__(self, snapshot: object) -> None:
        self._snapshot = snapshot

    def read_sequential_run_computer_operation_inspection_snapshot(
        self,
        *,
        operation_id: str,
    ) -> object:
        del operation_id
        return self._snapshot


if __name__ == "__main__":
    unittest.main()
