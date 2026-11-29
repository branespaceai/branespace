"""Host-only native result correlation; these helpers grant no execution authority."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.services.agents.tools.unified_execution.catalogue import (
    bound_operation_definitions,
)
from branespace.app.services.agents.tools.unified_execution.custody import RunOperationCustody
from branespace.kernel.domain.models.model_inference_tools import ModelUnifiedToolProposal
from tests.contract.tools.agent.test_definition_validation_work import binding_set


class UnifiedOperationCustodyTests(unittest.TestCase):
    def custody(self, *, saved=1, **roles):
        custody = RunOperationCustody(
            saved_bindings=binding_set(("remote",) * saved),
            run_binding_digest="sha256:" + "a" * 64,
            image_model_id="fixture-image" if roles.get("image") else None,
            operations=bound_operation_definitions(
                **(
                    dict(computer=False, image=False, web=True, acquisition=False, skills=False)
                    | roles
                )
            ),
        )
        self.addCleanup(custody.close)
        return custody

    def propose(self, custody, *, position=0, alias="operation_0003", arguments=None):
        arguments = arguments or {"query": "fixture weather"}
        model = SimpleNamespace(id=str(uuid4()), move_type="agent.run.model_inference.v1")
        frame = custody.admit(
            proposal=ModelUnifiedToolProposal(alias, json.dumps(arguments)),
            source_model_move_id=model.id,
            selected_entry_count=position,
        )
        return model, frame

    def settle(self, custody, model, *, operation="web_search", payload=None, result=None):
        custody.stage_result(
            operation=operation,
            payload=payload or {"query": "fixture weather"},
            result=result or {"answer": "fixture answer", "sources": []},
            completed_prefix=(
                model,
                SimpleNamespace(
                    id=str(uuid4()),
                    move_type={
                        "web_search": "agent.run.web_search.v1",
                        "computer_execution": "agent.run.computer_execution.v1",
                    }[operation],
                ),
            ),
        )

    def test_all_saved_tools_and_only_bound_native_roles_share_one_catalogue(self):
        custody = self.custody(saved=32, computer=True, image=True, acquisition=True, skills=True)
        self.assertEqual(len(custody.definitions), 37)
        self.assertEqual(len({item["tool_alias"] for item in custody.definitions}), 37)
        self.assertEqual(len(self.custody(web=False).definitions), 1)

    def test_file_proposal_requires_an_explicit_purpose_and_binds_it_to_the_read(self):
        custody = self.custody(acquisition=True)
        request = {"schema_version": 2, "path": "/fixture/scene.project", "purpose": "preview"}
        for invalid in (
            {"schema_version": 1, "path": request["path"]},
            {key: value for key, value in request.items() if key != "purpose"},
            request | {"purpose": "send"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.propose(custody, alias="operation_0004", arguments=invalid)
        self.propose(custody, alias="operation_0004", arguments=request)
        with self.assertRaises(ValueError):
            custody.require_operation(
                "computer_artifact_acquisition", {"request": request | {"purpose": "inspect"}}
            )
        custody.require_operation("computer_artifact_acquisition", {"request": request})

    def test_catalogue_routes_file_review_only_to_a_bound_acquisition(self):
        def descriptions(acquisition):
            return {
                item["tool_alias"]: item["public_description"]
                for item in self.custody(computer=True, acquisition=acquisition).definitions
            }

        both = descriptions(True)
        self.assertIn("operation_0004", both["operation_0001"])
        self.assertIn("file review", both["operation_0004"])
        self.assertIn("summarize", both["operation_0004"])
        command_only = descriptions(False)
        self.assertNotIn("operation_0004", command_only)
        self.assertNotIn("operation_0004", command_only["operation_0001"])

    def test_result_is_not_released_until_delivery_acknowledgment(self):
        custody = self.custody()
        model, frame = self.propose(custody)
        with self.assertRaisesRegex(ValueError, "unsettled"):
            custody.merge(())
        self.settle(custody, model)
        with self.assertRaisesRegex(ValueError, "unsettled"):
            custody.merge(())
        custody.acknowledge()
        exchange = custody.merge(())
        self.assertEqual([item["kind"] for item in exchange], ["proposal", "success"])
        self.assertEqual({item["model_call_id"] for item in exchange}, {frame["model_call_id"]})
        self.assertEqual(
            json.loads(exchange[1]["canonical_json_content"])["answer"], "fixture answer"
        )

    def test_alias_arguments_and_callback_must_match_exact_proposal(self):
        custody = self.custody()
        with self.assertRaises((KeyError, ValueError)):
            self.propose(custody, alias="operation_0002")
        with self.assertRaises(ValueError):
            self.propose(custody, arguments={"prompt": "wrong field"})
        self.propose(custody)
        for operation, payload in (
            ("image_generation", {"query": "fixture weather"}),
            ("web_search", {"query": "substituted"}),
            ("web_search", {"query": "fixture weather", "extra": True}),
        ):
            with self.subTest(operation=operation, payload=payload), self.assertRaises(ValueError):
                custody.require_operation(operation, payload)

    def test_actual_source_and_result_move_are_required_before_staging(self):
        for prefix_kind in ("missing", "model_only", "wrong_role"):
            with self.subTest(prefix=prefix_kind):
                custody = self.custody()
                model, _ = self.propose(custody)
                prefix = {
                    "missing": (),
                    "model_only": (model,),
                    "wrong_role": (
                        model,
                        SimpleNamespace(id=str(uuid4()), move_type="agent.run.image_generation.v1"),
                    ),
                }[prefix_kind]
                with self.assertRaises(ValueError):
                    custody.stage_result(
                        operation="web_search",
                        payload={"query": "fixture weather"},
                        result={"answer": "cannot release"},
                        completed_prefix=prefix,
                    )
                with self.assertRaises(ValueError):
                    custody.acknowledge()

    def test_selected_and_native_results_preserve_chronological_order(self):
        custody = self.custody()
        selected_call = str(uuid4())
        selected = (
            {
                "schema_version": 1,
                "kind": "proposal",
                "model_call_id": selected_call,
                "tool_alias": "tool_0001",
                "arguments_canonical_json": '{"document_id":"fixture"}',
            },
            {
                "schema_version": 1,
                "kind": "success",
                "model_call_id": selected_call,
                "tool_alias": "tool_0001",
                "settlement": "succeeded",
                "content_class": "canonical_json",
                "canonical_json_content": '{"text":"selected result"}',
            },
        )
        first, _ = self.propose(custody)
        self.settle(custody, first)
        custody.acknowledge()
        second, _ = self.propose(custody, position=2)
        self.settle(custody, second)
        custody.acknowledge()
        self.assertEqual(
            [item["tool_alias"] for item in custody.merge(selected)],
            ["operation_0003"] * 2 + ["tool_0001"] * 2 + ["operation_0003"] * 2,
        )

    def test_large_computer_response_uses_native_not_legacy_saved_result_bound(self):
        custody = self.custody(computer=True)
        request = {"schema_version": 1, "executable": "/bin/echo", "arguments": [], "cwd": "/tmp"}
        model, _ = self.propose(custody, alias="operation_0001", arguments=request)
        result = {"response": {"stdout": "x" * 300_000, "stderr": "", "outcome": "succeeded"}}
        self.settle(
            custody,
            model,
            operation="computer_execution",
            payload={"request": request},
            result=result,
        )
        custody.acknowledge()
        self.assertEqual(json.loads(custody.merge(())[1]["canonical_json_content"]), result)

    def test_close_drops_results_and_prevents_further_release(self):
        custody = self.custody()
        model, _ = self.propose(custody)
        self.settle(custody, model)
        custody.acknowledge()
        custody.close()
        self.assertEqual(custody.definitions, ())
        for action in (
            lambda: custody.merge(()),
            lambda: custody.contains("operation_0003"),
            custody.acknowledge,
        ):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                action()

    def test_oversize_result_and_cross_thread_cannot_publish_success(self):
        custody = self.custody()
        model, _ = self.propose(custody)
        with self.assertRaises(ValueError):
            self.settle(custody, model, result={"answer": "x" * 3_145_728})
        with self.assertRaises(ValueError):
            custody.acknowledge()
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            self.assertRaisesRegex(ValueError, "unavailable"),
        ):
            pool.submit(custody.contains, "operation_0003").result(timeout=5)
