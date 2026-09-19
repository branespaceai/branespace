from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from tests.system.agents.runs.dynamic_callbacks.controller import (
    DynamicAgentProofContext,
)
from tests.system.agents.runs.dynamic_callbacks.operation import (
    grant_dynamic_agent_operation_authorities,
)
from tests.system.agents.runs.dynamic_callbacks.preparation_fixture import (
    build_dynamic_agent_preparation_fixture,
)
from tests.system.agents.runs.dynamic_callbacks.proof import (
    invoke_dynamic_agent_callback_proof,
    proof_model_request,
)
from tests.system.agents.runs.dynamic_callbacks.proof_readback import (
    PROOF_FAILURE_EVENT_TYPE,
)
from tests.system.agents.runs.dynamic_callbacks.restart_inspection import (
    DynamicAgentCallbackProofAssertions,
    inspect_database,
)
from tests.system.agents.runs.dynamic_callbacks.restart_rows import (
    DynamicAgentCallbackInspectionError,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


class DynamicAgentCallbackDurabilityProofTests(
    DynamicAgentCallbackProofAssertions,
    unittest.TestCase,
):
    def test_transaction_body_failures_have_confirmed_rollback_and_known_closure(self) -> None:
        for stage, expected_state, expected_move_count, expected_completed in (
            ("initialize_body", "unavailable", 0, 0),
            ("move_allocation_body", "failed", 0, 0),
            ("relation_body", "failed", 1, 0),
            ("move_transition_body", "failed", 1, 0),
            ("completion_fact_body", "failed", 1, 1),
            ("run_completion_body", "failed", 1, 1),
            ("job_completion_body", "failed", 1, 1),
        ):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmpdir:
                fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
                grant_dynamic_agent_operation_authorities(fixture)

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    stage: str = stage,
                ) -> None:
                    if candidate == stage:
                        raise RuntimeError("injected transaction body fault")

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                ) -> object:
                    context.invoke_bound_model_inference(
                        proof_model_request("transient transaction request")
                    )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )

                self.assertEqual(result.invocation_state, expected_state)
                self.assertEqual(result.completed_move_count, expected_completed)
                if result.job_id is None:
                    self.assertEqual(stage, "initialize_body")
                    self.assert_no_lifecycle_rows(fixture.app_home)
                    continue
                inspection = self.inspect_result(result)
                self.assertEqual(inspection["job"]["state"], "failed")
                self.assertEqual(inspection["run"]["state"], "failed")
                self.assertEqual(inspection["move_count"], expected_move_count)
                self.assertEqual(
                    inspection["closure"]["event_type"],
                    PROOF_FAILURE_EVENT_TYPE,
                )

    def test_post_commit_uncertainty_is_never_closed_or_retried(self) -> None:
        cases = (
            ("initialize_after_commit", "running", 0, None, "completed"),
            ("move_allocation_after_commit", "running", 1, "running", "completed"),
            ("relation_after_commit", "running", 1, None, "completed"),
            ("success_after_commit", "completed", 1, None, "completed"),
            ("failure_after_commit", "failed", 0, None, "raise"),
        )
        for stage, parent_state, move_count, active_move_state, handler_mode in cases:
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmpdir:
                provider_call_count = 0

                def model_handler(_payload: object) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    return {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "transient"}],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    stage: str = stage,
                ) -> None:
                    if candidate == stage:
                        raise RuntimeError("injected post-commit uncertainty")

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    handler_mode: str = handler_mode,
                    stage: str = stage,
                ) -> object:
                    if handler_mode == "raise":
                        raise RuntimeError("agent failed before failure closure")
                    if stage != "initialize_after_commit":
                        context.invoke_bound_model_inference(
                            proof_model_request("transient uncertain request")
                        )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertEqual(inspection["job"]["state"], parent_state)
                self.assertEqual(inspection["run"]["state"], parent_state)
                self.assertEqual(inspection["move_count"], move_count)
                self.assertEqual(inspection["active_move_state"], active_move_state)
                self.assertLessEqual(provider_call_count, 1)
                if parent_state == "running":
                    self.assertIsNone(inspection["closure"])

    def test_readback_uncertainty_at_every_atomic_boundary_is_not_compensated(self) -> None:
        cases = (
            ("initialize_readback", "running", 0, None, "completed", 0),
            ("move_allocation_readback", "running", 1, "running", "completed", 0),
            ("relation_readback", "running", 1, None, "completed", 1),
            ("success_readback", "completed", 1, None, "completed", 1),
            ("failure_readback", "failed", 0, None, "raise", 0),
        )
        for (
            stage,
            parent_state,
            move_count,
            active_move_state,
            handler_mode,
            expected_provider_calls,
        ) in cases:
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmpdir:
                provider_call_count = 0

                def model_handler(_payload: object) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    return {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "transient"}],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    stage: str = stage,
                ) -> None:
                    if candidate == stage:
                        raise RuntimeError("injected readback uncertainty")

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    handler_mode: str = handler_mode,
                    stage: str = stage,
                ) -> object:
                    if handler_mode == "raise":
                        raise RuntimeError("agent failed before failure closure")
                    if stage != "initialize_readback":
                        context.invoke_bound_model_inference(
                            proof_model_request("transient readback request")
                        )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertEqual(provider_call_count, expected_provider_calls)
                self.assertEqual(inspection["job"]["state"], parent_state)
                self.assertEqual(inspection["run"]["state"], parent_state)
                self.assertEqual(inspection["move_count"], move_count)
                self.assertEqual(inspection["active_move_state"], active_move_state)
                if parent_state == "running":
                    self.assertIsNone(inspection["closure"])

    def test_real_post_commit_read_failures_are_outcome_unknown_without_closure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            with patch.object(
                SQLiteRuntimeStore,
                "list_moves_for_run",
                autospec=True,
                side_effect=RuntimeError("simulated initialization read failure"),
            ):
                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=lambda _request, _context: {"status": "completed"},
                )

            inspection = self.inspect_result(result)
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(inspection["job"]["state"], "running")
            self.assertEqual(inspection["run"]["state"], "running")
            self.assertEqual(inspection["move_count"], 0)
            self.assertIsNone(inspection["closure"])

        for failure_readback, expected_provider_calls, expected_move_state in (
            (1, 0, "running"),
            (2, 1, "completed"),
        ):
            with (
                self.subTest(failure_readback=failure_readback),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                provider_call_count = 0

                def model_handler(_payload: object) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    return {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "transient"}],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)
                original_get_move = SQLiteRuntimeStore.get_move
                post_commit_read_count = 0

                def fail_selected_readback(
                    store: SQLiteRuntimeStore,
                    move_id: str,
                    *,
                    failure_readback: int = failure_readback,
                    original_get_move: object = original_get_move,
                ) -> object:
                    nonlocal post_commit_read_count
                    if not store._connection.in_transaction:
                        post_commit_read_count += 1
                        if post_commit_read_count == failure_readback:
                            raise RuntimeError("simulated post-commit Move read failure")
                    return original_get_move(store, move_id)  # type: ignore[operator]

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                ) -> object:
                    context.invoke_bound_model_inference(
                        proof_model_request("transient read failure request")
                    )
                    return {"status": "completed"}

                with patch.object(
                    SQLiteRuntimeStore,
                    "get_move",
                    autospec=True,
                    side_effect=fail_selected_readback,
                ):
                    result = invoke_dynamic_agent_callback_proof(
                        fixture,
                        agent_handler=agent_handler,
                    )

                inspection = self.inspect_result(result)
                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertEqual(provider_call_count, expected_provider_calls)
                self.assertEqual(inspection["job"]["state"], "running")
                self.assertEqual(inspection["run"]["state"], "running")
                self.assertEqual(inspection["move_count"], 1)
                self.assertEqual(inspection["moves"][0]["state"], expected_move_state)
                self.assertIsNone(inspection["closure"])

    def test_confirmed_failure_closure_body_rollback_does_not_guess_a_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            def fault_hook(stage: str, _ordinal: int | None) -> None:
                if stage == "failure_fact_body":
                    raise RuntimeError("injected failure closure body fault")

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=lambda _request, _context: (_ for _ in ()).throw(
                    RuntimeError("private handler failure")
                ),
                fault_hook=fault_hook,
            )
            inspection = self.inspect_result(result)

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(inspection["job"]["state"], "running")
            self.assertEqual(inspection["run"]["state"], "running")
            self.assertEqual(inspection["move_count"], 0)
            self.assertIsNone(inspection["closure"])

    def test_fresh_process_probe_reconstructs_success_failure_and_running_states(self) -> None:
        cases = ("success", "failure", "running")
        for mode in cases:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
                if mode == "failure":

                    def model_handler(_payload: object) -> object:
                        raise RuntimeError("private provider failure")

                else:
                    model_handler = None
                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)

                def fault_hook(
                    stage: str,
                    _ordinal: int | None,
                    mode: str = mode,
                ) -> None:
                    if mode == "running" and stage == "initialize_after_commit":
                        raise RuntimeError("uncertain initialization acknowledgement")

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    mode: str = mode,
                ) -> object:
                    if mode != "running":
                        context.invoke_bound_model_inference(
                            proof_model_request("fresh-process transient request")
                        )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                output = self.run_restart_probe(result)

                expected_parent_state = {
                    "success": "completed",
                    "failure": "failed",
                    "running": "running",
                }[mode]
                self.assertEqual(output["status"], "ok")
                self.assertEqual(output["job"]["state"], expected_parent_state)
                self.assertEqual(output["run"]["state"], expected_parent_state)

    def test_fresh_process_probe_covers_unbounded_success_and_prefix_failures(self) -> None:
        for callback_count in (0, 1, 2, 17):
            with (
                self.subTest(state="success", callback_count=callback_count),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
                grant_dynamic_agent_operation_authorities(fixture)

                def successful_agent(
                    _request: object,
                    context: DynamicAgentProofContext,
                    callback_count: int = callback_count,
                ) -> object:
                    for ordinal in range(callback_count):
                        context.invoke_bound_model_inference(
                            proof_model_request(f"fresh transient request {ordinal}")
                        )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=successful_agent,
                )
                output = self.run_restart_probe(result)

                self.assertEqual(result.invocation_state, "completed")
                self.assertEqual(output["move_count"], callback_count)
                self.assertEqual(output["completed_move_count"], callback_count)
                self.assertEqual(
                    [move["sequence"] for move in output["moves"]],
                    list(range(1, callback_count + 1)),
                )

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            def zero_move_failure(
                _request: object,
                _context: DynamicAgentProofContext,
            ) -> object:
                raise RuntimeError("private zero-move failure")

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=zero_move_failure,
            )
            output = self.run_restart_probe(result)

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(output["move_count"], 0)
            self.assertEqual(output["job"]["state"], "failed")

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            def prefix_then_failed_active(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                context.invoke_bound_model_inference(proof_model_request("prefix one"))
                context.invoke_bound_model_inference(proof_model_request("prefix two"))
                context.invoke_bound_model_inference({"schema_version": 1})
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=prefix_then_failed_active,
            )
            output = self.run_restart_probe(result)

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(output["completed_move_count"], 2)
            self.assertEqual(output["active_move_state"], "failed")
            self.assertEqual(
                [move["state"] for move in output["moves"]],
                ["completed", "completed", "failed"],
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            def interrupt_third_allocation(stage: str, ordinal: int | None) -> None:
                if stage == "move_allocation_after_commit" and ordinal == 3:
                    raise RuntimeError("lost third allocation acknowledgement")

            def prefix_then_running_active(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                for ordinal in range(3):
                    context.invoke_bound_model_inference(
                        proof_model_request(f"running prefix {ordinal}")
                    )
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=prefix_then_running_active,
                fault_hook=interrupt_third_allocation,
            )
            output = self.run_restart_probe(result)

            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(output["completed_move_count"], 2)
            self.assertEqual(output["active_move_state"], "running")
            self.assertEqual(
                [move["state"] for move in output["moves"]],
                ["completed", "completed", "running"],
            )

    def test_fresh_process_inspector_rejects_exact_evidence_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir) / "baseline")
            grant_dynamic_agent_operation_authorities(fixture)

            def two_move_agent(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                context.invoke_bound_model_inference(proof_model_request("first"))
                context.invoke_bound_model_inference(proof_model_request("second"))
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=two_move_agent,
            )
            clean_inspection = self.inspect_result(result)
            source_database = database_path(result.app_home)
            closure = clean_inspection["closure"]
            self.assertIsInstance(closure, dict)
            self.assertEqual(len(result.move_ids), 2)

            tamper_cases = (
                ("job_shape", "jobs", result.job_id, "unexpected", True),
                (
                    "move_binding",
                    "moves",
                    result.move_ids[0],
                    "binding_digest",
                    "sha256:" + ("f" * 64),
                ),
                ("move_ordinal", "moves", result.move_ids[1], "callback_ordinal", 7),
                ("closure_shape", "events", closure["event_id"], "unexpected", True),
                (
                    "closure_reason",
                    "events",
                    closure["event_id"],
                    "reason",
                    "tampered closure reason",
                ),
            )
            for label, table_name, row_id, field_name, field_value in tamper_cases:
                with self.subTest(label=label):
                    tampered_database = Path(tmpdir) / f"{label}.sqlite3"
                    shutil.copyfile(source_database, tampered_database)
                    with closing(connect_database(tampered_database)) as connection:
                        if table_name == "events":
                            connection.execute("DROP TRIGGER events_no_update")
                        row = connection.execute(
                            f"SELECT payload_json FROM {table_name} WHERE id = ?",
                            (row_id,),
                        ).fetchone()
                        self.assertIsNotNone(row)
                        payload = json.loads(row["payload_json"])
                        payload[field_name] = field_value
                        connection.execute(
                            f"UPDATE {table_name} SET payload_json = ? WHERE id = ?",
                            (json.dumps(payload, sort_keys=True), row_id),
                        )

                    with self.assertRaises(DynamicAgentCallbackInspectionError) as caught:
                        inspect_database(
                            tampered_database,
                            job_id=result.job_id,
                            run_id=result.run_id,
                        )
                    self.assertEqual(
                        str(caught.exception),
                        "dynamic callback inspection invalid.",
                    )

    def test_transient_request_response_and_test_fixture_identity_are_excluded(self) -> None:
        request_secret = "PRIVATE-DYNAMIC-REQUEST-4b5f8b09"
        response_secret = "PRIVATE-DYNAMIC-RESPONSE-9dd18e73"
        with tempfile.TemporaryDirectory() as tmpdir:

            def model_handler(_payload: object) -> object:
                return {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": response_secret}],
                    "stop_reason": "complete",
                    "usage": {},
                }

            fixture = build_dynamic_agent_preparation_fixture(
                Path(tmpdir),
                model_handler=model_handler,
            )
            grant_dynamic_agent_operation_authorities(fixture)

            def agent_handler(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                context.invoke_bound_model_inference(proof_model_request(request_secret))
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=agent_handler,
            )

            self.assertEqual(result.invocation_state, "completed")
            durable_bytes = b"".join(
                path.read_bytes() for path in fixture.app_home.rglob("*") if path.is_file()
            )
            self.assertNotIn(request_secret.encode(), durable_bytes)
            self.assertNotIn(response_secret.encode(), durable_bytes)

        for production_path in (REPOSITORY_ROOT / "branespace").rglob("*.py"):
            source = production_path.read_text(encoding="utf-8")
            self.assertNotIn("tests.dynamic_agent_callback", source, production_path)
            self.assertNotIn("DynamicAgentProof", source, production_path)

    def test_recursive_durable_content_and_policy_exclusion(self) -> None:
        markers = {
            "goal": "PRIVATE-DYNAMIC-GOAL-7d45cfd1",
            "prompt": "PRIVATE-DYNAMIC-PROMPT-612b2679",
            "output": "PRIVATE-DYNAMIC-OUTPUT-900c52ff",
            "provider_error": "PRIVATE-DYNAMIC-PROVIDER-ERROR-e245a9c8",
            "connection": "PRIVATE-DYNAMIC-CONNECTION-62ad0b92",
            "secret": "PRIVATE-DYNAMIC-SECRET-cd01df08",
            "control": "PRIVATE-DYNAMIC-CONTROL-b01529dc",
            "policy_value": "PRIVATE-DYNAMIC-POLICY-6b89227c",
        }
        forbidden_policy_keys = {
            "max_moves",
            "move_limit",
            "token_budget",
            "cost_budget",
            "time_budget",
            "time_budget_ms",
            "timeout",
            "timeout_ms",
            "deadline",
            "remaining_budget",
        }

        with tempfile.TemporaryDirectory() as tmpdir:

            def successful_model(_payload: object) -> object:
                return {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": markers["output"]}],
                    "stop_reason": "complete",
                    "usage": {},
                }

            fixture = build_dynamic_agent_preparation_fixture(
                Path(tmpdir),
                model_handler=successful_model,
            )
            grant_dynamic_agent_operation_authorities(fixture)

            def successful_agent(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                context.invoke_bound_model_inference(
                    {
                        "schema_version": 1,
                        "input": [{"type": "text", "text": markers["prompt"]}],
                        "generation": {"max_output_tokens": 987_654_321},
                    }
                )
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                request={
                    "goal": markers["goal"],
                    "control": markers["control"],
                    "secret": markers["secret"],
                    "plugin_policy": {
                        "max_moves": markers["policy_value"],
                    },
                },
                agent_handler=successful_agent,
            )
            documents = self.read_durable_json_documents(fixture.app_home)
            probe_output = json.dumps(self.run_restart_probe(result), sort_keys=True)
            durable_bytes = b"".join(
                path.read_bytes() for path in fixture.app_home.rglob("*") if path.is_file()
            )

            self.assertEqual(result.invocation_state, "completed")
            self.assertTrue(self.recursive_keys(documents).isdisjoint(forbidden_policy_keys))
            self.assertNotIn("987654321", json.dumps(documents, sort_keys=True))
            for marker in markers.values():
                self.assertNotIn(marker, probe_output)
                self.assertNotIn(marker.encode(), durable_bytes)

        with tempfile.TemporaryDirectory() as tmpdir:

            def failing_model(_payload: object) -> object:
                raise RuntimeError(
                    " | ".join(
                        (
                            markers["provider_error"],
                            markers["connection"],
                            markers["secret"],
                        )
                    )
                )

            fixture = build_dynamic_agent_preparation_fixture(
                Path(tmpdir),
                model_handler=failing_model,
            )
            grant_dynamic_agent_operation_authorities(fixture)

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                request={"goal": markers["goal"]},
                agent_handler=lambda _request, context: (
                    context.invoke_bound_model_inference(proof_model_request(markers["prompt"])),
                    {"status": "completed"},
                )[-1],
            )
            documents = self.read_durable_json_documents(fixture.app_home)
            probe_output = json.dumps(self.run_restart_probe(result), sort_keys=True)
            durable_bytes = b"".join(
                path.read_bytes() for path in fixture.app_home.rglob("*") if path.is_file()
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertTrue(self.recursive_keys(documents).isdisjoint(forbidden_policy_keys))
            for marker in markers.values():
                self.assertNotIn(marker, probe_output)
                self.assertNotIn(marker.encode(), durable_bytes)


if __name__ == "__main__":
    unittest.main()
