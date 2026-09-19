from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from branespace.app.services.governance.secrets import SecretCommandError
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.connections import (
    ConnectionOrigin,
    ConnectionRecord,
    ConnectionValidationError,
    validate_connection_id,
)
from branespace.kernel.domain.substrate.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_EVENT_SOURCE,
    SECRET_STORED_EVENT_TYPE,
    SecretLifecycleValidationError,
    SecretOrigin,
    SecretRef,
    SecretRefValidationError,
    parse_secret_stored_payload,
    secret_deleted_payload,
)
from branespace.kernel.domain.substrate.secrets import (
    validate_requirement_name as validate_secret_requirement_name,
)
from branespace.kernel.ports.substrate.secrets import SecretVaultError
from branespace.kernel.services.connections.service import (
    ConnectionDeleteResult,
    ConnectionLifecycleService,
)


@dataclass(frozen=True)
class OwnedGeneratedSecretRef:
    secret_ref: SecretRef
    requirement_name: str


class SecretCleanupVault(Protocol):
    def delete_secret(self, secret_ref: SecretRef) -> None: ...


def is_generated_connection_secret_ref_shape(*, connection_id: str, secret_ref: str) -> bool:
    try:
        normalized_connection_id = validate_connection_id(connection_id)
    except ConnectionValidationError:
        return False
    return (
        generated_connection_secret_ref_candidate(
            connection_id=normalized_connection_id,
            secret_ref=secret_ref,
        )
        is not None
    )


def owned_generated_secret_refs_for_record(
    record: ConnectionRecord,
    *,
    event_store: SQLiteEventStore,
) -> tuple[OwnedGeneratedSecretRef, ...]:
    provenances = bound_stored_secret_provenances(event_store)
    owned_refs: list[OwnedGeneratedSecretRef] = []
    for secret_ref in record.secret_refs.values():
        owned_ref = generated_connection_secret_ref_candidate(
            connection_id=record.connection_id,
            secret_ref=secret_ref,
        )
        if (
            owned_ref is not None
            and (
                str(owned_ref.secret_ref),
                record.connection_id,
                owned_ref.requirement_name,
            )
            in provenances
        ):
            owned_refs.append(owned_ref)
    return tuple(owned_refs)


def generated_connection_secret_ref_candidate(
    *,
    connection_id: str,
    secret_ref: str,
) -> OwnedGeneratedSecretRef | None:
    try:
        ref = SecretRef.parse(secret_ref)
    except SecretRefValidationError:
        return None

    if ref.namespace != "os":
        return None

    expected_prefix = f"{connection_id}."
    if not ref.name.startswith(expected_prefix):
        return None

    requirement_name = ref.name.removeprefix(expected_prefix)
    if not requirement_name:
        return None
    try:
        validate_secret_requirement_name(requirement_name)
    except SecretLifecycleValidationError:
        return None

    return OwnedGeneratedSecretRef(secret_ref=ref, requirement_name=requirement_name)


def bound_stored_secret_provenances(
    event_store: SQLiteEventStore,
) -> frozenset[tuple[str, str, str]]:
    provenances: set[tuple[str, str, str]] = set()
    for event in event_store.list_events_by_type(event_types=(SECRET_STORED_EVENT_TYPE,)):
        if event.source != SECRET_EVENT_SOURCE:
            continue
        payload = parse_secret_stored_payload(event.payload)
        binding = payload.get("connection_binding")
        if binding is None:
            continue
        provenances.add(
            (
                payload["secret_ref"],
                binding["connection_id"],
                binding["requirement_name"],
            )
        )
    return frozenset(provenances)


def resolve_secret_cleanup_vault(vault: SecretCleanupVault | None) -> SecretCleanupVault:
    if vault is not None:
        return vault
    return default_secret_vault_registry()


def delete_owned_generated_secret_refs(
    owned_secret_refs: Iterable[OwnedGeneratedSecretRef],
    *,
    vault: SecretCleanupVault,
) -> None:
    for owned_ref in owned_secret_refs:
        try:
            vault.delete_secret(owned_ref.secret_ref)
        except SecretVaultError:
            raise SecretCommandError("secret vault operation failed.") from None


def delete_connection_with_secret_events(
    *,
    connection,
    service: ConnectionLifecycleService,
    owned_secret_refs: Iterable[OwnedGeneratedSecretRef],
    connection_id: str,
    connection_origin: ConnectionOrigin,
    secret_origin: SecretOrigin,
    actor_id: str | None,
    require_local_cleanup=None,
) -> ConnectionDeleteResult:
    event_store = SQLiteEventStore(connection)
    transactions = SQLiteUnitOfWork(connection)
    with transactions.transaction():
        if require_local_cleanup is not None and require_local_cleanup() is not None:
            raise SecretCommandError("connection credential cleanup is incomplete.")
        for owned_ref in owned_secret_refs:
            event_store.append(
                event_type=SECRET_DELETED_EVENT_TYPE,
                actor_id=actor_id,
                source=SECRET_EVENT_SOURCE,
                payload=secret_deleted_payload(
                    secret_ref=str(owned_ref.secret_ref),
                    connection_id=connection_id,
                    requirement_name=owned_ref.requirement_name,
                    origin=secret_origin,
                ),
            )
        return service.delete_in_current_transaction(
            connection_id=connection_id,
            origin=connection_origin,
            actor_id=actor_id,
        )
