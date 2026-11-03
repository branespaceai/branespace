"""Local managed-context commands; remote canonical state is never mirrored.

The local operator chooses trust explicitly. Browser authentication and the
service's live membership check finish before the local transaction starts.
Only exact non-secret configuration and the resulting remote scope persist.
"""

from __future__ import annotations

import asyncio
import webbrowser
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

from branespace.app.runtime.managed.client import (
    ManagedClientError,
    ManagedMetadataClient,
    ManagedServiceConfiguration,
)
from branespace.app.runtime.storage.selection import (
    close_selected_storage,
    report_storage_cleanup_failure,
)
from branespace.app.services.governance.managed_access.config import (
    ManagedAuthenticationError,
    OidcClientConfiguration,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.identity import (
    LocalIdentityUnavailable,
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.domain.governance.managed_identity import (
    LocalManagedContext,
    ManagedContextConfiguration,
    ManagedContextError,
    ManagedIdentityError,
)
from branespace.kernel.domain.substrate.branes import BraneValidationError
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.branes.managed_contexts import ManagedContextRegistry
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied

from .storage import capture_origin_storage, origin_identity_session, origin_storage_scope


class LocalManagedContextError(ValueError):
    """Content-free command failure; no upstream response or token is retained."""


class LocalManagedContextOutcomeUnknown(LocalManagedContextError):
    """Inspect the exact local context; a missing response does not authorize retry."""


_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(
            f"kernel.identity.context.{action}",
            (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        )
        for action in ("join", "rejoin", "leave")
    )
)


def _require_operator(action: str, command_origin: str | None) -> None:
    try:
        _POLICY.require_allowed(CommandRequest(f"kernel.identity.context.{action}", command_origin))
    except CommandPolicyDenied, CommandValidationError:
        raise LocalManagedContextError(
            "Managed context change requires local operator authority."
        ) from None


def service_configuration(
    configuration: ManagedContextConfiguration,
) -> ManagedServiceConfiguration:
    """The saved selection supplies policy; discovery cannot change it."""
    if not isinstance(configuration, ManagedContextConfiguration):
        raise LocalManagedContextError("Managed context configuration is invalid.")
    return ManagedServiceConfiguration(
        service_origin=configuration.service_origin,
        store_id=configuration.store_id,
        history_id=configuration.history_id,
        tls_ca_file=configuration.service_ca_file,
        oidc=OidcClientConfiguration(
            context_id=configuration.context_id,
            issuer=configuration.issuer,
            discovery_url=configuration.discovery_url,
            client_id=configuration.client_id,
            redirect_uri=configuration.redirect_uri,
            signing_algorithm=configuration.signing_algorithm,
            resource=configuration.resource,
            tls_ca_file=configuration.issuer_ca_file,
        ),
    )


@contextmanager
def _local_storage(home: Path, *, readonly=False, storage_provider=None, expected_history=None):
    acknowledged = False
    try:
        with origin_storage_scope(home, storage_provider) as provider:
            with origin_identity_session(
                provider, readonly=readonly, expected_history=expected_history
            ) as (session, identity, history, scope):
                registry = ManagedContextRegistry(
                    contexts=session.managed_contexts,
                    registry=BraneRegistryService(
                        branes=session.branes,
                        relations=session.relations,
                        events=session.events,
                        transactions=session,
                    ),
                    events=session.events,
                    transactions=session,
                )
                yield (
                    identity.principal_id,
                    session.managed_contexts,
                    registry,
                    scope,
                    history,
                    provider,
                )
            acknowledged = not readonly
    except TransactionOutcomeUnknownError:
        if acknowledged:
            report_storage_cleanup_failure()
            return
        raise LocalManagedContextOutcomeUnknown(
            "Local context outcome is unconfirmed; inspect its exact selection before retrying."
        ) from None
    except (
        ManagedIdentityError,
        ManagedContextError,
        LocalIdentityUnavailable,
        ResourceAuthorityError,
        BraneValidationError,
        EventValidationError,
        CoreStorageUnavailable,
        ConversationStorageError,
        TransactionError,
    ):
        if acknowledged:
            report_storage_cleanup_failure()
            return
        raise LocalManagedContextError(
            "Local managed context is unavailable or inconsistent."
        ) from None
    except Exception:
        if acknowledged:
            report_storage_cleanup_failure()
            return
        raise


def inspect_managed_contexts(
    *, home: Path, command_origin: str | None, storage_provider=None
) -> tuple[LocalManagedContext, ...]:
    if command_origin not in (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN):
        raise LocalManagedContextError("Context inspection requires local operator authority.")
    with _local_storage(home, readonly=True, storage_provider=storage_provider) as (
        principal,
        contexts,
        _registry,
        _scope,
        _history,
        _provider,
    ):
        return contexts.list(local_principal_id=principal)


def read_owned_context(
    *, home: Path, context_id: str, storage_provider=None, expected_history=None
) -> LocalManagedContext:
    """Read exact local custody, including left contexts, without remote authority.

    Trusted origin recovery may retain evidence after leaving. This reader does
    not activate a context, release a bearer or authorize a new effect.
    """
    with _local_storage(
        home, readonly=True, storage_provider=storage_provider, expected_history=expected_history
    ) as (principal, contexts, _registry, _scope, _history, _provider):
        value = contexts.get(context_id, local_principal_id=principal)
        if value is None:
            raise LocalManagedContextError("Managed context is unavailable.")
        return value


def read_active_context(
    *,
    home: Path,
    context_id: str,
    expected_revision: int,
    expected_configuration_digest: str,
    expected_remote_scope: PrincipalScope,
    storage_provider=None,
    expected_history=None,
) -> LocalManagedContext:
    """One local admission point; the result is not reusable remote authority.

    New submit and dispatch owners call this afresh, then retain their existing
    live service/namespace, enrolled-node and provider-grant admission. Leaving
    committed before this snapshot defeats the new local admission.
    """
    value = read_owned_context(
        home=home,
        context_id=context_id,
        storage_provider=storage_provider,
        expected_history=expected_history,
    )
    if (
        type(expected_revision) is not int
        or value.state != "active"
        or value.revision != expected_revision
        or value.configuration.digest != expected_configuration_digest
        or value.remote_scope != expected_remote_scope
    ):
        raise LocalManagedContextError("Managed context admission changed.")
    return value


def _verified_scope(configuration: ManagedContextConfiguration, *, opener) -> PrincipalScope:
    client = None
    try:
        client = ManagedMetadataClient(service_configuration(configuration))
        asyncio.run(client.deployment())
        client.authenticate(opener)
        profile = asyncio.run(client.profile())
        return PrincipalScope(profile.principal_id, profile.private_space_id)
    except ManagedClientError, ManagedAuthenticationError:
        raise LocalManagedContextError(
            "Managed sign-in or service admission failed; no local context was changed."
        ) from None
    finally:
        if client is not None:
            client.sign_out()


@dataclass(frozen=True, slots=True)
class PreparedManagedContext:
    action: str
    configuration: ManagedContextConfiguration
    expected_history: CoreHistoryAdmission
    local_principal_id: str
    _storage_provider: ConversationStorageProvider = field(repr=False, compare=False)
    _home: Path = field(repr=False, compare=False)
    existing: LocalManagedContext | None = None
    _owned_storage: object | None = field(default=None, repr=False, compare=False)

    def close(self):
        if self._owned_storage is not None:
            self._owned_storage.close()


def prepare_managed_context(
    *,
    home: Path,
    action: str,
    command_origin: str | None,
    configuration: ManagedContextConfiguration | None = None,
    context_id: str | None = None,
    expected_revision: int | None = None,
    storage_provider=None,
) -> PreparedManagedContext:
    """Capture exact personal custody before network or browser effects."""
    if action not in ("join", "rejoin"):
        raise LocalManagedContextError("Managed context action is invalid.")
    _require_operator(action, command_origin)
    if storage_provider is None:
        provider, owned = capture_origin_storage(home)
        try:
            prepared = prepare_managed_context(
                home=home,
                action=action,
                command_origin=command_origin,
                configuration=configuration,
                context_id=context_id,
                expected_revision=expected_revision,
                storage_provider=provider,
            )
        except BaseException as error:
            close_selected_storage(owned, error=error)
            raise
        return replace(prepared, _owned_storage=owned)
    with _local_storage(home, readonly=True, storage_provider=storage_provider) as (
        principal,
        contexts,
        _registry,
        _scope,
        history,
        provider,
    ):
        existing = None
        if action == "rejoin":
            existing = contexts.get(context_id, local_principal_id=principal)
            if (
                existing is None
                or existing.revision != expected_revision
                or existing.state != "left"
            ):
                raise LocalManagedContextError("Context state changed; inspect before rejoining.")
            configuration = existing.configuration
        if not isinstance(configuration, ManagedContextConfiguration):
            raise LocalManagedContextError("Managed context configuration is invalid.")
        return PreparedManagedContext(
            action, configuration, history, principal, provider, resolve_home(home), existing
        )


def complete_managed_context(
    *,
    home: Path,
    prepared: PreparedManagedContext,
    remote_scope: PrincipalScope,
    command_origin: str | None,
) -> LocalManagedContext:
    """Publish after trusted composition verifies the exact remote profile.

    The calling ceremony serializes this local transaction with cancellation.
    It cannot accept a scope or preparation object from an HTTP caller.
    """
    _require_operator(prepared.action, command_origin)
    if resolve_home(home) != prepared._home:
        raise LocalManagedContextError("Managed context preparation belongs to another home.")
    with _local_storage(
        home,
        storage_provider=prepared._storage_provider,
        expected_history=prepared.expected_history,
    ) as (
        principal,
        _contexts,
        registry,
        scope,
        _history,
        _provider,
    ):
        if principal != prepared.local_principal_id:
            raise LocalManagedContextError("Personal identity changed during managed sign-in.")
        if prepared.action == "join":
            return registry.join(
                local_principal_id=principal,
                configuration=prepared.configuration,
                remote_scope=remote_scope,
                actor_id=principal,
                scope=scope,
            )
        existing = prepared.existing
        if existing is None:
            raise LocalManagedContextError("Managed context preparation is invalid.")
        return registry.rejoin(
            context_id=existing.context_id,
            local_principal_id=principal,
            configuration=existing.configuration,
            remote_scope=remote_scope,
            expected_revision=existing.revision,
            actor_id=principal,
            scope=scope,
        )


def join_managed_context(
    *,
    home: Path,
    configuration: ManagedContextConfiguration,
    command_origin: str | None,
    opener=webbrowser.open,
    storage_provider=None,
) -> LocalManagedContext:
    prepared = prepare_managed_context(
        home=home,
        action="join",
        storage_provider=storage_provider,
        configuration=configuration,
        command_origin=command_origin,
    )
    return _verify_and_complete(home, prepared, opener, command_origin)


def leave_managed_context(
    *,
    home: Path,
    context_id: str,
    expected_revision: int,
    command_origin: str | None,
    storage_provider=None,
) -> LocalManagedContext:
    _require_operator("leave", command_origin)
    with _local_storage(home, storage_provider=storage_provider) as (
        principal,
        _contexts,
        registry,
        scope,
        _history,
        _provider,
    ):
        return registry.leave(
            context_id=context_id,
            local_principal_id=principal,
            expected_revision=expected_revision,
            actor_id=principal,
            scope=scope,
        )


def rejoin_managed_context(
    *,
    home: Path,
    context_id: str,
    expected_revision: int,
    command_origin: str | None,
    opener=webbrowser.open,
    storage_provider=None,
) -> LocalManagedContext:
    prepared = prepare_managed_context(
        home=home,
        action="rejoin",
        storage_provider=storage_provider,
        context_id=context_id,
        expected_revision=expected_revision,
        command_origin=command_origin,
    )
    return _verify_and_complete(home, prepared, opener, command_origin)


def _verify_and_complete(home, prepared, opener, command_origin):
    try:
        remote_scope = _verified_scope(prepared.configuration, opener=opener)
        result = complete_managed_context(
            home=home, prepared=prepared, remote_scope=remote_scope, command_origin=command_origin
        )
    except BaseException as error:
        close_selected_storage(prepared, error=error)
        raise
    try:
        prepared.close()
    except Exception:
        report_storage_cleanup_failure()
    return result
