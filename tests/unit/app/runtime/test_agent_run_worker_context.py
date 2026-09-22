from __future__ import annotations

import copy
import inspect
import pickle
import threading
import unittest
from types import MappingProxyType
from typing import Any
from uuid import uuid4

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

    def test_computer_allowance_accepts_positive_exact_integers_above_sixteen(self) -> None:
        for allowance in (1, 16, 17, MAX_EXACT_INTEGER):
            with self.subTest(allowance=allowance):
                plan = {**_computer_plan(), "allowance_total": allowance}
                _, context, exchange = _build(computer_plan=plan)

                self.assertEqual(context.computer_plan["allowance_total"], allowance)
                self.assertIs(type(context.computer_plan["allowance_total"]), int)
                self.assertEqual(exchange.calls, [])

    def test_computer_allowance_rejects_nonpositive_noninteger_and_inexact_values(self) -> None:
        for allowance in (True, False, 0, -1, 1.5, 17.0, MAX_EXACT_INTEGER + 1, "17", None):
            with self.subTest(allowance=allowance):
                plan = {**_computer_plan(), "allowance_total": allowance}
                with self.assertRaisesRegex(ValueError, "computer allowance is invalid"):
                    _build(computer_plan=plan)

    def test_larger_computer_allowance_does_not_expand_the_predicate_limit(self) -> None:
        plan = {
            **_computer_plan(),
            "allowance_total": MAX_EXACT_INTEGER,
            "approved_predicates": [{"predicate": ordinal} for ordinal in range(16)],
        }
        _, context, _ = _build(computer_plan=plan)
        self.assertEqual(len(context.computer_plan["approved_predicates"]), 16)

        plan["approved_predicates"].append({"predicate": 16})
        with self.assertRaisesRegex(ValueError, "computer predicates are invalid"):
            _build(computer_plan=plan)

    def test_request_freeze_accepts_bounded_conversation_metadata(self) -> None:
        request = _request()
        turn_id = str(uuid4())
        request["metadata"] = {
            "branespace.conversation_turn.v1": {
                "schema_version": 1,
                "turn_id": turn_id,
                "conversation_id": str(uuid4()),
                "preset_id": "preset_" + ("1" * 32),
                "preset_revision": "rev_" + ("2" * 32),
                "conversation_authority_agent_provider_id": "agent.example",
                "conversation_authority_agent_provider_plugin_id": "plugin.agent.example",
                "accepted_event_id": str(uuid4()),
                "claimed_generation_id": str(uuid4()),
            },
            "branespace.conversation_context.v1": {
                "schema_version": 1,
                "truncated": False,
                "messages": [
                    {
                        "role": "user",
                        "content": [{"type": "text", "text": "Earlier request"}],
                    }
                ],
            },
            "branespace.operation_workspace.v1": {
                "schema_version": 1,
                "working_directory": "/tmp/conversation/work",
                "input_directory": "/tmp/conversation/inputs",
                "output_directory": "/tmp/conversation/outputs",
                "input_files": ["01-input.txt"],
                "output_limits": {
                    "max_files": 4,
                    "max_file_bytes": 786_432,
                    "max_aggregate_bytes": 2_097_152,
                },
            },
        }

        frozen, _ = _build_agent_run_sequential_worker_context(
            request=request,
            binding_digest=_DIGEST,
            memory_mode="bound",
            plugin_settings=_settings(),
            computer_plan=_computer_plan(),
            exchange=_Exchange(),
        )

        self.assertEqual(
            frozen["metadata"]["branespace.conversation_turn.v1"]["turn_id"],
            turn_id,
        )
        self.assertIsInstance(frozen["metadata"], MappingProxyType)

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
        self.assertEqual(
            str(inspect.signature(context.generate_bound_image)),
            "(*, prompt, display_name)",
        )
        self.assertEqual(
            str(inspect.signature(context.search_bound_web)),
            "(*, query)",
        )
        self.assertEqual(
            str(inspect.signature(context.emit_activity)),
            "(kind, payload, /)",
        )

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

    def test_native_tool_context_accepts_only_current_profiles(self) -> None:
        for execution_profile in (
            "agent.run.sequential.conversation_tools_trusted_host.v4",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
        ):
            with self.subTest(execution_profile=execution_profile):
                _, context, _ = _build(
                    native_tools=(True, False),
                    execution_profile=execution_profile,
                )
                self.assertEqual(context.execution_profile, execution_profile)
                self.assertTrue(context.image_generation_available)
        for retained_profile in (
            "agent.run.sequential.conversation_tools_trusted_host.v2",
            "agent.run.sequential.conversation_tools_trusted_host.v3",
            "agent.run.sequential.conversation_contextual_tools_trusted_host.v4",
        ):
            with self.subTest(retained_profile=retained_profile), self.assertRaises(TypeError):
                _build(
                    native_tools=(True, False),
                    execution_profile=retained_profile,
                )

    def test_native_tool_mirror_rejects_noncanonical_names_and_oversized_web_evidence(
        self,
    ) -> None:
        for invalid_name in (
            "cafe\N{COMBINING ACUTE ACCENT}.png",
            "control\n.png",
        ):
            with self.subTest(display_name=repr(invalid_name)):
                _, context, exchange = _build(native_tools=(True, False))
                with self.assertRaisesRegex(RuntimeError, "^agent callback failed\\.$"):
                    context.generate_bound_image(
                        prompt="prompt",
                        display_name=invalid_name,
                    )
                self.assertEqual(exchange.calls, [])

        for field_name, response in (
            ("answer", _web_result(answer="x" * 65_537)),
            ("title", _web_result(title="x" * 513)),
            ("url", _web_result(url="https://example.com/" + "x" * 2_048)),
        ):
            with self.subTest(field_name=field_name):
                exchange = _Exchange()
                exchange.responses["web_search"] = response
                _, context, _ = _build(
                    exchange=exchange,
                    native_tools=(False, True),
                )
                with self.assertRaisesRegex(RuntimeError, "^agent callback failed\\.$"):
                    context.search_bound_web(query="query")

    def test_native_image_metadata_accepts_eight_mebibytes_and_rejects_plus_one(self) -> None:
        exact_exchange = _Exchange()
        exact_exchange.responses["image_generation"] = _image_result(size_bytes=8 * 1024 * 1024)
        _, exact, _ = _build(exchange=exact_exchange, native_tools=(True, False))

        self.assertEqual(
            exact.generate_bound_image(prompt="prompt", display_name="circle.png")["artifact"][
                "size_bytes"
            ],
            8 * 1024 * 1024,
        )

        oversized_exchange = _Exchange()
        oversized_exchange.responses["image_generation"] = _image_result(
            size_bytes=8 * 1024 * 1024 + 1
        )
        _, oversized, _ = _build(
            exchange=oversized_exchange,
            native_tools=(True, False),
        )
        with self.assertRaisesRegex(RuntimeError, "^agent callback failed\\.$"):
            oversized.generate_bound_image(prompt="prompt", display_name="circle.png")

    def test_activity_is_closed_bounded_and_not_a_durable_callback(self) -> None:
        _, context, exchange = _build()

        self.assertTrue(context.activity_available)
        self.assertIsNone(
            context.emit_activity(
                "reasoning_summary",
                {"summary": "Planning the next bounded step."},
            )
        )

        operation, payload = exchange.calls[-1]
        self.assertEqual(operation, "emit_activity")
        self.assertEqual(payload["kind"], "reasoning_summary")
        self.assertEqual(
            dict(payload["payload"]),
            {"summary": "Planning the next bounded step."},
        )
        snapshot = context._snapshot()
        self.assertEqual(snapshot.callback_attempts, 0)
        self.assertEqual(snapshot.callback_successes, 0)
        self.assertEqual(snapshot.exchange_attempts, 1)

        _, oversized_context, oversized_exchange = _build()
        with self.assertRaisesRegex(RuntimeError, "^agent callback failed\\.$"):
            oversized_context.emit_activity(
                "status",
                {"message": "x" * (16 * 1024)},
            )
        self.assertEqual(oversized_exchange.calls, [])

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
