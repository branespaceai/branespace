from __future__ import annotations

import inspect
import os
import socket
import sys
import threading
import time
import types
import unittest
from unittest.mock import patch

from branespace.app.runtime.computer import worker as worker_module
from branespace.app.runtime.computer.recipe import (
    ComputerSupervisorLaunchRecipe,
)
from branespace.app.runtime.computer.supervisor import ComputerProviderSupervisorManager
from branespace.app.runtime.computer.worker import (
    _PARENT_LIVENESS_POLL_SECONDS,
    _PARENT_LOSS_EXIT_SECONDS,
    _ExactComputerCallbackSeal,
    _ExactComputerRegistrationContext,
    _ParentLivenessMonitor,
    _parse_worker_arguments,
    _require_exact_python_callback,
    _validate_worker_callback_result,
)
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactImportProvenance,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionResponse,
)
from branespace.kernel.domain.governance.permissions import RiskClass

_PROVIDER_ID = "ai.branespace.fixture.supervised_computer.local"
_PLUGIN_ID = "ai.branespace.fixture.supervised_computer"
_DIGEST = "sha256:" + ("a" * 64)


def _recipe() -> ComputerSupervisorLaunchRecipe:
    return ComputerSupervisorLaunchRecipe(
        provider_id=_PROVIDER_ID,
        provider_plugin_id=_PLUGIN_ID,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        activated_manifest_digest=_DIGEST,
        runtime_artifact_revision=_DIGEST,
        runtime_artifact_paths=("runtime.py",),
        runtime_entrypoint="runtime:register",
        steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    )


def _resolver() -> object:
    return object()


def _handler(request: object, context: object) -> tuple[object, object]:
    return request, context


def _registered_context() -> _ExactComputerRegistrationContext:
    registration = _ExactComputerRegistrationContext(_recipe())
    registration.provide_capability(
        provider_id=_PROVIDER_ID,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class=RiskClass.CRITICAL,
        handler=_handler,
    )
    registration.declare_computer_resource_resolver(
        provider_id=_PROVIDER_ID,
        resolver=_resolver,
    )
    registration.declare_provider_contract(
        provider_id=_PROVIDER_ID,
        steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    )
    return registration


def _provenance() -> RuntimeArtifactImportProvenance:
    return RuntimeArtifactImportProvenance(
        code_objects=(_resolver.__code__, _handler.__code__),
    )


def _completed_response() -> ComputerExecutionResponse:
    return ComputerExecutionResponse.from_payload(
        {
            "schema_version": COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION,
            "outcome": "completed",
            "termination": {"kind": "exit_code", "code": 0},
            "stdout": {"data_base64": "", "byte_count": 0, "complete": True},
            "stderr": {"data_base64": "", "byte_count": 0, "complete": True},
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def _deadline_response() -> ComputerExecutionResponse:
    return ComputerExecutionResponse.from_payload(
        {
            "schema_version": COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION,
            "outcome": "deadline_exceeded",
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


class _EqualitySpoof:
    def __eq__(self, other: object) -> bool:
        del other
        return True


class ComputerSupervisorWorkerTests(unittest.TestCase):
    def test_terminal_response_has_eof_even_if_launcher_retains_a_socket_duplicate(self) -> None:
        if sys.platform == "win32":
            from tests.system.computer.windows.support import WindowsSupervisorFixture

            fixture = WindowsSupervisorFixture()
            request = fixture.request()
        else:
            from tests.support.computer.supervision.supervisor import _request, _SupervisorFixture

            fixture = _SupervisorFixture()
            request = _request()
        self.addCleanup(fixture.close)
        manager = self.enterContext(ComputerProviderSupervisorManager(app_home=fixture.app_home))
        original_pair = socket.socketpair
        retained = []

        def socketpair(*args, **kwargs):
            parent, child = original_pair(*args, **kwargs)
            if not retained:
                retained.append(self.enterContext(child.dup()))
            return parent, child

        with patch.object(socket, "socketpair", side_effect=socketpair):
            proxy = manager.launch(
                recipe=fixture.recipe,
                mounted_resource=fixture.mounted,
                binding=fixture.binding,
                declaration=fixture.declaration,
            )
        self.assertEqual(len(retained), 1)
        lease = proxy.freeze_for_operation("00000000-0000-4000-8000-000000000013")
        result = lease.invoke(
            request=request,
            deadline_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
            limits=fixture.declaration.limits,
        )
        self.assertEqual(result.outcome, "completed")
        self.assertTrue(proxy._custody.snapshot().is_clean_exit)

    def test_main_uses_captured_process_exit_after_worker_finally(self) -> None:
        with (
            patch.object(worker_module.sys, "argv", ["worker", "3", "4", "123"]),
            patch.object(worker_module, "_worker_main", return_value=0) as worker_main,
            patch.object(worker_module, "_PROCESS_EXIT") as process_exit,
        ):
            worker_module.main()

        worker_main.assert_called_once_with(3, 4, 123)
        process_exit.assert_called_once_with(0)

    def test_worker_arguments_require_exact_parent_pid_after_two_descriptors(self) -> None:
        self.assertEqual(_parse_worker_arguments(["3", "4", "123"]), (3, 4, 123))
        for arguments in (
            ["3", "4"],
            ["3", "4", "123", "5"],
            ["3", "4", "0"],
            ["3", "4", "-1"],
            ["3", "4", " 123"],
            ["2", "4", "123"],
        ):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                _parse_worker_arguments(arguments)

    def test_callback_shape_uses_underlying_python_code_not_inspect_signature(self) -> None:
        def forged(request: object) -> object:
            return request

        forged.__signature__ = inspect.Signature(
            parameters=(
                inspect.Parameter("request", inspect.Parameter.POSITIONAL_OR_KEYWORD),
                inspect.Parameter("context", inspect.Parameter.POSITIONAL_OR_KEYWORD),
            )
        )
        with self.assertRaises(TypeError):
            _require_exact_python_callback(
                forged,
                positional_argument_count=2,
                subject="handler",
            )

    def test_callback_shape_rejects_non_functions_defaults_variadics_and_async(self) -> None:
        class CallableObject:
            def __call__(self, request: object, context: object) -> None:
                del request, context

        def defaulted(request: object, context: object = None) -> None:
            del request, context

        def variadic(*values: object) -> None:
            del values

        def keyword_only(request: object, *, context: object) -> None:
            del request, context

        async def asynchronous(request: object, context: object) -> None:
            del request, context

        def generator(request: object, context: object):
            del request, context
            yield None

        for value in (
            CallableObject(),
            len,
            defaulted,
            variadic,
            keyword_only,
            asynchronous,
            generator,
        ):
            with self.subTest(value=type(value).__name__), self.assertRaises(TypeError):
                _require_exact_python_callback(
                    value,
                    positional_argument_count=2,
                    subject="handler",
                )

    def test_callback_shape_accepts_exact_functions_and_bound_methods(self) -> None:
        class Provider:
            def resolver(self) -> None:
                return None

            def handler(self, request: object, context: object) -> tuple[object, object]:
                return request, context

        provider = Provider()
        self.assertIs(
            _require_exact_python_callback(
                _resolver,
                positional_argument_count=0,
                subject="resolver",
            ),
            _resolver.__code__,
        )
        self.assertIs(
            _require_exact_python_callback(
                provider.resolver,
                positional_argument_count=0,
                subject="resolver",
            ),
            Provider.resolver.__code__,
        )
        self.assertIs(
            _require_exact_python_callback(
                provider.handler,
                positional_argument_count=2,
                subject="handler",
            ),
            Provider.handler.__code__,
        )

    def test_registration_requires_exact_builtin_strings_and_risk_enum(self) -> None:
        registration = _ExactComputerRegistrationContext(_recipe())
        for provider_id, capability_name in (
            (_EqualitySpoof(), COMPUTER_EXECUTE_CAPABILITY_NAME),
            (_PROVIDER_ID, _EqualitySpoof()),
        ):
            with (
                self.subTest(
                    provider_id=type(provider_id).__name__,
                    capability_name=type(capability_name).__name__,
                ),
                self.assertRaises(ValueError),
            ):
                registration.provide_capability(
                    provider_id=provider_id,  # type: ignore[arg-type]
                    capability_name=capability_name,  # type: ignore[arg-type]
                    risk_class=RiskClass.CRITICAL,
                    handler=_handler,
                )
        with self.assertRaises(ValueError):
            registration.provide_capability(
                provider_id=_PROVIDER_ID,
                capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
                risk_class="critical",
                handler=_handler,
            )
        registration.provide_capability(
            provider_id=_PROVIDER_ID,
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            risk_class=RiskClass.CRITICAL,
            handler=_handler,
        )
        with self.assertRaises(ValueError):
            registration.declare_computer_resource_resolver(
                provider_id=_EqualitySpoof(),  # type: ignore[arg-type]
                resolver=_resolver,
            )
        registration.declare_computer_resource_resolver(
            provider_id=_PROVIDER_ID,
            resolver=_resolver,
        )
        valid_contract = {
            "provider_id": _PROVIDER_ID,
            "steward_plugin_id": COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            "contract_digest": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        }
        for field_name in valid_contract:
            invalid_contract = dict(valid_contract)
            invalid_contract[field_name] = _EqualitySpoof()
            with self.subTest(field_name=field_name), self.assertRaises(ValueError):
                registration.declare_provider_contract(
                    **invalid_contract,  # type: ignore[arg-type]
                )
        registration.declare_provider_contract(
            **valid_contract,
        )

    def test_callback_seal_rejects_an_equivalent_but_different_function_object(self) -> None:
        callback_seal = _ExactComputerCallbackSeal(
            resolver=_resolver,
            handler=_handler,
            provenance=_provenance(),
        )
        replacement = types.FunctionType(
            _handler.__code__,
            _handler.__globals__,
            _handler.__name__,
        )
        with self.assertRaises(ValueError):
            callback_seal.revalidate(
                provenance=_provenance(),
                resolver=_resolver,
                handler=replacement,
            )

    def test_callback_object_and_code_identity_are_revalidated(self) -> None:
        registration = _registered_context()
        resolver, handler = registration.exact_callbacks(provenance=_provenance())

        def replacement_handler(request: object, context: object) -> tuple[object, object]:
            return context, request

        original_handler_code = _handler.__code__
        try:
            _handler.__code__ = replacement_handler.__code__
            with self.assertRaises(ValueError):
                registration.revalidate_exact_callbacks(
                    provenance=RuntimeArtifactImportProvenance(
                        code_objects=(_resolver.__code__, replacement_handler.__code__),
                    ),
                    resolver=resolver,
                    handler=handler,
                )
        finally:
            _handler.__code__ = original_handler_code

        def replacement_resolver() -> None:
            return None

        original_resolver_code = _resolver.__code__
        try:
            _resolver.__code__ = replacement_resolver.__code__
            with self.assertRaises(ValueError):
                registration.revalidate_exact_callbacks(
                    provenance=RuntimeArtifactImportProvenance(
                        code_objects=(replacement_resolver.__code__, _handler.__code__),
                    ),
                    resolver=resolver,
                    handler=handler,
                )
        finally:
            _resolver.__code__ = original_resolver_code

    def test_callback_seal_is_independent_of_retained_registration_state(self) -> None:
        registration = _registered_context()
        resolver, handler = registration.exact_callbacks(provenance=_provenance())
        callback_seal = _ExactComputerCallbackSeal(
            resolver=resolver,
            handler=handler,
            provenance=_provenance(),
        )
        object.__setattr__(
            registration,
            "_ExactComputerRegistrationContext__handler_code",
            _resolver.__code__,
        )

        callback_seal.revalidate(
            provenance=_provenance(),
            resolver=resolver,
            handler=handler,
        )

    def test_registration_context_rejects_direct_state_mutation(self) -> None:
        registration = _ExactComputerRegistrationContext(_recipe())
        self.assertNotIn(_PROVIDER_ID, repr(registration))
        with self.assertRaises(AttributeError):
            registration._handler = _handler  # type: ignore[attr-defined]

    def test_only_deadline_response_may_cross_the_operation_deadline(self) -> None:
        contract_id = COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
        completed = _completed_response()
        deadline = _deadline_response()

        self.assertEqual(
            _validate_worker_callback_result(
                completed,
                contract_id=contract_id,
                operation_deadline_monotonic_ns=101,
                observed_monotonic_ns=100,
            ).outcome,
            "completed",
        )
        self.assertEqual(
            _validate_worker_callback_result(
                deadline,
                contract_id=contract_id,
                operation_deadline_monotonic_ns=100,
                observed_monotonic_ns=100,
            ).outcome,
            "deadline_exceeded",
        )
        with self.assertRaises(ValueError):
            _validate_worker_callback_result(
                completed,
                contract_id=contract_id,
                operation_deadline_monotonic_ns=100,
                observed_monotonic_ns=101,
            )

    def test_ppid_monitor_detects_parent_loss_with_liveness_writer_still_open(self) -> None:
        liveness_reader, liveness_writer = os.pipe()
        parent_control, worker_control = socket.socketpair()
        monitor = _ParentLivenessMonitor(
            liveness_reader=liveness_reader,
            control=worker_control,
            expected_parent_pid=os.getpid(),
        )
        exit_statuses: list[int] = []
        watchdog_sleeps: list[float] = []
        exit_called = threading.Event()

        def record_exit(status: int) -> None:
            exit_statuses.append(status)
            exit_called.set()

        def record_watchdog_sleep(seconds: float) -> None:
            watchdog_sleeps.append(seconds)
            time.sleep(0.01)

        try:
            with (
                patch.object(worker_module, "_PARENT_LOSS_EXIT_SECONDS", 0.01),
                patch.object(worker_module, "_SLEEP", side_effect=record_watchdog_sleep),
                patch.object(worker_module, "_PROCESS_EXIT", side_effect=record_exit),
            ):
                monitor.start()
                parent_lost = object.__getattribute__(monitor, "_parent_lost")
                self.assertTrue(parent_lost.wait(1))
                self.assertTrue(exit_called.wait(1))
                thread = object.__getattribute__(monitor, "_thread")
                thread.join(1)
                self.assertFalse(thread.is_alive())
            parent_control.settimeout(1)
            self.assertEqual(parent_control.recv(1), b"")
            self.assertEqual(watchdog_sleeps, [0.01])
            self.assertEqual(exit_statuses, [72])
        finally:
            os.close(liveness_writer)
            parent_control.close()
            worker_control.close()

    def test_parent_loss_watchdog_exceeds_private_cleanup_window(self) -> None:
        self.assertGreater(_PARENT_LOSS_EXIT_SECONDS, 30.0)
        self.assertLessEqual(_PARENT_LIVENESS_POLL_SECONDS, 0.1)


if __name__ == "__main__":
    unittest.main()
