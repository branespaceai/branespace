from __future__ import annotations

import dataclasses
import pickle
import unittest

from branespace.kernel.domain.capability_contracts import canonical_json_bytes
from branespace.kernel.domain.computer_resource_bindings import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    COMPUTER_RESOURCE_PLATFORM_WINDOWS,
    COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING,
    COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED,
    COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
    ComputerExecutionBinding,
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    ComputerResourceAffordances,
    ComputerResourceBindingValidationError,
    ComputerResourceDescriptor,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceInspectionRecord,
    ComputerResourceMountedSeal,
    ComputerResourceShellProfile,
    computer_execution_binding_digest,
    computer_execution_limits_digest,
    computer_execution_policy_digest,
    computer_resource_descriptor_digest,
    computer_resource_physical_lock_id,
    computer_resource_principal_digest,
    inspect_computer_resource,
    parse_computer_execution_binding,
    parse_computer_execution_direct_policy,
    parse_computer_execution_limits,
    parse_computer_resource_descriptor,
    parse_computer_resource_descriptor_declaration,
    parse_computer_resource_inspection_record,
    revalidate_computer_execution_binding,
    revalidate_computer_execution_binding_against_mounted_resource,
    revalidate_computer_execution_request_against_limits,
    revalidate_computer_resource_descriptor,
    revalidate_mounted_computer_resource,
    seal_computer_execution_binding,
    seal_computer_execution_direct_policy,
    seal_computer_resource_descriptor,
    seal_mounted_computer_resource,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionRequest,
)

_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000005"
_OTHER_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000006"
_HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000002"
_MANIFEST_DIGEST = "sha256:" + ("1" * 64)
_ARTIFACT_REVISION = "sha256:" + ("2" * 64)


class _StringSubclass(str):
    pass


def _affordances() -> ComputerResourceAffordances:
    return ComputerResourceAffordances(
        filesystem="ambient",
        network="ambient",
        persistence="ambient",
        stdin="eof",
        pty="unsupported",
        streaming="buffered",
        background="unsupported",
        descendant_lifetime="unmanaged",
    )


def _limits(
    *,
    deadline_milliseconds: int = 120_000,
    stdout_bytes: int = 786_432,
    stderr_bytes: int = 786_432,
    argument_count: int = 128,
    argument_bytes: int = 8_192,
    aggregate_argument_bytes: int = 65_536,
    command_line_limit: int | None = None,
    command_line_unit: str = "none",
    concurrency: int = 1,
) -> ComputerExecutionLimits:
    return ComputerExecutionLimits(
        schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
        deadline_milliseconds=deadline_milliseconds,
        stdout_bytes=stdout_bytes,
        stderr_bytes=stderr_bytes,
        argument_count=argument_count,
        argument_bytes=argument_bytes,
        aggregate_argument_bytes=aggregate_argument_bytes,
        command_line_limit=command_line_limit,
        command_line_unit=command_line_unit,
        concurrency=concurrency,
    )


def _request(
    *,
    arguments: list[str] | None = None,
    windows: bool = False,
) -> ComputerExecutionRequest:
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
            "executable": "C:\\tools\\echo.exe" if windows else "/bin/echo",
            "arguments": ["hello"] if arguments is None else arguments,
            "cwd": "C:\\work" if windows else "/tmp",
        },
        contract_id=(
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
            if windows
            else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
        ),
    )


def _shell_profile(
    *,
    shell_profile_id: str = "shell.posix.sh.v1",
    executable: str = "/bin/sh",
    executable_revision: str = "fixture-shell-revision",
) -> ComputerResourceShellProfile:
    return ComputerResourceShellProfile(
        shell_profile_id=shell_profile_id,
        executable=executable,
        executable_revision=executable_revision,
        dialect_id="shell.posix.v1",
    )


def _declaration(
    *,
    provider_resource_id: str = "local.current_host",
    provider_principal_revision: str = "provider-current-user-revision",
    display_label: str = "Local macOS computer",
    shell_profiles: tuple[ComputerResourceShellProfile, ...] | None = None,
    limits: ComputerExecutionLimits | None = None,
) -> ComputerResourceDescriptorDeclaration:
    return ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id=provider_resource_id,
        provider_principal_revision=provider_principal_revision,
        display_label=display_label,
        target_kind="local_current_host",
        platform_family="macos",
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        shell_profiles=(_shell_profile(),) if shell_profiles is None else shell_profiles,
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=_affordances(),
        limits=_limits() if limits is None else limits,
    )


def _windows_declaration() -> ComputerResourceDescriptorDeclaration:
    return ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="local.current_host",
        provider_principal_revision="provider-windows-user-revision",
        display_label="Local Windows computer",
        target_kind="local_current_host",
        platform_family="windows",
        platform_release="11",
        platform_build="26100",
        architecture="amd64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="shell.windows.cmd.v1",
                executable="C:\\Windows\\System32\\cmd.exe",
                executable_revision="fixture-windows-shell-revision",
                dialect_id="shell.windows.cmd.v1",
            ),
        ),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=_affordances(),
        limits=_limits(
            command_line_limit=32_767,
            command_line_unit="utf16_code_units",
        ),
    )


def _linux_declaration(
    *,
    shell_profile: ComputerResourceShellProfile | None = None,
    limits: ComputerExecutionLimits | None = None,
) -> ComputerResourceDescriptorDeclaration:
    return ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="local.current_host",
        provider_principal_revision="provider-linux-user-revision",
        display_label="Local Linux computer",
        target_kind="local_current_host",
        platform_family="linux",
        platform_release="6.12",
        platform_build="",
        architecture="x86_64",
        shell_profiles=(_shell_profile(),) if shell_profile is None else (shell_profile,),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=_affordances(),
        limits=_limits() if limits is None else limits,
    )


def _descriptor(
    *,
    declaration: ComputerResourceDescriptorDeclaration | None = None,
    resource_reference: str = _RESOURCE_REFERENCE,
    provider_id: str = "provider.local.alpha",
    provider_plugin_id: str = "ai.branespace.computer.local",
    activated_manifest_digest: str = _MANIFEST_DIGEST,
) -> ComputerResourceDescriptor:
    return seal_computer_resource_descriptor(
        declaration=_declaration() if declaration is None else declaration,
        resource_reference=resource_reference,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class="critical",
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=_ARTIFACT_REVISION,
        contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        runtime_sidecar_steward_plugin_id=(COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID),
        runtime_sidecar_contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID),
        runtime_sidecar_contract_digest=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST),
        argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        host_platform_family="macos",
        host_platform_release="15.5",
        host_platform_build="24F74",
        host_architecture="arm64",
    )


def _mounted_resource(
    *,
    declaration: ComputerResourceDescriptorDeclaration | None = None,
    host_generation_id: str = _HOST_GENERATION_ID,
    resource_reference: str = _RESOURCE_REFERENCE,
    provider_id: str = "provider.local.alpha",
    provider_plugin_id: str = "ai.branespace.computer.local",
    activated_manifest_digest: str = _MANIFEST_DIGEST,
    runtime_artifact_revision: str = _ARTIFACT_REVISION,
) -> ComputerResourceMountedSeal:
    return seal_mounted_computer_resource(
        host_generation_id=host_generation_id,
        declaration=_declaration() if declaration is None else declaration,
        resource_reference=resource_reference,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class="critical",
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        runtime_sidecar_steward_plugin_id=(COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID),
        runtime_sidecar_contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID),
        runtime_sidecar_contract_digest=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST),
        argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        host_platform_family="macos",
        host_platform_release="15.5",
        host_platform_build="24F74",
        host_architecture="arm64",
    )


def _binding(
    *,
    mounted_resource: ComputerResourceMountedSeal | None = None,
    declaration: ComputerResourceDescriptorDeclaration | None = None,
    provider_id: str = "provider.local.alpha",
    provider_plugin_id: str = "ai.branespace.computer.local",
    host_principal_revision: str = "host-user-501",
) -> ComputerExecutionBinding:
    exact_declaration = _declaration() if declaration is None else declaration
    exact_mounted_resource = (
        _mounted_resource(
            declaration=exact_declaration,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
        )
        if mounted_resource is None
        else mounted_resource
    )
    return seal_computer_execution_binding(
        mounted_resource=exact_mounted_resource,
        policy=seal_computer_execution_direct_policy(
            limits=exact_mounted_resource.descriptor.limits
        ),
        host_principal_revision=host_principal_revision,
    )


class ComputerResourceBindingDomainTests(unittest.TestCase):
    def test_provider_declaration_is_closed_immutable_and_repr_hidden(self) -> None:
        declaration = _declaration()
        parsed = parse_computer_resource_descriptor_declaration(declaration.payload)

        self.assertEqual(parsed, declaration)
        self.assertFalse(hasattr(declaration, "__dict__"))
        self.assertEqual(repr(declaration), "<Computer resource descriptor declaration>")
        self.assertNotIn("provider-current-user-revision", repr(declaration))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            declaration.display_label = "changed"  # type: ignore[misc]

        unknown = dict(declaration.payload)
        unknown["provider_id"] = "provider.secret"
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_resource_descriptor_declaration(unknown)
        missing = dict(declaration.payload)
        del missing["target_kind"]
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_resource_descriptor_declaration(missing)
        with self.assertRaises(ComputerResourceBindingValidationError):
            _declaration(provider_resource_id=_StringSubclass("local.current_host"))

    def test_nested_records_are_strict_frozen_and_repr_hidden(self) -> None:
        values = (_shell_profile(), _affordances(), _limits())
        for value in values:
            with self.subTest(type=type(value).__name__):
                self.assertFalse(hasattr(value, "__dict__"))
                self.assertNotIn("fixture-shell-revision", repr(value))
                field_name = dataclasses.fields(value)[0].name
                with self.assertRaises(dataclasses.FrozenInstanceError):
                    setattr(value, field_name, "changed")

        with self.assertRaises(ComputerResourceBindingValidationError):
            ComputerResourceShellProfile(
                shell_profile_id=_StringSubclass("shell.posix.sh.v1"),
                executable="/bin/sh",
                executable_revision="revision",
                dialect_id="shell.posix.v1",
            )
        with self.assertRaises(ComputerResourceBindingValidationError):
            ComputerResourceAffordances(
                filesystem=True,  # type: ignore[arg-type]
                network="ambient",
                persistence="ambient",
                stdin="eof",
                pty="unsupported",
                streaming="buffered",
                background="unsupported",
                descendant_lifetime="unmanaged",
            )

    def test_text_and_shell_cardinality_boundaries_are_exact(self) -> None:
        profiles = tuple(
            _shell_profile(shell_profile_id=f"shell.posix.fixture_{index}.v1")
            for index in range(16)
        )
        declaration = _declaration(
            provider_resource_id="a" * 255,
            provider_principal_revision="r" * 255,
            display_label="é" * 128,
            shell_profiles=profiles,
        )
        executable = "/" + ("x" * 4_095)
        exact_path = _declaration(
            shell_profiles=(_shell_profile(executable=executable),),
        )

        self.assertEqual(len(declaration.display_label.encode()), 256)
        self.assertEqual(len(declaration.shell_profiles), 16)
        self.assertEqual(len(exact_path.shell_profiles[0].executable.encode()), 4_096)

        invalid_factories = (
            lambda: _declaration(provider_resource_id="a" * 256),
            lambda: _declaration(provider_resource_id="a\ud800"),
            lambda: _declaration(provider_principal_revision="r" * 256),
            lambda: _declaration(provider_principal_revision=" padded "),
            lambda: _declaration(display_label="é" * 129),
            lambda: _declaration(shell_profiles=profiles + (_shell_profile(),)),
            lambda: _declaration(shell_profiles=(_shell_profile(executable="/" + ("x" * 4_096)),)),
            lambda: _declaration(shell_profiles=(_shell_profile(executable="bin/sh"),)),
        )
        for index, factory in enumerate(invalid_factories):
            with (
                self.subTest(case=index),
                self.assertRaises(ComputerResourceBindingValidationError),
            ):
                factory()

        oversized_descriptor_profiles = tuple(
            _shell_profile(
                shell_profile_id=f"shell.posix.large_{index}.v1",
                executable="/" + (str(index) * 4_095),
            )
            for index in range(8)
        )
        with self.assertRaises(ComputerResourceBindingValidationError):
            _descriptor(declaration=_declaration(shell_profiles=oversized_descriptor_profiles))

    def test_untrusted_arrays_are_cardinality_checked_before_nested_parsing(self) -> None:
        declaration_payload = dict(_declaration().payload)
        declaration_payload["shell_profiles"] = [None] * 17
        with self.assertRaisesRegex(
            ComputerResourceBindingValidationError,
            "at most 16",
        ):
            parse_computer_resource_descriptor_declaration(declaration_payload)

        descriptor_payload = dict(_descriptor().payload)
        descriptor_payload["shell_profiles"] = [None] * 17
        with self.assertRaisesRegex(
            ComputerResourceBindingValidationError,
            "at most 16",
        ):
            parse_computer_resource_descriptor(descriptor_payload)

        policy_payload = dict(seal_computer_execution_direct_policy(limits=_limits()).payload)
        policy_payload["allowed_origins"] = [None, None, None]
        with self.assertRaisesRegex(
            ComputerResourceBindingValidationError,
            "exactly two",
        ):
            parse_computer_execution_direct_policy(policy_payload)

    def test_limit_boundaries_and_platform_matrix_fail_closed(self) -> None:
        exact = _limits()
        minimum = _limits(
            deadline_milliseconds=1,
            stdout_bytes=1,
            stderr_bytes=1,
            argument_count=1,
            argument_bytes=1,
            aggregate_argument_bytes=1,
        )
        windows = _limits(
            command_line_limit=32_767,
            command_line_unit="utf16_code_units",
        )

        self.assertEqual(parse_computer_execution_limits(exact.payload), exact)
        self.assertEqual(minimum.aggregate_argument_bytes, 1)
        self.assertEqual(
            parse_computer_execution_limits(
                windows.payload,
                platform_family=COMPUTER_RESOURCE_PLATFORM_WINDOWS,
            ),
            windows,
        )
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_execution_limits(windows.payload, platform_family="macos")

        invalid_kwargs = (
            {"deadline_milliseconds": 0},
            {"deadline_milliseconds": 120_001},
            {"stdout_bytes": 786_433},
            {"argument_count": 129},
            {"argument_bytes": 8_193},
            {"argument_count": 2, "argument_bytes": 3, "aggregate_argument_bytes": 7},
            {"argument_count": 2, "argument_bytes": 3, "aggregate_argument_bytes": 2},
            {"concurrency": 2},
            {"concurrency": True},
            {"command_line_limit": None, "command_line_unit": "utf16_code_units"},
        )
        for kwargs in invalid_kwargs:
            with (
                self.subTest(kwargs=kwargs),
                self.assertRaises(ComputerResourceBindingValidationError),
            ):
                _limits(**kwargs)

    def test_request_limit_revalidation_copies_and_enforces_utf8_argument_budgets(
        self,
    ) -> None:
        request = _request(arguments=["é", ""])
        snapshot = revalidate_computer_execution_request_against_limits(
            request,
            limits=_limits(
                argument_count=2,
                argument_bytes=2,
                aggregate_argument_bytes=2,
            ),
        )

        self.assertEqual(snapshot, request)
        self.assertIsNot(snapshot, request)
        mutable_payload = dict(request.payload)
        mutable_payload["arguments"] = ["before"]
        object.__setattr__(request, "payload", mutable_payload)
        copied = revalidate_computer_execution_request_against_limits(
            request,
            limits=_limits(
                argument_count=1,
                argument_bytes=6,
                aggregate_argument_bytes=6,
            ),
        )
        mutable_payload["arguments"][0] = "after"
        self.assertEqual(copied.arguments, ("before",))

        cases = (
            (
                _request(arguments=["a", "b"]),
                _limits(
                    argument_count=1,
                    argument_bytes=1,
                    aggregate_argument_bytes=1,
                ),
                "argument count",
            ),
            (
                _request(arguments=["é"]),
                _limits(
                    argument_count=1,
                    argument_bytes=1,
                    aggregate_argument_bytes=1,
                ),
                "per-argument byte",
            ),
            (
                _request(arguments=["é", "a"]),
                _limits(
                    argument_count=2,
                    argument_bytes=2,
                    aggregate_argument_bytes=2,
                ),
                "aggregate argument byte",
            ),
        )
        for candidate, limits, message in cases:
            with (
                self.subTest(message=message),
                self.assertRaisesRegex(
                    ComputerResourceBindingValidationError,
                    message,
                ),
            ):
                revalidate_computer_execution_request_against_limits(
                    candidate,
                    limits=limits,
                )

    def test_request_limit_revalidation_enforces_transport_and_full_windows_line(
        self,
    ) -> None:
        posix_limits = _limits()
        windows_limits = _limits(
            command_line_limit=32_767,
            command_line_unit="utf16_code_units",
        )
        windows_request = _request(windows=True)

        windows_snapshot = revalidate_computer_execution_request_against_limits(
            windows_request,
            limits=windows_limits,
        )
        self.assertEqual(windows_snapshot, windows_request)
        self.assertIsNot(windows_snapshot, windows_request)

        with self.assertRaisesRegex(
            ComputerResourceBindingValidationError,
            "POSIX.*null command-line",
        ):
            revalidate_computer_execution_request_against_limits(
                _request(),
                limits=windows_limits,
            )
        with self.assertRaisesRegex(
            ComputerResourceBindingValidationError,
            "Windows.*command-line limit",
        ):
            revalidate_computer_execution_request_against_limits(
                windows_request,
                limits=posix_limits,
            )

        rendered_overflow = _request(
            arguments=["a" * 8_191] * 4,
            windows=True,
        )
        with self.assertRaisesRegex(
            ComputerResourceBindingValidationError,
            "Windows command-line limit",
        ):
            revalidate_computer_execution_request_against_limits(
                rendered_overflow,
                limits=windows_limits,
            )

    def test_request_limit_revalidation_reparses_both_values_exactly(self) -> None:
        with self.assertRaisesRegex(
            ComputerResourceBindingValidationError,
            "request must be",
        ):
            revalidate_computer_execution_request_against_limits(
                object(),
                limits=_limits(),
            )
        with self.assertRaisesRegex(
            ComputerResourceBindingValidationError,
            "limits must be",
        ):
            revalidate_computer_execution_request_against_limits(
                _request(),
                limits=object(),
            )

        request = _request()
        object.__setattr__(
            request,
            "payload",
            {
                "schema_version": COMPUTER_EXECUTE_REQUEST_SCHEMA_VERSION,
                "executable": "/bin/echo",
                "arguments": [object()],
                "cwd": "/tmp",
            },
        )
        with self.assertRaisesRegex(
            ComputerResourceBindingValidationError,
            "request is invalid",
        ):
            revalidate_computer_execution_request_against_limits(
                request,
                limits=_limits(),
            )

        limits = _limits()
        object.__setattr__(limits, "argument_count", 129)
        with self.assertRaises(ComputerResourceBindingValidationError):
            revalidate_computer_execution_request_against_limits(
                _request(),
                limits=limits,
            )

    def test_descriptor_is_host_only_closed_and_safe(self) -> None:
        descriptor = _descriptor()
        parsed = parse_computer_resource_descriptor(descriptor.payload)

        self.assertEqual(parsed, descriptor)
        self.assertIs(revalidate_computer_resource_descriptor(descriptor), descriptor)
        self.assertFalse(hasattr(descriptor, "__dict__"))
        self.assertEqual(repr(descriptor), "<Computer resource descriptor>")
        with self.assertRaises(TypeError):
            ComputerResourceDescriptor()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            descriptor.display_label = "changed"  # type: ignore[misc]

        self.assertEqual(
            set(descriptor.payload),
            {
                "schema_id",
                "resource_reference",
                "descriptor_revision",
                "descriptor_digest",
                "display_label",
                "target_kind",
                "platform_family",
                "platform_release",
                "platform_build",
                "architecture",
                "contract_steward_plugin_id",
                "contract_id",
                "contract_digest",
                "argument_transport_id",
                "shell_profiles",
                "principal_class",
                "trust_class",
                "containment",
                "affordances",
                "limits",
            },
        )
        forbidden = {
            "provider_id",
            "provider_plugin_id",
            "provider_resource_id",
            "provider_principal_revision",
            "activated_manifest_digest",
            "runtime_artifact_revision",
            "host_generation_id",
            "physical_resource_lock_id",
            "principal_digest",
            "policy_digest",
            "binding_digest",
        }
        self.assertTrue(forbidden.isdisjoint(descriptor.payload))

    def test_mounted_seal_deep_snapshots_provider_objects_and_is_process_local(self) -> None:
        declaration = _declaration()
        mounted_resource = _mounted_resource(declaration=declaration)
        descriptor = mounted_resource.descriptor
        original_descriptor_bytes = canonical_json_bytes(descriptor.payload)

        object.__setattr__(
            declaration.shell_profiles[0],
            "executable_revision",
            "provider-mutated-shell-revision",
        )
        object.__setattr__(declaration.affordances, "network", "provider-mutated")
        object.__setattr__(declaration.limits, "deadline_milliseconds", 1)
        object.__setattr__(declaration, "provider_resource_id", "substituted.resource")
        object.__setattr__(
            declaration,
            "provider_principal_revision",
            "substituted-provider-principal",
        )

        self.assertEqual(canonical_json_bytes(descriptor.payload), original_descriptor_bytes)
        self.assertEqual(descriptor.shell_profiles[0].executable_revision, "fixture-shell-revision")
        self.assertEqual(descriptor.affordances.network, "ambient")
        self.assertEqual(descriptor.limits.deadline_milliseconds, 120_000)
        self.assertIs(
            revalidate_mounted_computer_resource(mounted_resource),
            mounted_resource,
        )
        binding = _binding(mounted_resource=mounted_resource)
        self.assertEqual(binding.provider_resource_id, "local.current_host")

        self.assertFalse(hasattr(mounted_resource, "__dict__"))
        self.assertFalse(hasattr(mounted_resource, "payload"))
        self.assertFalse(hasattr(mounted_resource, "digest"))
        self.assertEqual(repr(mounted_resource), "<Computer resource mounted seal>")
        with self.assertRaises(TypeError):
            ComputerResourceMountedSeal()
        with self.assertRaises(TypeError):
            pickle.dumps(mounted_resource)
        with self.assertRaises(AttributeError):
            mounted_resource._provider_id = "provider.changed"  # type: ignore[attr-defined]

    def test_mounted_seal_rejects_private_id_or_sentinel_substitution(self) -> None:
        declaration = _declaration()
        mounted_resource = _mounted_resource(declaration=declaration)
        substituted_id = _declaration(provider_resource_id="substituted.resource")
        substituted_sentinel = _declaration(
            provider_principal_revision="substituted-provider-principal"
        )

        self.assertEqual(_descriptor(declaration=substituted_id), mounted_resource.descriptor)
        self.assertEqual(
            _descriptor(declaration=substituted_sentinel),
            mounted_resource.descriptor,
        )
        for substituted in (substituted_id, substituted_sentinel):
            with (
                self.subTest(substituted=substituted),
                self.assertRaises(ComputerResourceBindingValidationError),
            ):
                revalidate_mounted_computer_resource(
                    mounted_resource,
                    declaration=substituted,
                )

    def test_every_schema_bearing_parser_rejects_a_wrong_schema_literal(self) -> None:
        limits = _limits()
        policy = seal_computer_execution_direct_policy(limits=limits)
        descriptor = _descriptor()
        inspection = inspect_computer_resource(
            descriptor,
            resource_quarantined=False,
            handler_present=True,
            supervisor_available=True,
        )
        binding = _binding()
        cases = (
            (parse_computer_execution_limits, limits.payload),
            (parse_computer_execution_direct_policy, policy.payload),
            (parse_computer_resource_descriptor_declaration, _declaration().payload),
            (parse_computer_resource_descriptor, descriptor.payload),
            (parse_computer_resource_inspection_record, inspection.payload),
            (parse_computer_execution_binding, binding.payload),
        )
        for parser, valid_payload in cases:
            invalid = dict(valid_payload)
            invalid["schema_id"] = "computer.invalid.v1"
            with (
                self.subTest(parser=parser.__name__),
                self.assertRaises(ComputerResourceBindingValidationError),
            ):
                parser(invalid)

    def test_descriptor_digest_rotates_only_with_safe_semantics(self) -> None:
        baseline = _descriptor()
        another_reference = _descriptor(resource_reference=_OTHER_RESOURCE_REFERENCE)
        provider_alias = _descriptor(
            provider_id="provider.local.beta",
            provider_plugin_id="ai.branespace.computer.alternative",
            activated_manifest_digest="sha256:" + ("3" * 64),
        )
        private_declaration_drift = _descriptor(
            declaration=_declaration(
                provider_resource_id="alias.current_host",
                provider_principal_revision="changed-private-sentinel",
            )
        )
        changed_label = _descriptor(declaration=_declaration(display_label="Changed label"))
        changed_executable = _descriptor(
            declaration=_declaration(
                shell_profiles=(_shell_profile(executable_revision="new-executable-revision"),)
            )
        )

        self.assertEqual(baseline.descriptor_revision, baseline.descriptor_digest)
        self.assertEqual(another_reference.digest, baseline.digest)
        self.assertEqual(provider_alias, baseline)
        self.assertEqual(private_declaration_drift, baseline)
        self.assertNotEqual(changed_label.digest, baseline.digest)
        self.assertNotEqual(changed_executable.digest, baseline.digest)
        self.assertEqual(computer_resource_descriptor_digest(baseline), baseline.digest)

    def test_descriptor_sealing_requires_exact_host_contract_and_sidecar(self) -> None:
        base = dict(
            declaration=_declaration(),
            resource_reference=_RESOURCE_REFERENCE,
            provider_id="provider.local.alpha",
            provider_plugin_id="ai.branespace.computer.local",
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            risk_class="critical",
            activated_manifest_digest=_MANIFEST_DIGEST,
            runtime_artifact_revision=_ARTIFACT_REVISION,
            contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
            runtime_sidecar_steward_plugin_id=(COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID),
            runtime_sidecar_contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID),
            runtime_sidecar_contract_digest=(
                COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
            ),
            argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
            host_platform_family="macos",
            host_platform_release="15.5",
            host_platform_build="24F74",
            host_architecture="arm64",
        )
        mutations = (
            {"risk_class": "low"},
            {"host_platform_release": "changed"},
            {
                "runtime_sidecar_contract_id": (
                    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
                )
            },
            {
                "runtime_sidecar_contract_digest": (
                    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST
                )
            },
            {"argument_transport_id": COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT},
        )
        for mutation in mutations:
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(ComputerResourceBindingValidationError),
            ):
                seal_computer_resource_descriptor(**{**base, **mutation})

    def test_windows_contract_transport_and_limit_matrix_seals_exactly(self) -> None:
        descriptor = seal_computer_resource_descriptor(
            declaration=_windows_declaration(),
            resource_reference=_RESOURCE_REFERENCE,
            provider_id="provider.local.windows",
            provider_plugin_id="ai.branespace.computer.local",
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            risk_class="critical",
            activated_manifest_digest=_MANIFEST_DIGEST,
            runtime_artifact_revision=_ARTIFACT_REVISION,
            contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID),
            contract_digest=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST),
            runtime_sidecar_steward_plugin_id=(COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID),
            runtime_sidecar_contract_id=(
                COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
            ),
            runtime_sidecar_contract_digest=(
                COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST
            ),
            argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT,
            host_platform_family="windows",
            host_platform_release="11",
            host_platform_build="26100",
            host_architecture="amd64",
        )

        self.assertEqual(descriptor.platform_family, "windows")
        self.assertEqual(
            descriptor.argument_transport_id,
            COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT,
        )
        self.assertEqual(descriptor.limits.command_line_limit, 32_767)
        self.assertEqual(descriptor.limits.command_line_unit, "utf16_code_units")

    def test_linux_uses_posix_contract_paths_limits_and_binding(self) -> None:
        declaration = _linux_declaration()
        descriptor_kwargs = dict(
            declaration=declaration,
            resource_reference=_RESOURCE_REFERENCE,
            provider_id="provider.local.linux",
            provider_plugin_id="ai.branespace.computer.local",
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            risk_class="critical",
            activated_manifest_digest=_MANIFEST_DIGEST,
            runtime_artifact_revision=_ARTIFACT_REVISION,
            contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
            runtime_sidecar_steward_plugin_id=(COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID),
            runtime_sidecar_contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID),
            runtime_sidecar_contract_digest=(
                COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
            ),
            argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
            host_platform_family="linux",
            host_platform_release="6.12",
            host_platform_build="",
            host_architecture="x86_64",
        )
        mounted_resource = seal_mounted_computer_resource(
            host_generation_id=_HOST_GENERATION_ID,
            **descriptor_kwargs,
        )
        descriptor = mounted_resource.descriptor
        policy = seal_computer_execution_direct_policy(limits=descriptor.limits)
        binding = seal_computer_execution_binding(
            mounted_resource=mounted_resource,
            policy=policy,
            host_principal_revision="linux-uid-1000",
        )

        self.assertEqual(descriptor.platform_family, "linux")
        self.assertEqual(
            descriptor.argument_transport_id,
            COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        )
        self.assertIsNone(descriptor.limits.command_line_limit)
        self.assertEqual(binding.platform_family, "linux")

        windows_shell = ComputerResourceShellProfile(
            shell_profile_id="shell.windows.cmd.v1",
            executable="C:\\Windows\\System32\\cmd.exe",
            executable_revision="windows-shell-revision",
            dialect_id="shell.windows.cmd.v1",
        )
        with self.assertRaises(ComputerResourceBindingValidationError):
            _linux_declaration(shell_profile=windows_shell)
        with self.assertRaises(ComputerResourceBindingValidationError):
            _linux_declaration(
                limits=_limits(
                    command_line_limit=32_767,
                    command_line_unit="utf16_code_units",
                )
            )
        with self.assertRaises(ComputerResourceBindingValidationError):
            seal_computer_resource_descriptor(
                **{
                    **descriptor_kwargs,
                    "argument_transport_id": (COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT),
                }
            )

    def test_policy_and_digest_envelopes_are_exact(self) -> None:
        limits = _limits()
        policy = seal_computer_execution_direct_policy(limits=limits)

        self.assertEqual(
            computer_execution_limits_digest(limits),
            "sha256:c8b058b36ad15bdc1f27293b2816e73ae7b3af86c8e014c9ef4ba8525adcee5d",
        )
        self.assertEqual(
            computer_execution_policy_digest(policy),
            "sha256:b8eb598c0be5bd1a3a40dc2862c564524c9e06f669b9f049ba1aa3d428ad1486",
        )
        self.assertEqual(policy.digest, computer_execution_policy_digest(policy))
        self.assertEqual(policy.allowed_origins, ("local.cli", "local.http"))
        self.assertEqual(policy.challenge_lifetime_seconds, 300)
        self.assertEqual(policy.limits_digest, limits.digest)
        self.assertEqual(parse_computer_execution_direct_policy(policy.payload), policy)
        self.assertFalse(hasattr(policy, "__dict__"))
        self.assertEqual(repr(policy), "<Computer execution direct policy>")
        with self.assertRaises(TypeError):
            ComputerExecutionDirectPolicy()

        changed = seal_computer_execution_direct_policy(
            limits=_limits(deadline_milliseconds=119_999)
        )
        self.assertNotEqual(changed.digest, policy.digest)
        invalid = dict(policy.payload)
        invalid["allowed_origins"] = ["local.http", "local.cli"]
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_execution_direct_policy(invalid)
        unknown = dict(policy.payload)
        unknown["limit_override"] = 1
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_execution_direct_policy(unknown)

    def test_principal_and_physical_lock_fixed_vectors(self) -> None:
        self.assertEqual(
            computer_resource_principal_digest(
                platform_family="macos",
                host_principal_revision="host-user-501",
            ),
            "sha256:987db4bd6e0a32594bb7135f1ce54d3459ee44211b567d7f1b5d15c29b5633e3",
        )
        self.assertEqual(
            computer_resource_physical_lock_id(),
            "sha256:336d08b0ecda9beed8477b4d8a0bd5374641d407e4ae9e36b0846d75e06675cc",
        )
        self.assertNotEqual(
            computer_resource_principal_digest(
                platform_family="macos",
                host_principal_revision="host-user-502",
            ),
            computer_resource_principal_digest(
                platform_family="macos",
                host_principal_revision="host-user-501",
            ),
        )

    def test_binding_is_private_closed_self_sealed_and_sidecar_exact(self) -> None:
        binding = _binding()
        parsed = parse_computer_execution_binding(binding.payload)

        self.assertEqual(parsed, binding)
        self.assertIs(revalidate_computer_execution_binding(binding), binding)
        self.assertEqual(binding.digest, computer_execution_binding_digest(binding))
        self.assertEqual(
            binding.digest,
            "sha256:f626e8efc38c107acba1267fbee1545c59d22f5f48c51914de37b74601c7fdba",
        )
        self.assertEqual(
            set(binding.payload),
            {field.name for field in dataclasses.fields(ComputerExecutionBinding)},
        )
        self.assertFalse(hasattr(binding, "__dict__"))
        self.assertEqual(repr(binding), "<Computer execution binding>")
        with self.assertRaises(TypeError):
            ComputerExecutionBinding()

        tampered = dict(binding.payload)
        tampered["provider_id"] = "provider.local.tampered"
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_execution_binding(tampered)
        unknown = dict(binding.payload)
        unknown["request"] = {"executable": "/bin/sh"}
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_execution_binding(unknown)

    def test_binding_revalidation_requires_exact_fresh_mounted_resource(self) -> None:
        declaration = _declaration()
        mounted_resource = _mounted_resource(declaration=declaration)
        binding = _binding(mounted_resource=mounted_resource)

        self.assertIs(
            revalidate_computer_execution_binding_against_mounted_resource(
                binding,
                mounted_resource=mounted_resource,
                declaration=declaration,
            ),
            binding,
        )

        for drifted_declaration in (
            _declaration(display_label="Drifted label"),
            _declaration(provider_resource_id="drifted.current_host"),
            _declaration(provider_principal_revision="drifted-provider-principal"),
        ):
            with (
                self.subTest(drifted_declaration=drifted_declaration),
                self.assertRaises(ComputerResourceBindingValidationError),
            ):
                revalidate_computer_execution_binding_against_mounted_resource(
                    binding,
                    mounted_resource=mounted_resource,
                    declaration=drifted_declaration,
                )

    def test_binding_revalidation_rejects_every_mounted_identity_drift(self) -> None:
        declaration = _declaration()
        mounted_resource = _mounted_resource(declaration=declaration)
        windows_mounted_resource = seal_mounted_computer_resource(
            host_generation_id=_HOST_GENERATION_ID,
            declaration=_windows_declaration(),
            resource_reference=_RESOURCE_REFERENCE,
            provider_id="provider.local.windows",
            provider_plugin_id="ai.branespace.computer.local",
            capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
            risk_class="critical",
            activated_manifest_digest=_MANIFEST_DIGEST,
            runtime_artifact_revision=_ARTIFACT_REVISION,
            contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID),
            contract_digest=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST),
            runtime_sidecar_steward_plugin_id=(COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID),
            runtime_sidecar_contract_id=(
                COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
            ),
            runtime_sidecar_contract_digest=(
                COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST
            ),
            argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT,
            host_platform_family="windows",
            host_platform_release="11",
            host_platform_build="26100",
            host_architecture="amd64",
        )
        drifted_mounts = (
            _mounted_resource(
                declaration=declaration,
                host_generation_id="00000000-0000-4000-8000-000000000003",
            ),
            _mounted_resource(
                declaration=declaration,
                provider_id="provider.local.beta",
            ),
            _mounted_resource(
                declaration=declaration,
                provider_plugin_id="ai.branespace.computer.alternative",
            ),
            _mounted_resource(
                declaration=declaration,
                activated_manifest_digest="sha256:" + ("3" * 64),
            ),
            _mounted_resource(
                declaration=declaration,
                runtime_artifact_revision="sha256:" + ("4" * 64),
            ),
            _mounted_resource(
                declaration=declaration,
                resource_reference=_OTHER_RESOURCE_REFERENCE,
            ),
            _mounted_resource(
                declaration=_declaration(provider_resource_id="alternative.current_host"),
            ),
            _mounted_resource(
                declaration=_declaration(display_label="Alternative label"),
            ),
            _mounted_resource(
                declaration=_declaration(
                    limits=_limits(deadline_milliseconds=119_999),
                ),
            ),
            windows_mounted_resource,
        )

        for drifted_mount in drifted_mounts:
            drifted_binding = _binding(mounted_resource=drifted_mount)
            with (
                self.subTest(drifted_binding=drifted_binding),
                self.assertRaises(ComputerResourceBindingValidationError),
            ):
                revalidate_computer_execution_binding_against_mounted_resource(
                    drifted_binding,
                    mounted_resource=mounted_resource,
                    declaration=declaration,
                )

    def test_provider_aliases_share_one_physical_lock_but_not_one_binding(self) -> None:
        alpha = _binding()
        beta_declaration = _declaration(provider_resource_id="alternative.current_host")
        beta = _binding(
            declaration=beta_declaration,
            provider_id="provider.local.beta",
            provider_plugin_id="ai.branespace.computer.alternative",
        )
        changed_principal = _binding(host_principal_revision="host-user-502")

        self.assertEqual(alpha.physical_resource_lock_id, beta.physical_resource_lock_id)
        self.assertEqual(
            alpha.physical_resource_lock_id,
            changed_principal.physical_resource_lock_id,
        )
        self.assertNotEqual(alpha.binding_digest, beta.binding_digest)
        self.assertEqual(beta.provider_resource_id, beta_declaration.provider_resource_id)
        self.assertNotEqual(alpha.principal_digest, changed_principal.principal_digest)
        self.assertNotEqual(alpha.binding_digest, changed_principal.binding_digest)

    def test_raw_principal_values_never_enter_safe_or_durable_values(self) -> None:
        provider_revision = "provider-sensitive-principal-revision"
        host_revision = "host-sensitive-principal-revision"
        declaration = _declaration(provider_principal_revision=provider_revision)
        mounted_resource = _mounted_resource(declaration=declaration)
        descriptor = mounted_resource.descriptor
        binding = _binding(
            mounted_resource=mounted_resource,
            host_principal_revision=host_revision,
        )
        policy = seal_computer_execution_direct_policy(limits=descriptor.limits)

        serialized = b"\n".join(
            (
                canonical_json_bytes(descriptor.payload),
                canonical_json_bytes(binding.payload),
                canonical_json_bytes(policy.payload),
                canonical_json_bytes(descriptor.limits.payload),
            )
        )
        self.assertNotIn(provider_revision.encode(), serialized)
        self.assertNotIn(host_revision.encode(), serialized)
        self.assertNotIn(
            "provider_principal_revision",
            {field.name for field in dataclasses.fields(ComputerExecutionBinding)},
        )
        self.assertNotIn(
            "host_principal_revision",
            {field.name for field in dataclasses.fields(ComputerExecutionBinding)},
        )

    def test_readiness_precedence_and_closed_inspection(self) -> None:
        descriptor = _descriptor()
        cases = (
            (
                dict(
                    resource_quarantined=True,
                    handler_present=False,
                    supervisor_available=False,
                ),
                COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED,
            ),
            (
                dict(
                    resource_quarantined=False,
                    handler_present=False,
                    supervisor_available=False,
                ),
                COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING,
            ),
            (
                dict(
                    resource_quarantined=False,
                    handler_present=True,
                    supervisor_available=False,
                ),
                COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
            ),
            (
                dict(
                    resource_quarantined=False,
                    handler_present=True,
                    supervisor_available=True,
                ),
                None,
            ),
        )
        for kwargs, expected_code in cases:
            with self.subTest(kwargs=kwargs):
                record = inspect_computer_resource(descriptor, **kwargs)
                self.assertEqual(record.unavailable_code, expected_code)
                self.assertEqual(record.execution_ready, expected_code is None)
                self.assertEqual(
                    parse_computer_resource_inspection_record(record.payload),
                    record,
                )

        self.assertFalse(hasattr(record, "__dict__"))
        self.assertEqual(repr(record), "<Computer resource inspection record>")
        with self.assertRaises(TypeError):
            ComputerResourceInspectionRecord()
        invalid = dict(record.payload)
        invalid["execution_ready"] = False
        with self.assertRaises(ComputerResourceBindingValidationError):
            parse_computer_resource_inspection_record(invalid)

    def test_descriptor_and_binding_digest_vectors(self) -> None:
        mounted_resource = _mounted_resource()
        descriptor = mounted_resource.descriptor
        binding = _binding(mounted_resource=mounted_resource)

        self.assertEqual(
            descriptor.digest,
            "sha256:7d64ce62f8bff0672b03fa103c832acf8ec1235bc31b65da534675c5f9c740c3",
        )
        self.assertEqual(descriptor.descriptor_revision, descriptor.digest)
        self.assertEqual(
            binding.digest,
            "sha256:f626e8efc38c107acba1267fbee1545c59d22f5f48c51914de37b74601c7fdba",
        )

    def test_resource_and_generation_uuids_require_rfc_4122_variant(self) -> None:
        non_rfc_uuid = "00000000-0000-0000-0000-000000000005"
        with self.assertRaises(ComputerResourceBindingValidationError):
            _descriptor(resource_reference=non_rfc_uuid)

        with self.assertRaises(ComputerResourceBindingValidationError):
            _mounted_resource(host_generation_id=non_rfc_uuid)


if __name__ == "__main__":
    unittest.main()
