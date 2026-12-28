from __future__ import annotations

import copy
import pickle
import threading
import unittest
from types import MappingProxyType
from typing import Any

from branespace.app.runtime.agent_worker.context import (
    _build_agent_run_sequential_worker_context,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER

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


def _image_result(
    display_name: str = "circle.png",
    *,
    size_bytes: int = 8,
) -> dict[str, Any]:
    return {
        "schema_id": "agent.run.sequential.image_generation_result.v1",
        "schema_version": 1,
        "artifact": {
            "display_name": display_name,
            "media_type": "image/png",
            "size_bytes": size_bytes,
            "sha256": "sha256:" + "b" * 64,
        },
    }


def _web_result(
    *,
    answer: str = " A bounded answer. ",
    title: str = "Example",
    url: str = "https://example.com/",
) -> dict[str, Any]:
    return {
        "schema_id": "agent.run.sequential.web_search_result.v1",
        "schema_version": 1,
        "answer": answer,
        "sources": [
            {
                "source_ordinal": 1,
                "title": title,
                "url": url,
            }
        ],
    }


class _Exchange:
    def __init__(self) -> None:
        self.calls: list[tuple[str, MappingProxyType]] = []
        self.responses: dict[str, Any] = {
            "emit_activity": {},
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
            "image_generation": _image_result(),
            "web_search": _web_result(),
        }

    def __call__(self, operation: str, body: MappingProxyType) -> dict[str, Any]:
        self.calls.append((operation, body))
        response = self.responses[operation]
        if isinstance(response, BaseException):
            raise response
        return response


def _build(
    *,
    memory_mode: str = "bound",
    exchange: Any = None,
    native_tools: tuple[bool, bool] = (False, False),
    execution_profile: str | None = None,
    computer_plan: dict[str, Any] | None = None,
):
    selected_exchange = _Exchange() if exchange is None else exchange
    request, context = _build_agent_run_sequential_worker_context(
        request=_request(),
        execution_profile=(
            execution_profile
            or (
                "agent.run.sequential.conversation_tools_trusted_host.v4"
                if any(native_tools)
                else "agent.run.sequential.trusted_host.v1"
            )
        ),
        binding_digest=_DIGEST,
        memory_mode=memory_mode,
        plugin_settings=_settings(),
        computer_plan=_computer_plan() if computer_plan is None else computer_plan,
        exchange=selected_exchange,
        image_generation_available=native_tools[0],
        web_search_available=native_tools[1],
    )
    return request, context, selected_exchange


class AgentRunSequentialWorkerContextTests(unittest.TestCase):
    def test_computer_allowance_rejects_nonpositive_noninteger_and_inexact_values(self) -> None:
        for allowance in (True, False, 0, -1, 1.5, 17.0, MAX_EXACT_INTEGER + 1, "17", None):
            with self.subTest(allowance=allowance):
                plan = {**_computer_plan(), "allowance_total": allowance}
                with self.assertRaisesRegex(ValueError, "computer allowance is invalid"):
                    _build(computer_plan=plan)

    def test_native_tool_callbacks_are_role_gated_and_preserve_bounded_text(self) -> None:
        _, context, exchange = _build(native_tools=(True, True))

        image = context.generate_bound_image(
            prompt=" Draw a blue circle. ",
            display_name="circle.png",
        )
        search = context.search_bound_web(query=" What changed? ")

        self.assertTrue(context.image_generation_available)
        self.assertTrue(context.web_search_available)
        self.assertIsInstance(image, MappingProxyType)
        self.assertIsInstance(image["artifact"], MappingProxyType)
        self.assertEqual(image["artifact"]["display_name"], "circle.png")
        self.assertEqual(search["answer"], " A bounded answer. ")
        self.assertIsInstance(search["sources"], tuple)
        self.assertEqual(exchange.calls[-2][0], "image_generation")
        self.assertEqual(exchange.calls[-2][1]["prompt"], " Draw a blue circle. ")
        self.assertEqual(exchange.calls[-1][0], "web_search")
        self.assertEqual(exchange.calls[-1][1]["query"], " What changed? ")

        _, image_only, image_exchange = _build(native_tools=(True, False))
        with self.assertRaisesRegex(RuntimeError, "^agent callback failed\\.$"):
            image_only.search_bound_web(query="query")
        self.assertEqual(image_exchange.calls, [])

        _, web_only, web_exchange = _build(native_tools=(False, True))
        with self.assertRaisesRegex(RuntimeError, "^agent callback failed\\.$"):
            web_only.generate_bound_image(prompt="prompt", display_name="image.png")
        self.assertEqual(web_exchange.calls, [])

    def test_activity_rejects_output_deltas_and_private_extra_fields_before_exchange(
        self,
    ) -> None:
        for kind, payload in (
            ("output_text_delta", {"text": "private model protocol"}),
            (
                "tool_started",
                {
                    "tool_name": "Computer",
                    "summary": "Preparing an operation.",
                    "command": "private command",
                },
            ),
        ):
            with self.subTest(kind=kind):
                _, context, exchange = _build()
                with self.assertRaisesRegex(RuntimeError, "^agent callback failed\\.$"):
                    context.emit_activity(kind, payload)
                self.assertEqual(exchange.calls, [])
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


if __name__ == "__main__":
    unittest.main()
