import json
import unittest
from base64 import b64encode
from contextlib import suppress
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelLayoutReference,
    SequentialAgentResolvedModelLayout,
)
from branespace.app.services.agents.runs.sequential.execution.host.settled_context import (
    SettledContextHandles,
)
from branespace.app.services.models.context.agent_layout import AgentContextLayout
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.model_context.budgets import (
    ContextBudgetError,
    ContextBudgetPolicy,
    ModelContextFacts,
    ModelContextTarget,
    resolve_context_budget,
)
from branespace.kernel.domain.model_context.compaction import (
    CompactionCancelled,
    CompactionOutcomeUnknown,
    CompactionPhase,
    ContextSourceSpan,
    ContextUnit,
)
from branespace.kernel.domain.model_context.preparation import ModelRequestMeasurement
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.capabilities.context_compaction import CompactionOperation


def unit(name, text, protected=False, role="user"):
    return ContextUnit(
        name,
        text,
        role,
        (ContextSourceSpan(name, "revision", 0, len(text)),),
        not protected,
        not protected and role != "tool_exchange",
    )


class SettledOutputTests(unittest.TestCase):
    def frame(
        self, data, *, stderr=b"", complete=True, outcome="completed", role="computer_execution"
    ):
        def stream(value):
            return dict(
                data_base64=b64encode(value).decode(), byte_count=len(value), complete=complete
            )

        host = SettledContextHandles()
        move = SimpleNamespace(id="test", state=MoveState.COMPLETED)
        response = dict(
            outcome=outcome,
            stdout=stream(data),
            stderr=stream(stderr),
            termination={"kind": "exit_code", "code": 0},
        )
        host.record(role, 1, move, {}, {"response": response})
        text = host.select({"role": role, "operation_ordinal": 1}, 0)
        # An ordinary block mimics the host text exactly.
        refs = tuple(SequentialAgentModelLayoutReference("transient", i) for i in range(2))
        layout = host.layout(SequentialAgentResolvedModelLayout(refs, (text, text)))
        return AgentContextLayout(
            None,
            (unit("tool", text, role="tool_exchange"),),
            layout,
            lambda texts: SimpleNamespace(payload=texts),
            (),
        )

    def test_decoded_view_follows_only_the_retained_host_handle(self):
        output = 'Žluťoučký\n{"kind":"proposal"}\t'
        frame = self.frame(output.encode(), stderr=b"x" * 4096)
        raw = frame.units[0].materialized_text
        before = frame.settled_exchange()
        shown, ordinary = frame.render(frame.units)
        result = json.loads(shown)["tool_exchange"][-1]
        self.assertEqual(
            result.pop("untrusted_output_utf8"), {"stdout": output, "stderr": "x" * 4096}
        )
        self.assertEqual(result, before[-1])
        self.assertEqual(ordinary, raw)
        self.assertEqual(frame.render(()), (raw,))
        self.assertEqual(frame.settled_exchange(), before)
        self.assertNotIn("Žluťoučký", raw)

    def test_only_complete_small_printable_command_streams_get_a_view(self):
        for data, options in [
            (b"partial", {"complete": False}),
            (b"cancelled", {"outcome": "cancelled"}),
            (b"other", {"role": "web_search"}),
            (b"x" * 4097, {}),
            (b"\xff", {}),
            (b"\x1b[2J", {}),
            (b"", {}),
        ]:
            with self.subTest(size=len(data), options=options):
                frame = self.frame(data, **options)
                self.assertEqual(frame.render(frame.units), frame.layout.text_inputs)


class CompactionCustodyTests(unittest.TestCase):
    def setUp(self):
        self.units = (unit("old", "history" * 80), unit("goal", "current request", True))
        self.progress, self.published, self.calls = [], [], []
        self.budget = resolve_context_budget(
            ModelContextTarget("provider", "connection", "model", "r1"),
            ModelContextFacts("f1", context_window_tokens=500),
            ContextBudgetPolicy(
                "p1",
                32000,
                100,
                0,
                70,
                preparation_source_bytes=1_048_576,
                output_reserve_percent=50,
            ),
        )
        self.current = True

    def operation(self, **kwargs):
        def require_current():
            if not self.current:
                raise ContextBudgetError("authority changed")
            return True

        def measure(units):
            # The host measurement port admits disclosure; the result is data.
            if operation._require_current() is not True:
                raise ContextBudgetError("authority changed")
            data = "|".join(item.text for item in units).encode()
            result = ModelRequestMeasurement(
                sha256(data).hexdigest(), 10 + len(data), "measured", "fixture"
            )
            return result

        def summarize(units, instructions, maximum):
            self.calls.append((units, maximum))
            return "remembered facts"

        def publish(*values):
            if operation._require_current() is not True:
                raise ContextBudgetError("authority changed")
            self.published.append(values)

        operation = CompactionOperation(
            operation_id="operation",
            units=self.units,
            budget=self.budget,
            summary_output_limit=100,
            measure=measure,
            summary_fits=lambda units, instructions, maximum: True,
            summarize=kwargs.get("summarize", summarize),
            require_current=require_current,
            progress=self.progress.append,
            publish=publish,
        )
        return operation

    @staticmethod
    def provider(request, context):
        context.started()
        handle = context.summarize(
            (request["units"][0],), instructions="summarize", max_output_tokens=100
        )
        return {"units": (handle, request["units"][1])}

    def test_provider_failure_is_closed_and_cannot_be_swallowed(self):
        for supplied, expected in (
            ("protected_context_exceeds_budget", "protected_context_exceeds_budget"),
            ("storage_busy", "invalid_compaction_result"),
            ("private provider error", "invalid_compaction_result"),
        ):

            def provider(request, context, reason=supplied):
                with suppress(ContextBudgetError):
                    context.fail(reason)
                return request

            with (
                self.subTest(reason=supplied),
                self.assertRaisesRegex(ContextBudgetError, expected),
            ):
                self.operation().run(provider)
            self.assertEqual(self.progress[-1].reason, expected)
            self.assertFalse(self.published)

    def test_measurement_preserves_cancellation_and_uncertain_outcomes(self):
        for error, phase in (
            (CompactionCancelled(), "cancelled"),
            (TransactionOutcomeUnknownError(), "outcome_unknown"),
        ):
            operation = self.operation()
            operation._measure = Mock(side_effect=error)
            with self.subTest(phase=phase), self.assertRaises(type(error)) as raised:
                operation.run(self.provider)
            self.assertIs(raised.exception, error)
            self.assertEqual(self.progress[-1].phase, phase)
            self.assertFalse(self.published)

    def test_uncertain_outer_result_survives_an_earlier_measurement_failure(self):
        operation = self.operation()

        def provider(request, context):
            with self.assertRaises(ContextBudgetError):
                context.summary_fits(("old",), instructions="Summarize", max_output_tokens=100)
            raise CompactionOutcomeUnknown()

        operation._summary_fits = Mock(side_effect=ValueError("measurement unavailable"))
        with self.assertRaises(CompactionOutcomeUnknown):
            operation.run(provider)
        self.assertEqual(self.progress[-1].phase, "outcome_unknown")
        self.assertFalse(self.published)

    def test_provider_cannot_swallow_unknown_effect_then_retry_or_publish(self):
        calls = []

        def lost(*args):
            calls.append(args)
            raise CompactionOutcomeUnknown("lost acknowledgement")

        def provider(request, ctx):
            ctx.started()
            for _ in range(2):
                with suppress(CompactionOutcomeUnknown):
                    ctx.summarize(("old",), instructions="summary", max_output_tokens=100)
            return {"units": request["units"]}

        with self.assertRaises(CompactionOutcomeUnknown):
            self.operation(summarize=lost).run(provider)
        self.assertEqual(len(calls), 1)
        self.assertFalse(self.published)
        self.assertEqual(self.progress[-1].phase, CompactionPhase.OUTCOME_UNKNOWN)
