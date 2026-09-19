from __future__ import annotations

import hashlib
import sqlite3
import unittest
from dataclasses import replace as dataclass_replace
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.inspection import (
    SequentialRunComputerOperationInspector,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.sqlite_inspection import (
    SQLiteSequentialRunComputerOperationInspectionSnapshotReader,
)
from branespace.data_layer.sqlite.agents.delegations import (
    SQLiteSequentialRunComputerExecutionStore,
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.serialization.json_codec import (
    decode_json,
    encode_canonical_json,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    reserve_sequential_run_delegation_operation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
    build_sequential_run_computer_execution_intent,
    create_intent_sequential_run_computer_operation,
    sequential_run_computer_operation_request_commitment,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata import (
    validate_recorded_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_AGENT_RUN_BINDING_DIGEST_PROTOCOL,
    SequentialAgentSessionMetadataValidationError,
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
)
from branespace.kernel.ports.agents.sequential_computer_executions import (
    ComputerExecutionPhysicalResourceReservation,
    SequentialRunComputerExecutionPersistenceError,
    SequentialRunComputerExecutionResourceLockedError,
)
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationPersistenceError,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationState,
    ComputerExecutionPersistenceError,
)
from tests.integration.agents.runs.sequential.computer.test_operation_sqlite_projection import (
    _TOKEN,
    _FixedOperationSnapshotReader,
    _request,
    _SequentialRunComputerOperationSQLiteFixture,
)
from tests.support.computer.persistence.sqlite import (
    ONE_MINUTE_LATER,
    _prepared_challenge,
    _uuid,
)

_RECORDED_PROFILE_TEST_VECTORS = (
    (
        "agent.run.sequential.trusted_host.v1",
        "sha256:883ffc246d1113340401a1b9c247f646a09d92690706aeab518eb538b6d02bf6",
        "model.infer.v1",
        "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        "sha256:5e8632ada70a37e51e0fcddaa35fa7674b4f329f25ad332163de9a3c8ed110f1",
        None,
    ),
    (
        "agent.run.sequential.contextual_trusted_host.v1",
        "sha256:b8880b2dc5ca8fd8638157dc7bab088c15cd0f673428f470394b7efb0e92a279",
        "model.infer.contextual.v1",
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:4a81fd84305c561437065f59453651c9a83c023a1941591e6ed14478a8bd7203",
        None,
    ),
    (
        "agent.run.sequential.conversation_trusted_host.v1",
        "sha256:6ebd32c39dbda0ae9943390be4f1a8eadb2e388d0b9b11bb79582ac0e735bf33",
        "model.infer.v1",
        "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        "sha256:c2324646c570dcb4cea19e631ae324ba22d90f31daecbdb2f97653c3a3a8a6e5",
        None,
    ),
    (
        "agent.run.sequential.conversation_contextual_trusted_host.v1",
        "sha256:8a1f8ca6f222b8b10233c25408ea4e7c4bc21520392f46829a42cdcae9030e71",
        "model.infer.contextual.v1",
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:1b9e8cc7e877e3a13acc9820f45f4b83c95ebc9d436a7337d465cfe388166736",
        None,
    ),
    (
        "agent.run.sequential.conversation_tools_trusted_host.v2",
        "sha256:76715e6209aca4b6c4132f6b656fed4abe070503d18232db658e39e6bc6f5a95",
        "model.infer.v1",
        "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        "sha256:28331488af1fcbb0675d379f697efa8b25075f45728ab003a862aa5d6b0a2e31",
        1,
    ),
    (
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v2",
        "sha256:9f7a07d03e644194ac774cbefeeed2cd8243bdc89c659b344af050c2e3881c9d",
        "model.infer.contextual.v1",
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:6ca4fc86d7c2ba9bd9b33985155b4888b6a270904b2c0ee34e3ebafaf0e3ee4c",
        1,
    ),
    (
        "agent.run.sequential.conversation_tools_trusted_host.v3",
        "sha256:bf11d6b8a127ea292282b397fa13f9d5aaf1cd723a03860db92ec199c25798b8",
        "model.infer.v1",
        "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        "sha256:72d94c3037a7db3b96c305af94cc047c4daf14c8c975c2037c108d80ddcdd97b",
        2,
    ),
    (
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v3",
        "sha256:0c26e10f178613d8fa2fb0f187b3d33ae3246ea614e0ec6887cced530f3d2782",
        "model.infer.contextual.v1",
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:83fc70377022c5059cb5e55bd9fec749a8d65e0acf961e60433bf6c5109d47e1",
        2,
    ),
    (
        "agent.run.sequential.conversation_tools_trusted_host.v4",
        "sha256:6678deddf8650658e2be8030a6a8eaae9812f374874b96f5930a3d6e084d02eb",
        "model.infer.v1",
        "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391",
        "sha256:847846539a54e38963f7c25f6dc45f3e82e0b4c7370136674aad5dc963471d15",
        2,
    ),
    (
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v4",
        "sha256:de6d765cc45977e8eb5a8ef00baef8b9c4b8ba42115b94f00e152064d9b84afb",
        "model.infer.contextual.v1",
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:743d2d886c0c265eacb992486d22dcbcce87d2d42615aecf88128da8775e63b9",
        2,
    ),
    (
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
        "sha256:f2fbd06e444113f12bc998137a10a1236f95dcd9112c4ab84bf3826f32afc0d0",
        "model.infer.contextual.v1",
        "sha256:6cadc1b2f7db6451593a402008fe328fcd31ca18c38fe78d6fbdb3d21d07e397",
        "sha256:b8a5c69456a603fe0feb854e8946a1dbef4c1e904a8081b19e32cd2cc34b8531",
        2,
    ),
)


class SequentialRunComputerOperationSQLiteIntegrityTests(
    _SequentialRunComputerOperationSQLiteFixture,
    unittest.TestCase,
):
    def test_completed_historical_run_survives_current_contract_digest_drift(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("a" * 64),
            identity=910,
        )
        terminal = self._terminalize_run_operation(self._record_run_intent(fixture))
        job = SQLiteRuntimeStore(self.connection).get_job(fixture.active.scope.job_id)
        assert job is not None

        with patch(
            "branespace.kernel.domain.agents.sequential.contracts.sequential_requirements."
            "AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_CONTRACT_DIGEST",
            "sha256:" + ("f" * 64),
        ):
            with self.assertRaises(SequentialAgentSessionMetadataValidationError):
                validate_sequential_agent_run_job_metadata(job.payload)
            self.assertEqual(
                validate_recorded_sequential_agent_run_job_metadata(job.payload),
                job.payload,
            )
            self._reopen_database()
            self.assertNotIn(
                terminal.payload["physical_resource_lock_id"],
                self.store.list_quarantining_physical_resource_lock_ids(),
            )

    def test_recorded_job_parser_retains_exact_v1_through_v4_packages(self) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("b" * 64),
            identity=920,
        )
        job = SQLiteRuntimeStore(self.connection).get_job(fixture.active.scope.job_id)
        assert job is not None

        for (
            profile,
            agent_contract_digest,
            model_contract_id,
            model_contract_digest,
            runtime_requirement_digest,
            image_version,
        ) in _RECORDED_PROFILE_TEST_VECTORS:
            with self.subTest(profile=profile):
                payload = dict(job.payload)
                binding = dict(payload["binding"])
                binding.update(
                    {
                        "execution_profile": profile,
                        "agent_contract_id": profile,
                        "agent_contract_digest": agent_contract_digest,
                        "agent_runtime_sidecar_contract_id": profile,
                        "agent_runtime_sidecar_contract_digest": agent_contract_digest,
                        "model_contract_id": model_contract_id,
                        "model_contract_digest": model_contract_digest,
                        "model_runtime_sidecar_contract_id": model_contract_id,
                        "model_runtime_sidecar_contract_digest": model_contract_digest,
                        "runtime_requirement_digest": runtime_requirement_digest,
                    }
                )
                if image_version is None:
                    del binding["image_generation_binding"]
                    del binding["web_search_binding"]
                else:
                    binding["image_generation_binding"] = _recorded_image_binding(
                        version=image_version
                    )
                    binding["web_search_binding"] = _recorded_web_search_binding()
                payload["execution_profile"] = profile
                payload["binding"] = binding
                payload["binding_digest"] = _recorded_binding_digest(binding)

                self.assertEqual(
                    validate_recorded_sequential_agent_run_job_metadata(payload),
                    payload,
                )

                for primary, sidecar in (
                    ("agent_contract_digest", "agent_runtime_sidecar_contract_digest"),
                    ("model_contract_digest", "model_runtime_sidecar_contract_digest"),
                ):
                    forged = dict(binding)
                    forged[primary] = "sha256:" + ("7" * 64)
                    forged[sidecar] = "sha256:" + ("7" * 64)
                    self._assert_recorded_binding_rejected(payload, forged)

                forged = dict(binding)
                forged["runtime_requirement_digest"] = "sha256:" + ("7" * 64)
                self._assert_recorded_binding_rejected(payload, forged)

                if image_version is not None:
                    missing = dict(binding)
                    del missing["image_generation_binding"]
                    self._assert_recorded_binding_rejected(payload, missing)

                    wrong_schema = dict(binding)
                    wrong_schema["image_generation_binding"] = _recorded_image_binding(
                        version=2 if image_version == 1 else 1
                    )
                    self._assert_recorded_binding_rejected(payload, wrong_schema)

                    for field_name in ("image_generation_binding", "web_search_binding"):
                        forged_tool = dict(binding[field_name])
                        forged_tool["contract_digest"] = "sha256:" + ("7" * 64)
                        forged_tool["runtime_sidecar_contract_digest"] = "sha256:" + ("7" * 64)
                        forged = dict(binding)
                        forged[field_name] = forged_tool
                        self._assert_recorded_binding_rejected(payload, forged)

    def test_recorded_job_parser_requires_exact_computer_contract_by_platform(self) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("f" * 64),
            identity=925,
        )
        job = SQLiteRuntimeStore(self.connection).get_job(fixture.active.scope.job_id)
        assert job is not None

        for platform, contract_id, contract_digest in (
            (
                "posix",
                "computer.execute.trusted_host.posix_argv.v1",
                "sha256:5f3e7cc852e6b57e0b670d3bb3b52aaac0d50364a1ef3c06c7618f07617c267c",
            ),
            (
                "windows",
                "computer.execute.trusted_host.windows_create_process.v1",
                "sha256:fe203dd7519ca4a26a861f6bfbe87d69a69d6a602e5afee5e232d135290d531b",
            ),
        ):
            with self.subTest(platform=platform):
                payload = dict(job.payload)
                binding = dict(payload["binding"])
                computer = dict(binding["computer_binding"])
                computer.update(
                    {
                        "platform_family": platform,
                        "contract_id": contract_id,
                        "contract_digest": contract_digest,
                        "runtime_sidecar_contract_id": contract_id,
                        "runtime_sidecar_contract_digest": contract_digest,
                    }
                )
                binding["computer_binding"] = computer
                payload["binding"] = binding
                payload["binding_digest"] = _recorded_binding_digest(binding)
                self.assertEqual(
                    validate_recorded_sequential_agent_run_job_metadata(payload),
                    payload,
                )

                forged_computer = dict(computer)
                forged_computer["contract_digest"] = "sha256:" + ("7" * 64)
                forged_computer["runtime_sidecar_contract_digest"] = "sha256:" + ("7" * 64)
                forged = dict(binding)
                forged["computer_binding"] = forged_computer
                self._assert_recorded_binding_rejected(payload, forged)

    def test_recorded_job_parser_keeps_dynamic_release_pins_syntactic(self) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("9" * 64),
            identity=927,
        )
        job = SQLiteRuntimeStore(self.connection).get_job(fixture.active.scope.job_id)
        assert job is not None
        payload = dict(job.payload)
        binding = dict(payload["binding"])
        binding.update(
            {
                "agent_manifest_digest": "sha256:" + ("1" * 64),
                "agent_runtime_artifact_revision": "sha256:" + ("2" * 64),
                "model_manifest_digest": "sha256:" + ("3" * 64),
                "model_runtime_artifact_revision": "sha256:" + ("4" * 64),
            }
        )
        computer = dict(binding["computer_binding"])
        computer["activated_manifest_digest"] = "sha256:" + ("5" * 64)
        computer["runtime_artifact_revision"] = "sha256:" + ("6" * 64)
        binding["computer_binding"] = computer
        payload["binding"] = binding
        payload["binding_digest"] = _recorded_binding_digest(binding)

        self.assertEqual(
            validate_recorded_sequential_agent_run_job_metadata(payload),
            payload,
        )

    def _assert_recorded_binding_rejected(
        self,
        payload: dict[str, object],
        binding: dict[str, object],
    ) -> None:
        forged = dict(payload)
        forged["binding"] = binding
        forged["binding_digest"] = _recorded_binding_digest(binding)
        with self.assertRaises(SequentialAgentSessionMetadataValidationError):
            validate_recorded_sequential_agent_run_job_metadata(forged)

    def test_mutated_job_row_cannot_clear_completed_run_quarantine(self) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("c" * 64),
            identity=930,
        )
        terminal = self._terminalize_run_operation(self._record_run_intent(fixture))
        job = SQLiteRuntimeStore(self.connection).get_job(fixture.active.scope.job_id)
        assert job is not None
        mutated = dict(job.payload)
        mutated["authority_scope_digest"] = "sha256:" + ("e" * 64)
        self.connection.execute(
            "UPDATE jobs SET payload_json = ? WHERE id = ?",
            (encode_canonical_json(mutated), job.id),
        )
        self.connection.commit()
        self._reopen_database()

        self.assertIn(
            terminal.payload["physical_resource_lock_id"],
            self.store.list_quarantining_physical_resource_lock_ids(),
        )

    def test_duplicate_job_created_event_cannot_clear_completed_run_quarantine(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("d" * 64),
            identity=940,
        )
        terminal = self._terminalize_run_operation(self._record_run_intent(fixture))
        row = self._job_created_event_row(job_id=fixture.active.scope.job_id)
        self.events.append(
            event_type=JOB_CREATED_EVENT_TYPE,
            actor_id=row["actor_id"],
            source=RUNTIME_EVENT_SOURCE,
            payload=decode_json(row["payload_json"]),
        )
        self.connection.commit()
        self._reopen_database()

        self.assertIn(
            terminal.payload["physical_resource_lock_id"],
            self.store.list_quarantining_physical_resource_lock_ids(),
        )

    def test_late_job_created_event_cannot_clear_completed_run_quarantine(self) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("e" * 64),
            identity=950,
        )
        terminal = self._terminalize_run_operation(self._record_run_intent(fixture))
        row = self._job_created_event_row(job_id=fixture.active.scope.job_id)
        self.connection.execute("DROP TRIGGER events_no_delete")
        self.connection.execute("DELETE FROM events WHERE id = ?", (row["id"],))
        self.events.append(
            event_type=JOB_CREATED_EVENT_TYPE,
            actor_id=row["actor_id"],
            source=RUNTIME_EVENT_SOURCE,
            payload=decode_json(row["payload_json"]),
        )
        self.connection.commit()
        self._reopen_database()

        self.assertIn(
            terminal.payload["physical_resource_lock_id"],
            self.store.list_quarantining_physical_resource_lock_ids(),
        )

    def test_wrong_job_created_actor_cannot_clear_completed_run_quarantine(self) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("f" * 64),
            identity=960,
        )
        terminal = self._terminalize_run_operation(self._record_run_intent(fixture))
        row = self._job_created_event_row(job_id=fixture.active.scope.job_id)
        self.connection.execute("DROP TRIGGER events_no_update")
        self.connection.execute(
            "UPDATE events SET actor_id = ? WHERE id = ?",
            ("plugin.operator.forged", row["id"]),
        )
        self.connection.commit()
        self._reopen_database()

        self.assertIn(
            terminal.payload["physical_resource_lock_id"],
            self.store.list_quarantining_physical_resource_lock_ids(),
        )

    def _job_created_event_row(self, *, job_id: str) -> sqlite3.Row:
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

    def test_private_terminal_inspection_requires_exact_active_successor_reservation(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("6" * 64),
            identity=865,
        )
        recorded = self._record_run_intent(fixture)
        terminal = self._terminalize_run_operation(recorded)
        snapshot = SQLiteSequentialRunComputerOperationInspectionSnapshotReader(
            app_home=self.app_home
        ).read_sequential_run_computer_operation_inspection_snapshot(
            operation_id=terminal.operation_id
        )
        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        assert snapshot.delegation is not None
        successor_operation_id = _uuid(865_101)
        successor_delegation = reserve_sequential_run_delegation_operation(
            snapshot.delegation,
            expected_revision=snapshot.delegation.revision,
            operation_id=successor_operation_id,
            transitioned_at="2026-07-26T12:00:05Z",
        )
        successor_intent = build_sequential_run_computer_execution_intent(
            delegation=successor_delegation,
            operation_id=successor_operation_id,
            invocation_id=fixture.active.scope.invocation_id,
            job_id=fixture.active.scope.job_id,
            run_id=fixture.active.scope.run_id,
            move_id=_uuid(865_102),
            move_sequence=2,
            agent_binding_digest=fixture.agent_binding_digest,
            binding=fixture.binding,
            policy=fixture.policy,
            limits=fixture.limits,
            operation_request_commitment=sequential_run_computer_operation_request_commitment(
                challenge_token=_TOKEN,
                operation_id=successor_operation_id,
                delegation_id=fixture.active.delegation_id,
                allowance_ordinal=2,
                request=_request(),
            ),
            recorded_at="2026-07-26T12:00:05Z",
        )
        successor = create_intent_sequential_run_computer_operation(
            intent=successor_intent,
            intent_event_id=_uuid(865_103),
        )
        exact_reservation = ComputerExecutionPhysicalResourceReservation(
            physical_resource_lock_id=successor.payload["physical_resource_lock_id"],
            operation_schema_id=successor.payload["schema_id"],
            operation_id=successor.operation_id,
            reserved_at=successor.payload["created_at"],
        )
        with_successor = dataclass_replace(
            snapshot,
            delegation=successor_delegation,
            active_operation=successor,
            reservation=exact_reservation,
            completed_computer_move_count=1,
            running_computer_move_count=1,
        )
        valid = SequentialRunComputerOperationInspector(
            _FixedOperationSnapshotReader(with_successor)
        ).inspect(operation_id=terminal.operation_id)
        self.assertEqual((valid.validation_state, valid.reason_code), ("valid", None))

        invalid = SequentialRunComputerOperationInspector(
            _FixedOperationSnapshotReader(
                dataclass_replace(
                    with_successor,
                    reservation=dataclass_replace(
                        exact_reservation,
                        reserved_at="2026-07-26T12:00:06Z",
                    ),
                )
            )
        ).inspect(operation_id=terminal.operation_id)
        self.assertEqual(
            (invalid.validation_state, invalid.reason_code, invalid.record),
            ("invalid", "structural_invalid", None),
        )

    def test_private_operation_inspection_preserves_wrapped_sqlite_read_failures(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("7" * 64),
            identity=875,
        )
        recorded = self._record_run_intent(fixture)
        inspector = SequentialRunComputerOperationInspector(
            SQLiteSequentialRunComputerOperationInspectionSnapshotReader(app_home=self.app_home)
        )

        def delegation_read_failure(*_args, **_kwargs):
            try:
                raise sqlite3.OperationalError("simulated delegation read failure")
            except sqlite3.Error as exc:
                raise SequentialRunDelegationPersistenceError(
                    "delegation could not be read"
                ) from exc

        def reservation_read_failure(*_args, **_kwargs):
            try:
                raise sqlite3.OperationalError("simulated reservation read failure")
            except sqlite3.Error as exc:
                raise SequentialRunComputerExecutionPersistenceError(
                    "reservation could not be read"
                ) from exc

        def operation_read_failure(*_args, **_kwargs):
            try:
                raise sqlite3.OperationalError("simulated operation read failure")
            except sqlite3.Error as exc:
                raise SequentialRunComputerExecutionPersistenceError(
                    "operation could not be read"
                ) from exc

        for target, method, failure in (
            (
                SQLiteSequentialRunComputerExecutionStore,
                "get_operation",
                operation_read_failure,
            ),
            (SQLiteSequentialRunDelegationStore, "get", delegation_read_failure),
            (
                SQLiteSequentialRunComputerExecutionStore,
                "get_physical_resource_reservation",
                reservation_read_failure,
            ),
        ):
            with self.subTest(method=method), patch.object(target, method, side_effect=failure):
                unavailable = inspector.inspect(operation_id=recorded.operation.operation_id)
                self.assertEqual(
                    (
                        unavailable.validation_state,
                        unavailable.reason_code,
                        unavailable.record,
                    ),
                    ("unavailable", "inspection_unavailable", None),
                )

        def contradictory_delegation(*_args, **_kwargs):
            try:
                raise ValueError("simulated readable delegation contradiction")
            except ValueError as exc:
                raise SequentialRunDelegationPersistenceError(
                    "delegation row is contradictory"
                ) from exc

        with patch.object(
            SQLiteSequentialRunDelegationStore,
            "get",
            side_effect=contradictory_delegation,
        ):
            invalid = inspector.inspect(operation_id=recorded.operation.operation_id)
        self.assertEqual(
            (invalid.validation_state, invalid.reason_code, invalid.record),
            ("invalid", "structural_invalid", None),
        )

        def contradictory_operation(*_args, **_kwargs):
            try:
                raise ValueError("simulated readable operation contradiction")
            except ValueError as exc:
                raise SequentialRunComputerExecutionPersistenceError(
                    "operation row is contradictory"
                ) from exc

        with patch.object(
            SQLiteSequentialRunComputerExecutionStore,
            "get_operation",
            side_effect=contradictory_operation,
        ):
            invalid = inspector.inspect(operation_id=recorded.operation.operation_id)
        self.assertEqual(
            (invalid.validation_state, invalid.reason_code, invalid.record),
            ("invalid", "structural_invalid", None),
        )

    def test_direct_operation_blocks_run_t1_and_rolls_back_its_prefix(self) -> None:
        direct = self._approve(
            self._prepare(
                _prepared_challenge(
                    902,
                    physical_resource_lock_id="shared-direct-first-resource",
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        _, _, direct_operation, _ = self._record_intent(
            direct,
            authority_id=_uuid(902_001),
            operation_id=_uuid(902_002),
            recorded_at=ONE_MINUTE_LATER,
        )
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id=direct_operation.physical_resource_lock_id,
            identity=820,
        )
        self._reopen_database()

        with self.assertRaises(SequentialRunComputerExecutionResourceLockedError):
            self._record_run_intent(fixture)

        self.assertEqual(self.delegations.get(fixture.active.delegation_id), fixture.active)
        self.assertEqual(
            SQLiteRuntimeStore(self.connection).list_moves_for_run(fixture.active.scope.run_id),
            (),
        )
        self.assertIsNone(self.run_operations.get_operation(fixture.operation_id))
        count = self.connection.execute(
            "SELECT COUNT(*) FROM events WHERE event_type = ?",
            (SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,),
        ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_canonical_run_intent_survives_lost_projections_and_blocks_direct_use(
        self,
    ) -> None:
        direct = self._approve(
            self._prepare(
                _prepared_challenge(
                    904,
                    physical_resource_lock_id="lost-run-projections-resource",
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id=direct.physical_resource_lock_id,
            identity=830,
        )
        recorded = self._record_run_intent(fixture)

        self.connection.execute(
            "DELETE FROM agent_run_sequential_computer_operations WHERE operation_id = ?",
            (recorded.operation.operation_id,),
        )
        self.connection.execute(
            "DELETE FROM computer_execution_physical_resource_reservations "
            "WHERE physical_resource_lock_id = ?",
            (direct.physical_resource_lock_id,),
        )
        self.connection.commit()
        self._reopen_database()

        self.assertIsNone(self.run_operations.get_operation(recorded.operation.operation_id))
        self.assertIsNone(
            self.run_operations.get_physical_resource_reservation(direct.physical_resource_lock_id)
        )
        self.assertIn(
            direct.physical_resource_lock_id,
            self.store.list_quarantining_physical_resource_lock_ids(),
        )
        self.assertEqual(
            self._prepare_result(
                _prepared_challenge(
                    905,
                    physical_resource_lock_id="lost-run-projections-resource",
                )
            ).state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )
        with self.assertRaises(ComputerExecutionPersistenceError):
            self._record_intent(
                direct,
                authority_id=_uuid(904_001),
                operation_id=_uuid(904_002),
                recorded_at=ONE_MINUTE_LATER,
            )

    def test_orphan_run_intent_projection_without_event_or_reservation_still_quarantines(
        self,
    ) -> None:
        direct = self._approve(
            self._prepare(
                _prepared_challenge(
                    905,
                    physical_resource_lock_id="orphan-run-intent-resource",
                )
            ),
            now=ONE_MINUTE_LATER,
        )
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id=direct.physical_resource_lock_id,
            identity=835,
        )
        recorded = self._record_run_intent(fixture)

        self.connection.execute("PRAGMA foreign_keys = OFF")
        self.connection.execute("DROP TRIGGER events_no_delete")
        self.connection.execute(
            "DELETE FROM events WHERE id = ?",
            (recorded.intent_event_id,),
        )
        self.connection.execute(
            "DELETE FROM computer_execution_physical_resource_reservations "
            "WHERE physical_resource_lock_id = ?",
            (direct.physical_resource_lock_id,),
        )
        self.connection.commit()
        self.connection.execute("PRAGMA foreign_keys = ON")
        self._reopen_database()

        self.assertIn(
            direct.physical_resource_lock_id,
            self.store.list_quarantining_physical_resource_lock_ids(),
        )
        self.assertEqual(
            self._prepare_result(
                _prepared_challenge(
                    906,
                    physical_resource_lock_id="orphan-run-intent-resource",
                )
            ).state,
            ComputerChallengePreparationState.RESOURCE_QUARANTINED,
        )

    def test_malformed_orphan_run_intent_projection_makes_quarantine_unavailable(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("7" * 64),
            identity=837,
        )
        recorded = self._record_run_intent(fixture)

        self.connection.execute("PRAGMA foreign_keys = OFF")
        self.connection.execute("PRAGMA ignore_check_constraints = ON")
        self.connection.execute("DROP TRIGGER events_no_delete")
        self.connection.execute(
            "DROP TRIGGER agent_run_sequential_computer_operations_transition_coherence"
        )
        self.connection.execute(
            "DELETE FROM events WHERE id = ?",
            (recorded.intent_event_id,),
        )
        self.connection.execute(
            "DELETE FROM computer_execution_physical_resource_reservations WHERE operation_id = ?",
            (recorded.operation.operation_id,),
        )
        self.connection.execute(
            "UPDATE agent_run_sequential_computer_operations "
            "SET physical_resource_lock_id = 'malformed' WHERE operation_id = ?",
            (recorded.operation.operation_id,),
        )
        self.connection.commit()
        self.connection.execute("PRAGMA ignore_check_constraints = OFF")
        self.connection.execute("PRAGMA foreign_keys = ON")
        self._reopen_database()

        with self.assertRaises(ComputerExecutionPersistenceError):
            self.store.list_quarantining_physical_resource_lock_ids()

    def test_t1_reservation_timestamp_readback_mismatch_rolls_back_entire_prefix(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("8" * 64),
            identity=839,
        )
        exact_get = self.run_operations.get_physical_resource_reservation

        def mismatched_reservation(lock_id: str):
            reservation = exact_get(lock_id)
            if reservation is None:
                return None
            return dataclass_replace(
                reservation,
                reserved_at="2026-07-26T12:00:05Z",
            )

        with (
            patch.object(
                self.run_operations,
                "get_physical_resource_reservation",
                side_effect=mismatched_reservation,
            ),
            self.assertRaises(SequentialRunComputerExecutionPersistenceError),
        ):
            self._record_run_intent(fixture)

        self.assertEqual(self.delegations.get(fixture.active.delegation_id), fixture.active)
        self.assertEqual(
            SQLiteRuntimeStore(self.connection).list_moves_for_run(fixture.active.scope.run_id),
            (),
        )
        self.assertIsNone(self.run_operations.get_operation(fixture.operation_id))
        self.assertIsNone(
            self.run_operations.get_physical_resource_reservation(
                fixture.active.scope.payload["physical_resource_lock_id"]
            )
        )
        count = self.connection.execute(
            "SELECT COUNT(*) FROM events WHERE event_type = ?",
            (SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,),
        ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_t2_requires_reservation_timestamp_identity_and_rolls_back_release(
        self,
    ) -> None:
        fixture = self._initialize_sequential_fixture(
            physical_resource_lock_id="sha256:" + ("9" * 64),
            identity=841,
        )
        recorded = self._record_run_intent(fixture)
        self.connection.execute(
            "UPDATE computer_execution_physical_resource_reservations "
            "SET reserved_at = '2026-07-26T12:00:05Z' WHERE operation_id = ?",
            (recorded.operation.operation_id,),
        )
        self.connection.commit()

        with self.assertRaises(SequentialRunComputerExecutionPersistenceError):
            self._terminalize_run_operation(recorded)

        self.assertEqual(
            self.run_operations.get_operation(recorded.operation.operation_id),
            recorded.operation,
        )
        reservation = self.run_operations.get_physical_resource_reservation(
            fixture.active.scope.payload["physical_resource_lock_id"]
        )
        self.assertIsNotNone(reservation)
        assert reservation is not None
        self.assertEqual(reservation.reserved_at, "2026-07-26T12:00:05Z")
        count = self.connection.execute(
            "SELECT COUNT(*) FROM events WHERE event_type = ?",
            (SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,),
        ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_forged_or_null_run_event_actor_cannot_clear_canonical_quarantine(
        self,
    ) -> None:
        locks: list[str] = []
        for offset, actor_id in enumerate((None, "plugin.agent.forged")):
            with self.subTest(actor_id=actor_id):
                fixture = self._initialize_sequential_fixture(
                    physical_resource_lock_id=(
                        _prepared_challenge(
                            906 + offset,
                            physical_resource_lock_id=f"forged-run-actor-{offset}",
                        ).physical_resource_lock_id
                    ),
                    identity=840 + (offset * 10),
                )
                recorded = self._record_run_intent(fixture, actor_id=actor_id)
                terminal = self._terminalize_run_operation(
                    recorded,
                    actor_id=actor_id,
                )
                lock_id = terminal.payload["physical_resource_lock_id"]
                locks.append(lock_id)
                self.assertIsNone(self.run_operations.get_physical_resource_reservation(lock_id))

        self._reopen_database()
        quarantining = self.store.list_quarantining_physical_resource_lock_ids()
        for lock_id in locks:
            self.assertIn(lock_id, quarantining)


def _recorded_binding_digest(binding: dict[str, object]) -> str:
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": SEQUENTIAL_AGENT_RUN_BINDING_DIGEST_PROTOCOL,
        "binding": binding,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _recorded_image_binding(*, version: int) -> dict[str, object]:
    contract_id = f"image.generate.v{version}"
    digest = (
        "sha256:3d2a6587bc4aeb7fe3f65a79be3e21cc64f875a9282a9803f6aa04d3f67ecbbd"
        if version == 1
        else "sha256:1667c849d3ac0ea6fcb2088ebe2fe818fe311e809ca32ddd0b1123d0473653ad"
    )
    return {
        "schema_id": f"agent.run.sequential.image_generation_binding.v{version}",
        "schema_version": version,
        "capability_name": "image.generate",
        "provider_id": "fixture.image",
        "provider_plugin_id": "fixture.tools",
        "model_id": "fixture-image-model",
        "activated_manifest_digest": "sha256:" + ("4" * 64),
        "runtime_artifact_revision": "sha256:" + ("3" * 64),
        "contract_steward_plugin_id": "ai.branespace.core.tools",
        "contract_id": contract_id,
        "contract_digest": digest,
        "runtime_sidecar_steward_plugin_id": "ai.branespace.core.tools",
        "runtime_sidecar_contract_id": contract_id,
        "runtime_sidecar_contract_digest": digest,
        "provider_class": "remote",
        "data_egress_class": "bounded",
        "connection_type_id": "fixture.connection",
        "authority_scope_schema_id": f"image.generate.authority_scope.v{version}",
        "authority_scope_digest": "sha256:" + ("6" * 64),
    }


def _recorded_web_search_binding() -> dict[str, object]:
    digest = "sha256:9e8298d087b08ca3f51e9a92ded965a5bdf2d4db119a26051c902740246a9f4f"
    return {
        "schema_id": "agent.run.sequential.web_search_binding.v1",
        "schema_version": 1,
        "capability_name": "web.search",
        "provider_id": "fixture.search",
        "provider_plugin_id": "fixture.tools",
        "model_id": "fixture-search-index",
        "activated_manifest_digest": "sha256:" + ("4" * 64),
        "runtime_artifact_revision": "sha256:" + ("3" * 64),
        "contract_steward_plugin_id": "ai.branespace.core.tools",
        "contract_id": "web.search.v1",
        "contract_digest": digest,
        "runtime_sidecar_steward_plugin_id": "ai.branespace.core.tools",
        "runtime_sidecar_contract_id": "web.search.v1",
        "runtime_sidecar_contract_digest": digest,
        "provider_class": "remote",
        "data_egress_class": "bounded",
        "connection_type_id": "fixture.connection",
        "authority_scope_schema_id": "web.search.authority_scope.v1",
        "authority_scope_digest": "sha256:" + ("6" * 64),
    }


if __name__ == "__main__":
    unittest.main()
