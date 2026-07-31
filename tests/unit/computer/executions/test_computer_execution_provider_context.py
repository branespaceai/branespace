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
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
)

OPERATION_ID = "00000000-0000-4000-8000-000000000001"
OTHER_OPERATION_ID = "00000000-0000-4000-8000-000000000002"
DEADLINE_MONOTONIC_NS = 8_000_000_000_000
OBSERVED_MONOTONIC_NS = DEADLINE_MONOTONIC_NS - 1_000_000_000


def _limits(*, deadline_milliseconds: int = 120_000) -> ComputerExecutionLimits:
    return ComputerExecutionLimits(
        schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
        deadline_milliseconds=deadline_milliseconds,
        stdout_bytes=786_432,
        stderr_bytes=786_432,
        argument_count=128,
        argument_bytes=8_192,
        aggregate_argument_bytes=65_536,
        command_line_limit=None,
        command_line_unit="none",
        concurrency=1,
    )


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

    def test_context_and_host_control_cannot_be_forged_or_subclassed(self) -> None:
        with self.assertRaises(TypeError):
            ComputerExecutionProviderContext()
        with self.assertRaises(TypeError):
            _ComputerExecutionProviderContextHostControl()

        with self.assertRaises(TypeError):

            class _ForgedContext(ComputerExecutionProviderContext):
                pass

        with self.assertRaises(TypeError):

            class _ForgedControl(_ComputerExecutionProviderContextHostControl):
                pass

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
                seal_computer_execution_provider_context(
                    operation_id=value,  # type: ignore[arg-type]
                    observed_monotonic_ns=OBSERVED_MONOTONIC_NS,
                    deadline_monotonic_ns=DEADLINE_MONOTONIC_NS,
                    limits=_limits(),
                )

    def test_monotonic_observation_requires_an_exact_non_negative_signed_64_bit_value(
        self,
    ) -> None:
        for observed in (False, -1, 1.0, "1", 1 << 63):
            with (
                self.subTest(observed=observed),
                self.assertRaises(ComputerExecutionProviderContextValidationError),
            ):
                _control(observed_monotonic_ns=observed)  # type: ignore[arg-type]

        control = _control(observed_monotonic_ns=0, deadline_monotonic_ns=1)
        with control as context:
            self.assertEqual(context.deadline_monotonic_ns, 1)

    def test_deadline_requires_an_exact_signed_64_bit_integer(self) -> None:
        for deadline in (False, -1, 0, 1.0, "1", 1 << 63):
            with (
                self.subTest(deadline=deadline),
                self.assertRaises(ComputerExecutionProviderContextValidationError),
            ):
                _control(deadline_monotonic_ns=deadline)  # type: ignore[arg-type]

    def test_deadline_is_live_and_bounded_by_the_exact_sealed_duration(self) -> None:
        observed = 5_000_000_000
        limits = _limits(deadline_milliseconds=1)
        maximum = observed + 1_000_000

        for deadline in (observed + 1, maximum):
            with self.subTest(valid_deadline=deadline):
                control = _control(
                    observed_monotonic_ns=observed,
                    deadline_monotonic_ns=deadline,
                    limits=limits,
                )
                with control as context:
                    self.assertEqual(context.deadline_monotonic_ns, deadline)
                    self.assertEqual(context.limits.deadline_milliseconds, 1)

        for deadline in (observed - 1, observed, maximum + 1):
            with (
                self.subTest(invalid_deadline=deadline),
                self.assertRaises(ComputerExecutionProviderContextValidationError),
            ):
                _control(
                    observed_monotonic_ns=observed,
                    deadline_monotonic_ns=deadline,
                    limits=limits,
                )

    def test_deadline_signed_64_bit_upper_boundary_cannot_overflow_or_expire(self) -> None:
        maximum_signed = (1 << 63) - 1
        control = _control(
            observed_monotonic_ns=maximum_signed - 1,
            deadline_monotonic_ns=maximum_signed,
        )
        with control as context:
            self.assertEqual(context.deadline_monotonic_ns, maximum_signed)

        with self.assertRaises(ComputerExecutionProviderContextValidationError):
            _control(
                observed_monotonic_ns=maximum_signed,
                deadline_monotonic_ns=maximum_signed,
            )

    def test_limits_require_the_exact_closed_domain_value(self) -> None:
        for value in (None, {}, object()):
            with (
                self.subTest(value=value),
                self.assertRaises(ComputerExecutionProviderContextValidationError),
            ):
                seal_computer_execution_provider_context(
                    operation_id=OPERATION_ID,
                    observed_monotonic_ns=OBSERVED_MONOTONIC_NS,
                    deadline_monotonic_ns=DEADLINE_MONOTONIC_NS,
                    limits=value,  # type: ignore[arg-type]
                )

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

    def test_callback_scope_revokes_every_public_read_after_normal_return(self) -> None:
        control = _control()
        with control as retained:
            self.assertEqual(retained.operation_id, OPERATION_ID)

        probes = (
            lambda: retained.schema_id,
            lambda: retained.operation_id,
            lambda: retained.deadline_monotonic_ns,
            lambda: retained.limits,
            retained.cancellation_requested,
        )
        for probe in probes:
            with (
                self.subTest(probe=probe),
                self.assertRaises(ComputerExecutionProviderContextUnavailableError),
            ):
                probe()

        with self.assertRaises(ComputerExecutionProviderContextUnavailableError):
            control.request_cancellation()
        with self.assertRaises(ComputerExecutionProviderContextUnavailableError), control:
            pass

    def test_callback_scope_revokes_after_base_exception(self) -> None:
        control = _control()
        retained: ComputerExecutionProviderContext | None = None

        with self.assertRaises(KeyboardInterrupt), control as context:
            retained = context
            raise KeyboardInterrupt

        self.assertIsNotNone(retained)
        with self.assertRaises(ComputerExecutionProviderContextUnavailableError):
            retained.cancellation_requested()  # type: ignore[union-attr]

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
