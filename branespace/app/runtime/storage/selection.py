"""Admit a complete startup profile, never infer eligibility from a driver proof."""

import hashlib
import logging
import sys
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import lru_cache, partial
from inspect import getattr_static
from pathlib import Path
from types import FunctionType, MemberDescriptorType
from uuid import uuid4

from branespace.bootstrap.home.paths import EMPTY_HOME_REQUIRED, ensure_home, resolve_home
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.destination import publish_destination, read_destination
from branespace.bootstrap.storage.files import publish_binding, read_bindings
from branespace.bootstrap.storage.history import read_history_binding
from branespace.bootstrap.storage.maintenance import (
    capture_settled_binding,
    require_settled_maintenance,
)
from branespace.bootstrap.storage.runtime import (
    StorageMaintenanceCustody,
    personal_storage_runtime,
    require_storage_maintenance,
)
from branespace.data_layer.common.native_files import resources
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ToolReadbackPhase,
)
from branespace.kernel.ports.extensions.configuration import PluginConfigurationProvider
from branespace.kernel.ports.extensions.record_fields import RecordSchemaMaintenance
from branespace.kernel.ports.governance.browser_bindings import LocalShellBrowserBindingStore
from branespace.kernel.ports.infrastructure.core_storage import (
    CORE_STORAGE_CONTRACT,
    CoreStorageContext,
    CoreStorageFactory,
    CoreStorageServices,
    StorageSetupNativeIndexFact,
    StorageSetupProbeFailure,
)
from branespace.kernel.ports.memory.native_vector_layouts import MemoryNativeVectorLayoutProvisioner
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutProvisioner
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.kernel.ports.substrate.storage import CoreStorageBootstrap

from .providers import CoreStorageOperationResult, StorageProviderEligibility

BUNDLED_SQLITE_PROVIDER = "branespace.storage.sqlite.bundled"
FULL_CORE_PROFILE = "personal-core.v1"
MANAGED_MODEL_PROFILE = "managed-core.model-only.v1"
BUNDLED_POSTGRESQL_PROVIDER = "branespace.storage.postgresql.bundled"
BUNDLED_ORACLE_PROVIDER = "branespace.storage.oracle.bundled"
BUNDLED_MYSQL_PROVIDER = "branespace.storage.mysql.bundled"
BUNDLED_SQLSERVER_PROVIDER = "branespace.storage.sqlserver.bundled"


@dataclass(frozen=True, slots=True)
class _AdmittedProvider:
    eligibility: StorageProviderEligibility
    factory: CoreStorageFactory

    def compose(self, home, binding, vault, *, destination_bytes=None):
        if binding.destination_digest is None:
            destination = home / binding.destination
        elif destination_bytes is not None:
            destination = destination_bytes
        else:
            destination = read_destination(home, binding.destination_digest)
        credentials = BootCredentialResolver(home, None) if vault is None else vault
        credentials.require_home(home)
        from .personal_history import bind_personal_history

        history = read_history_binding(home, binding.identity)
        services = self.factory(
            CoreStorageContext(
                binding.admitted_revision,
                destination,
                credentials,
                history=None if history is None else history.admission,
            )
        )
        try:
            return bind_personal_history(services, history)
        except BaseException as error:
            close_selected_storage(services, error=error)
            raise


def _binding_descriptor(
    binding: CoreStorageBinding, home: Path, *, fresh: bool = False
) -> StorageProviderEligibility:
    engines = {
        BUNDLED_SQLITE_PROVIDER: "sqlite",
        BUNDLED_POSTGRESQL_PROVIDER: "postgresql",
        BUNDLED_ORACLE_PROVIDER: "oracle",
        BUNDLED_MYSQL_PROVIDER: "mysql",
        BUNDLED_SQLSERVER_PROVIDER: "sqlserver",
    }
    engine = engines.get(binding.provider_id)
    if binding.profile != FULL_CORE_PROFILE:
        raise CoreStorageUnavailable(
            "Selected storage provider is not admitted for this Core profile."
        )
    if engine is None:
        from .packages import admitted_package

        descriptor, _ = admitted_package(home, binding.provider_id, fresh=fresh)
    else:
        descriptor = admitted_provider(engine=engine, fresh=fresh)
    if (binding.provider_id, binding.profile, binding.contract_id, binding.destination) != (
        descriptor.provider_id,
        descriptor.profile,
        descriptor.contract_id,
        descriptor.destination,
    ):
        raise CoreStorageUnavailable(
            "Selected storage provider is not admitted for this Core profile."
        )
    if (descriptor.destination_kind == "local-path") != (binding.destination_digest is None):
        raise CoreStorageUnavailable("Selected Core destination binding is invalid.")
    return descriptor


def _selected_provider(
    binding: CoreStorageBinding, home: Path, *, fresh: bool = False
) -> _AdmittedProvider:
    # Deliberate host allow-list: a binding never supplies a module/import path.
    descriptor = _binding_descriptor(binding, home, fresh=fresh)
    if binding.artifact_digest != descriptor.artifact_digest:
        raise CoreStorageUnavailable(
            "Selected storage artifact changed; stop Core and run branespace storage-maintain "
            "for this home to admit the new artifact explicitly."
        )
    if descriptor.provider_id not in (
        BUNDLED_SQLITE_PROVIDER,
        BUNDLED_POSTGRESQL_PROVIDER,
        BUNDLED_ORACLE_PROVIDER,
        BUNDLED_MYSQL_PROVIDER,
        BUNDLED_SQLSERVER_PROVIDER,
    ):
        from .packages import admitted_package

        admitted, factory = admitted_package(home, descriptor.provider_id, fresh=fresh)
        if admitted != descriptor:
            raise CoreStorageUnavailable("Storage package admission changed during selection.")
        return _AdmittedProvider(descriptor, factory)
    if descriptor.provider_id == BUNDLED_SQLITE_PROVIDER:
        from branespace.data_layer.sqlite.runtime.provider import compose_core_storage

        return _AdmittedProvider(descriptor, compose_core_storage)
    if descriptor.provider_id == BUNDLED_ORACLE_PROVIDER:
        from branespace.data_layer.oracle.runtime.provider import compose_core_storage

        return _AdmittedProvider(descriptor, compose_core_storage)
    if descriptor.provider_id == BUNDLED_MYSQL_PROVIDER:
        from branespace.data_layer.mysql.runtime.provider import compose_core_storage

        return _AdmittedProvider(descriptor, compose_core_storage)
    if descriptor.provider_id == BUNDLED_SQLSERVER_PROVIDER:
        from branespace.data_layer.sqlserver.runtime.provider import compose_core_storage

        return _AdmittedProvider(descriptor, compose_core_storage)
    from branespace.data_layer.postgresql.runtime.provider import compose_core_storage

    return _AdmittedProvider(descriptor, compose_core_storage)


def _artifact_digest(root) -> str:
    """Hash admitted package resources identically from a source tree or wheel.

    The bundled provider imports host kernel/plugin contracts. Include the whole
    Core Python/resource package, not merely its driver entrypoint. Package paths
    and bytes count; filesystem roots, pycache and build outputs do not.
    """
    digest = hashlib.sha256()

    def visit(directory, prefix=""):
        for item in sorted(directory.iterdir(), key=lambda entry: entry.name):
            if item.name in {"__pycache__", ".git", "dist", "build"}:
                continue
            if isinstance(item, Path) and item.is_symlink():
                raise CoreStorageUnavailable("Bundled storage artifact contains an indirect path.")
            relative = prefix + item.name
            if item.is_dir():
                visit(item, relative + "/")
            elif not item.is_file():
                raise CoreStorageUnavailable("Bundled storage artifact entry is unavailable.")
            elif item.name.endswith((".py", ".sql", ".json")):
                name, content = relative.encode(), item.read_bytes()
                digest.update(len(name).to_bytes(8))
                digest.update(name)
                digest.update(len(content).to_bytes(8))
                digest.update(content)

    visit(root)
    return digest.hexdigest()


def _bundled_artifact_digest() -> str:
    return _artifact_digest(resources.files("branespace"))


# Every bundled engine and profile ships in the same Core package.
_process_bundled_artifact_digest = lru_cache(maxsize=1)(_bundled_artifact_digest)


def admitted_provider(
    profile: str = FULL_CORE_PROFILE, *, engine: str | None = None, fresh: bool = False
) -> StorageProviderEligibility:
    if engine is None:
        engine = "postgresql" if profile == MANAGED_MODEL_PROFILE else "sqlite"
    remote = {
        "postgresql": BUNDLED_POSTGRESQL_PROVIDER,
        "oracle": BUNDLED_ORACLE_PROVIDER,
        "mysql": BUNDLED_MYSQL_PROVIDER,
        "sqlserver": BUNDLED_SQLSERVER_PROVIDER,
    }
    if engine == "sqlite" and profile == FULL_CORE_PROFILE:
        from branespace.data_layer.sqlite.database.manager import DEFAULT_DB_FILENAME

        provider_id = BUNDLED_SQLITE_PROVIDER
        destination = f"data/{DEFAULT_DB_FILENAME}"
        destination_kind = "local-path"
    elif engine in remote and profile in (FULL_CORE_PROFILE, MANAGED_MODEL_PROFILE):
        from branespace.bootstrap.storage.destination import DESTINATION_REFERENCE

        provider_id = remote[engine]
        destination = DESTINATION_REFERENCE
        destination_kind = "coordinates"
    else:
        raise CoreStorageUnavailable("Requested Core storage profile is not admitted.")

    return StorageProviderEligibility(
        provider_id,
        engine,
        profile,
        CORE_STORAGE_CONTRACT,
        _bundled_artifact_digest() if fresh else _process_bundled_artifact_digest(),
        destination,
        destination_kind,
    )


# Keep the existing process-admission invalidation used by update and recovery checks.
admitted_provider.cache_clear = _process_bundled_artifact_digest.cache_clear


@dataclass(frozen=True, slots=True)
class SelectedCoreStorage:
    home: Path
    binding: CoreStorageBinding
    bootstrap: CoreStorageBootstrap
    _services: CoreStorageServices
    engine: str

    def close(self) -> None:
        """Close the selected owner after its consumers settle, even after withdrawal."""
        self._services.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        close_selected_storage(self, error=error)

    def native_statistics_repository(self) -> NativeStatsRepository:
        return self._services.statistics

    def browser_binding_storage(self) -> LocalShellBrowserBindingStore:
        return self._services.browser_bindings

    def record_schema_maintenance(self) -> RecordSchemaMaintenance | None:
        """Captured operator-only schema port; construction performs no effects."""
        return self._services.record_schemas

    def native_vector_layouts(self) -> NativeVectorLayoutProvisioner | None:
        """Captured operator port; never rediscover a destination or open storage."""
        return self._services.native_vector_layouts

    def memory_native_vector_layouts(self) -> MemoryNativeVectorLayoutProvisioner | None:
        """Captured Memory maintenance port; no selection or database side effects."""
        return self._services.memory_native_vector_layouts

    def conversation_storage(self) -> ConversationStorageProvider:
        return self._services.conversations

    def deferred_trace_storage(self):
        """Capture an exact storage scope for an explicitly requested later trace."""
        return partial(_open_deferred_trace_storage, self.home, self.binding)

    def plugin_configuration_storage(self) -> PluginConfigurationProvider:
        return self._services.configuration


def close_selected_storage(owner, *, error=None):
    """Preserve a primary outcome while making unsuccessful resource cleanup visible."""
    try:
        owner.close()
    except BaseException:
        if error is None:
            raise
        error.add_note("Selected storage cleanup could not be confirmed.")


def report_storage_cleanup_failure():
    """Report unsuccessful post-acknowledgement cleanup without native details."""
    with suppress(Exception):
        logging.getLogger(__name__).warning("Selected storage cleanup could not be confirmed.")


@contextmanager
def selected_storage_scope(home, selected_storage=None):
    """Borrow an injected selection or own a standalone consumer's full lifetime."""
    if selected_storage is not None:
        yield selected_storage
        return
    with select_core_storage(home) as selected:
        yield selected


def selected_core_binding(home, *, vault=None):
    """Return inert binding facts only after full readiness and owned closure."""
    with select_core_storage(home, vault=vault) as selected:
        return selected.binding


@contextmanager
def owned_storage_services(services):
    """Bound an already composed owned service bundle and preserve a primary error."""
    try:
        yield services
    finally:
        close_selected_storage(services, error=sys.exception())


@contextmanager
def conversation_storage_scope(home, storage_provider=None, *, preserve_result=None):
    """Borrow an injected facet or own one standalone operation's exact selection."""
    if storage_provider is not None:
        yield storage_provider
        return
    selected = select_core_storage(home)
    with _owned_conversation_storage(selected, preserve_result) as provider:
        yield provider


@contextmanager
def _open_deferred_trace_storage(home, binding, requested_home):
    if requested_home != home:
        raise CoreStorageUnavailable("The invocation belongs to a different home.")
    selected = select_core_storage(home, expected_binding=binding)
    # A normal exit means the trace consumer already has its terminal result.
    with _owned_conversation_storage(selected, lambda: True) as provider:
        yield provider


@contextmanager
def _owned_conversation_storage(selected, preserve_result):
    try:
        yield selected.conversation_storage()
    except BaseException as error:
        close_selected_storage(selected, error=error)
        raise
    try:
        selected.close()
    except Exception:
        # The caller supplies actual transaction/readback acknowledgement.
        # A body failure (including an uncertain transaction) never reaches it.
        if preserve_result is None or not preserve_result():
            raise
        report_storage_cleanup_failure()


def select_core_storage(
    home: Path,
    *,
    vault: BootCredentialResolver | None = None,
    expected_binding: CoreStorageBinding | None = None,
) -> SelectedCoreStorage:
    home = resolve_home(home)
    services = None
    try:
        _, current = read_bindings(home)
        if current is None:
            raise CoreStorageUnavailable(
                "Core storage initialization is incomplete; run branespace init for this home."
            )
        if expected_binding is not None and current != expected_binding:
            raise CoreStorageUnavailable("The selected storage binding has changed.")
        provider = _selected_provider(current, home)
        require_settled_maintenance(home, current)
        services = provider.compose(home, current, vault)
        services.bootstrap.require_ready(current.identity)
        services.require_revision()
        return SelectedCoreStorage(
            home, current, services.bootstrap, services, provider.eligibility.engine
        )
    except BaseException as error:
        if services is not None:
            close_selected_storage(services, error=error)
        if isinstance(error, CoreStorageUnavailable) or not isinstance(error, Exception):
            raise
        raise CoreStorageUnavailable(
            "Selected Core storage is unavailable; recovery is required."
        ) from error


@contextmanager
def capture_native_statistics_repository(home: Path):
    """Pin optional reporting before an effect without opening its database.

    This captures a configured destination, not storage readiness. The adapter
    must validate the exact canonical identity and admission inside each later
    operation, so optional recording never follows a replacement selection.
    """
    home = resolve_home(home)
    current = capture_settled_binding(home)
    provider = _selected_provider(current, home)
    services = provider.compose(home, current, None)
    try:
        yield services.statistics
    finally:
        close_selected_storage(services, error=sys.exception())


def probe_new_storage(services):
    """Admit only closed, content-free facts from a read-only setup probe."""
    try:
        result = services.probe_initialization()
        if result is None:
            return None
        if type(result) is StorageSetupNativeIndexFact:
            result.__post_init__()
            return result
    except StorageSetupProbeFailure as failure:
        if type(failure) is StorageSetupProbeFailure:
            # Reconstruct the allowlisted diagnostic. Never propagate native text.
            raise StorageSetupProbeFailure(getattr(failure, "code", None)) from None
    except Exception:
        pass
    raise CoreStorageUnavailable("Database prerequisites could not be confirmed.")


def initialize_selected_core(
    home: Path,
    *,
    engine: str | None = None,
    destination: Path | None = None,
    provider_id: str | None = None,
    require_empty_home: bool = False,
) -> CoreStorageOperationResult:
    """Select once for a fresh home or settle its exact retained initialization."""
    try:
        home = resolve_home(home)
        config = home / "config"
        staged, current = (
            read_bindings(home, initializing=True)
            if config.exists() or config.is_symlink()
            else (None, None)
        )
        retained = current or staged
        if retained is not None:
            descriptor = _binding_descriptor(retained, home)
            if engine is not None and engine != descriptor.engine:
                raise CoreStorageUnavailable(
                    "An initialized home cannot select another storage engine."
                )
            if provider_id is not None and provider_id != descriptor.provider_id:
                raise CoreStorageUnavailable("An initialized home cannot select another provider.")
        elif provider_id is not None:
            from .packages import admitted_package

            descriptor, _ = admitted_package(home, provider_id)
            if engine is not None and descriptor.engine != engine:
                raise CoreStorageUnavailable(
                    "Storage provider does not implement the requested engine."
                )
        else:
            descriptor = admitted_provider(engine=engine)
        contents = None
        if descriptor.destination_kind == "coordinates":
            if destination is not None:
                from .destination_input import load_destination_bytes

                contents = load_destination_bytes(destination)
            elif retained is not None:
                contents = read_destination(home, retained.destination_digest)
            else:
                raise CoreStorageUnavailable(
                    "Selected storage initialization requires a private destination file."
                )
        elif destination is not None:
            raise CoreStorageUnavailable(
                "Selected local storage does not accept remote destination coordinates."
            )
        try:
            home = ensure_home(home, require_empty=require_empty_home)
        except FileExistsError:
            if require_empty_home:
                raise CoreStorageUnavailable(EMPTY_HOME_REQUIRED) from None
            raise
        with personal_storage_runtime(home):
            return _initialize_admitted_core(home, descriptor, destination=contents)
    except CoreStorageUnavailable:
        raise
    except Exception as exc:
        raise CoreStorageUnavailable(
            "Core storage initialization is unsettled; inspect the staged intent before retrying."
        ) from exc


def _initialize_admitted_core(
    home: Path,
    descriptor: StorageProviderEligibility,
    *,
    expected_binding: CoreStorageBinding | None = None,
    destination: bytes | None = None,
    vault: BootCredentialResolver | None = None,
) -> CoreStorageOperationResult:
    if expected_binding is None:
        from branespace.bootstrap.storage.credential_intents import read_setup_custody

        active = read_setup_custody(home).active
        if active is not None and active.state != "published":
            raise CoreStorageUnavailable(
                "Native setup requires explicit reconciliation of its saved intent."
            )
    staged, current = read_bindings(home, initializing=True)
    retained = current or staged
    if retained is not None and _binding_descriptor(retained, home) != descriptor:
        raise CoreStorageUnavailable(
            "Core storage selection differs from the requested initialization."
        )
    if expected_binding is not None:
        _selected_provider(expected_binding, home)
        destination_digest = (
            None if destination is None else hashlib.sha256(destination).hexdigest()
        )
        if destination_digest != expected_binding.destination_digest:
            raise CoreStorageUnavailable("Core destination differs from its exact setup intent.")
        if (
            expected_binding.selection_revision != 1
            or (staged is not None and staged != expected_binding)
            or (current is not None and current != expected_binding)
        ):
            raise CoreStorageUnavailable("Core initialization differs from its setup intent.")
    if current is not None:
        if (
            destination is not None
            and read_destination(home, current.destination_digest) != destination
        ):
            raise CoreStorageUnavailable("Core destination differs from its admitted binding.")
        with select_core_storage(home, vault=vault) as selected:
            return CoreStorageOperationResult(descriptor.engine, selected._services.location, 0)
    if (
        destination is None
        and staged is None
        and (
            (home / descriptor.destination).exists() or (home / descriptor.destination).is_symlink()
        )
    ):
        staged, current = read_bindings(home)
        if staged is None:
            raise CoreStorageUnavailable(
                "Existing data has no Core storage binding; refusing adoption."
            )
    digest = None if destination is None else hashlib.sha256(destination).hexdigest()
    if staged is None:
        candidate = expected_binding or CoreStorageBinding(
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
        # A factory validates its own closed non-secret destination schema before
        # the host persists coordinates. Composition cannot open a DB or read credentials.
        with owned_storage_services(
            _selected_provider(candidate, home).compose(
                home, candidate, vault, destination_bytes=destination
            )
        ) as services:
            # Fresh headless setup has no preceding interactive probe. Never
            # require an empty target when settling a retained initialization.
            if expected_binding is None and destination is not None:
                probe_new_storage(services)
        if destination is not None:
            publish_destination(home, destination)
        staged = publish_binding(home, candidate)
    if _binding_descriptor(staged, home) != descriptor or staged.destination_digest != digest:
        raise CoreStorageUnavailable("Core selection differs from its staged initialization.")
    provider = _selected_provider(staged, home)
    services = provider.compose(home, staged, vault)
    try:
        applied = services.bootstrap.initialize(staged.identity)
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )

        with services.conversations.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        services.bootstrap.require_ready(staged.identity)
        services.require_revision()
        location = services.location
    finally:
        close_selected_storage(services, error=sys.exception())
    if publish_binding(home, staged, current=True) != staged:
        raise CoreStorageUnavailable("Core storage selection changed during initialization.")
    if capture_settled_binding(home) != staged:
        raise CoreStorageUnavailable("Core initialization publication did not settle.")
    return CoreStorageOperationResult(descriptor.engine, location, applied)


def initialize_selected_core_under_maintenance(
    home: Path,
    *,
    custody: StorageMaintenanceCustody,
    expected_binding: CoreStorageBinding,
    destination: bytes | None = None,
    vault: BootCredentialResolver | None = None,
) -> CoreStorageOperationResult:
    """Use the same initializer while a native setup owner retains exclusion."""
    require_storage_maintenance(custody, home)
    try:
        return _initialize_admitted_core(
            home,
            _binding_descriptor(expected_binding, home),
            expected_binding=expected_binding,
            destination=destination,
            vault=vault,
        )
    except CoreStorageUnavailable:
        raise
    except Exception as exc:
        raise CoreStorageUnavailable("Core initialization requires exact setup recovery.") from exc


_PROVIDER_LOCATIONS = tuple(
    "branespace.data_layer." + engine + location
    for engine, location in (
        ("sqlite", ".agents.conversation_turns.provider"),
        *(
            (engine, ".agents.composition.provider")
            for engine in ("postgresql", "mysql", "oracle", "sqlserver")
        ),
    )
)


def initial_preparation_provider_original(provider):
    """Compare loaded original identities; never infer trust from a class name."""
    # Provider construction already loaded its module. Inspect only these fixed
    # pins; do not import another engine or a caller-selected module.
    for path in _PROVIDER_LOCATIONS:
        module = sys.modules.get(path)
        pin = None if module is None else vars(module).get("_INITIAL_PREPARATION_PROVIDER")
        if pin is None or type(provider) is not pin[0]:
            continue
        cls, methods = pin
        lookup = next(
            vars(base)["__getattribute__"]
            for base in cls.__mro__
            if "__getattribute__" in vars(base)
        )
        if (
            lookup is not object.__getattribute__
            or any("__getattr__" in vars(base) for base in cls.__mro__)
            or any(vars(cls).get(name) is not value for name, value in methods)
        ):
            return False
        for name, descriptor in methods:
            if type(descriptor) not in (FunctionType, staticmethod, classmethod):
                continue
            read = object.__getattribute__(provider, name)
            original = descriptor if type(descriptor) is FunctionType else descriptor.__func__
            if (
                getattr(read, "__func__", read) is not original
                or type(descriptor) is FunctionType
                and getattr(read, "__self__", None) is not provider
                or type(descriptor) is classmethod
                and getattr(read, "__self__", None) is not cls
            ):
                return False
        return True
    return False


def _native_phase_owner(owner):
    from branespace.data_layer.common.transactions.phase import DeferredStorageSession

    return owner if type(owner) is DeferredStorageSession else None


def selected_tool_phase(owner: object) -> ToolReadbackPhase | None:
    """Only the selected implementation receives receipt selectors and attests stable reads."""
    return _native_phase_owner(owner)


def select_cancellation_writer(owner):
    """Let the selected storage owner reserve its cancellation writer before entry."""
    select = getattr(type(owner), "select_cancellation_writer", None)
    if select is not None:
        select(owner)


def admitted_publication_read(provider, owner, publication):
    """Check the caller's runtime cursor in the native snapshot's admission query."""
    from .managed_history import has_native_phase_reader

    if (
        publication is not None
        and _native_phase_owner(owner) is not None
        and has_native_phase_reader(provider)
    ):
        return owner.admitted_read_for_runtime_cursor(publication.cursor)
    return owner.admitted_read()


def preparation_admission(
    provider, owner, *, writer, runtime_hint, profile_hint=None, reservation_time=None
):
    """Supply an optional cursor only to the exact selected phase implementation."""
    method = owner.admitted_transaction if writer else owner.admitted_read
    has_selectors = (
        runtime_hint is not None or profile_hint is not None or reservation_time is not None
    )
    if has_selectors and _native_phase_owner(owner) is not None:
        from .managed_history import has_native_phase_reader

        if has_native_phase_reader(provider):
            if writer and reservation_time is not None:
                return owner.command_reservation(
                    reservation_time, runtime_hint=runtime_hint, profile_hint=profile_hint
                )
            return method(runtime_hint=runtime_hint, profile_hint=profile_hint)
    return method()


def public_catalog_composition_supported(provider):
    """Original priority adapters only; unsupported providers keep their old path."""
    if not initial_preparation_provider_original(provider):
        return False
    for path in _PROVIDER_LOCATIONS:
        module = sys.modules.get(path)
        pin = None if module is None else vars(module).get("_INITIAL_PREPARATION_PROVIDER")
        if pin is None or type(provider) is not pin[0]:
            continue
        dialect = path.split(".")[2]
        if dialect not in ("sqlite", "postgresql", "oracle", "mysql", "sqlserver"):
            return False
        catalog = sys.modules.get(
            "branespace.data_layer.sqlite.governance.connections.remote_catalog"
            if dialect == "sqlite"
            else f"branespace.data_layer.{dialect}.tools.catalog_operations"
        )
        return catalog is not None and "_SAVED_READERS" in vars(catalog)
    return False


def select_claim_inputs(session, scope):
    from branespace.data_layer.common.agent_custody.model_start.inputs import ModelClaimInputAdapter

    # Only already loaded concrete compositions may lend facts in this writer.
    # Each adapter still matches the exact session class and its original code;
    # a custom provider receives no inferred database-specific behavior.
    name = type(session).__module__
    admitted = {
        "branespace.data_layer.sqlite.agents.conversation_turns.composition",
        *(
            f"branespace.data_layer.{dialect}.agents.composition.session"
            for dialect in ("postgresql", "mysql", "oracle", "sqlserver")
        ),
    }
    module = sys.modules.get(name) if name in admitted else None
    adapter = None if module is None else vars(module).get("_MODEL_CLAIM_INPUTS")
    return None if type(adapter) is not ModelClaimInputAdapter else adapter.select(session, scope)


def selected_submission_writer(provider, session):
    """Use only the already loaded original provider's explicit adapter pin."""
    from branespace.data_layer.common.agent_custody.turns.submission_facts import SubmissionAdapter

    from .managed_history import HistoryBoundStorage, has_native_phase_reader

    if type(provider) is HistoryBoundStorage:
        if (
            not has_native_phase_reader(provider)
            or session.admitted_history != provider.expected_history
        ):
            return None
        provider_type = type(provider.native)
    else:
        provider_type = type(provider)

    for dialect, suffix in (
        ("sqlite", ".agents.conversation_turns.provider"),
        *(
            (kind, ".agents.composition.provider")
            for kind in ("postgresql", "mysql", "oracle", "sqlserver")
        ),
    ):
        module = sys.modules.get("branespace.data_layer." + dialect + suffix)
        adapter = None if module is None else vars(module).get("_PERSONAL_SUBMISSION")
        provider_pin = None if module is None else vars(module).get("_INITIAL_PREPARATION_PROVIDER")
        if (
            type(adapter) is SubmissionAdapter
            and provider_pin is not None
            and provider_type is provider_pin[0]
        ):
            return adapter.bind(session)
    return None


def _source_selection_key(provider):
    """Recognize captured inert selection; unknown wrappers retain scalar reads."""
    from branespace.app.runtime.storage.managed_history import HistoryBoundStorage
    from branespace.bootstrap.storage.history import CoreHistoryBinding
    from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageRevision

    binding = None
    if type(provider) is HistoryBoundStorage:
        binding = provider.binding
        if type(binding) is not CoreHistoryBinding:
            return None
        native = provider.native
    else:
        native = provider
    values = []
    for name in ("expected_history", "expected_revision"):
        descriptor = getattr_static(native, name, None)
        # Native selected providers own these frozen dataclass slots. Do not
        # evaluate a supplied property or wrapper callback while classifying.
        if type(descriptor) is not MemberDescriptorType:
            return None
        values.append(descriptor.__get__(native, type(native)))
    history, revision = values
    if (
        type(history) not in (CoreHistoryAdmission, type(None))
        or type(revision) is not CoreStorageRevision
        or (history is not None and history.identity != revision.identity)
        or (binding is not None and history is not None and binding.admission != history)
    ):
        return None
    expected_history = history if binding is None else binding.admission
    if expected_history is not None and expected_history.identity != revision.identity:
        return None
    return id(native), id(binding), id(history), id(revision), expected_history, revision


def prompt_read_cut(session, observer, changes):
    from branespace.data_layer.common.transactions.admission import prompt_read_cut as acquire

    return acquire(session, observer, changes)


def confirm_prompt_read_cut(session, observer, changes, before, cut, checkpoint):
    from branespace.data_layer.common.transactions.admission import (
        confirm_prompt_read_cut as confirm,
    )

    return confirm(session, observer, changes, before, cut, checkpoint)
