from __future__ import annotations

import inspect
import json
import tempfile
import threading
import unittest
from contextlib import closing, suppress
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.system.agents.runs.dynamic_callbacks.controller import (
    DynamicAgentCallbackUnavailable,
    DynamicAgentProofContext,
)
from tests.system.agents.runs.dynamic_callbacks.operation import (
    grant_dynamic_agent_operation_authorities,
    prepare_fixture_operation,
    revoke_dynamic_agent_operation_authority,
)
from tests.system.agents.runs.dynamic_callbacks.preparation_fixture import (
    build_dynamic_agent_preparation_fixture,
)
from tests.system.agents.runs.dynamic_callbacks.proof import (
    invoke_dynamic_agent_callback_proof,
    proof_model_request,
)
from tests.system.agents.runs.dynamic_callbacks.proof_readback import (
    PROOF_COMPLETION_EVENT_TYPE,
    PROOF_FAILURE_EVENT_TYPE,
    PROOF_INTENT_EVENT_TYPE,
)
from tests.system.agents.runs.dynamic_callbacks.restart_inspection import (
    DynamicAgentCallbackProofAssertions,
)


class DynamicAgentCallbackLifecycleProofTests(
    DynamicAgentCallbackProofAssertions,
    unittest.TestCase,
):
    def test_zero_one_two_and_seventeen_callbacks_form_exact_completed_prefixes(self) -> None:
        for callback_count in (0, 1, 2, 17):
            with (
                self.subTest(callback_count=callback_count),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                provider_calls: list[object] = []

                def model_handler(
                    payload: object,
                    provider_calls: list[object] = provider_calls,
                ) -> object:
                    provider_calls.append(payload)
                    return {
                        "schema_version": 1,
                        "output": [
                            {
                                "type": "text",
                                "text": f"transient-reply-{len(provider_calls)}",
                            }
                        ],
                        "stop_reason": "complete",
                        "usage": {},
                    }

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)
                child_results: list[object] = []

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    callback_count: int = callback_count,
                    child_results: list[object] = child_results,
                ) -> object:
                    invoke = context.invoke_bound_model_inference
                    for ordinal in range(1, callback_count + 1):
                        child_results.append(
                            invoke(proof_model_request(f"transient-request-{ordinal}"))
                        )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "completed")
                self.assertEqual(result.completed_move_count, callback_count)
                self.assertEqual(len(result.move_ids), callback_count)
                self.assertEqual(len(provider_calls), callback_count)
                self.assertEqual(len(child_results), callback_count)
                self.assertEqual(inspection["job"]["state"], "completed")
                self.assertEqual(inspection["run"]["state"], "completed")
                self.assertEqual(inspection["move_count"], callback_count)
                self.assertEqual(inspection["completed_move_count"], callback_count)
                self.assertEqual(
                    [move["sequence"] for move in inspection["moves"]],
                    list(range(1, callback_count + 1)),
                )
                self.assertTrue(all(move["provenance"] is not None for move in inspection["moves"]))
                self.assertEqual(
                    inspection["closure"]["event_type"],
                    PROOF_COMPLETION_EVENT_TYPE,
                )
                self.assertEqual(
                    inspection["relevant_event_counts"][
                        "tests.dynamic_agent_callback.model_intent"
                    ],
                    callback_count,
                )

    def test_initialization_has_no_move_and_no_core_resource_policy_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            grant_dynamic_agent_operation_authorities(fixture)

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=lambda _request, _context: {"status": "completed"},
            )
            inspection = self.inspect_result(result)

            self.assertEqual(result.invocation_state, "completed")
            self.assertEqual(inspection["move_count"], 0)
            with closing(connect_database(database_path(fixture.app_home))) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM moves").fetchone()[0], 0)
                payload = json.loads(
                    connection.execute(
                        "SELECT payload_json FROM jobs WHERE id = ?",
                        (result.job_id,),
                    ).fetchone()[0]
                )

            self.assertEqual(
                set(payload),
                {
                    "schema_version",
                    "caller_plugin_id",
                    "agent_plugin_id",
                    "model_provider_id",
                    "model_provider_plugin_id",
                    "model_id",
                    "binding_digest",
                    "steward_plugin_id",
                    "contract_id",
                    "contract_digest",
                    "agent_manifest_digest",
                    "model_provider_manifest_digest",
                    "model_provider_runtime_artifact_revision",
                    "provider_class",
                    "data_egress_class",
                    "connection_type_id",
                    "operation_authority_scope_schema_id",
                    "operation_authority_scope_digest",
                    "model_authority_scope_schema_id",
                    "model_authority_scope_digest",
                    "payload_persisted",
                    "response_data_persisted",
                },
            )
            forbidden = {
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
            self.assertTrue(set(payload).isdisjoint(forbidden))
            self.assertTrue(
                set(inspect.signature(invoke_dynamic_agent_callback_proof).parameters).isdisjoint(
                    forbidden
                )
            )

    def test_provider_failure_and_invalid_response_terminalize_one_failed_move(self) -> None:
        for mode, terminal_event_type in (
            ("provider_failed", "kernel.model.invocation.failed"),
            ("response_invalid", "kernel.model.invocation.response_invalid"),
        ):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
                provider_call_count = 0

                def model_handler(_payload: object, mode: str = mode) -> object:
                    nonlocal provider_call_count
                    provider_call_count += 1
                    if mode == "provider_failed":
                        raise RuntimeError("private provider detail")
                    return {}

                fixture = build_dynamic_agent_preparation_fixture(
                    Path(tmpdir),
                    model_handler=model_handler,
                )
                grant_dynamic_agent_operation_authorities(fixture)

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                ) -> object:
                    context.invoke_bound_model_inference(
                        proof_model_request("transient provider request")
                    )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(result.completed_move_count, 0)
                self.assertEqual(provider_call_count, 1)
                self.assertEqual(inspection["job"]["state"], "failed")
                self.assertEqual(inspection["run"]["state"], "failed")
                self.assertEqual(inspection["active_move_state"], "failed")
                self.assertEqual(inspection["moves"][0]["state"], "failed")
                self.assertEqual(
                    inspection["moves"][0]["provenance"]["terminal_event_type"],
                    terminal_event_type,
                )
                self.assertEqual(
                    inspection["closure"]["event_type"],
                    PROOF_FAILURE_EVENT_TYPE,
                )

    def test_handler_failure_and_invalid_final_result_fail_parents_without_retry(self) -> None:
        for mode in ("handler_raised", "invalid_final_result"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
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

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    mode: str = mode,
                ) -> object:
                    if mode == "handler_raised":
                        raise RuntimeError("private agent detail")
                    context.invoke_bound_model_inference(
                        proof_model_request("transient final-result request")
                    )
                    return {"status": "not-completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                )
                inspection = self.inspect_result(result)

                expected_count = 0 if mode == "handler_raised" else 1
                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(result.completed_move_count, expected_count)
                self.assertEqual(provider_call_count, expected_count)
                self.assertEqual(inspection["job"]["state"], "failed")
                self.assertEqual(inspection["run"]["state"], "failed")
                self.assertEqual(inspection["move_count"], expected_count)
                self.assertEqual(
                    inspection["closure"]["event_type"],
                    PROOF_FAILURE_EVENT_TYPE,
                )

    def test_revocation_before_admission_creates_nothing_and_between_moves_preserves_prefix(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = build_dynamic_agent_preparation_fixture(Path(tmpdir))
            requirements = grant_dynamic_agent_operation_authorities(fixture)
            prepared = prepare_fixture_operation(fixture)
            revoke_dynamic_agent_operation_authority(
                app_home=fixture.app_home,
                grant=requirements.caller_operation_grant,
            )

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                prepared=prepared,
                agent_handler=lambda _request, _context: {"status": "completed"},
            )

            self.assertEqual(result.invocation_state, "admission_denied")
            self.assertIsNone(result.job_id)
            self.assert_no_lifecycle_rows(fixture.app_home)

        with tempfile.TemporaryDirectory() as tmpdir:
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
            requirements = grant_dynamic_agent_operation_authorities(fixture)
            prepared = prepare_fixture_operation(fixture)

            def revoking_agent(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                invoke = context.invoke_bound_model_inference
                invoke(proof_model_request("first transient request"))
                revoke_dynamic_agent_operation_authority(
                    app_home=fixture.app_home,
                    grant=requirements.agent_model_grant,
                )
                invoke(proof_model_request("second transient request"))
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                prepared=prepared,
                agent_handler=revoking_agent,
            )
            inspection = self.inspect_result(result)

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.completed_move_count, 1)
            self.assertEqual(provider_call_count, 1)
            self.assertEqual(inspection["move_count"], 1)
            self.assertEqual(inspection["moves"][0]["state"], "completed")
            self.assertEqual(inspection["job"]["state"], "failed")
            self.assertEqual(inspection["run"]["state"], "failed")

    def test_revocation_after_allocation_and_before_finalization_fails_closed(self) -> None:
        for stage, expected_completed, expected_provenance in (
            ("before_provider", 0, False),
            ("before_finalization", 1, True),
        ):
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
                requirements = grant_dynamic_agent_operation_authorities(fixture)
                prepared = prepare_fixture_operation(fixture)
                revoked = False

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    *,
                    stage: str = stage,
                    requirements=requirements,
                    fixture=fixture,
                ) -> None:
                    nonlocal revoked
                    if candidate != stage or revoked:
                        return
                    revoked = True
                    grant = (
                        requirements.agent_model_grant
                        if stage == "before_provider"
                        else requirements.caller_operation_grant
                    )
                    revoke_dynamic_agent_operation_authority(
                        app_home=fixture.app_home,
                        grant=grant,
                    )

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                ) -> object:
                    context.invoke_bound_model_inference(
                        proof_model_request("transient revocation request")
                    )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    prepared=prepared,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(result.completed_move_count, expected_completed)
                self.assertEqual(provider_call_count, expected_completed)
                self.assertEqual(inspection["job"]["state"], "failed")
                self.assertEqual(inspection["run"]["state"], "failed")
                self.assertEqual(inspection["move_count"], 1)
                self.assertEqual(
                    inspection["moves"][0]["provenance"] is not None,
                    expected_provenance,
                )

    def test_malformed_callback_and_duplicate_child_facts_fail_without_reinvocation(self) -> None:
        for mode in ("malformed_callback", "duplicate_child"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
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
                duplicated = False

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    *,
                    mode: str = mode,
                    fixture=fixture,
                ) -> None:
                    nonlocal duplicated
                    if (
                        mode != "duplicate_child"
                        or candidate != "after_child_before_validation"
                        or duplicated
                    ):
                        return
                    duplicated = True
                    with closing(connect_database(database_path(fixture.app_home))) as connection:
                        events = SQLiteEventStore(connection)
                        intent = events.list_events_by_type(event_types=(PROOF_INTENT_EVENT_TYPE,))[
                            -1
                        ]
                        events.append(
                            event_type=intent.event_type,
                            actor_id=intent.actor_id,
                            source=intent.source,
                            payload=dict(intent.payload),
                        )

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    mode: str = mode,
                ) -> object:
                    payload = (
                        {"schema_version": 1}
                        if mode == "malformed_callback"
                        else proof_model_request("transient duplicate request")
                    )
                    context.invoke_bound_model_inference(payload)
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(result.completed_move_count, 0)
                self.assertEqual(
                    provider_call_count,
                    0 if mode == "malformed_callback" else 1,
                )
                self.assertEqual(inspection["moves"][0]["state"], "failed")
                self.assertIsNone(inspection["moves"][0]["provenance"])
                self.assertEqual(
                    inspection["relevant_event_counts"][PROOF_INTENT_EVENT_TYPE],
                    0 if mode == "malformed_callback" else 2,
                )

    def test_cross_thread_and_reentrant_use_fail_before_move_allocation(self) -> None:
        for mode in ("cross_thread", "reentrant"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmpdir:
                provider_call_count = 0
                retained: dict[str, DynamicAgentProofContext] = {}
                abuse_errors: list[BaseException] = []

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
                reentered = False

                def fault_hook(
                    candidate: str,
                    _ordinal: int | None,
                    *,
                    mode: str = mode,
                    retained: dict[str, DynamicAgentProofContext] = retained,
                    abuse_errors: list[BaseException] = abuse_errors,
                ) -> None:
                    nonlocal reentered
                    if mode != "reentrant" or candidate != "before_callback" or reentered:
                        return
                    reentered = True
                    try:
                        retained["context"].invoke_bound_model_inference(
                            proof_model_request("reentrant transient request")
                        )
                    except BaseException as exc:
                        abuse_errors.append(exc)

                def agent_handler(
                    _request: object,
                    context: DynamicAgentProofContext,
                    mode: str = mode,
                    retained: dict[str, DynamicAgentProofContext] = retained,
                    abuse_errors: list[BaseException] = abuse_errors,
                ) -> object:
                    retained["context"] = context
                    if mode == "cross_thread":

                        def foreign_use() -> None:
                            try:
                                context.invoke_bound_model_inference(
                                    proof_model_request("cross-thread transient request")
                                )
                            except BaseException as exc:
                                abuse_errors.append(exc)

                        thread = threading.Thread(target=foreign_use)
                        thread.start()
                        thread.join()
                    else:
                        with suppress(DynamicAgentCallbackUnavailable):
                            context.invoke_bound_model_inference(
                                proof_model_request("outer transient request")
                            )
                    return {"status": "completed"}

                result = invoke_dynamic_agent_callback_proof(
                    fixture,
                    agent_handler=agent_handler,
                    fault_hook=fault_hook,
                )
                inspection = self.inspect_result(result)

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(result.completed_move_count, 0)
                self.assertEqual(provider_call_count, 0)
                self.assertEqual(inspection["move_count"], 0)
                self.assertEqual(len(abuse_errors), 1)
                self.assertIsInstance(abuse_errors[0], DynamicAgentCallbackUnavailable)

    def test_retained_context_is_denial_only_after_terminalization(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            provider_call_count = 0
            retained: dict[str, DynamicAgentProofContext] = {}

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

            def agent_handler(
                _request: object,
                context: DynamicAgentProofContext,
            ) -> object:
                retained["context"] = context
                context.invoke_bound_model_inference(
                    proof_model_request("in-scope transient request")
                )
                return {"status": "completed"}

            result = invoke_dynamic_agent_callback_proof(
                fixture,
                agent_handler=agent_handler,
            )
            before = self.inspect_result(result)
            retained_context = retained["context"]

            with self.assertRaises(DynamicAgentCallbackUnavailable):
                retained_context.invoke_bound_model_inference(
                    proof_model_request("retained transient request")
                )
            after = self.inspect_result(result)

            self.assertEqual(result.invocation_state, "completed")
            self.assertEqual(provider_call_count, 1)
            self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
