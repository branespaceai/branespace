"""Selected direct-resource journals with protocol-owner-validated records."""

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.governance.permissions import PermissionGrantRecord
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision


@dataclass(frozen=True, slots=True)
class OAuthResourceReadRequest:
    """Exact operation selectors, not policy or permission to use a credential."""

    connection_type_id: str
    invocation_id: str
    caller_plugin_id: str
    capability_name: str
    plugin_ids: tuple[str, ...]
    runtime_cursor: ProfilePreparationChangeCursor

    def __post_init__(self):
        values = (
            self.connection_type_id,
            self.invocation_id,
            self.caller_plugin_id,
            self.capability_name,
        )
        if (
            any(type(value) is not str or not value for value in values)
            or type(self.plugin_ids) is not tuple
            or any(type(value) is not str or not value for value in self.plugin_ids)
            or len(set(self.plugin_ids)) != len(self.plugin_ids)
            or type(self.runtime_cursor) is not ProfilePreparationChangeCursor
        ):
            raise ValueError("Resource observation selectors are invalid.")


class OAuthPermissionObservation(Protocol):
    """Opaque provider-issued grant facts with an explicitly checked lifetime."""

    @property
    def history(self) -> CoreHistoryAdmission: ...

    @property
    def permissions(self) -> tuple[PermissionGrantRecord, ...]: ...

    def require_issued(self) -> None: ...

    def require_permissions_selector(self, caller_plugin_id: str, capability_name: str) -> None: ...

    def require_runtime_cursor(self, expected: ProfilePreparationChangeCursor) -> None: ...


class OAuthResourceObservation(OAuthPermissionObservation, Protocol):
    """Detached canonical facts acquired at one fresh snapshot visibility point.

    Native sessions, transactions and callbacks are never part of this value.
    Permission facts are inputs to current host policy, not cached decisions.
    Current authorization/input/journal records retain their existing owner types;
    this port does not confer another owner's authority or expose repositories.
    """

    @property
    def history(self) -> CoreHistoryAdmission: ...

    @property
    def revision(self) -> CoreStorageRevision: ...

    @property
    def runtime_cursor(self) -> ProfilePreparationChangeCursor: ...

    @property
    def permissions(self) -> tuple[PermissionGrantRecord, ...]: ...

    @property
    def current(self) -> object: ...

    @property
    def inputs(self) -> object: ...

    @property
    def activations(self) -> tuple: ...

    @property
    def invocation(self) -> object: ...

    @property
    def connection_type_id(self) -> str: ...

    def require_issued(self) -> None: ...

    def require_permissions_selector(self, caller_plugin_id: str, capability_name: str) -> None: ...

    def require_runtime_cursor(self, expected: ProfilePreparationChangeCursor) -> None: ...

    def require_oauth_fence(self, reservation: object) -> None: ...

    def prepare_oauth_fences(self, fields: Mapping[str, object]) -> object: ...


class OAuthResourcePhaseEvidence(OAuthResourceObservation, Protocol):
    """Adapter custody for the existing callback-bearing phase and writer paths."""

    def read_permissions(self, phase: object) -> OAuthPermissionObservation: ...

    def bind_writer_permissions(
        self, *, session: object, scope: object, checkpoint: object
    ) -> AbstractContextManager[OAuthPermissionObservation]: ...


class OAuthResourceReadOwner(Protocol):
    """One logical operation; every read owns and retires a new short lease.

    The provider and first request remain exact for this owner's lifetime.
    Reuse of detached raw facts requires fresh complete dependency evidence.
    No application callback runs during acquisition, and cleanup must succeed
    before the observation escapes. The host still applies policy, deadline,
    runtime and sealed operation checks immediately before the relevant action.
    """

    def read_current(self, request: OAuthResourceReadRequest) -> OAuthResourceObservation: ...

    def execute_command(self, command: object, *, environment: object) -> object:
        """Execute an exact OAuth contract command without application callbacks.

        The selected adapter checks fresh authority and returns only after native
        commit and cleanup. The host must independently acknowledge its exact
        canonical result before exposing it or performing another effect.
        """
        ...

    def discard_retained_facts(self) -> None:
        """Drop raw backing after an owned write without advancing any authority."""
        ...

    def close(self) -> None: ...


class ExternalResourceInvocationStore(Protocol):
    """Direct journal commands participate in the selected session's writer.

    Within a host-admitted writer, commands join its exact scope and acknowledge
    only their fixed repository writes under phase_session's existing contract.
    They never commit/replace that transaction or acknowledge callback mutations.
    Their returned record is provisional until the host owner commits and obtains
    independent committed readback. Without an admitted writer, each command owns
    its transaction and committed readback. Fence validation is mandatory in both
    paths; sharing already acquired facts is an internal adapter optimization.

    All admitted storage implementations obey these semantics. The public method
    signatures require no bundled-adapter helpers or private observation arguments.
    """

    def get(self, invocation_id: str) -> object | None: ...

    def get_if_direct(self, invocation_id: str | None) -> object | None: ...

    def prepare_oauth_fences(self, operation_fields: Mapping[str, object]) -> object: ...

    def require_oauth_fence(self, reservation: object) -> None: ...

    def reserve(
        self, *, base: object, reservation: object, require_current: Callable[[], None]
    ) -> object: ...

    def mark_dispatch(
        self,
        *,
        expected: object,
        base: object,
        protected_resource_dispatch: object,
        require_current: Callable[[], None],
    ) -> object: ...

    def settle(
        self,
        *,
        expected: object,
        base: object,
        settlement: object,
        require_evidence: Callable[[], None],
    ) -> object: ...
