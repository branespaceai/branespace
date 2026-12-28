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
from tests.contract.tools.agent.definition_validation_work_support import binding_set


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
