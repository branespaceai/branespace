"""Trusted local commands; authorization precedes home access and egress."""

import base64
import platform
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from tuf.api.exceptions import DownloadError

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.runtime.registry_acquisition.custody import PackageCustody
from branespace.app.runtime.registry_acquisition.profile import (
    METADATA_LIMITS,
    PROFILE,
    AcquisitionRejected,
    RegistryInstallSourceConflict,
    digest,
    sha,
    token,
)
from branespace.app.runtime.registry_acquisition.transport import RegistryFetcher
from branespace.app.runtime.registry_acquisition.verification import (
    VerifiedRepository,
    metadata,
    verify_bootstrap,
)
from branespace.app.runtime.storage.selection import report_storage_cleanup_failure
from branespace.app.services.extensions.management.persistence.storage import (
    ValidatedConfigurationTransactions,
    plugin_configuration_storage_scope,
)
from branespace.app.services.extensions.registry.contracts import is_official_plugin_registry
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.services.commands import CommandPolicy
from branespace.kernel.services.extensions.plugins.lifecycle import PluginLifecycleService
from branespace.kernel.services.extensions.registry_acquisition.facts import (
    read_state,
    require_source,
)
from branespace.kernel.services.extensions.registry_acquisition.service import commit_fact
from branespace.release_identity import (
    REGISTRY_CORE_BASELINE,
    REGISTRY_CORE_COMPATIBILITY,
    __version__,
)

from .sources import has_installed_registry_receipt, receipt_release

POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(
            name="kernel.plugin_registry_acquisition." + name,
            allowed_origins=("local.cli", "local.http"),
        )
        for name in ("probe", "trust", "install", "reconcile")
    )
)


def _admit(name, command_origin, actor_id):
    POLICY.require_allowed(
        CommandRequest(
            command_name="kernel.plugin_registry_acquisition." + name,
            origin=command_origin,
            actor_id=actor_id,
        )
    )


def _read(provider, source_id, expected_revision):
    with provider.session(readonly=True) as session, session.read_snapshot():
        source = require_source(session.registry_sources.get(source_id), expected_revision)
        state = read_state(session, source)
        history = session.history.current()
    return source, state, history.history_id


def _require_registry_install_source(session, custody, plugin_id):
    installed = session.lifecycle.get(plugin_id)
    if installed is not None and not has_installed_registry_receipt(session, custody, installed):
        raise RegistryInstallSourceConflict()


def _bootstrap(fetcher):
    try:
        return fetcher.download_bytes(fetcher.metadata_url + "1.root.json", METADATA_LIMITS["root"])
    except DownloadError:
        raise AcquisitionRejected("Registry signing root could not be retrieved.") from None


@contextmanager
def _acquisition_storage(home, storage_provider):
    """Close standalone custody without obscuring an acknowledged command."""
    committed = [False]
    completed = False
    try:
        with plugin_configuration_storage_scope(home, storage_provider) as provider:
            yield provider, committed
            completed = True
    except Exception:
        if not completed or not committed[0]:
            raise
        report_storage_cleanup_failure()


def _commit(
    provider,
    source,
    state,
    history_id,
    kind,
    body,
    command_origin,
    actor_id,
    binding_id=None,
    *,
    committed,
):
    with provider.session() as session:
        result = commit_fact(
            session=session,
            source_id=source.source_id,
            expected_revision=source.revision,
            history_id=history_id,
            binding_id=binding_id or state.binding_id,
            kind=kind,
            body=body,
            timestamp=datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            command_origin=command_origin,
            actor_id=actor_id,
        )

    committed[0] = True
    return result


def probe_acquisition(
    *,
    home: Path | None,
    source_id: str,
    expected_revision: str,
    command_origin: str,
    actor_id=None,
    storage_provider=None,
    fetcher_factory=RegistryFetcher,
):
    _admit("probe", command_origin, actor_id)
    with _acquisition_storage(home, storage_provider) as (provider, committed):
        source, _, _ = _read(provider, source_id, expected_revision)
        fetcher = fetcher_factory(source.document.base_url)
        root = _bootstrap(fetcher)
        verify_bootstrap(root, digest(root))
        return {
            "source_id": source_id,
            "source_revision": source.revision,
            "registry_id": source.document.registry_id,
            "root_sha256": digest(root),
            "requires_explicit_confirmation": True,
        }


def trust_acquisition(
    *,
    home: Path | None,
    source_id: str,
    expected_revision: str,
    expected_root_sha256: str,
    command_origin: str,
    actor_id=None,
    storage_provider=None,
    fetcher_factory=RegistryFetcher,
):
    _admit("trust", command_origin, actor_id)
    sha(expected_root_sha256)
    app_home = resolve_home(home)
    with _acquisition_storage(app_home, storage_provider) as (provider, committed):
        source, state, history_id = _read(provider, source_id, expected_revision)
        if state.binding_id is not None:
            state.require_history(history_id)
            if digest(state.bootstrap) != expected_root_sha256:
                raise AcquisitionRejected(
                    "An existing acquisition root cannot be replaced in place."
                )
            return {
                "source_id": source_id,
                "source_revision": source.revision,
                "root_sha256": expected_root_sha256,
                "changed": False,
            }
        fetcher = fetcher_factory(source.document.base_url)
        raw = _bootstrap(fetcher)
        verify_bootstrap(raw, expected_root_sha256)
        PackageCustody(app_home).put_blob(raw)
        source, _ = _commit(
            provider,
            source,
            state,
            history_id,
            "trust",
            {
                "root_sha256": expected_root_sha256,
                "root_base64": base64.b64encode(raw).decode("ascii"),
            },
            command_origin,
            actor_id,
            "registry_trust_" + uuid4().hex,
            committed=committed,
        )
        return {
            "source_id": source_id,
            "source_revision": source.revision,
            "root_sha256": expected_root_sha256,
            "changed": True,
        }


def _compatible(release, source):
    value = release["compatibility"]
    document = source.document
    supported = (__version__,)
    if release["profile"] == PROFILE and is_official_plugin_registry(
        document.kind, document.registry_id, document.api_base_url
    ):
        supported = (REGISTRY_CORE_BASELINE, REGISTRY_CORE_COMPATIBILITY)
    machine = platform.machine()
    architecture = {"aarch64": "arm64", "ARM64": "arm64", "AMD64": "x86_64"}.get(machine, machine)
    if (
        value["coreVersion"] not in supported
        or value["python"] != f"{sys.version_info.major}.{sys.version_info.minor}"
        or sys.platform not in value["platforms"]
        or architecture not in value["architectures"]
    ):
        raise AcquisitionRejected(
            "This release does not declare compatibility with the current Core, Python or host."
        )


def _fresh(blobs):
    if any(metadata(raw, role).signed.is_expired() for role, raw in blobs.items()):
        raise AcquisitionRejected("Registry metadata expired before package admission.")


def acquire_plugin(
    *,
    home: Path | None,
    source_id: str,
    expected_revision: str,
    plugin_id: str,
    version: str,
    command_origin: str,
    actor_id=None,
    storage_provider=None,
    fetcher_factory=RegistryFetcher,
    lifecycle_admission=None,
):
    _admit("install", command_origin, actor_id)
    token(plugin_id)
    token(version)
    app_home = resolve_home(home)
    with _acquisition_storage(app_home, storage_provider) as (provider, committed):
        source, state, history_id = _read(provider, source_id, expected_revision)
        state.require_history(history_id)
        custody = PackageCustody(app_home)
        with provider.session(readonly=True) as session, session.read_snapshot():
            _require_registry_install_source(session, custody, plugin_id)
        retained = {
            role: custody.blob(item["sha256"], METADATA_LIMITS[role])
            for role, item in state.high_water.items()
        }
        with VerifiedRepository(
            bootstrap=state.bootstrap,
            retained=retained,
            high_water=state.high_water,
            fetcher=fetcher_factory(source.document.base_url),
        ) as repository:
            try:
                repository.refresh()
            finally:
                # Authenticated high-water marks survive a later failed target fetch.
                if repository.high_water != state.high_water:
                    for raw in repository.blobs.values():
                        custody.put_blob(raw)
                    source, state = _commit(
                        provider,
                        source,
                        state,
                        history_id,
                        "observation",
                        {"metadata": repository.high_water},
                        command_origin,
                        actor_id,
                        committed=committed,
                    )
            release_raw, release = repository.release(
                registry_id=source.document.registry_id, plugin_id=plugin_id, version=version
            )
            _compatible(release, source)
            package = repository.package(release)
            root = custody.materialize(package, release)
            custody.put_blob(release_raw)
            _fresh(repository.blobs)
            receipt = {
                "plugin_id": plugin_id,
                "version": version,
                "name": release["name"],
                "package_sha256": release["package"]["sha256"],
                "manifest_sha256": release["manifestSha256"],
                "release_sha256": digest(release_raw),
                "source_root": str(root),
                "manifest_path": str(root / plugin_id / "plugin.json"),
                "metadata": repository.high_water,
            }
            if state.receipts.get((plugin_id, version)) != receipt:
                source, state = _commit(
                    provider,
                    source,
                    state,
                    history_id,
                    "receipt",
                    receipt,
                    command_origin,
                    actor_id,
                    committed=committed,
                )
            _fresh(repository.blobs)
            result = _install(
                provider,
                app_home,
                source,
                history_id,
                receipt,
                command_origin,
                actor_id,
                lifecycle_admission,
            )
            committed[0] = True
            return result


def reconcile_install(
    *,
    home: Path | None,
    source_id: str,
    expected_revision: str,
    plugin_id: str,
    version: str,
    command_origin: str,
    actor_id=None,
    storage_provider=None,
    lifecycle_admission=None,
):
    _admit("reconcile", command_origin, actor_id)
    app_home = resolve_home(home)
    with _acquisition_storage(app_home, storage_provider) as (provider, committed):
        source, state, history_id = _read(provider, source_id, expected_revision)
        state.require_history(history_id)
        receipt = state.receipts.get((plugin_id, version))
        if receipt is None:
            raise AcquisitionRejected("No canonical package receipt exists for this release.")
        result = _install(
            provider,
            app_home,
            source,
            history_id,
            receipt,
            command_origin,
            actor_id,
            lifecycle_admission,
        )
        committed[0] = True
        return result


def _install(
    provider, home, source, history_id, receipt, command_origin, actor_id, lifecycle_admission=None
):
    if lifecycle_admission is not None:
        return lifecycle_admission.change_plugin(
            _install, provider, home, source, history_id, receipt, command_origin, actor_id
        )
    _compatible(receipt_release(home, source, receipt), source)
    discovery = discover_source_plugins((Path(receipt["source_root"]),))
    with provider.session() as session:

        def validate():
            current = require_source(
                session.registry_sources.get(source.source_id), source.revision
            )
            state = read_state(session, current)
            state.require_history(session.history.current().history_id)
            if (
                state.history_id != history_id
                or state.receipts.get((receipt["plugin_id"], receipt["version"])) != receipt
            ):
                raise AcquisitionRejected(
                    "Acquisition receipt changed before lifecycle installation."
                )
            _require_registry_install_source(session, PackageCustody(home), receipt["plugin_id"])

        service = PluginLifecycleService(
            lifecycle=session.lifecycle,
            events=session.events,
            transactions=ValidatedConfigurationTransactions(session, validate),
        )
        outcome = service.install_from_source_catalog_with_outcome(
            plugin_id=receipt["plugin_id"],
            source_catalog=discovery,
            actor_id=actor_id,
        )
    return {
        "source_id": source.source_id,
        "source_revision": source.revision,
        "plugin_id": receipt["plugin_id"],
        "version": receipt["version"],
        "package_sha256": receipt["package_sha256"],
        "state": outcome.record.state.value,
        "acquired": True,
        "activation_changed": False,
    }
