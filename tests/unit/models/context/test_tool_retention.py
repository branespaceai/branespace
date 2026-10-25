import unittest

from branespace.app.services.models.context.tool_retention import settled_groups
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from tests.contract.tools.agent.test_model_exchange import proposal, success


class SettledContextTests(unittest.TestCase):
    def test_complete_pair_stays_indivisible(self):
        pair = (proposal(), success())
        self.assertEqual(settled_groups(pair), (pair,))

    def test_pending_unknown_foreign_and_duplicate_exchange_cannot_be_retained(self):
        for entries in (
            (proposal(),),
            (success(),),
            (proposal(), success() | {"settlement": "outcome_unknown"}),
            (proposal(), success("other")),
            (proposal(), success(), proposal(), success()),
        ):
            with self.subTest(entries=entries), self.assertRaises(ContextBudgetError):
                settled_groups(entries)


class SettledNativeHandleTests(unittest.TestCase):
    def test_only_exact_completed_host_results_can_be_selected(self):
        from types import SimpleNamespace

        from branespace.app.services.agents.runs.sequential.execution.host.settled_context import (
            SettledContextHandles,
        )

        handles = SettledContextHandles()
        request, result = {"query": "public facts"}, {"answer": "untrusted tool text"}
        move = SimpleNamespace(id="move", state=SimpleNamespace(value="running"))
        with self.assertRaises(ValueError):
            handles.record("web_search", 11, move, request, result)
        move.state.value = "completed"
        handles.record("web_search", 11, move, request, result)
        result["answer"] = "forged after delivery"
        with self.assertRaises(ValueError):
            handles.select({"role": "web_search", "operation_ordinal": 11}, 0)
        text = handles.select({"role": "web_search", "operation_ordinal": 1}, 0)
        self.assertIn("untrusted tool text", text)
        self.assertNotIn("forged", text)
        with self.assertRaises(ValueError):
            handles.select({"role": "web_search", "operation_ordinal": 1}, 1)
        handles.clear()
        with self.assertRaises(ValueError):
            handles.select({"role": "web_search", "operation_ordinal": 1}, 1)

    def test_tool_observation_cannot_be_promoted_to_instructions(self):
        from types import SimpleNamespace

        from branespace.app.services.agents.runs.sequential.execution.host.settled_context import (
            SettledContextHandles,
        )

        handles = SettledContextHandles()
        handles.handles[0] = "untrusted"
        layout = SimpleNamespace(
            references=(),
            text_inputs=(),
            instruction_references=(SimpleNamespace(handle_ordinal=0),),
        )
        with self.assertRaises(ValueError):
            handles.layout(layout)
