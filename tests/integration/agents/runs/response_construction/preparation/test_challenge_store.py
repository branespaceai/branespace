from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.sqlite.agents.challenges.records import (
    CHALLENGE_COLUMNS,
    CHALLENGE_COLUMNS_SQL,
    CHALLENGE_PAYLOAD_COLUMNS,
    challenge_from_row,
    placeholders,
)
from branespace.data_layer.sqlite.agents.challenges.store import (
    SQLiteSequentialRunChallengeStore,
)
from branespace.data_layer.sqlite.computer_executions.challenge_coordination import (
    SQLiteSupervisedChallengeCoordinationError,
    active_sequential_challenge_for_tuple,
)
from branespace.data_layer.sqlite.computer_executions.store import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as construction,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID,
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    invalidate_sequential_run_response_construction_challenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID,
    SequentialRunSupervisedChallenge,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePersistenceError,
    SequentialRunChallengePreparationState,
)
from branespace.kernel.ports.computer.computer_executions import ComputerChallengePreparationState
from tests.support.computer.persistence.sqlite import (
    _prepared_challenge as _prepared_direct_challenge,
)

_ISSUED = "2026-07-26T12:00:00Z"
_AFTER_ISSUED = "2026-07-26T12:00:01Z"
_EXPIRES = "2026-07-26T12:05:00Z"
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_DIGEST_3 = "sha256:" + ("3" * 64)
_DIGEST_4 = "sha256:" + ("4" * 64)
_DIGEST_5 = "sha256:" + ("5" * 64)
_DIGEST_6 = "sha256:" + ("6" * 64)
_PLAN_COMMITMENT = "hmac-sha256:" + ("a" * 64)


class SequentialResponseConstructionChallengePersistenceTests(unittest.TestCase):
    def test_baseline_preserves_exact_v1_rows_and_existing_invariants(self) -> None:
        challenge = _v1_challenge()
        migrations = load_migrations()
        through_v1 = migrations

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            closing(connect_database(Path(tmpdir) / "branespace.sqlite3")) as connection,
        ):
            run_migrations(connection, through_v1)
            connection.execute(
                f"""
                    INSERT INTO agent_run_sequential_supervised_challenges (
                        {", ".join(CHALLENGE_PAYLOAD_COLUMNS)}
                    ) VALUES ({placeholders(CHALLENGE_PAYLOAD_COLUMNS)})
                    """,
                tuple(challenge.payload[column] for column in CHALLENGE_PAYLOAD_COLUMNS),
            )
            connection.commit()

            self.assertEqual(run_migrations(connection, migrations), 0)
            store = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            )
            readback = store.get(challenge.challenge_id)
            raw = connection.execute(
                """
                    SELECT response_construction_json,
                           response_construction_display_digest
                    FROM agent_run_sequential_supervised_challenges
                    WHERE challenge_id = ?
                    """,
                (challenge.challenge_id,),
            ).fetchone()
            triggers = {
                row["name"]
                for row in connection.execute(
                    """
                        SELECT name FROM sqlite_master
                        WHERE type = 'trigger' AND name LIKE '%cross_profile_insert'
                        """
                )
            }
            foreign_key_problems = connection.execute("PRAGMA foreign_key_check").fetchall()

        self.assertEqual(readback, challenge)
        self.assertIsNone(raw["response_construction_json"])
        self.assertIsNone(raw["response_construction_display_digest"])
        self.assertEqual(
            triggers,
            {
                "agent_run_sequential_challenges_cross_profile_insert",
                "computer_supervised_challenges_cross_profile_insert",
            },
        )
        self.assertEqual(foreign_key_problems, [])

    def test_v2_store_persists_only_canonical_display_and_digest(self) -> None:
        challenge = _v2_challenge()
        with _Database() as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                result = store.prepare(scope=scope, challenge=challenge, now=_ISSUED)
            readback = store.get(challenge.challenge_id)
            raw = connection.execute(
                f"""
                SELECT {CHALLENGE_COLUMNS_SQL}
                FROM agent_run_sequential_supervised_challenges
                WHERE challenge_id = ?
                """,
                (challenge.challenge_id,),
            ).fetchone()
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(agent_run_sequential_supervised_challenges)"
                )
            }

        expected_display = canonical_json_bytes(challenge.payload["response_construction"]).decode(
            "utf-8"
        )
        self.assertIs(result.state, SequentialRunChallengePreparationState.PREPARED)
        self.assertEqual(result.challenge, challenge)
        self.assertEqual(readback, challenge)
        self.assertEqual(raw["response_construction_json"], expected_display)
        self.assertEqual(
            raw["response_construction_display_digest"],
            challenge.payload["response_construction_display_digest"],
        )
        self.assertIsNone(raw["remote_channel_json"])
        self.assertNotIn("goal", raw["response_construction_json"])
        self.assertNotIn("blocks", raw["response_construction_json"])
        self.assertNotIn("challenge_token", raw["response_construction_json"])
        self.assertEqual(columns, set(CHALLENGE_COLUMNS))
        self.assertEqual(
            columns - set(CHALLENGE_PAYLOAD_COLUMNS),
            {
                "response_construction_json",
                "response_construction_display_digest",
                "remote_channel_json",
            },
        )

    def test_v2_store_accepts_exact_nonempty_stage_display(self) -> None:
        challenge = _v2_challenge(display=_one_stage_display())
        with _Database() as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                result = store.prepare(scope=scope, challenge=challenge, now=_ISSUED)
            readback = store.get(challenge.challenge_id)

        self.assertIs(result.state, SequentialRunChallengePreparationState.PREPARED)
        self.assertEqual(readback, challenge)
        self.assertEqual(
            readback.payload["response_construction"]["selection"]["operator_provider_ids"],
            ("com.example.response.redact",),
        )

    def test_v2_compare_and_set_retains_display_and_new_invalidation_code(self) -> None:
        challenge = _v2_challenge()
        replacement = invalidate_sequential_run_response_construction_challenge(
            challenge,
            invalidation_code=(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED
            ),
            transitioned_at=_AFTER_ISSUED,
        )
        with _Database() as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                store.prepare(scope=scope, challenge=challenge, now=_ISSUED)
            with transactions.transaction() as scope:
                persisted = store.compare_and_set(
                    scope=scope,
                    expected=challenge,
                    replacement=replacement,
                )
            readback = store.get(challenge.challenge_id)

        self.assertEqual(persisted, replacement)
        self.assertEqual(readback, replacement)
        self.assertIs(
            persisted.invalidation_code,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
        )
        self.assertEqual(
            persisted.payload["response_construction"],
            challenge.payload["response_construction"],
        )

    def test_sql_and_row_adapter_reject_noncanonical_or_digest_drift(self) -> None:
        challenge = _v2_challenge()
        with _Database() as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                store.prepare(scope=scope, challenge=challenge, now=_ISSUED)
            raw = connection.execute(
                """
                SELECT response_construction_json
                FROM agent_run_sequential_supervised_challenges
                WHERE challenge_id = ?
                """,
                (challenge.challenge_id,),
            ).fetchone()["response_construction_json"]
            connection.execute("DROP TRIGGER agent_run_sequential_challenges_transition_discipline")
            connection.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    UPDATE agent_run_sequential_supervised_challenges
                    SET response_construction_json = ?
                    WHERE challenge_id = ?
                    """,
                    (" " + raw, challenge.challenge_id),
                )
            connection.rollback()
            missing_gate = json.loads(raw)
            missing_gate.pop("gate_id")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    UPDATE agent_run_sequential_supervised_challenges
                    SET response_construction_json = ?
                    WHERE challenge_id = ?
                    """,
                    (
                        canonical_json_bytes(missing_gate).decode("utf-8"),
                        challenge.challenge_id,
                    ),
                )
            connection.rollback()
            connection.execute(
                """
                UPDATE agent_run_sequential_supervised_challenges
                SET response_construction_display_digest = ?
                WHERE challenge_id = ?
                """,
                ("sha256:" + ("f" * 64), challenge.challenge_id),
            )
            connection.commit()
            with self.assertRaisesRegex(
                SequentialRunChallengePersistenceError,
                "durable initial Run challenge is invalid",
            ) as caught:
                store.get(challenge.challenge_id)
            self.assertIsNone(caught.exception.__cause__)
            self.assertNotIn("f" * 64, str(caught.exception))

    def test_poisoned_v2_rows_have_no_raw_exception_custody(self) -> None:
        challenge = _v2_challenge()
        with _Database() as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                store.prepare(scope=scope, challenge=challenge, now=_ISSUED)
            raw = connection.execute(
                f"""
                SELECT {CHALLENGE_COLUMNS_SQL}
                FROM agent_run_sequential_supervised_challenges
                WHERE challenge_id = ?
                """,
                (challenge.challenge_id,),
            ).fetchone()
            self.assertIsNotNone(raw)
            select_columns = ", ".join(f"? AS {column}" for column in CHALLENGE_COLUMNS)
            poison_cases = (
                (
                    "invalid_family",
                    "ADR125-invalid-family-raw-row-canary",
                    {"schema_id": "ADR125-invalid-family-raw-row-canary"},
                ),
                (
                    "noncanonical_display",
                    "ADR125-noncanonical-display-raw-row-canary",
                    {
                        "response_construction_json": (
                            ' {"canary":"ADR125-noncanonical-display-raw-row-canary"}'
                        )
                    },
                ),
                (
                    "oversize_display",
                    "ADR125-oversize-display-raw-row-canary",
                    {
                        "response_construction_json": (
                            "ADR125-oversize-display-raw-row-canary"
                            + (
                                "x"
                                * (
                                    construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_DISPLAY_BYTES
                                    + 1
                                )
                            )
                        )
                    },
                ),
            )

            for case_name, canary, overrides in poison_cases:
                with self.subTest(case=case_name):
                    poisoned_row = connection.execute(
                        f"SELECT {select_columns}",
                        tuple(overrides.get(column, raw[column]) for column in CHALLENGE_COLUMNS),
                    ).fetchone()
                    self.assertIsNotNone(poisoned_row)

                    try:
                        challenge_from_row(poisoned_row)
                    except SequentialRunChallengePersistenceError as exc:
                        error = exc
                        error_traceback = exc.__traceback__
                    else:
                        self.fail("poisoned durable challenge row was accepted")

                    self.assertEqual(
                        str(error),
                        "durable initial Run challenge is invalid.",
                    )
                    self.assertIsNone(error.__cause__)
                    self.assertIsNone(error.__context__)
                    records_frames: list[tuple[str, dict[str, object]]] = []
                    traceback = error_traceback
                    records_filename = challenge_from_row.__code__.co_filename
                    while traceback is not None:
                        if traceback.tb_frame.f_code.co_filename == records_filename:
                            records_frames.append(
                                (
                                    traceback.tb_frame.f_code.co_name,
                                    dict(traceback.tb_frame.f_locals),
                                )
                            )
                        traceback = traceback.tb_next

                    self.assertEqual(
                        [name for name, _frame_locals in records_frames],
                        ["challenge_from_row"],
                    )
                    for _name, frame_locals in records_frames:
                        self.assertNotIn("row", frame_locals)
                        self.assertNotIn("payload", frame_locals)
                        self.assertFalse(
                            any(isinstance(value, sqlite3.Row) for value in frame_locals.values())
                        )
                        self.assertFalse(
                            any(
                                isinstance(
                                    value,
                                    (
                                        SequentialRunSupervisedChallenge,
                                        SequentialRunResponseConstructionSupervisedChallenge,
                                    ),
                                )
                                for value in frame_locals.values()
                            )
                        )
                        self.assertNotIn(canary, repr(frame_locals))

    def test_poisoned_v2_rows_do_not_escape_through_store_or_coordination(self) -> None:
        challenge = _v2_challenge()
        canary = "sha256:" + ("c0ffee" * 10) + "c0ff"
        with _Database() as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                store.prepare(scope=scope, challenge=challenge, now=_ISSUED)
            connection.execute("DROP TRIGGER agent_run_sequential_challenges_transition_discipline")
            connection.execute(
                """
                UPDATE agent_run_sequential_supervised_challenges
                SET response_construction_display_digest = ?
                WHERE challenge_id = ?
                """,
                (canary, challenge.challenge_id),
            )
            connection.commit()

            operations = (
                (
                    "store_get",
                    SequentialRunChallengePersistenceError,
                    lambda: store.get(challenge.challenge_id),
                ),
                (
                    "shared_coordination",
                    SQLiteSupervisedChallengeCoordinationError,
                    lambda: active_sequential_challenge_for_tuple(
                        connection,
                        authority_scope=challenge.payload["authority_scope"],
                        physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
                    ),
                ),
            )
            for case_name, error_type, operation in operations:
                with self.subTest(case=case_name):
                    try:
                        operation()
                    except error_type as exc:
                        error = exc
                    else:
                        self.fail("poisoned durable challenge row was accepted")

                    self.assertIsNone(error.__cause__)
                    self.assertIsNone(error.__context__)
                    _assert_no_sqlite_row_or_canary_in_data_layer_traceback(
                        self,
                        error,
                        canary=canary,
                    )

    def test_direct_profile_atomically_replaces_active_v2_tuple(self) -> None:
        challenge = _v2_challenge()
        direct_candidate = replace(
            _prepared_direct_challenge(9_501, issued_at=_AFTER_ISSUED),
            authority_scope=challenge.payload["authority_scope"],
            physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
        )
        with _Database() as connection:
            transactions = SQLiteUnitOfWork(connection)
            sequential = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            direct = SQLiteComputerExecutionStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                sequential.prepare(scope=scope, challenge=challenge, now=_ISSUED)
            with transactions.transaction() as scope:
                result = direct.prepare_challenge(
                    scope=scope,
                    challenge=direct_candidate,
                    now=_AFTER_ISSUED,
                )
            replaced = sequential.get(challenge.challenge_id)

        self.assertIs(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertEqual(result.challenge, direct_candidate)
        self.assertIsInstance(
            replaced,
            SequentialRunResponseConstructionSupervisedChallenge,
        )
        self.assertIs(
            replaced.invalidation_code,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.REPLACED,
        )

    def test_direct_profile_expires_stale_v2_before_admission(self) -> None:
        challenge = _v2_challenge()
        direct_candidate = replace(
            _prepared_direct_challenge(9_502, issued_at=_EXPIRES),
            authority_scope=challenge.payload["authority_scope"],
            physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
        )
        with _Database() as connection:
            transactions = SQLiteUnitOfWork(connection)
            sequential = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            direct = SQLiteComputerExecutionStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                sequential.prepare(scope=scope, challenge=challenge, now=_ISSUED)
            with transactions.transaction() as scope:
                result = direct.prepare_challenge(
                    scope=scope,
                    challenge=direct_candidate,
                    now=_EXPIRES,
                )
            expired = sequential.get(challenge.challenge_id)

        self.assertIs(result.state, ComputerChallengePreparationState.PREPARED)
        self.assertEqual(result.challenge, direct_candidate)
        self.assertIsInstance(
            expired,
            SequentialRunResponseConstructionSupervisedChallenge,
        )
        self.assertIs(
            expired.invalidation_code,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.EXPIRED,
        )


def _v1_challenge() -> SequentialRunSupervisedChallenge:
    return SequentialRunSupervisedChallenge(
        {
            "schema_id": SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID,
            "schema_version": 1,
            "challenge_id": _id(1),
            "invocation_id": _id(2),
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "state": "prepared",
            "actor_id": "local.node.operator",
            "command_name": "kernel.agent_runs.invoke",
            "command_origin": "local.cli",
            "authority_scope": "app_home:/tmp/brane",
            "presenter_id": "agent.run.presenter.local_cli_controlling_tty.v1",
            "approval_method": "agent.run.approval.controlling_tty_exact_phrase.v1",
            "warning_id": "agent.run.warning.trusted_host_delegation.v1",
            "presenter_nonce": "A" * 43,
            "presenter_session_id": None,
            "host_generation_id": _id(4),
            "agent_provider_id": "agent.example",
            "agent_provider_plugin_id": "plugin.agent.example",
            "agent_runtime_artifact_revision": _DIGEST_1,
            "model_provider_id": "model.example",
            "model_provider_plugin_id": "plugin.model.example",
            "model_id": "example-model",
            "model_provider_class": "cloud_api",
            "model_data_egress_class": "external_provider",
            "memory_mode": "bound",
            "memory_plugin_id": "plugin.memory.example",
            "memory_recall_provider_id": "memory.recall.example",
            "memory_observe_provider_id": "memory.observe.example",
            "memory_scope_id": "memory.scope.example",
            "resource_reference": _id(5),
            "resource_descriptor_digest": _DIGEST_2,
            "principal_class": "current_user",
            "agent_binding_digest": _DIGEST_3,
            "computer_binding_digest": _DIGEST_4,
            "physical_resource_lock_id": _DIGEST_2,
            "policy_digest": _DIGEST_5,
            "limits_digest": _DIGEST_6,
            "predicate_count": 1,
            "computer_output_flow_id": (
                "computer.output_to_agent_bound_model_and_local_operator.v1"
            ),
            "concurrency": 1,
            "plan_commitment": _PLAN_COMMITMENT,
            "fingerprint": "a" * 16,
            "request_schema_id": "agent.run.request.v1",
            "computer_allowance": 2,
            "delegation_lifetime_seconds": 600,
            "issued_at": _ISSUED,
            "expires_at": _EXPIRES,
            "state_changed_at": _ISSUED,
            "approved_at": None,
            "consumed_at": None,
            "job_id": None,
            "run_id": None,
            "delegation_id": None,
            "invalidation_code": None,
        }
    )


def _v2_challenge(
    *,
    display: construction.AgentRunSequentialResponseConstructionDisplay | None = None,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    exact_display = _zero_stage_display() if display is None else display
    payload = dict(_v1_challenge().payload)
    payload.update(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_SUPERVISED_CHALLENGE_SCHEMA_ID,
            "schema_version": 2,
            "warning_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
            "response_construction": exact_display.payload,
            "response_construction_display_digest": (
                construction.agent_run_sequential_response_construction_display_digest(
                    exact_display
                )
            ),
        }
    )
    return SequentialRunResponseConstructionSupervisedChallenge(payload)


def _zero_stage_display() -> construction.AgentRunSequentialResponseConstructionDisplay:
    selection = construction.AgentRunSequentialResponseConstructionSelection(
        {
            "schema_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID
            ),
            "schema_version": 1,
            "operator_provider_ids": [],
        }
    )
    return construction.AgentRunSequentialResponseConstructionDisplay(
        {
            "schema_id": construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_DISPLAY_SCHEMA_ID,
            "schema_version": 1,
            "profile_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_EXPLICIT_PROFILE_ID
            ),
            "profile_revision": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION
            ),
            "selection": selection.payload,
            "selection_digest": (
                construction.agent_run_sequential_response_construction_selection_digest(selection)
            ),
            "source_adapter_id": construction.AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID,
            "source_response_schema_id": "agent.run.sequential.response.v1",
            "construction_port_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID
            ),
            "subject_id": construction.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
            "operator_capability_name": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
            ),
            "operator_contract_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
            ),
            "operator_contract_digest": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST
            ),
            "operator_request_schema_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID
            ),
            "operator_response_schema_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID
            ),
            "stages": [],
            "execution_location": "local_same_process",
            "mediated_nested_effects": "none",
            "containment": "none",
            "purpose": construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PURPOSE,
            "gate_id": construction.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
            "sink_contract_id": (
                construction.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID
            ),
            "sink_adapter_id": (
                construction.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID
            ),
            "command_result_schema_id": (
                construction.AGENT_RUN_SEQUENTIAL_CONSTRUCTED_COMMAND_RESULT_SCHEMA_ID
            ),
            "failure_policy": "withhold",
            "fallback_policy": "none",
            "retry_policy": "none",
        }
    )


def _one_stage_display() -> construction.AgentRunSequentialResponseConstructionDisplay:
    selection = construction.AgentRunSequentialResponseConstructionSelection(
        {
            "schema_id": (
                construction.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID
            ),
            "schema_version": 1,
            "operator_provider_ids": ["com.example.response.redact"],
        }
    )
    payload = dict(_zero_stage_display().payload)
    payload.update(
        {
            "selection": selection.payload,
            "selection_digest": (
                construction.agent_run_sequential_response_construction_selection_digest(selection)
            ),
            "stages": [
                {
                    "ordinal": 1,
                    "provider_id": "com.example.response.redact",
                    "provider_plugin_id": "com.example.redaction",
                    "capability_name": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
                    ),
                    "risk_class": "high",
                    "activated_manifest_digest": _DIGEST_1,
                    "runtime_artifact_revision": _DIGEST_2,
                    "steward_plugin_id": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID
                    ),
                    "contract_id": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID
                    ),
                    "contract_digest": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST
                    ),
                    "handler_shape": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_HANDLER_SHAPE
                    ),
                    "configuration_digest": (
                        construction.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST
                    ),
                }
            ],
        }
    )
    return construction.AgentRunSequentialResponseConstructionDisplay(payload)


def _assert_no_sqlite_row_or_canary_in_data_layer_traceback(
    testcase: unittest.TestCase,
    error: BaseException,
    *,
    canary: str,
) -> None:
    traceback = error.__traceback__
    inspected = 0
    while traceback is not None:
        if traceback.tb_frame.f_globals["__name__"].startswith("branespace.data_layer.sqlite."):
            inspected += 1
            for value in traceback.tb_frame.f_locals.values():
                testcase.assertFalse(_contains_sqlite_row(value))
                testcase.assertFalse(_contains_exact_text(value, canary))
        traceback = traceback.tb_next
    testcase.assertGreater(inspected, 0)


def _contains_sqlite_row(value: object, *, _seen: set[int] | None = None) -> bool:
    if isinstance(value, sqlite3.Row):
        return True
    seen = set() if _seen is None else _seen
    identity = id(value)
    if identity in seen:
        return False
    seen.add(identity)
    if type(value) is dict:
        return any(
            _contains_sqlite_row(item, _seen=seen) for pair in value.items() for item in pair
        )
    if type(value) in {list, tuple, set, frozenset}:
        return any(_contains_sqlite_row(item, _seen=seen) for item in value)
    return False


def _contains_exact_text(
    value: object,
    canary: str,
    *,
    _seen: set[int] | None = None,
) -> bool:
    if type(value) is str:
        return canary in value
    if isinstance(value, sqlite3.Row):
        return any(_contains_exact_text(item, canary) for item in tuple(value))
    seen = set() if _seen is None else _seen
    identity = id(value)
    if identity in seen:
        return False
    seen.add(identity)
    if type(value) is dict:
        return any(
            _contains_exact_text(item, canary, _seen=seen)
            for pair in value.items()
            for item in pair
        )
    if type(value) in {list, tuple, set, frozenset}:
        return any(_contains_exact_text(item, canary, _seen=seen) for item in value)
    return False


class _Database:
    def __enter__(self) -> sqlite3.Connection:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._path = Path(self._tmpdir.name) / "branespace.sqlite3"
        self._connection = connect_database(self._path)
        run_migrations(self._connection, load_migrations())
        return self._connection

    def __exit__(self, *_: object) -> None:
        self._connection.close()
        self._tmpdir.cleanup()


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


if __name__ == "__main__":
    unittest.main()
