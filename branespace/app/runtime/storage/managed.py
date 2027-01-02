"""Explicit managed-profile selection through admitted storage factories."""

import hashlib
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from uuid import uuid4

from branespace.bootstrap.home.paths import ensure_home, resolve_home
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.destination import publish_destination, read_destination
from branespace.bootstrap.storage.files import publish_binding, read_bindings
from branespace.bootstrap.storage.history import CoreHistoryBinding, read_history_binding
from branespace.bootstrap.storage.maintenance import require_settled_maintenance
from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    personal_storage_maintenance,
    require_storage_maintenance,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.infrastructure.core_storage import CoreStorageContext
from branespace.kernel.ports.infrastructure.managed_storage import (
    ManagedCoreStorageContext,
    ManagedCoreStorageFactory,
    ManagedCoreStorageServices,
)
from branespace.kernel.ports.substrate.namespace import (
    ManagedNamespace,
    ManagedStorageMaintenance,
    ManagedStorageRestoration,
)

from .selection import (
    BUNDLED_MYSQL_PROVIDER,
    BUNDLED_ORACLE_PROVIDER,
    BUNDLED_POSTGRESQL_PROVIDER,
    BUNDLED_SQLSERVER_PROVIDER,
    MANAGED_MODEL_PROFILE,
    admitted_provider,
    close_selected_storage,
    owned_storage_services,
    probe_new_storage,
)


def _managed_provider(home, provider_id):
    if provider_id == BUNDLED_MYSQL_PROVIDER:
        from branespace.data_layer.mysql.runtime.provider import compose_managed_core_storage

        return admitted_provider(
            MANAGED_MODEL_PROFILE, engine="mysql"
        ), compose_managed_core_storage
    if provider_id == BUNDLED_SQLSERVER_PROVIDER:
        from branespace.data_layer.sqlserver.runtime.provider import compose_managed_core_storage

        return admitted_provider(
            MANAGED_MODEL_PROFILE, engine="sqlserver"
        ), compose_managed_core_storage
    if provider_id == BUNDLED_ORACLE_PROVIDER:
        from branespace.data_layer.oracle.runtime.provider import compose_managed_core_storage

        return admitted_provider(
            MANAGED_MODEL_PROFILE, engine="oracle"
        ), compose_managed_core_storage
    if provider_id == BUNDLED_POSTGRESQL_PROVIDER:
        from branespace.data_layer.postgresql.runtime.provider import compose_managed_core_storage

        return admitted_provider(MANAGED_MODEL_PROFILE), compose_managed_core_storage
    from .packages import admitted_package

    descriptor, factory = admitted_package(home, provider_id)
    if descriptor.profile != MANAGED_MODEL_PROFILE or descriptor.destination_kind != "coordinates":
        raise CoreStorageUnavailable("Requested package does not provide managed Core storage.")
    return descriptor, factory


def _managed_selection(binding, home, *, current_artifact=True):
    descriptor, factory = _managed_provider(home, binding.provider_id)
    if (binding.provider_id, binding.profile, binding.contract_id, binding.destination) != (
        descriptor.provider_id,
        descriptor.profile,
        descriptor.contract_id,
        descriptor.destination,
    ) or binding.destination_digest is None:
        raise CoreStorageUnavailable(
            "Selected storage is not admitted for the managed model profile."
        )
    if current_artifact and binding.artifact_digest != descriptor.artifact_digest:
        raise CoreStorageUnavailable(
            "Managed storage artifact changed; explicitly drain and run managed-service maintain."
        )
    return descriptor, factory


def _compose(home, binding, vault):
    _, factory = _managed_selection(binding, home, current_artifact=False)
    destination = read_destination(home, binding.destination_digest)
    resolver = (
        vault if isinstance(vault, BootCredentialResolver) else BootCredentialResolver(home, vault)
    )
    resolver.require_home(home)
    selected = SelectedManagedCoreStorage(
        home,
        binding,
        CoreStorageContext(binding.admitted_revision, destination, resolver),
        factory,
        read_history_binding(home, binding.identity),
    )
    return selected


def compose_managed_setup(home, binding, destination, vault=None) -> ManagedCoreStorageServices:
    """Validate/probe the same factory before an initialization binding exists."""
    _, factory = _managed_selection(binding, home)
    if type(destination) is not bytes or (
        hashlib.sha256(destination).hexdigest() != binding.destination_digest
    ):
        raise CoreStorageUnavailable("Managed setup destination differs from its exact intent.")
    # Setup composition may supply an exact, transient probe-only resolver.
    # Ordinary managed runtime composition continues to enforce durable custody.
    resolver = BootCredentialResolver(home, None) if vault is None else vault
    resolver.require_home(home)
    return factory(ManagedCoreStorageContext(binding.admitted_revision, destination, resolver))


@dataclass(frozen=True, slots=True)
class SelectedManagedCoreStorage:
    home: Path
    binding: CoreStorageBinding
    _context: CoreStorageContext = field(repr=False, compare=False)
    _factory: ManagedCoreStorageFactory = field(repr=False, compare=False)
    history_binding: CoreHistoryBinding | None = None
    _retained_services: ManagedCoreStorageServices = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        services = self._factory(
            ManagedCoreStorageContext(
                self._context.revision,
                self._context.destination,
                self._context.credentials,
                history=None if self.history_binding is None else self.history_binding.admission,
            )
        )
        if type(services) is not ManagedCoreStorageServices:
            raise CoreStorageUnavailable("Managed storage factory contract is unavailable.")
        object.__setattr__(self, "_retained_services", services)

    def close(self) -> None:
        self._retained_services.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        close_selected_storage(self, error=error)

    def with_history(self, binding):
        """Retire a settled prior owner before constructing the exact replacement pin."""
        self.close()
        return replace(self, history_binding=binding)

    @property
    def identity(self):
        return self.binding.identity

    def _services(self) -> ManagedCoreStorageServices:
        return self._retained_services

    def _storage(self, *, operator):
        services = self._services()
        native = services.operator if operator else services.runtime
        if self.history_binding is None:
            return native
        from .managed_history import HistoryBoundStorage

        return HistoryBoundStorage(self.history_binding, native)

    def runtime_storage(self):
        return self._storage(operator=False)

    def operator_storage(self):
        return self._storage(operator=True)

    def maintenance_storage(self) -> ManagedStorageMaintenance:
        native = self._services().maintenance
        if self.history_binding is None:
            return native
        from .managed_history import HistoryBoundMaintenance

        return HistoryBoundMaintenance(self.history_binding, native)

    def operator_namespace(self) -> ManagedNamespace:
        native = self._services().namespace
        if self.history_binding is None:
            return native
        from .managed_history import HistoryBoundNamespace

        return HistoryBoundNamespace(self.history_binding, native)

    def restoration_storage(self) -> ManagedStorageRestoration:
        """Restore owner alone consumes this under independent exclusive anchor custody."""
        return self._services().restoration


def select_managed_core_storage(home: Path, *, vault) -> SelectedManagedCoreStorage:
    """Read-only startup; credential resolution follows exact profile/destination validation."""
    home = resolve_home(home)
    _, binding = read_bindings(home)
    if binding is None:
        raise CoreStorageUnavailable("Managed Core initialization requires explicit settlement.")
    _managed_selection(binding, home)
    require_settled_maintenance(home, binding)
    selected = _compose(home, binding, vault)
    try:
        with selected.runtime_storage().session(readonly=True):
            pass
    except BaseException as error:
        close_selected_storage(selected, error=error)
        raise
    return selected


def initialize_managed_core(
    home: Path, *, destination: bytes, vault, provider_id: str | None = None
) -> SelectedManagedCoreStorage:
    """Explicit operator setup only; normal selection never runs schema or grants."""
    home = ensure_home(home)
    with personal_storage_maintenance(home) as custody:
        return initialize_managed_core_under_maintenance(
            home, custody=custody, destination=destination, vault=vault, provider_id=provider_id
        )


def initialize_managed_core_under_maintenance(
    home: Path,
    *,
    custody: StorageMaintenanceCustody,
    destination: bytes,
    vault,
    provider_id: str | None = None,
    expected_binding: CoreStorageBinding | None = None,
) -> SelectedManagedCoreStorage:
    """Retain the native setup owner's exclusion through initialization/publication."""
    require_storage_maintenance(custody, home)

    if type(destination) is not bytes:
        raise CoreStorageUnavailable("Managed destination requires canonical coordinates.")
    if expected_binding is None:
        from branespace.bootstrap.storage.credential_intents import read_setup_custody

        active = read_setup_custody(home).active
        if active is not None and active.state != "published":
            raise CoreStorageUnavailable(
                "Native setup requires explicit reconciliation of its saved intent."
            )
    staged, current = read_bindings(home, initializing=True)
    retained = current or staged
    if provider_id is not None:
        requested = provider_id
    elif expected_binding is not None:
        requested = expected_binding.provider_id
    elif retained is not None:
        requested = retained.provider_id
    else:
        requested = BUNDLED_POSTGRESQL_PROVIDER
    descriptor, _ = _managed_provider(home, requested)
    if retained is not None and retained.provider_id != requested:
        raise CoreStorageUnavailable("Managed initialization cannot change the selected provider.")
    digest = hashlib.sha256(destination).hexdigest()
    if expected_binding is not None:
        _managed_selection(expected_binding, home)
        if (
            expected_binding.selection_revision != 1
            or expected_binding.provider_id != requested
            or (staged is not None and staged != expected_binding)
            or expected_binding.destination_digest != digest
        ):
            raise CoreStorageUnavailable("Managed initialization differs from its setup intent.")
    if current is not None:
        selected = select_managed_core_storage(home, vault=vault)
        if selected.binding.destination_digest != digest:
            selected.close()
            raise CoreStorageUnavailable("Managed destination differs from its binding.")
        return selected
    binding = (
        staged
        or expected_binding
        or CoreStorageBinding(
            provider_id=descriptor.provider_id,
            profile=descriptor.profile,
            contract_id=descriptor.contract_id,
            artifact_digest=descriptor.artifact_digest,
            initial_artifact_digest=descriptor.artifact_digest,
            destination=descriptor.destination,
            destination_digest=digest,
            store_id=str(uuid4()),
            history_id=str(uuid4()),
            initialization_id=str(uuid4()),
        )
    )
    _managed_selection(binding, home)
    if binding.destination_digest != digest:
        raise CoreStorageUnavailable("Managed destination differs from the staged intent.")
    # Validate through the admitted adapter before persisting target coordinates
    # or initialization intent. Constructing a factory does not read credentials.
    credentials = (
        vault if isinstance(vault, BootCredentialResolver) else BootCredentialResolver(home, vault)
    )
    with owned_storage_services(
        compose_managed_setup(home, binding, destination, credentials)
    ) as services:
        if staged is None and expected_binding is None:
            probe_new_storage(services)
    if publish_destination(home, destination) != digest:
        raise CoreStorageUnavailable("Managed destination changed during publication.")
    if staged is None:
        staged = publish_binding(home, binding)
    selected = _compose(home, staged, vault)
    try:
        bootstrap = selected._services().bootstrap
        bootstrap.initialize(staged.identity)
        bootstrap.require_ready(staged.identity)
        namespace = selected.operator_namespace()
        namespace.provision()
        namespace.provision_runtime_access()
        with selected.runtime_storage().session(readonly=True):
            pass
    finally:
        close_selected_storage(selected, error=sys.exception())
    if publish_binding(home, staged, current=True) != staged:
        raise CoreStorageUnavailable("Managed Core binding changed during publication.")
    return select_managed_core_storage(home, vault=vault)
