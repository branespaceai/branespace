from __future__ import annotations

import copy
import pickle
import unittest
from dataclasses import FrozenInstanceError
from threading import Event, Thread

from branespace.kernel.domain.computer.resources.computer_execution_provider_context import (
    COMPUTER_EXECUTION_PROVIDER_CONTEXT_SCHEMA_ID,
    ComputerExecutionProviderContext,
    ComputerExecutionProviderContextUnavailableError,
    ComputerExecutionProviderContextValidationError,
    _ComputerExecutionProviderContextHostControl,
    seal_computer_execution_provider_context,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
)
from tests.support.computer.resources.descriptors import _limits

OPERATION_ID = "00000000-0000-4000-8000-000000000001"
OTHER_OPERATION_ID = "00000000-0000-4000-8000-000000000002"
DEADLINE_MONOTONIC_NS = 8_000_000_000_000
OBSERVED_MONOTONIC_NS = DEADLINE_MONOTONIC_NS - 1_000_000_000


def _control(
    *,
    operation_id: str = OPERATION_ID,
    observed_monotonic_ns: int = OBSERVED_MONOTONIC_NS,
    deadline_monotonic_ns: int = DEADLINE_MONOTONIC_NS,
    limits: ComputerExecutionLimits | None = None,
) -> _ComputerExecutionProviderContextHostControl:
    return seal_computer_execution_provider_context(
        operation_id=operation_id,
        observed_monotonic_ns=observed_monotonic_ns,
        deadline_monotonic_ns=deadline_monotonic_ns,
        limits=_limits() if limits is None else limits,
    )


class ComputerExecutionProviderContextTests(unittest.TestCase):
    def test_host_scope_exposes_only_exact_context_values_and_snapshots_limits(self) -> None:
        original_limits = _limits()
        control = _control(limits=original_limits)

        with control as context:
            self.assertIs(type(context), ComputerExecutionProviderContext)
            self.assertEqual(context.schema_id, COMPUTER_EXECUTION_PROVIDER_CONTEXT_SCHEMA_ID)
            self.assertEqual(context.operation_id, OPERATION_ID)
            self.assertEqual(context.deadline_monotonic_ns, DEADLINE_MONOTONIC_NS)
            self.assertEqual(context.limits, original_limits)
            self.assertIsNot(context.limits, original_limits)
            self.assertFalse(context.cancellation_requested())
            self.assertFalse(hasattr(context, "__dict__"))
            self.assertFalse(hasattr(context, "payload"))

    def test_operation_id_is_an_exact_canonical_rfc_4122_uuid(self) -> None:
        invalid_values = (
            None,
            1,
            "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA",
            "00000000-0000-0000-0000-000000000000",
            "not-a-uuid",
        )
        for value in invalid_values:
            with (
                self.subTest(value=value),
                self.assertRaises(ComputerExecutionProviderContextValidationError),
            ):
                _control(operation_id=value)  # type: ignore[arg-type]

    def test_deadline_requires_an_exact_signed_64_bit_integer(self) -> None:
        for deadline in (False, -1, 0, 1.0, "1", 1 << 63):
            with (
                self.subTest(deadline=deadline),
                self.assertRaises(ComputerExecutionProviderContextValidationError),
            ):
                _control(deadline_monotonic_ns=deadline)  # type: ignore[arg-type]

    def test_limits_and_context_are_immutable(self) -> None:
        control = _control()
        with control as context:
            with self.assertRaises(AttributeError):
                context.operation_id = OTHER_OPERATION_ID  # type: ignore[misc]
            with self.assertRaises(FrozenInstanceError):
                context.limits.deadline_milliseconds = 1  # type: ignore[misc]
            with self.assertRaises(AttributeError):
                control.marker = True  # type: ignore[attr-defined]
            self.assertFalse(hasattr(context, "request_cancellation"))
            self.assertFalse(hasattr(context, "revoke"))

    def test_provider_context_cannot_use_the_private_state_as_host_control(self) -> None:
        control = _control()
        with control as context:
            state = object.__getattribute__(
                context,
                "_ComputerExecutionProviderContext__state",
            )
            with self.assertRaises(ComputerExecutionProviderContextUnavailableError):
                state.revoke(object())
            with self.assertRaises(AttributeError):
                state._active = False
            self.assertFalse(context.cancellation_requested())

    def test_cancellation_is_operation_affine_and_visible_across_threads(self) -> None:
        first = _control()
        second = _control(operation_id=OTHER_OPERATION_ID)
        checked = Event()
        release = Event()
        observations: list[bool] = []

        with first as first_context, second as second_context:

            def observe() -> None:
                observations.append(first_context.cancellation_requested())
                checked.set()
                release.wait(timeout=2)
                observations.append(first_context.cancellation_requested())

            observer = Thread(target=observe)
            observer.start()
            self.assertTrue(checked.wait(timeout=2))
            first.request_cancellation()
            release.set()
            observer.join(timeout=2)

            self.assertFalse(observer.is_alive())
            self.assertEqual(observations, [False, True])
            self.assertFalse(second_context.cancellation_requested())

    def test_context_retained_by_background_work_is_unusable_after_callback_return(self) -> None:
        control = _control()
        provider_returned = Event()
        observer_ready = Event()
        observations: list[type[BaseException]] = []

        with control as context:

            def use_retained_context() -> None:
                observer_ready.set()
                provider_returned.wait(timeout=2)
                try:
                    context.cancellation_requested()
                except BaseException as exc:
                    observations.append(type(exc))

            observer = Thread(target=use_retained_context)
            observer.start()
            self.assertTrue(observer_ready.wait(timeout=2))

        provider_returned.set()
        observer.join(timeout=2)
        self.assertFalse(observer.is_alive())
        self.assertEqual(observations, [ComputerExecutionProviderContextUnavailableError])

    def test_manual_revocation_is_idempotent_and_ends_callback_use(self) -> None:
        control = _control()
        with (
            self.assertRaises(ComputerExecutionProviderContextUnavailableError),
            control as context,
        ):
            control.revoke()
            control.revoke()
            context.cancellation_requested()

    def test_context_and_control_are_redacted_noncopyable_and_nonserializable(self) -> None:
        control = _control()
        with control as context:
            for value in (context, control):
                with self.subTest(value=type(value).__name__):
                    representation = repr(value)
                    self.assertIn("redacted", representation)
                    self.assertNotIn(OPERATION_ID, representation)
                    self.assertNotIn(str(DEADLINE_MONOTONIC_NS), representation)
                    for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                        with self.assertRaises(TypeError):
                            operation(value)


if __name__ == "__main__":
    unittest.main()
