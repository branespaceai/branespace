from __future__ import annotations

import unittest
from threading import Event, Thread
from time import monotonic
from unittest.mock import patch

from branespace.app.services.construction_flows import coordinator as coordinator_module
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionDisposition,
    ConstructionSinkState,
    ConstructionWithholdReason,
)

from .app_fixtures import (
    RuntimeFixture,
    SnapshotCodec,
    prepare_harness,
    snapshot,
)
from .fixtures import make_plan


class ZeroStageConstructionRuntimeFenceTests(unittest.TestCase):
    def test_zero_stage_stop_after_sink_admission_wins_before_true_claim(self) -> None:
        runtime = RuntimeFixture()
        original = coordinator_module._PreparedConstructionFlow._revalidate_sink

        def admit_then_stop(*args: object, **kwargs: object):
            action = original(*args, **kwargs)  # type: ignore[arg-type]
            runtime.stop()
            return action

        try:
            harness = prepare_harness(
                plan=make_plan(stage_count=0),
                codec=SnapshotCodec(),
                value=snapshot("private-candidate"),
                runtime_fence=runtime.fence,
            )
            with patch.object(
                coordinator_module._PreparedConstructionFlow,
                "_revalidate_sink",
                new=admit_then_stop,
            ):
                outcome = harness.prepared.evaluate()

            self.assertIs(outcome.disposition, ConstructionDisposition.WITHHELD)
            self.assertIs(
                outcome.withhold_reason,
                ConstructionWithholdReason.SINK_UNAVAILABLE,
            )
            self.assertEqual(harness.source.calls, 1)
            self.assertEqual(harness.gate.calls, 1)
            self.assertEqual((harness.sink.calls, harness.sink.destination_claims), (0, 0))
            self.assertEqual(runtime.active_scope_count(), 0)
        finally:
            runtime.close()

    def test_zero_stage_true_sink_claim_wins_and_runtime_stop_waits(self) -> None:
        runtime = RuntimeFixture()
        entered = Event()
        continue_sink = Event()
        outcomes: list[object] = []
        failures: list[BaseException] = []

        def consume(_value: object) -> ConstructionSinkState:
            entered.set()
            if not continue_sink.wait(timeout=5.0):
                return ConstructionSinkState.OUTCOME_UNKNOWN
            return ConstructionSinkState.SUCCEEDED

        def evaluate() -> None:
            try:
                outcomes.append(harness.prepared.evaluate())
            except BaseException as exc:
                failures.append(exc)

        try:
            harness = prepare_harness(
                plan=make_plan(stage_count=0),
                codec=SnapshotCodec(),
                value=snapshot("approved-candidate"),
                runtime_fence=runtime.fence,
                sink_callback=consume,
            )
            evaluator = Thread(target=evaluate, daemon=True)
            evaluator.start()
            self.assertTrue(entered.wait(timeout=5.0), "true sink claim was not reached")
            self.assertEqual(harness.sink.destination_claims, 1)

            stopper = Thread(target=runtime.stop, daemon=True)
            stopper.start()
            self.assertTrue(_wait_until_stopping(runtime), "runtime stop did not linearize")
            self.assertTrue(stopper.is_alive(), "runtime stop did not wait for the sink claim")
            continue_sink.set()
            evaluator.join(timeout=5.0)
            stopper.join(timeout=5.0)

            self.assertFalse(evaluator.is_alive())
            self.assertFalse(stopper.is_alive())
            self.assertEqual(failures, [])
            self.assertEqual(len(outcomes), 1)
            self.assertIs(
                outcomes[0].disposition,  # type: ignore[attr-defined]
                ConstructionDisposition.SUCCEEDED,
            )
            self.assertEqual((harness.sink.calls, harness.sink.destination_claims), (1, 1))
            self.assertEqual(runtime.active_scope_count(), 0)
        finally:
            continue_sink.set()
            runtime.close()


def _wait_until_stopping(runtime: RuntimeFixture) -> bool:
    registry = object.__getattribute__(
        runtime.mounted_runtime,
        "_operation_scope_registry",
    )
    lock = object.__getattribute__(registry, "_lock")
    deadline = monotonic() + 5.0
    pause = Event()
    while True:
        with lock:
            stopping = not object.__getattribute__(registry, "_accepting")
        if stopping or monotonic() >= deadline:
            return stopping
        pause.wait(0.001)


if __name__ == "__main__":
    unittest.main()
