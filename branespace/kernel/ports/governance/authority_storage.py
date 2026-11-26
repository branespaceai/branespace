"""Coherent persistence used by permission and connection lifecycle owners."""

from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSnapshot,
    validate_plugin_settings_plugin_id,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangeCursor,
    ProfilePreparationChanges,
)
from branespace.kernel.domain.governance.identity import LocalIdentity
from branespace.kernel.domain.governance.permissions import PermissionGrantRecord, PermissionRequest
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.governance.permissions import (
    PermissionGrantStore,
    ScopedPermissionGrantCurrentReader,
    ScopedPermissionGrantSetReader,
    ScopedPermissionGrantStore,
)
from branespace.kernel.ports.substrate.connections import ConnectionCurrentReader, ConnectionStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


class AuthorityStorageError(RuntimeError):
    """The selected authority persistence session is unavailable."""


@dataclass(frozen=True, slots=True)
class RuntimeAuthorityRequest:
    """Finite raw facts nested in concrete host acquisitions, never an allow decision."""

    history: CoreHistoryAdmission
    runtime_cursors: tuple[ProfilePreparationChangeCursor, ...]
    settings_plugin_ids: tuple[str, ...]
    scoped_grants: tuple[ScopedPermissionGrant, ...]
    permission_request: PermissionRequest | None = None
    include_identity: bool = False

    def __post_init__(self):
        if (
            type(self.history) is not CoreHistoryAdmission
            or type(self.runtime_cursors) is not tuple
            or not self.runtime_cursors
            or any(
                type(value) is not ProfilePreparationChangeCursor for value in self.runtime_cursors
            )
            or type(self.settings_plugin_ids) is not tuple
            or any(type(value) is not str for value in self.settings_plugin_ids)
            or len(set(self.settings_plugin_ids)) != len(self.settings_plugin_ids)
            or type(self.scoped_grants) is not tuple
            or any(type(value) is not ScopedPermissionGrant for value in self.scoped_grants)
            or len(set(self.scoped_grants)) != len(self.scoped_grants)
            or self.permission_request is not None
            and type(self.permission_request) is not PermissionRequest
            or type(self.include_identity) is not bool
        ):
            raise ValueError("Runtime authority selectors are invalid.")
        for value in self.settings_plugin_ids:
            validate_plugin_settings_plugin_id(value)
        for value in self.scoped_grants:
            value.__post_init__()
        if self.permission_request is not None:
            self.permission_request.__post_init__()
        for cursor in self.runtime_cursors:
            if (
                (cursor.store_id, cursor.history_id)
                != (self.history.identity.store_id, self.history.history_id)
                or type(cursor.sequence) is not int
                or not 0 <= cursor.sequence < 2**63
            ):
                raise ValueError("Runtime authority cursor belongs to another history.")


@dataclass(frozen=True, slots=True)
class RuntimeScopedGrantFacts:
    selector: ScopedPermissionGrant
    record: ScopedPermissionGrantRecord | None
    event_revision: int | None


@dataclass(frozen=True, slots=True)
class RuntimeAuthorityFacts:
    """Detached owner-decoded records; policy still runs at its named boundary."""

    request: RuntimeAuthorityRequest
    runtime_changes: tuple[ProfilePreparationChanges, ...]
    settings: tuple[tuple[str, PluginSettingsSnapshot | None], ...]
    scoped_grants: tuple[RuntimeScopedGrantFacts, ...]
    permissions: tuple[PermissionGrantRecord, ...] | None
    identity: LocalIdentity | None

    @property
    def cursor(self):
        return self.runtime_changes[0].cursor


class AuthorityScopedPermissions(
    ScopedPermissionGrantStore,
    ScopedPermissionGrantCurrentReader,
    ScopedPermissionGrantSetReader,
    Protocol,
):
    def get_projection_set(
        self, *, grants: tuple[ScopedPermissionGrant, ...]
    ) -> tuple[ScopedPermissionGrantRecord | None, ...]:
        """Optional fresh set equivalent to scalar ``get`` in the caller's snapshot.

        Preserve selectors' order and duplicates, projection decoding and native
        coordinate checks. This deliberately adds no canonical-event comparison:
        consumption compares these rows with its separately captured authority.
        Missing rows remain None; malformed projections retain scalar refusal.
        """
        ...


class AuthorityConnections(ConnectionStore, ConnectionCurrentReader, Protocol):
    pass


class AuthorityStorageSession(ScopedTransactionManager, Protocol):
    grants: PermissionGrantStore
    scoped_grants: AuthorityScopedPermissions
    connections: AuthorityConnections
    events: EventAppender

    def require_participants(self, scope: TransactionScope) -> None: ...

    def read_snapshot(self) -> AbstractContextManager[None]: ...


class AuthorityStorageProvider(Protocol):
    def session(
        self, *, readonly: bool = False
    ) -> AbstractContextManager[AuthorityStorageSession]: ...
