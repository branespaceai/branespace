from __future__ import annotations

from typing import Any, NoReturn, final

from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    PreparedComputerResource,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
    parse_computer_execution_binding,
    revalidate_computer_execution_binding_against_mounted_resource,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    parse_computer_execution_direct_policy,
    parse_computer_execution_limits,
    revalidate_computer_execution_direct_policy,
    revalidate_computer_execution_limits,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceDescriptorDeclaration,
    parse_computer_resource_descriptor_declaration,
    revalidate_computer_resource_descriptor_declaration,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceMountedSeal,
)
from branespace.kernel.domain.computer.resources.resource_sealing import (
    revalidate_mounted_computer_resource,
)

__all__ = (
    "COMPUTER_RESOURCE_PREPARATION_INVALID_REASON",
    "ComputerResourcePreparationSnapshot",
    "ComputerResourcePreparationValidationError",
    "snapshot_prepared_computer_resource",
)


COMPUTER_RESOURCE_PREPARATION_INVALID_REASON = "computer resource preparation is invalid."


@final
class ComputerResourcePreparationValidationError(ValueError):
    """Fixed, content-free failure for an incoherent prepared resource."""

    def __init__(self) -> None:
        super().__init__(COMPUTER_RESOURCE_PREPARATION_INVALID_REASON)


@final
class ComputerResourcePreparationSnapshot:
    """Immutable private values copied from one coherent prepared resource."""

    __slots__ = ("_binding", "_limits", "_policy")

    def __init__(self) -> None:
        raise TypeError("computer resource preparation snapshots must be host-created.")

    @property
    def binding(self) -> ComputerExecutionBinding:
        return self._binding

    @property
    def policy(self) -> ComputerExecutionDirectPolicy:
        return self._policy

    @property
    def limits(self) -> ComputerExecutionLimits:
        return self._limits

    @property
    def resource_reference(self) -> str:
        return self._binding.resource_reference

    @property
    def physical_resource_lock_id(self) -> str:
        return self._binding.physical_resource_lock_id

    def __repr__(self) -> str:
        return "<computer resource preparation snapshot redacted>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("computer resource preparation snapshots are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("computer resource preparation snapshots are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("computer resource preparation snapshots are process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("computer resource preparation snapshots are process-local.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("computer resource preparation snapshots are process-local.")


def snapshot_prepared_computer_resource(
    preparation: object,
) -> ComputerResourcePreparationSnapshot:
    """Copy and cross-check the metadata-only values of one exact preparation."""

    try:
        if type(preparation) is not PreparedComputerResource:
            raise ComputerResourcePreparationValidationError

        mounted_resource = object.__getattribute__(preparation, "_mounted_resource")
        declaration = object.__getattribute__(preparation, "_declaration")
        binding = object.__getattribute__(preparation, "_binding")
        policy = object.__getattribute__(preparation, "_policy")
        if (
            type(mounted_resource) is not ComputerResourceMountedSeal
            or type(declaration) is not ComputerResourceDescriptorDeclaration
            or type(binding) is not ComputerExecutionBinding
            or type(policy) is not ComputerExecutionDirectPolicy
        ):
            raise ComputerResourcePreparationValidationError

        declaration_snapshot = parse_computer_resource_descriptor_declaration(declaration.payload)
        revalidate_computer_resource_descriptor_declaration(declaration_snapshot)
        revalidate_mounted_computer_resource(
            mounted_resource,
            declaration=declaration_snapshot,
        )

        binding_snapshot = parse_computer_execution_binding(binding.payload)
        revalidate_computer_execution_binding_against_mounted_resource(
            binding_snapshot,
            mounted_resource=mounted_resource,
            declaration=declaration_snapshot,
        )

        policy_snapshot = parse_computer_execution_direct_policy(policy.payload)
        revalidate_computer_execution_direct_policy(policy_snapshot)

        mounted_limits = mounted_resource.descriptor.limits
        limits_snapshot = parse_computer_execution_limits(
            mounted_limits.payload,
            platform_family=binding_snapshot.platform_family,
        )
        revalidate_computer_execution_limits(
            limits_snapshot,
            platform_family=binding_snapshot.platform_family,
        )

        limits_digest = limits_snapshot.digest
        policy_digest = policy_snapshot.digest
        if (
            preparation.resource_reference != binding_snapshot.resource_reference
            or preparation.physical_resource_lock_id != binding_snapshot.physical_resource_lock_id
            or declaration_snapshot.limits != limits_snapshot
            or mounted_limits != limits_snapshot
            or policy_snapshot.limits_digest != limits_digest
            or binding_snapshot.limits_digest != limits_digest
            or binding_snapshot.policy_digest != policy_digest
        ):
            raise ComputerResourcePreparationValidationError

        # Require the source graph to remain equal to the exact copies through
        # the complete capture. The returned value retains none of this graph.
        if (
            object.__getattribute__(preparation, "_mounted_resource") is not mounted_resource
            or object.__getattribute__(preparation, "_declaration") is not declaration
            or object.__getattribute__(preparation, "_binding") is not binding
            or object.__getattribute__(preparation, "_policy") is not policy
            or declaration != declaration_snapshot
            or binding != binding_snapshot
            or policy != policy_snapshot
        ):
            raise ComputerResourcePreparationValidationError
        revalidate_mounted_computer_resource(
            mounted_resource,
            declaration=declaration_snapshot,
        )
        revalidate_computer_execution_binding_against_mounted_resource(
            binding_snapshot,
            mounted_resource=mounted_resource,
            declaration=declaration_snapshot,
        )

        return _new_snapshot(
            binding=binding_snapshot,
            policy=policy_snapshot,
            limits=limits_snapshot,
        )
    except ComputerResourcePreparationValidationError:
        raise
    except Exception:
        raise ComputerResourcePreparationValidationError from None


def _new_snapshot(
    *,
    binding: ComputerExecutionBinding,
    policy: ComputerExecutionDirectPolicy,
    limits: ComputerExecutionLimits,
) -> ComputerResourcePreparationSnapshot:
    snapshot = object.__new__(ComputerResourcePreparationSnapshot)
    object.__setattr__(snapshot, "_binding", binding)
    object.__setattr__(snapshot, "_policy", policy)
    object.__setattr__(snapshot, "_limits", limits)
    return snapshot
