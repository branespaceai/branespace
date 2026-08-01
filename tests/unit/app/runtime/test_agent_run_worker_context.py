from __future__ import annotations

import copy
import inspect
import pickle
import threading
import unittest
from types import MappingProxyType
from typing import Any

from branespace.app.runtime.agent_run_worker_context import (
    _build_agent_run_sequential_worker_context,
)

_DIGEST = "sha256:" + "a" * 64
_POSIX_CONTRACT = "computer.execute.trusted_host.posix_argv.v1"


def _request() -> dict[str, Any]:
    return {"schema_version": 1, "goal": [{"type": "text", "text": "goal"}]}


def _settings() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.sequential.worker_settings.v1",
        "schema_version": 1,
        "plugin_id": "plugin.agent",
        "plugin_version": "1.0.0",
        "manifest_digest": _DIGEST,
        "revision": None,
        "settings": {},
    }


def _computer_plan() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.sequential.computer_plan.v1",
        "schema_version": 1,
        "role_alias": "computer",
        "safe_resource_descriptor": {"contract_id": _POSIX_CONTRACT},
        "approved_cwd": "/tmp",
        "approved_predicates": [{"predicate": "fixture"}],
        "allowance_total": 2,
        "delegation_expires_at": "2026-08-01T12:00:00Z",
        "principal_class": "current_user",
        "computer_output_flow_id": "flow.fixture",
        "mediated_callbacks_only": True,
        "agent_worker_containment": "none",
    }


def _model_result(text: str = "answer") -> dict[str, Any]:
    return {
        "schema_id": "agent.run.sequential.model_callback_result.v1",
        "schema_version": 1,
        "output": [{"type": "text", "text": text}],
        "stop_reason": "complete",
    }


class _Exchange:
    def __init__(self) -> None:
        self.calls: list[tuple[str, MappingProxyType]] = []
        self.responses: dict[str, Any] = {
            "seal_base": {},
            "seal_transient": {},
            "memory_recall": {
                "schema_id": "agent.run.sequential.memory_recall_size_shadow.v1",
                "schema_version": 1,
                "state": "contributed",
                "items": [
                    {
                        "item_ordinal": 0,
                        "text": "remembered",
                        "handle_ordinal": 0,
                    }
                ],
            },
            "model_inference": _model_result(),
            "computer_execution": {
                "schema_id": "agent.run.sequential.computer_callback_result.v1",
                "schema_version": 1,
                "allowance_ordinal": 1,
                "allowance_remaining": 1,
                "delegation_state": "active",
                "response": {"schema_version": 1, "outcome": "launch_failed"},
            },
        }

    def __call__(self, operation: str, body: MappingProxyType) -> dict[str, Any]:
        self.calls.append((operation, body))
        response = self.responses[operation]
        if isinstance(response, BaseException):
            raise response
        return response


def _build(*, memory_mode: str = "bound", exchange: Any = None):
    selected_exchange = _Exchange() if exchange is None else exchange
    request, context = _build_agent_run_sequential_worker_context(
        request=_request(),
        binding_digest=_DIGEST,
        memory_mode=memory_mode,
        plugin_settings=_settings(),
        computer_plan=_computer_plan(),
        exchange=selected_exchange,
    )
    return request, context, selected_exchange


class AgentRunSequentialWorkerContextTests(unittest.TestCase):
    def test_provider_values_are_recursively_immutable_and_read_only(self) -> None:
        request, context, _ = _build()

        self.assertIsInstance(request, MappingProxyType)
        self.assertIsInstance(request["goal"], tuple)
        self.assertIsInstance(request["goal"][0], MappingProxyType)
        self.assertEqual(context.schema_id, "agent.run.sequential.provider_context.v1")
        self.assertEqual(context.schema_version, 1)
        self.assertEqual(context.execution_profile, "agent.run.sequential.trusted_host.v1")
        self.assertEqual(context.binding_digest, _DIGEST)
        self.assertEqual(context.memory_mode, "bound")
        self.assertIsInstance(context.plugin_settings, MappingProxyType)
        self.assertIsInstance(context.computer_plan, MappingProxyType)
        with self.assertRaises(TypeError):
            request["goal"] = ()
        with self.assertRaises(AttributeError):
            context.memory_mode = "disabled"

    def test_exact_method_signatures_match_the_structural_abi(self) -> None:
        _, context, _ = _build()
        self.assertEqual(str(inspect.signature(context.seal_base_blocks)), "(blocks, /)")
        self.assertEqual(str(inspect.signature(context.seal_transient_blocks)), "(blocks, /)")
        self.assertEqual(str(inspect.signature(context.recall_bound_memory)), "()")
        self.assertEqual(
            str(inspect.signature(context.invoke_bound_model_inference)),
            "(*, layout, generation)",
        )
        self.assertEqual(
            str(inspect.signature(context.execute_bound_computer)),
            "(*, request)",
        )

    def test_base_seal_is_exact_once_and_equal_to_the_request_goal(self) -> None:
        request, context, exchange = _build()
        handles = context.seal_base_blocks(tuple(request["goal"]))

        self.assertEqual(len(handles), 1)
        self.assertEqual(exchange.calls[0][0], "seal_base")
        self.assertEqual(exchange.calls[0][1]["handle_ordinals"], (0,))
        with self.assertRaisesRegex(RuntimeError, "^agent callback failed\\.$"):
            context.seal_base_blocks(tuple(request["goal"]))
        self.assertTrue(context._snapshot().revoked)

    def test_handle_classes_are_distinct_identity_only_and_redacted(self) -> None:
        request, context, _ = _build()
        base = context.seal_base_blocks(tuple(request["goal"]))[0]
        transient = context.seal_transient_blocks(({"type": "text", "text": "transient"},))[0]
        memory = context.recall_bound_memory()["items"][0]["handle"]

        self.assertEqual(len({type(base), type(memory), type(transient)}), 3)
        self.assertEqual(repr(base), "<opaque agent content handle>")
        for handle in (base, memory, transient):
            with self.assertRaises(TypeError):
                copy.copy(handle)
            with self.assertRaises(TypeError):
                copy.deepcopy(handle)
            with self.assertRaises(TypeError):
                pickle.dumps(handle)

    def test_handle_ordinals_are_independent_per_kind_and_layout_is_closed(self) -> None:
        request, context, exchange = _build()
        base = context.seal_base_blocks(tuple(request["goal"]))[0]
        transient = context.seal_transient_blocks(({"type": "text", "text": "first"},))[0]
        memory = context.recall_bound_memory()["items"][0]["handle"]
        context.invoke_bound_model_inference(
            layout=(base, memory, transient), generation={"max_output_tokens": 7}
        )

        model_body = exchange.calls[-1][1]
        self.assertEqual(
            tuple(dict(item) for item in model_body["layout"]),
            (
                {"kind": "base", "handle_ordinal": 0},
                {"kind": "memory", "handle_ordinal": 0},
                {"kind": "transient", "handle_ordinal": 0},
            ),
        )
        self.assertEqual(dict(model_body["generation"]), {"max_output_tokens": 7})

    def test_memory_recall_is_bound_only_at_most_once_and_immutable(self) -> None:
        _, context, _ = _build()
        recalled = context.recall_bound_memory()

        self.assertIsInstance(recalled, MappingProxyType)
        self.assertIsInstance(recalled["items"], tuple)
        self.assertIsInstance(recalled["items"][0], MappingProxyType)
        with self.assertRaisesRegex(RuntimeError, "^agent callback failed\\.$"):
            context.recall_bound_memory()

        _, disabled, exchange = _build(memory_mode="disabled")
        with self.assertRaisesRegex(RuntimeError, "^agent callback failed\\.$"):
            disabled.recall_bound_memory()
        self.assertEqual(exchange.calls, [])

    def test_model_result_is_strict_and_recursively_immutable(self) -> None:
        request, context, _ = _build()
        base = context.seal_base_blocks(tuple(request["goal"]))
        result = context.invoke_bound_model_inference(layout=base, generation={})

        self.assertIsInstance(result, MappingProxyType)
        self.assertIsInstance(result["output"], tuple)
        self.assertIsInstance(result["output"][0], MappingProxyType)
        self.assertEqual(result["output"][0]["text"], "answer")

    def test_duplicate_or_foreign_layout_handle_revokes_before_exchange(self) -> None:
        request, context, exchange = _build()
        base = context.seal_base_blocks(tuple(request["goal"]))[0]
        prior = len(exchange.calls)

        with self.assertRaisesRegex(RuntimeError, "^agent callback failed\\.$"):
            context.invoke_bound_model_inference(layout=(base, base), generation={})
        self.assertEqual(len(exchange.calls), prior)
        self.assertTrue(context._snapshot().revoked)

    def test_callback_error_is_sanitized_without_chaining_and_freezes_context(self) -> None:
        request, context, exchange = _build()
        base = context.seal_base_blocks(tuple(request["goal"]))
        exchange.responses["model_inference"] = {
            "schema_id": "agent.run.sequential.callback_error.v1",
            "schema_version": 1,
            "role": "model_inference",
            "reason": "provider_failed",
        }

        with self.assertRaises(RuntimeError) as caught:
            context.invoke_bound_model_inference(layout=base, generation={})
        self.assertEqual(str(caught.exception), "agent callback failed.")
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(context._snapshot().revoked)

    def test_computer_callback_validates_and_freezes_the_exact_dto(self) -> None:
        _, context, exchange = _build()
        result = context.execute_bound_computer(
            request={
                "schema_version": 1,
                "executable": "/bin/printf",
                "arguments": ["hello"],
                "cwd": "/tmp",
            }
        )

        self.assertIsInstance(result, MappingProxyType)
        self.assertIsInstance(result["response"], MappingProxyType)
        self.assertEqual(result["response"]["outcome"], "launch_failed")
        self.assertEqual(exchange.calls[-1][0], "computer_execution")

    def test_cross_thread_and_reentrant_use_are_fatal(self) -> None:
        _, context, _ = _build()
        failures: list[BaseException] = []

        def cross_thread() -> None:
            try:
                context.seal_transient_blocks(({"type": "text", "text": "x"},))
            except BaseException as exc:
                failures.append(exc)

        thread = threading.Thread(target=cross_thread)
        thread.start()
        thread.join()
        self.assertEqual(str(failures[0]), "agent callback failed.")
        self.assertTrue(context._snapshot().revoked)

        holder: dict[str, Any] = {}

        def reentrant(operation: str, body: MappingProxyType) -> dict[str, Any]:
            del body
            if operation == "seal_base":
                with self.assertRaises(RuntimeError):
                    holder["context"].recall_bound_memory()
            return {}

        request, context, _ = _build(exchange=reentrant)
        holder["context"] = context
        with self.assertRaises(RuntimeError):
            context.seal_base_blocks(tuple(request["goal"]))
        self.assertTrue(context._snapshot().revoked)

    def test_final_freeze_revokes_handles_and_proves_no_active_callback(self) -> None:
        request, context, _ = _build()
        base = context.seal_base_blocks(tuple(request["goal"]))
        context.invoke_bound_model_inference(layout=base, generation={})

        snapshot = context._freeze_after_handler_return()

        self.assertTrue(snapshot.frozen)
        self.assertFalse(snapshot.revoked)
        self.assertFalse(snapshot.in_flight)
        self.assertEqual(snapshot.live_handle_count, 0)
        self.assertEqual(snapshot.callback_attempts, 1)
        self.assertEqual(snapshot.callback_successes, 1)
        with self.assertRaises(RuntimeError):
            context.invoke_bound_model_inference(layout=base, generation={})


if __name__ == "__main__":
    unittest.main()
