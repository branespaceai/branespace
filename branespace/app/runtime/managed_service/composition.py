"""Host-owned service lifetime and captain composition over one selected Core."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.home.paths import resolve_home
from branespace.bootstrap.storage.runtime import personal_storage_runtime
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.namespace import ManagedRuntimeHandle

from .configuration import (
    ManagedIssuerPolicy,
    ManagedServiceConfigurationError,
    load_service_configuration,
)


@dataclass(frozen=True, slots=True)
class ManagedOperatorComposition:
    storage: ConversationStorageProvider
    namespace: ManagedRuntimeHandle
    public_origin: str
    identity_policy: ManagedIssuerPolicy
    history: CoreHistoryAdmission | None = None


def _selected(home, vault):
    from branespace.app.runtime.storage.managed import select_managed_core_storage

    return select_managed_core_storage(
        home, vault=default_secret_vault_registry() if vault is None else vault
    )


@contextmanager
def open_managed_operator(*, home: Path, configuration_file: Path, vault=None):
    """A captain's explicit local command, never an authority object exposed over HTTP."""
    configuration = load_service_configuration(configuration_file)
    home = resolve_home(home)
    with personal_storage_runtime(home):
        selected = _selected(home, vault)
        namespace = selected.operator_namespace().operator_admission()
        try:
            yield ManagedOperatorComposition(
                selected.operator_storage(),
                namespace,
                configuration.public_origin,
                configuration.issuer,
                None if selected.history_binding is None else selected.history_binding.admission,
            )
        finally:
            namespace.close()


def _require_private_key(path: Path) -> None:
    descriptor = None
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_uid != os.getuid()
            or opened.st_nlink != 1
            or stat.S_IMODE(opened.st_mode) not in {0o400, 0o600}
            or not 0 < opened.st_size <= 65536
        ):
            raise ValueError
    except OSError, ValueError:
        raise ManagedServiceConfigurationError("Managed TLS key custody is unavailable.") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


@contextmanager
def compose_managed_service(
    *,
    home: Path,
    configuration_file: Path,
    plugin_source_roots: Iterable[Path] = (),
    vault=None,
):
    """Retain native namespace ownership until all HTTP work has settled.

    No personal HTTP router, background scheduler, local canonical mirror or
    automatic migration is started. Private material, metadata and retained
    prior-attempt evidence remain available without a new-model-work selection.
    """
    from branespace.app.server.application.managed import ManagedConversationApplication
    from branespace.app.server.application.managed_artifacts import ManagedArtifactApplication
    from branespace.app.services.agents.runs.managed.application import ManagedExecutionApplication
    from branespace.app.services.agents.runs.managed.queue import (
        promote_managed_input_in_transaction,
    )
    from branespace.app.services.agents.runs.managed.runtime_contracts import (
        load_managed_runtime_contracts,
    )
    from branespace.app.services.agents.sessions.inputs.managed import ManagedInputApplication
    from branespace.app.services.agents.sessions.lifecycle.private_deletions import (
        reconcile_service_content_deletions,
    )
    from branespace.app.services.governance.managed_access.access_token import (
        ManagedAccessTokenVerifier,
    )
    from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
    from branespace.surfaces.http.application.managed import create_managed_asgi_app

    configuration = load_service_configuration(configuration_file)
    _require_private_key(Path(configuration.private_key_file))
    plugin_source_roots = tuple(plugin_source_roots)
    home = resolve_home(home)
    with personal_storage_runtime(home):
        selected = _selected(home, vault)
        namespace = selected.operator_namespace().start_service()
        try:
            storage = selected.runtime_storage()
            objects = LocalObjectStore(root=home / "objects")
            cleanup = reconcile_service_content_deletions(
                provider=storage, namespace=namespace, objects=objects, limit=100
            )
            contracts = None
            if configuration.execution is not None:
                contracts = load_managed_runtime_contracts(
                    home=home,
                    storage_provider=storage,
                    plugin_source_roots=tuple(plugin_source_roots),
                    expected_history=(
                        None
                        if selected.history_binding is None
                        else selected.history_binding.admission
                    ),
                    **configuration.execution.model_dump(),
                )
            metadata = ManagedConversationApplication(
                storage=storage,
                namespace=namespace,
                authentication=ManagedAccessTokenVerifier(configuration.issuer.oidc()),
                objects=objects,
                contracts=contracts,
            )
            execution = ManagedExecutionApplication(
                home=home,
                storage=storage,
                namespace=namespace,
                service_origin=configuration.public_origin,
                contracts=contracts,
            )
            queue = ManagedInputApplication(
                home=home,
                storage=storage,
                namespace=namespace,
                authentication=ManagedAccessTokenVerifier(configuration.issuer.oidc()),
                objects=objects,
                contracts=contracts,
                service_origin=configuration.public_origin,
                promote=promote_managed_input_in_transaction,
            )
            app = create_managed_asgi_app(
                endpoint=metadata,
                execution_endpoint=execution,
                queue_endpoint=queue,
                public_origin=configuration.public_origin,
                artifact_endpoint=ManagedArtifactApplication(
                    storage=storage,
                    namespace=namespace,
                    authentication=ManagedAccessTokenVerifier(configuration.issuer.oidc()),
                    objects=objects,
                    plugin_source_roots=tuple(plugin_source_roots),
                ),
            )
            app.state.managed_content_cleanup = cleanup
            yield app, configuration
        finally:
            namespace.close()


def run_managed_service(**options) -> int:
    from branespace.app.server.application.managed_transport import run_managed_https_server

    with compose_managed_service(**options) as (app, configuration):
        run_managed_https_server(
            app=app,
            host=configuration.bind_host,
            port=configuration.bind_port,
            certificate_file=Path(configuration.certificate_file),
            private_key_file=Path(configuration.private_key_file),
        )
    return 0


def reconcile_managed_service(*, home, configuration_file, vault=None):
    """One explicit bounded continuation of previously authorized content cleanup."""
    from branespace.app.services.agents.sessions.lifecycle.private_deletions import (
        reconcile_service_content_deletions,
    )
    from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore

    home = resolve_home(home)
    with open_managed_operator(
        home=home, configuration_file=configuration_file, vault=vault
    ) as selected:
        return reconcile_service_content_deletions(
            provider=selected.storage,
            namespace=selected.namespace,
            objects=LocalObjectStore(root=home / "objects"),
            limit=100,
        )
