from __future__ import annotations

import copy
import json
import pickle
import unittest
from dataclasses import dataclass

from branespace.app.services.computer_executions.approvals.resource_preparations import (
    COMPUTER_RESOURCE_PREPARATION_INVALID_REASON,
    ComputerResourcePreparationSnapshot,
    ComputerResourcePreparationValidationError,
    snapshot_prepared_computer_resource,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    ComputerResourcePreparationIdentity,
    PreparedComputerResource,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
    seal_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    seal_computer_execution_direct_policy,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceMountedSeal,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    seal_mounted_computer_resource,
)

_HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000301"
_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000302"
_OTHER_HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000303"
_OTHER_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000304"
_MANIFEST_DIGEST = "sha256:" + ("a" * 64)
_ARTIFACT_REVISION = "sha256:" + ("b" * 64)
_OTHER_DIGEST = "sha256:" + ("c" * 64)
_SECRET_MARKER = "resource-preparation-secret-marker"


@dataclass(frozen=True, slots=True)
class _PreparedFixture:
    preparation: PreparedComputerResource
    mounted_resource: ComputerResourceMountedSeal
    declaration: ComputerResourceDescriptorDeclaration
    binding: ComputerExecutionBinding
    policy: ComputerExecutionDirectPolicy
    limits: ComputerExecutionLimits


class _ExplosiveCallerObject:
    def __getattribute__(self, name: str) -> object:
        raise AssertionError(f"{_SECRET_MARKER}:{name}")


class ComputerExecutionResourcePreparationTests(unittest.TestCase):
    def test_snapshot_freshly_owns_exact_binding_policy_and_limits_for_each_platform(
        self,
    ) -> None:
        for platform_family in ("macos", "windows"):
            with self.subTest(platform_family=platform_family):
                fixture = _prepared_fixture(platform_family=platform_family)

                snapshot = snapshot_prepared_computer_resource(fixture.preparation)

                self.assertIs(type(snapshot), ComputerResourcePreparationSnapshot)
                self.assertEqual(snapshot.binding, fixture.binding)
                self.assertEqual(snapshot.policy, fixture.policy)
                self.assertEqual(snapshot.limits, fixture.limits)
                self.assertIsNot(snapshot.binding, fixture.binding)
                self.assertIsNot(snapshot.policy, fixture.policy)
                self.assertIsNot(snapshot.limits, fixture.limits)
                self.assertEqual(
                    snapshot.resource_reference,
                    fixture.binding.resource_reference,
                )
                self.assertEqual(
                    snapshot.physical_resource_lock_id,
                    fixture.binding.physical_resource_lock_id,
                )
                self.assertEqual(snapshot.policy.digest, snapshot.binding.policy_digest)
                self.assertEqual(snapshot.limits.digest, snapshot.binding.limits_digest)
                self.assertEqual(snapshot.limits.digest, snapshot.policy.limits_digest)

    def test_snapshot_retains_no_declaration_mount_or_runtime_protocol(self) -> None:
        fixture = _prepared_fixture()
        explosive = _ExplosiveCallerObject()
        object.__setattr__(fixture.preparation, "_catalog_token", explosive)
        object.__setattr__(fixture.preparation, "_identity", explosive)
        object.__setattr__(fixture.preparation, "_proxy", explosive)
        object.__setattr__(fixture.preparation, "_resource", explosive)
        object.__setattr__(fixture.preparation, "_state", explosive)

        snapshot = snapshot_prepared_computer_resource(fixture.preparation)

        self.assertEqual(
            ComputerResourcePreparationSnapshot.__slots__,
            ("_binding", "_limits", "_policy"),
        )
        for forbidden_name in (
            "catalog",
            "declaration",
            "handler",
            "identity",
            "mounted_resource",
            "provider_context",
            "proxy",
            "resource",
            "state",
        ):
            with self.subTest(forbidden_name=forbidden_name):
                self.assertFalse(hasattr(snapshot, forbidden_name))

    def test_snapshot_is_immutable_nonserializable_and_redacted(self) -> None:
        fixture = _prepared_fixture(provider_id="secret.provider.marker")
        snapshot = snapshot_prepared_computer_resource(fixture.preparation)

        self.assertEqual(
            repr(snapshot),
            "<computer resource preparation snapshot redacted>",
        )
        self.assertNotIn("secret.provider.marker", repr(snapshot))
        self.assertNotIn(_SECRET_MARKER, repr(snapshot))
        self.assertFalse(hasattr(snapshot, "__dict__"))
        with self.assertRaisesRegex(
            AttributeError,
            "^computer resource preparation snapshots are immutable\\.$",
        ):
            snapshot.binding = fixture.binding  # type: ignore[misc]
        with self.assertRaises(TypeError):
            copy.copy(snapshot)
        with self.assertRaises(TypeError):
            copy.deepcopy(snapshot)
        with self.assertRaises(TypeError):
            pickle.dumps(snapshot)
        with self.assertRaises(TypeError):
            json.dumps(snapshot)

    def test_snapshot_is_detached_from_later_source_object_corruption(self) -> None:
        fixture = _prepared_fixture(provider_id="source.provider.original")
        snapshot = snapshot_prepared_computer_resource(fixture.preparation)
        original_provider_id = snapshot.binding.provider_id
        original_policy_digest = snapshot.policy.digest
        original_deadline = snapshot.limits.deadline_milliseconds

        object.__setattr__(fixture.binding, "provider_id", "source.provider.mutated")
        object.__setattr__(fixture.policy, "limits_digest", _OTHER_DIGEST)
        object.__setattr__(fixture.limits, "deadline_milliseconds", 1)

        self.assertEqual(snapshot.binding.provider_id, original_provider_id)
        self.assertEqual(snapshot.policy.digest, original_policy_digest)
        self.assertEqual(snapshot.limits.deadline_milliseconds, original_deadline)

    def test_snapshot_rejects_nonexact_input_without_reading_caller_protocols(self) -> None:
        explosive = _ExplosiveCallerObject()

        with self.assertRaises(ComputerResourcePreparationValidationError) as captured:
            snapshot_prepared_computer_resource(explosive)

        self._assert_fixed_error(captured.exception)

    def test_snapshot_rejects_corrupted_preparation_graph_with_one_fixed_error(
        self,
    ) -> None:
        corruptions = (
            self._corrupt_declaration,
            self._replace_declaration_with_different_valid_value,
            self._corrupt_binding,
            self._replace_binding_with_different_valid_mount_binding,
            self._replace_policy_with_different_valid_policy,
            self._corrupt_mounted_descriptor_limits,
            self._replace_mounted_resource_with_arbitrary_object,
        )
        for corrupt in corruptions:
            with self.subTest(corrupt=corrupt.__name__):
                fixture = _prepared_fixture()
                corrupt(fixture)

                with self.assertRaises(ComputerResourcePreparationValidationError) as captured:
                    snapshot_prepared_computer_resource(fixture.preparation)

                self._assert_fixed_error(captured.exception)

    def test_snapshot_type_cannot_be_caller_constructed(self) -> None:
        with self.assertRaisesRegex(
            TypeError,
            "^computer resource preparation snapshots must be host-created\\.$",
        ):
            ComputerResourcePreparationSnapshot()

    def _assert_fixed_error(
        self,
        error: ComputerResourcePreparationValidationError,
    ) -> None:
        self.assertEqual(str(error), COMPUTER_RESOURCE_PREPARATION_INVALID_REASON)
        self.assertNotIn(_SECRET_MARKER, str(error))
        self.assertNotIn(_SECRET_MARKER, repr(error))
        self.assertIsNone(error.__cause__)

    def _corrupt_declaration(self, fixture: _PreparedFixture) -> None:
        object.__setattr__(fixture.declaration, "display_label", _SECRET_MARKER)

    def _replace_declaration_with_different_valid_value(
        self,
        fixture: _PreparedFixture,
    ) -> None:
        other = _prepared_fixture(
            provider_resource_id="other.local.resource",
        )
        object.__setattr__(fixture.preparation, "_declaration", other.declaration)

    def _corrupt_binding(self, fixture: _PreparedFixture) -> None:
        object.__setattr__(fixture.binding, "provider_id", _SECRET_MARKER)

    def _replace_binding_with_different_valid_mount_binding(
        self,
        fixture: _PreparedFixture,
    ) -> None:
        other = _prepared_fixture(
            host_generation_id=_OTHER_HOST_GENERATION_ID,
            resource_reference=_OTHER_RESOURCE_REFERENCE,
        )
        object.__setattr__(fixture.preparation, "_binding", other.binding)

    def _replace_policy_with_different_valid_policy(
        self,
        fixture: _PreparedFixture,
    ) -> None:
        narrowed_limits = _limits(deadline_milliseconds=60_000)
        other_policy = seal_computer_execution_direct_policy(limits=narrowed_limits)
        object.__setattr__(fixture.preparation, "_policy", other_policy)

    def _corrupt_mounted_descriptor_limits(
        self,
        fixture: _PreparedFixture,
    ) -> None:
        object.__setattr__(
            fixture.mounted_resource.descriptor,
            "limits",
            _limits(deadline_milliseconds=60_000),
        )

    def _replace_mounted_resource_with_arbitrary_object(
        self,
        fixture: _PreparedFixture,
    ) -> None:
        object.__setattr__(
            fixture.preparation,
            "_mounted_resource",
            _ExplosiveCallerObject(),
        )


def _limits(
    *,
    platform_family: str = "macos",
    deadline_milliseconds: int = 120_000,
) -> ComputerExecutionLimits:
    windows = platform_family == "windows"
    return ComputerExecutionLimits(
        schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
        deadline_milliseconds=deadline_milliseconds,
        stdout_bytes=786_432,
        stderr_bytes=786_432,
        argument_count=128,
        argument_bytes=8_192,
        aggregate_argument_bytes=65_536,
        command_line_limit=32_767 if windows else None,
        command_line_unit="utf16_code_units" if windows else "none",
        concurrency=1,
    )


def _prepared_fixture(
    *,
    platform_family: str = "macos",
    host_generation_id: str = _HOST_GENERATION_ID,
    resource_reference: str = _RESOURCE_REFERENCE,
    provider_id: str = "computer.local",
    provider_resource_id: str = "local.resource.snapshot_test",
) -> _PreparedFixture:
    windows = platform_family == "windows"
    limits = _limits(platform_family=platform_family)
    contract_id = (
        COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
        if windows
        else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID
    )
    contract_digest = (
        COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST
        if windows
        else COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST
    )
    argument_transport_id = (
        COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT
        if windows
        else COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV
    )
    declaration = ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id=provider_resource_id,
        provider_principal_revision="provider-principal-snapshot-test",
        display_label="Local computer",
        target_kind="local_current_host",
        platform_family=platform_family,
        platform_release="11" if windows else "15.5",
        platform_build="26100" if windows else "24F74",
        architecture="x86_64" if windows else "arm64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="local.powershell" if windows else "local.zsh",
                executable=(
                    "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
                    if windows
                    else "/bin/zsh"
                ),
                executable_revision="snapshot-shell-v1",
                dialect_id="windows.powershell" if windows else "posix.shell",
            ),
        ),
        principal_class="current_user",
        trust_class="trusted_host",
        containment="none",
        affordances=ComputerResourceAffordances(
            filesystem="ambient",
            network="ambient",
            persistence="ambient",
            stdin="eof",
            pty="unsupported",
            streaming="buffered",
            background="unsupported",
            descendant_lifetime="unmanaged",
        ),
        limits=limits,
    )
    mounted_resource = seal_mounted_computer_resource(
        host_generation_id=host_generation_id,
        declaration=declaration,
        resource_reference=resource_reference,
        provider_id=provider_id,
        provider_plugin_id="ai.branespace.computer.local",
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class="critical",
        activated_manifest_digest=_MANIFEST_DIGEST,
        runtime_artifact_revision=_ARTIFACT_REVISION,
        contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=contract_id,
        contract_digest=contract_digest,
        runtime_sidecar_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        runtime_sidecar_contract_id=contract_id,
        runtime_sidecar_contract_digest=contract_digest,
        argument_transport_id=argument_transport_id,
        host_platform_family=platform_family,
        host_platform_release=declaration.platform_release,
        host_platform_build=declaration.platform_build,
        host_architecture=declaration.architecture,
    )
    policy = seal_computer_execution_direct_policy(limits=limits)
    binding = seal_computer_execution_binding(
        mounted_resource=mounted_resource,
        policy=policy,
        host_principal_revision="host-current-user-snapshot-test",
    )
    identity = ComputerResourcePreparationIdentity(
        host_generation_id=binding.host_generation_id,
        resource_reference=binding.resource_reference,
        physical_resource_lock_id=binding.physical_resource_lock_id,
        binding_digest=binding.binding_digest,
        policy_digest=binding.policy_digest,
        limits_digest=binding.limits_digest,
    )
    preparation = object.__new__(PreparedComputerResource)
    object.__setattr__(preparation, "_binding", binding)
    object.__setattr__(preparation, "_catalog_token", object())
    object.__setattr__(preparation, "_declaration", declaration)
    object.__setattr__(preparation, "_identity", identity)
    object.__setattr__(preparation, "_mounted_resource", mounted_resource)
    object.__setattr__(preparation, "_policy", policy)
    object.__setattr__(preparation, "_proxy", object())
    object.__setattr__(preparation, "_resource", object())
    object.__setattr__(preparation, "_state", "ready")
    return _PreparedFixture(
        preparation=preparation,
        mounted_resource=mounted_resource,
        declaration=declaration,
        binding=binding,
        policy=policy,
        limits=mounted_resource.descriptor.limits,
    )


if __name__ == "__main__":
    unittest.main()
