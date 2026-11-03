from __future__ import annotations

import tempfile
import unittest
from collections.abc import Callable, Mapping
from contextlib import ExitStack, closing
from dataclasses import fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.construction.initial import (
    challenge_persistence as challenge_persistence,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_persistence import (
    consume_sequential_run_response_construction_challenge_in_current_transaction_with_receipt as _consume_v2_challenge,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpResponseConstructionStartCommand,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataState,
    SequentialHttpMetadataReadPurpose,
)
from branespace.app.services.agents.runs.sequential.http.construction import (
    command_projections as projection_subject,
)
from branespace.app.services.agents.runs.sequential.http.construction import (
    metadata as metadata_subject,
)
from branespace.app.services.agents.runs.sequential.http.construction import (
    metadata_classification as classification_subject,
)
from branespace.app.services.agents.runs.sequential.http.construction.command_projections import (
    project_sequential_http_response_construction_fresh_classification,
    project_sequential_http_response_construction_outcome_unknown,
    project_sequential_http_response_construction_reservation,
)
from branespace.app.services.agents.runs.sequential.http.construction.metadata import (
    SequentialHttpResponseConstructionMetadataEvidence,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    _delegation_scope_seed_for_response_construction_consumed_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.session.fixture_initialization import (
    _initialize_sequential_agent_session_for_test_fixture,
)
from branespace.data_layer.sqlite.agents.challenges.store import (
    SQLiteSequentialRunChallengeStore,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    agent_run_sequential_response_construction_display_digest,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plan_validation import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionDisplayedPlan,
    SequentialRunResponseConstructionPrepareRequest,
    build_sequential_run_response_construction_prepare_result,
    new_sequential_run_response_construction_challenge_packet,
    sequential_run_response_construction_cli_approval_phrase,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    new_prepared_sequential_run_response_construction_challenge,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResultState,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialObservationLaneState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)
from tests.integration.agents.runs.response_construction.preparation.test_app_persistence import (
    _persist,
)
from tests.integration.agents.runs.sequential.admission.test_initial_challenge import (
    _prepared_fixture,
)
from tests.support.agents.storage_inspection import construction as sqlite_metadata_subject
from tests.support.agents.storage_inspection.construction import (
    SQLiteSequentialHttpResponseConstructionMetadataAdapter,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider
from tests.unit.agents.run_contracts.test_sequential_response_construction_challenge_states import (
    _display,
    _fixture,
    _id,
    _selection,
)

_BEFORE_EXPIRY = "2026-07-26T12:00:02Z"
_AT_EXPIRY = "2026-07-26T12:05:00Z"
_JOB_ID = _id(20)
_RUN_ID = _id(21)
_DELEGATION_ID = _id(22)


class SequentialResponseConstructionHttpMetadataProjectionTests(unittest.TestCase):
    def test_sqlite_preflight_derives_exact_v2_input_and_prepared_classification(self) -> None:
        packet, plan, _, challenge = _http_fixture()
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            _persist(home, challenge)
            adapter = SQLiteSequentialHttpResponseConstructionMetadataAdapter(
                app_home=home,
                timestamp_now=lambda: _BEFORE_EXPIRY,
            )
            value = adapter.preflight_construction_start(
                SequentialHttpResponseConstructionStartCommand(packet),
                verified_authority_scope=plan.payload["authority_scope"],
                idempotency_key="selected-v2-preflight",
            )
            evidence = adapter.classify_construction_start(
                value=value,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )

        self.assertIsInstance(value, SequentialHttpConstructionStartIdempotencyInput)
        self.assertEqual(value.challenge_id, packet.challenge_id)
        self.assertEqual(value.invocation_id, plan.payload["invocation_id"])
        self.assertEqual(
            value.response_construction_display_digest,
            plan.payload["response_construction_display_digest"],
        )
        self.assertEqual(
            value.sink_adapter_id,
            "agent.run.sequential.public_response_sink.local_http.v1",
        )
        self.assertIs(evidence.state, SequentialHttpDurableMetadataState.PROVEN_NO_LIFECYCLE)
        self.assertFalse(evidence.lifecycle_present)

    def test_v2_preflight_rejects_wrong_authority_and_token_idempotency_collision(self) -> None:
        packet, plan, _, challenge = _http_fixture()
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            _persist(home, challenge)
            adapter = SQLiteSequentialHttpResponseConstructionMetadataAdapter(app_home=home)

            with self.assertRaises(ValueError):
                adapter.preflight_construction_start(
                    SequentialHttpResponseConstructionStartCommand(packet),
                    verified_authority_scope=plan.payload["authority_scope"] + ":wrong",
                    idempotency_key="wrong-authority",
                )
            with self.assertRaisesRegex(ValueError, "collides"):
                adapter.preflight_construction_start(
                    SequentialHttpResponseConstructionStartCommand(packet),
                    verified_authority_scope=plan.payload["authority_scope"],
                    idempotency_key=packet.challenge_token.to_transport_value(),
                )

    def test_classification_rejects_v2_display_drift_and_projects_expiry(self) -> None:
        packet, plan, _, challenge = _http_fixture()
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            _persist(home, challenge)
            before = SQLiteSequentialHttpResponseConstructionMetadataAdapter(
                app_home=home,
                timestamp_now=lambda: _BEFORE_EXPIRY,
            )
            value = before.preflight_construction_start(
                SequentialHttpResponseConstructionStartCommand(packet),
                verified_authority_scope=plan.payload["authority_scope"],
                idempotency_key="selected-v2-correlation",
            )
            changed_payload = value.to_payload()
            changed_payload["response_construction_display_digest"] = "sha256:" + ("f" * 64)
            changed = SequentialHttpConstructionStartIdempotencyInput(changed_payload)
            drift = before.classify_construction_start(
                value=changed,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )
            expired = SQLiteSequentialHttpResponseConstructionMetadataAdapter(
                app_home=home,
                timestamp_now=lambda: _AT_EXPIRY,
            ).classify_construction_start(
                value=value,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )

        self.assertIs(drift.state, SequentialHttpDurableMetadataState.READ_UNAVAILABLE)
        self.assertIs(expired.state, SequentialHttpDurableMetadataState.CHALLENGE_EXPIRED)
        result = project_sequential_http_response_construction_fresh_classification(
            command_input=value,
            evidence=expired,
        )
        self.assertIs(
            result.state,
            AgentRunSequentialResponseConstructionCommandResultState.CHALLENGE_EXPIRED,
        )
        self.assertEqual(result.challenge_id, value.challenge_id)
        self.assertEqual(result.invocation_id, value.invocation_id)

    def test_duplicate_projection_is_content_free_and_never_replays_disclosure(self) -> None:
        value = _construction_input()
        duplicate = project_sequential_http_response_construction_reservation(
            reservation_state=CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
            command_input=value,
        )
        conflict = project_sequential_http_response_construction_reservation(
            reservation_state=CommandIdempotencyReservationState.CONFLICT,
            command_input=value,
        )
        completed = project_sequential_http_response_construction_reservation(
            reservation_state=CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
            command_input=value,
            evidence=_lifecycle_evidence(
                purpose=SequentialHttpMetadataReadPurpose.DUPLICATE_COMPLETED,
                state=SequentialHttpDurableMetadataState.COMPLETED,
                lane=AgentRunSequentialObservationLaneState.SUCCEEDED,
            ),
        )

        self.assertEqual(
            (duplicate.state, duplicate.disclosure_disposition, duplicate.disclosure),
            (
                AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
                AgentRunSequentialDisclosureDisposition.NOT_REPLAYED,
                None,
            ),
        )
        self.assertFalse(duplicate.lifecycle_present)
        self.assertEqual(duplicate.challenge_id, value.challenge_id)
        self.assertIs(
            conflict.state,
            AgentRunSequentialResponseConstructionCommandResultState.IDEMPOTENCY_CONFLICT,
        )
        self.assertIsNone(conflict.challenge_id)
        self.assertIs(
            completed.state,
            AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_COMPLETED,
        )
        self.assertTrue(completed.lifecycle_present)
        self.assertIs(
            completed.disclosure_disposition, AgentRunSequentialDisclosureDisposition.NOT_REPLAYED
        )
        self.assertIsNone(completed.disclosure)

    def test_fresh_running_classification_is_metadata_only_already_running(self) -> None:
        value = _construction_input()
        result = project_sequential_http_response_construction_fresh_classification(
            command_input=value,
            evidence=_lifecycle_evidence(
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
                state=SequentialHttpDurableMetadataState.RUNNING,
                lane=AgentRunSequentialObservationLaneState.NOT_RECORDED,
            ),
        )

        self.assertIs(
            result.state,
            AgentRunSequentialResponseConstructionCommandResultState.ALREADY_RUNNING,
        )
        self.assertTrue(result.lifecycle_present)
        self.assertIs(
            result.disclosure_disposition, AgentRunSequentialDisclosureDisposition.NOT_REPLAYED
        )
        self.assertIsNone(result.disclosure)

    def test_outcome_unknown_does_not_accept_duplicate_purpose_as_fresh_evidence(self) -> None:
        value = _construction_input()
        result = project_sequential_http_response_construction_outcome_unknown(
            command_input=value,
            evidence=_lifecycle_evidence(
                purpose=SequentialHttpMetadataReadPurpose.DUPLICATE_IN_PROGRESS,
                state=SequentialHttpDurableMetadataState.RUNNING,
                lane=AgentRunSequentialObservationLaneState.NOT_RECORDED,
            ),
        )

        self.assertIs(
            result.state,
            AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
        )
        self.assertFalse(result.lifecycle_present)
        self.assertIsNone(result.challenge_id)
        self.assertIsNone(result.disclosure)

    def test_consumed_v2_duplicate_reads_only_content_free_lifecycle_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture, prepare_result, consumed, claim = _consumed_http_v2_lifecycle(
                Path(temporary), resources=resources
            )
            adapter = SQLiteSequentialHttpResponseConstructionMetadataAdapter(
                app_home=fixture.app_home,
                timestamp_now=lambda: consumed.payload["consumed_at"],
            )
            command_input = adapter.preflight_construction_start(
                SequentialHttpResponseConstructionStartCommand(prepare_result.challenge_packet),
                verified_authority_scope=consumed.payload["authority_scope"],
                idempotency_key="selected-v2-consumed-metadata",
            )

            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.construction.operation.source._claim_strict_successful_sequential_response_construction_source"
                ) as claim_source,
                patch(
                    "branespace.app.services.construction_flows.coordinator."
                    "_invoke_bound_construction_operator"
                ) as invoke_operator,
            ):
                evidence = adapter.classify_construction_start(
                    value=command_input,
                    purpose=SequentialHttpMetadataReadPurpose.DUPLICATE_IN_PROGRESS,
                )
                result = project_sequential_http_response_construction_reservation(
                    reservation_state=CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
                    command_input=command_input,
                    evidence=evidence,
                )

            claim_source.assert_not_called()
            invoke_operator.assert_not_called()
            with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
                persistence = connection.execute(
                    """
                    SELECT json_extract(payload_json, '$.payload_persisted') AS payload_persisted,
                           json_extract(payload_json, '$.response_data_persisted')
                               AS response_data_persisted,
                           json_type(payload_json, '$.payload_persisted') AS payload_type,
                           json_type(payload_json, '$.response_data_persisted') AS response_type
                    FROM jobs
                    WHERE id = ?
                    """,
                    (claim.job.id,),
                ).fetchone()

            self.assertIsNotNone(persistence)
            assert persistence is not None
            self.assertEqual(
                tuple(persistence),
                (0, 0, "false", "false"),
            )
            self.assertEqual(
                tuple(field.name for field in fields(evidence)),
                (
                    "purpose",
                    "state",
                    "challenge_id",
                    "invocation_id",
                    "job_id",
                    "run_id",
                    "delegation_id",
                    "resource_quarantined",
                    "observation_lane_state",
                ),
            )
            self.assertIs(evidence.state, SequentialHttpDurableMetadataState.OUTCOME_UNKNOWN)
            self.assertEqual(
                (
                    evidence.challenge_id,
                    evidence.invocation_id,
                    evidence.job_id,
                    evidence.run_id,
                    evidence.delegation_id,
                    evidence.resource_quarantined,
                    evidence.observation_lane_state,
                ),
                (
                    consumed.challenge_id,
                    consumed.payload["invocation_id"],
                    claim.job.id,
                    claim.run.id,
                    claim.delegation.delegation_id,
                    False,
                    AgentRunSequentialObservationLaneState.DISABLED,
                ),
            )
            self.assertIs(
                result.state,
                AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_IN_PROGRESS,
            )
            self.assertTrue(result.lifecycle_present)
            self.assertEqual(result.job_id, claim.job.id)
            self.assertIsNone(result.disclosure)
            self.assertIs(
                result.disclosure_disposition,
                AgentRunSequentialDisclosureDisposition.NOT_REPLAYED,
            )

    def test_metadata_and_projection_validation_drop_private_exception_graphs(self) -> None:
        private_canary = object()
        value = _construction_input()
        evidence = _lifecycle_evidence(
            purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            state=SequentialHttpDurableMetadataState.RUNNING,
            lane=AgentRunSequentialObservationLaneState.NOT_RECORDED,
        )
        with patch.object(
            metadata_subject,
            "_validate_shape",
            side_effect=_PrivateValidationError(private_canary),
        ):
            metadata_error = _capture_failure(
                lambda: metadata_subject.revalidate_sequential_http_response_construction_metadata(
                    evidence,
                    command_input=value,
                    purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
                ),
                metadata_subject.SequentialHttpResponseConstructionMetadataValidationError,
            )
        _assert_fixed_private_failure(
            self,
            metadata_error,
            module_names={metadata_subject.__name__},
            forbidden=(private_canary,),
        )

        corrupted = _construction_input()
        private_payload = {"private": private_canary}
        object.__setattr__(corrupted, "payload", private_payload)
        projection_error = _capture_failure(
            lambda: project_sequential_http_response_construction_reservation(
                reservation_state=CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
                command_input=corrupted,
            ),
            projection_subject.SequentialHttpResponseConstructionCommandProjectionError,
        )
        _assert_fixed_private_failure(
            self,
            projection_error,
            module_names={projection_subject.__name__},
            forbidden=(private_canary, private_payload, corrupted),
        )

    def test_sqlite_public_adapter_remaps_without_input_row_or_classifier_graphs(self) -> None:
        packet, plan, _, challenge = _http_fixture()
        private_canary = object()
        token_canary = packet.challenge_token.to_transport_value()
        with tempfile.TemporaryDirectory() as temporary:
            home = initialized_home(Path(temporary))
            _persist(home, challenge)
            adapter = SQLiteSequentialHttpResponseConstructionMetadataAdapter(app_home=home)
            reader_error = _PrivateValidationError(private_canary)
            with patch.object(
                sqlite_metadata_subject.SQLiteSequentialHttpMetadataReader,
                "read_challenge",
                side_effect=reader_error,
            ):
                preflight_error = _capture_failure(
                    lambda: adapter.preflight_construction_start(
                        SequentialHttpResponseConstructionStartCommand(packet),
                        verified_authority_scope=plan.payload["authority_scope"],
                        idempotency_key="selected-v2-private-reader-failure",
                    ),
                    RuntimeError,
                )
            self.assertIn("challenge is unavailable", str(preflight_error))
            _assert_fixed_private_failure(
                self,
                preflight_error,
                module_names={sqlite_metadata_subject.__name__, classification_subject.__name__},
                forbidden=(private_canary, reader_error, token_canary),
            )

            command_input = adapter.preflight_construction_start(
                SequentialHttpResponseConstructionStartCommand(packet),
                verified_authority_scope=plan.payload["authority_scope"],
                idempotency_key="selected-v2-private-classifier-failure",
            )
            private_rows = {"private_row": private_canary}
            classifier_error = _PrivateValidationError(private_canary)
            fallback_error = _PrivateValidationError(private_canary)
            with (
                patch.object(
                    sqlite_metadata_subject.SQLiteSequentialHttpMetadataReader,
                    "read_start",
                    return_value=private_rows,
                ),
                patch.object(
                    SQLiteSequentialHttpResponseConstructionMetadataAdapter,
                    "_classify_rows",
                    side_effect=classifier_error,
                ),
                patch.object(
                    classification_subject,
                    "_absent",
                    side_effect=fallback_error,
                ),
            ):
                classifier = _capture_failure(
                    lambda: adapter.classify_construction_start(
                        value=command_input,
                        purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
                    ),
                    RuntimeError,
                )
            self.assertIn("metadata is unavailable", str(classifier))
            _assert_fixed_private_failure(
                self,
                classifier,
                module_names={sqlite_metadata_subject.__name__, classification_subject.__name__},
                forbidden=(
                    private_canary,
                    private_rows,
                    classifier_error,
                    fallback_error,
                ),
            )


def _http_fixture():
    return _fixture(
        command_origin="local.http",
        presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
        approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
        presenter_session_id=_id(14),
    )


def _consumed_http_v2_lifecycle(root: Path, *, resources: ExitStack):
    fixture = _prepared_fixture(root, resources=resources)
    base = fixture.prepared.token_custody.prepare_result
    display = _display(command_origin="local.http")
    request_payload = dict(base.challenge_packet.prepare_request.payload)
    request_payload.update(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 2,
            "response_construction_selection": _selection().payload,
        }
    )
    packet = new_sequential_run_response_construction_challenge_packet(
        challenge_id=_id(901),
        safe_computer_resource_descriptor=base.challenge_packet.safe_computer_resource_descriptor,
        prepare_request=SequentialRunResponseConstructionPrepareRequest(request_payload),
        challenge_token=base.challenge_packet.challenge_token,
    )
    plan_payload = dict(base.plan.payload)
    plan_payload.update(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 2,
            "challenge_id": packet.challenge_id,
            "invocation_id": _id(902),
            "command_origin": "local.http",
            "warning_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
            "presenter_nonce": "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE",
            "response_construction": display.payload,
            "response_construction_display_digest": (
                agent_run_sequential_response_construction_display_digest(display)
            ),
        }
    )
    prepare_result = build_sequential_run_response_construction_prepare_result(
        packet,
        SequentialRunResponseConstructionDisplayedPlan(plan_payload),
    )
    challenge = new_prepared_sequential_run_response_construction_challenge(
        prepare_result,
        physical_resource_lock_id=fixture.binding.computer_binding["physical_resource_lock_id"],
    )
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        connection.execute(
            "DELETE FROM agent_run_sequential_supervised_challenges WHERE challenge_id = ?",
            (fixture.prepared.challenge.challenge_id,),
        )
        connection.commit()
    issued_at = plan_payload["issued_at"]
    approved_at = _after(issued_at, seconds=1)
    consumed_at = _after(issued_at, seconds=2)
    with patch.object(
        SQLiteConversationSession,
        "transaction_utc_timestamp",
        return_value=issued_at,
    ):
        persisted = (
            challenge_persistence.prepare_durable_sequential_run_response_construction_challenge(
                app_home=fixture.app_home,
                storage_provider=sqlite_storage_provider(fixture.app_home),
                expected_history=None,
                challenge=challenge,
                now=issued_at,
            )
        )
    if persisted.challenge != challenge:
        raise AssertionError("selected-v2 HTTP challenge was not persisted")
    with patch.object(
        SQLiteConversationSession,
        "transaction_utc_timestamp",
        return_value=approved_at,
    ):
        approved = challenge_persistence.apply_cli_sequential_run_response_construction_challenge_decision_with_receipt(
            app_home=fixture.app_home,
            storage_provider=sqlite_storage_provider(fixture.app_home),
            expected_history=None,
            expected=challenge,
            prepare_result=prepare_result,
            approval_phrase=sequential_run_response_construction_cli_approval_phrase(
                prepare_result.plan_commitment
            ),
            transitioned_at=approved_at,
        ).challenge
    if approved.state is not SequentialRunSupervisedChallengeState.APPROVED:
        raise AssertionError("selected-v2 HTTP challenge was not approved")
    initiator = AgentRunInitiator.for_local_operator(command_origin="local.http")
    authority_scope = sequential_agent_run_authority_scope(
        initiator=initiator,
        binding=fixture.binding,
        plan_commitment=prepare_result.plan_commitment,
    )
    selected = resources.enter_context(select_core_storage(fixture.app_home))
    initialized = _initialize_sequential_agent_session_for_test_fixture(
        app_home=fixture.app_home,
        storage_provider=selected.conversation_storage(),
        initiator=initiator,
        binding=fixture.binding,
        authority_scope=authority_scope,
        delegation_scope_seed=(
            _delegation_scope_seed_for_response_construction_consumed_challenge(
                challenge=approved,
                binding=fixture.binding,
                consumed_at=consumed_at,
                lifetime_seconds=approved.payload["delegation_lifetime_seconds"],
            )
        ),
        computer_policy=fixture.policy,
        computer_limits=fixture.limits,
    )
    if initialized.custody is None:
        raise AssertionError("selected-v2 HTTP lifecycle was not initialized")
    claim = initialized.custody.claim_for_worker_launch()
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        store = SQLiteSequentialRunChallengeStore(connection, transactions=transactions)
        with transactions.transaction() as scope:
            receipt = _consume_v2_challenge(
                scope=scope,
                store=store,
                expected=approved,
                prepare_result=prepare_result,
                job_id=claim.job.id,
                run_id=claim.run.id,
                delegation_id=claim.delegation.delegation_id,
                transitioned_at=consumed_at,
            )
    if not receipt.applied:
        raise AssertionError("selected-v2 HTTP challenge was not consumed")
    consumed = challenge_persistence.read_durable_sequential_run_response_construction_challenge(
        app_home=fixture.app_home,
        storage_provider=sqlite_storage_provider(fixture.app_home),
        expected_history=None,
        challenge_id=challenge.challenge_id,
    )
    if consumed != receipt.challenge:
        raise AssertionError("selected-v2 HTTP challenge readback was not exact")
    return fixture, prepare_result, consumed, claim


def _after(timestamp: str, *, seconds: int) -> str:
    parsed = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    return (parsed + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


class _PrivateValidationError(ValueError):
    __slots__ = ("private",)

    def __init__(self, private: object) -> None:
        self.private = private
        super().__init__("private validation failure")


def _capture_failure(
    call: Callable[[], object],
    expected: type[BaseException],
) -> BaseException:
    try:
        call()
    except expected as error:
        return error
    raise AssertionError(f"{expected.__name__} was not raised")


def _assert_fixed_private_failure(
    case: unittest.TestCase,
    error: BaseException,
    *,
    module_names: set[str],
    forbidden: tuple[object, ...],
) -> None:
    case.assertIsNone(error.__cause__)
    case.assertIsNone(error.__context__)
    traceback = error.__traceback__
    owned_frames = 0
    while traceback is not None:
        frame = traceback.tb_frame
        if frame.f_globals.get("__name__") in module_names:
            owned_frames += 1
            for value in frame.f_locals.values():
                case.assertFalse(_reachable_forbidden(value, forbidden=forbidden))
        traceback = traceback.tb_next
    case.assertGreater(owned_frames, 0)


def _reachable_forbidden(
    value: object,
    *,
    forbidden: tuple[object, ...],
    depth: int = 0,
    seen: set[int] | None = None,
) -> bool:
    if any(value is item for item in forbidden):
        return True
    if depth > 12:
        return False
    if isinstance(value, str):
        return any(type(item) is str and item in value for item in forbidden)
    if isinstance(value, bytes):
        return any(type(item) is str and item.encode("utf-8") in value for item in forbidden)
    if value is None or type(value) in {bool, int, float}:
        return False
    visited = set() if seen is None else seen
    identity = id(value)
    if identity in visited:
        return False
    visited.add(identity)
    if isinstance(value, Mapping):
        children = (*value.keys(), *value.values())
    elif isinstance(value, (list, tuple, set, frozenset)):
        children = tuple(value)
    elif isinstance(value, BaseException):
        children = (*value.args, value.__cause__, value.__context__)
    else:
        slots = getattr(type(value), "__slots__", ())
        names = (slots,) if isinstance(slots, str) else slots
        children = tuple(
            getattr(value, name) for name in names if isinstance(name, str) and hasattr(value, name)
        )
    return any(
        _reachable_forbidden(
            child,
            forbidden=forbidden,
            depth=depth + 1,
            seen=visited,
        )
        for child in children
    )


def _construction_input() -> SequentialHttpConstructionStartIdempotencyInput:
    _, plan, result, _ = _http_fixture()
    return SequentialHttpConstructionStartIdempotencyInput(
        {
            "command_origin": "local.http",
            "authority_scope": plan.payload["authority_scope"],
            "challenge_id": plan.payload["challenge_id"],
            "invocation_id": plan.payload["invocation_id"],
            "execution_profile": plan.payload["execution_profile"],
            "binding_digest": plan.payload["agent_binding_digest"],
            "plan_commitment": result.plan_commitment,
            "response_construction_display_digest": plan.payload[
                "response_construction_display_digest"
            ],
            "sink_adapter_id": plan.payload["response_construction"]["sink_adapter_id"],
        }
    )


def _lifecycle_evidence(
    *,
    purpose: SequentialHttpMetadataReadPurpose,
    state: SequentialHttpDurableMetadataState,
    lane: AgentRunSequentialObservationLaneState,
) -> SequentialHttpResponseConstructionMetadataEvidence:
    value = _construction_input()
    return SequentialHttpResponseConstructionMetadataEvidence(
        purpose=purpose,
        state=state,
        challenge_id=value.challenge_id,
        invocation_id=value.invocation_id,
        job_id=_JOB_ID,
        run_id=_RUN_ID,
        delegation_id=_DELEGATION_ID,
        resource_quarantined=False,
        observation_lane_state=lane,
    )


if __name__ == "__main__":
    unittest.main()
