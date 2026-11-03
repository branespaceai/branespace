"""Explicit origin credential preparation and live service proof of enrollment."""

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.storage.selection import (
    close_selected_storage,
    report_storage_cleanup_failure,
)
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialCustodyUnknown,
    NodeCredentialError,
    NodeCredentialRegistration,
    NodeCredentialTarget,
    PreparedNodeCredential,
    admit_local_node_operator,
    node_bearer_for_target,
    prepare_node_credential,
)
from branespace.app.services.governance.managed_access.node_enrollment import (
    require_node_enrollment_proof,
    verify_node_enrollment,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.identity import (
    LocalIdentityUnavailable,
    ResourceAuthorityError,
)
from branespace.kernel.domain.governance.managed_identity import (
    LocalManagedContext,
    LocalNodeBindingError,
    ManagedContextError,
    ManagedIdentityError,
    NodeAuthorityScope,
    NodeEnrollmentManifest,
)
from branespace.kernel.domain.substrate.branes import BraneValidationError
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.branes.local_nodes import LocalNodeBindingRegistry
from branespace.kernel.services.branes.service import BraneRegistryService

from .storage import capture_origin_storage, origin_identity_session, origin_storage_scope


class LocalNodeBindingOutcomeUnknown(LocalNodeBindingError):
    """Keep exact prepared custody; neither overwrite nor regenerate automatically."""


def _operator(command_origin):
    if command_origin != LOCAL_CLI_COMMAND_ORIGIN:
        raise LocalNodeBindingError("Local node enrollment requires explicit local CLI authority.")


@contextmanager
def _session(home, *, readonly=False, storage_provider=None, expected_history=None):
    try:
        with (
            origin_storage_scope(home, storage_provider) as provider,
            origin_identity_session(
                provider, readonly=readonly, expected_history=expected_history
            ) as (session, identity, history, scope),
        ):
            registry = LocalNodeBindingRegistry(
                nodes=session.local_node_bindings,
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
                session.local_node_bindings,
                registry,
                scope,
                history,
                provider,
            )
    except TransactionOutcomeUnknownError:
        raise LocalNodeBindingOutcomeUnknown(
            "Local node mutation is unconfirmed; inspect its exact context."
        ) from None
    except (
        TransactionError,
        ConversationStorageError,
        CoreStorageUnavailable,
        ManagedContextError,
        ManagedIdentityError,
        LocalIdentityUnavailable,
        ResourceAuthorityError,
        BraneValidationError,
        EventValidationError,
    ):
        raise LocalNodeBindingError("Local node custody is unavailable or inconsistent.") from None


def prepared_credential(binding):
    """Reconstruct the exact target-bound reference, never raw credentials."""
    manifest = binding.manifest
    return PreparedNodeCredential(
        NodeCredentialRegistration(
            manifest.credential_id,
            manifest.verifier_digest,
            NodeCredentialTarget(manifest.service_origin, manifest.authority_scope, "new_work"),
        ),
        binding.secret_ref,
    )


def inspect_local_node_binding(
    *, home: Path, context_id: str, command_origin: str, storage_provider=None
):
    _operator(command_origin)
    with _session(home, readonly=True, storage_provider=storage_provider) as (
        principal,
        contexts,
        nodes,
        _registry,
        _scope,
        _history,
        _provider,
    ):
        if contexts.get(context_id, local_principal_id=principal) is None:
            raise LocalNodeBindingError("Managed context was not found.")
        return nodes.for_context(context_id, local_principal_id=principal)


def read_active_local_node_binding(
    *, home: Path, context: LocalManagedContext, storage_provider=None
):
    """Trusted fixed-home composition capture; human authority is admitted separately.

    This read grants no remote execution authority. Submission must revalidate
    the captured context and binding in its own serialized custody transaction.
    """
    if not isinstance(context, LocalManagedContext):
        raise LocalNodeBindingError("Canonical managed context is required.")
    with _session(home, readonly=True, storage_provider=storage_provider) as (
        principal,
        contexts,
        nodes,
        _registry,
        _scope,
        _history,
        _provider,
    ):
        current = contexts.get(context.context_id, local_principal_id=principal)
        if current != context or current.state != "active":
            raise LocalNodeBindingError("Managed context admission changed.")
        binding = nodes.for_context(context.context_id, local_principal_id=principal)
        if (
            binding is None
            or binding.state != "active"
            or not binding.vault_confirmed
            or binding.context_revision != current.revision
            or binding.configuration_digest != current.configuration.digest
            or binding.manifest.authority_scope.principal_scope != current.remote_scope
        ):
            raise LocalNodeBindingError("Local node binding has no current verified context.")
        prepared_credential(binding)
        return binding


def prepare_local_node_binding(
    *,
    home: Path,
    context_id: str,
    expected_context_revision: int,
    command_origin: str,
    vault=None,
    storage_provider=None,
):
    _operator(command_origin)
    if storage_provider is None:
        provider, owned = capture_origin_storage(home)
        try:
            result = prepare_local_node_binding(
                home=home,
                context_id=context_id,
                expected_context_revision=expected_context_revision,
                command_origin=command_origin,
                vault=vault,
                storage_provider=provider,
            )
        except BaseException as error:
            close_selected_storage(owned, error=error)
            raise
        try:
            owned.close()
        except Exception:
            report_storage_cleanup_failure()
        return result
    with _session(home, readonly=True, storage_provider=storage_provider) as (
        principal,
        contexts,
        nodes,
        _registry,
        _scope,
        expected_history,
        provider,
    ):
        context = contexts.get(context_id, local_principal_id=principal)
        if (
            context is None
            or context.state != "active"
            or type(expected_context_revision) is not int
            or context.revision != expected_context_revision
        ):
            raise LocalNodeBindingError("Managed context admission changed.")
        if nodes.for_context(context_id, local_principal_id=principal) is not None:
            raise LocalNodeBindingError(
                "Context already has node custody; inspect it without regeneration."
            )
    target = NodeCredentialTarget(
        context.configuration.service_origin,
        NodeAuthorityScope(
            context.configuration.store_id,
            context.configuration.history_id,
            context.configuration.context_id,
            context.remote_scope,
        ),
        "new_work",
    )
    record = None

    def persist(prepared):
        nonlocal record
        registration = prepared.registration
        with _session(home, storage_provider=provider, expected_history=expected_history) as (
            owner,
            _contexts,
            _nodes,
            registry,
            scope,
            _history,
            _provider,
        ):
            if owner != principal:
                raise LocalNodeBindingError("Personal principal changed during preparation.")
            record = registry.prepare(
                context_id,
                local_principal_id=principal,
                expected_context_revision=expected_context_revision,
                manifest=NodeEnrollmentManifest(
                    target.service_origin,
                    target.authority_scope,
                    registration.credential_id,
                    registration.verifier_digest,
                ),
                secret_ref=prepared.secret_ref,
                actor_id=principal,
                scope=scope,
            )

    vault = default_secret_vault_registry() if vault is None else vault
    try:
        prepare_node_credential(
            vault=vault,
            target=target,
            operator=admit_local_node_operator(
                actor_id=principal, action="prepare", command_origin=command_origin
            ),
            persist_prepared=persist,
        )
    except NodeCredentialCustodyUnknown, NodeCredentialError:
        raise LocalNodeBindingOutcomeUnknown(
            "Prepared node vault custody is unconfirmed; inspect the exact context."
        ) from None
    with _session(home, storage_provider=provider, expected_history=expected_history) as (
        principal,
        _contexts,
        _nodes,
        registry,
        scope,
        _history,
        _provider,
    ):
        result = registry.confirm_vault(
            record.binding_id,
            local_principal_id=principal,
            expected_revision=record.revision,
            actor_id=principal,
            scope=scope,
        )
    return result


@dataclass(frozen=True)
class _VerifiedOwner:
    binding_id: str
    prepared: PreparedNodeCredential
    proof: object

    def require_verified(self, binding, *, node_id, node_revision, scope):
        if binding.binding_id != self.binding_id or prepared_credential(binding) != self.prepared:
            raise LocalNodeBindingError("Enrollment proof belongs to another local binding.")
        require_node_enrollment_proof(
            self.proof, prepared=self.prepared, node_id=node_id, node_revision=node_revision
        )


async def prove_local_node_binding(
    *,
    home: Path,
    context_id: str,
    expected_revision: int,
    node_id: str,
    node_revision: int,
    command_origin: str,
    vault=None,
    storage_provider=None,
):
    """Candidate IDs are selectors only; no supplied receipt can activate a node."""

    _operator(command_origin)
    if storage_provider is None:
        provider, owned = capture_origin_storage(home)
        try:
            result = await prove_local_node_binding(
                home=home,
                context_id=context_id,
                expected_revision=expected_revision,
                node_id=node_id,
                node_revision=node_revision,
                command_origin=command_origin,
                vault=vault,
                storage_provider=provider,
            )
        except BaseException as error:
            close_selected_storage(owned, error=error)
            raise
        try:
            owned.close()
        except Exception:
            report_storage_cleanup_failure()
        return result
    with _session(home, readonly=True, storage_provider=storage_provider) as (
        principal,
        contexts,
        nodes,
        _registry,
        _scope,
        expected_history,
        provider,
    ):
        context = contexts.get(context_id, local_principal_id=principal)
        binding = nodes.for_context(context_id, local_principal_id=principal)
        if (
            context is None
            or context.state != "active"
            or binding is None
            or type(expected_revision) is not int
            or binding.revision != expected_revision
        ):
            raise LocalNodeBindingError("Local node or context admission changed.")
    prepared = prepared_credential(binding)
    vault = default_secret_vault_registry() if vault is None else vault
    node_bearer_for_target(vault=vault, prepared=prepared, target=prepared.registration.target)
    if not binding.vault_confirmed:
        with _session(home, storage_provider=provider, expected_history=expected_history) as (
            principal,
            _contexts,
            _nodes,
            registry,
            scope,
            _history,
            _provider,
        ):
            binding = registry.confirm_vault(
                binding.binding_id,
                local_principal_id=principal,
                expected_revision=binding.revision,
                actor_id=principal,
                scope=scope,
            )
    proof = await verify_node_enrollment(
        vault=vault,
        prepared=prepared,
        node_id=node_id,
        node_revision=node_revision,
        ca_file=context.configuration.service_ca_file,
    )
    with _session(home, storage_provider=provider, expected_history=expected_history) as (
        principal,
        _contexts,
        _nodes,
        registry,
        scope,
        _history,
        _provider,
    ):
        result = registry.activate(
            binding.binding_id,
            local_principal_id=principal,
            expected_revision=binding.revision,
            expected_context_revision=context.revision,
            node_id=node_id,
            node_revision=node_revision,
            owner=_VerifiedOwner(binding.binding_id, prepared, proof),
            actor_id=principal,
            scope=scope,
        )
    return result
