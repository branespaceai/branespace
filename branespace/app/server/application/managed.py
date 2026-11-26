"""Compose the bounded private-conversation managed service profile.

This profile does not start local background workers or expose personal routes.
It proves live authority and replaceable storage before further managed
operations are admitted individually.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TypeVar
from uuid import UUID

from branespace.app.services.agents.runs.managed.runtime_contracts import (
    ManagedRuntimeContractsUnavailable,
    RegisteredManagedContracts,
    require_managed_runtime_contracts_current,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionNotFound,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ARCHIVE_COMMAND,
    AGENT_SESSION_RENAME_COMMAND,
    AGENT_SESSION_RESTORE_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.private_deletions import (
    delete_owned_conversation_in_transaction,
    reconcile_owned_content_deletions_in_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.private_mutations import (
    mutate_owned_conversation_in_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.private_receipts import (
    inspect_private_metadata_receipt,
)
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
    get_private_conversation_in_transaction,
    list_private_conversations_in_transaction,
)
from branespace.app.services.agents.sessions.projections.private_history import (
    read_private_history_in_transaction,
)
from branespace.app.services.governance.managed_access.access_token import (
    ManagedAccessTokenVerifier,
)
from branespace.app.services.governance.managed_access.config import ManagedAuthenticationError
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE,
    AgentRunCompositionPresetStatus,
    AgentRunCompositionPresetValidationError,
    require_current_preset,
    validate_preset_id,
)
from branespace.kernel.domain.agents.sessions.deletion import ConversationDeletionError
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AgentSessionRecord,
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyValidationError,
)
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.governance.managed_identity import (
    ManagedIdentityDenied,
    ManagedIdentityError,
)
from branespace.kernel.domain.substrate.branes import BraneValidationError
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.substrate.namespace import (
    ManagedRuntimeHandle,
    NamespaceAdmissionError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
    TransactionOutcomeUnknownError,
    TransactionScope,
)
from branespace.surfaces.http.features.governance.managed_access.contracts import (
    MANAGED_CONVERSATION_CONTRACT,
    ManagedConversationCreated,
    ManagedConversationDeleted,
    ManagedConversationMetadata,
    ManagedConversationPreset,
    ManagedConversationPresetPage,
    ManagedDeploymentCandidate,
    ManagedEndpointError,
    ManagedMetadataInspection,
    ManagedProfile,
)

_Result = TypeVar("_Result")


class ManagedConversationApplication:
    def __init__(
        self,
        *,
        storage: ConversationStorageProvider,
        namespace: ManagedRuntimeHandle,
        authentication: ManagedAccessTokenVerifier,
        clock: Callable[[], float] = time.time,
        objects: LocalObjectStore | None = None,
        contracts: RegisteredManagedContracts | None = None,
    ) -> None:
        self._storage = storage
        self._namespace = namespace
        self._authentication = authentication
        self._clock = clock
        self._objects = objects
        self._contracts = contracts

    def inspect_metadata_operation(
        self,
        *,
        authorization,
        contract,
        store_id,
        history_id,
        operation_id,
        action,
        conversation_id,
    ) -> ManagedMetadataInspection:
        try:
            if (
                action not in {"create", "rename", "archive", "restore", "delete"}
                or str(UUID(operation_id)) != operation_id
                or (action == "create") != (conversation_id is None)
                or (conversation_id is not None and str(UUID(conversation_id)) != conversation_id)
            ):
                raise ValueError
        except TypeError, ValueError, AttributeError:
            raise ManagedEndpointError("invalid_request") from None

        def inspect(session, transaction, scope):
            stamp = self._namespace.stamp
            subject = inspect_private_metadata_receipt(
                session=session,
                transaction_scope=transaction,
                principal_scope=scope,
                authority_scope=f"managed:{stamp.store_id}:{stamp.history_id}",
                now=datetime.fromtimestamp(self._clock(), UTC),
                action=action,
                operation_id=operation_id,
                conversation_id=conversation_id,
            )
            return ManagedMetadataInspection(
                operation_id,
                action,
                subject if action == "create" else conversation_id,
                "confirmed" if subject is not None else "unresolved",
                MANAGED_CONVERSATION_CONTRACT,
                stamp.store_id,
                stamp.history_id,
                scope.principal_id,
                scope.private_space_id,
            )

        return self._execute(authorization, contract, store_id, history_id, inspect)

    def presets(
        self, *, authorization, contract, store_id, history_id, limit=50, after_preset_id=None
    ) -> ManagedConversationPresetPage:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ManagedEndpointError("invalid_request")
        try:
            if after_preset_id is not None:
                validate_preset_id(after_preset_id)
        except AgentRunCompositionPresetValidationError:
            raise ManagedEndpointError("invalid_request") from None

        def catalog(session, transaction, _principal):
            facts = require_managed_runtime_contracts_current(session, transaction, self._contracts)
            if facts.execution_profile != AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE:
                raise ManagedRuntimeContractsUnavailable("Managed preset profile is unavailable.")
            # Canonical heads select the scan. A forged projection status cannot
            # hide an active preset, or expose an obsolete/deleted preset.
            heads = session.presets.list_latest_events(
                limit=limit + 1, after_preset_id=after_preset_id
            )
            values = []
            for event in heads[:limit]:
                identity = validate_preset_id(event.payload.get("preset_id"))
                record = require_current_preset(session.presets.get(identity), event)
                document = record.document
                if record.status is AgentRunCompositionPresetStatus.ACTIVE and (
                    document.agent_provider_id,
                    document.agent_provider_plugin_id,
                    document.model_provider_id,
                    document.model_provider_plugin_id,
                    document.model_id,
                ) == (
                    facts.agent_provider_id,
                    facts.agent_provider_plugin_id,
                    facts.model_provider_id,
                    facts.model_provider_plugin_id,
                    facts.selected_model_id,
                ):
                    values.append(
                        ManagedConversationPreset(identity, record.revision, document.display_name)
                    )
            # A page may be empty and still have a continuation. Filtering never
            # loops through further pages under a single admission permit.
            next_after = (
                validate_preset_id(heads[limit - 1].payload.get("preset_id"))
                if len(heads) > limit
                else None
            )
            return ManagedConversationPresetPage(tuple(values), next_after)

        return self._execute(authorization, contract, store_id, history_id, catalog)

    def deployment(self) -> ManagedDeploymentCandidate:
        """Public candidate facts grant no enrollment, issuer trust or resource access."""
        try:
            with (
                self._storage.session() as session,
                self._namespace.admission(session),
                session.transactions.transaction() as transaction,
            ):
                session.require_participants(transaction)
                self._namespace.validate_transaction(session, transaction)
                stamp = self._namespace.stamp
                return ManagedDeploymentCandidate(
                    stamp.store_id, stamp.history_id, (MANAGED_CONVERSATION_CONTRACT,)
                )
        except ConversationStorageError, NamespaceAdmissionError, TransactionError:
            raise ManagedEndpointError("unavailable") from None

    def profile(
        self, *, authorization: str, contract: str, store_id: str, history_id: str
    ) -> ManagedProfile:
        if _fixed_metadata_eligible(self):
            result = self._inspect(
                kind="profile",
                authorization=authorization,
                contract=contract,
                store_id=store_id,
                history_id=history_id,
            )
            scope = result.membership.principal_scope
            return ManagedProfile(
                scope.principal_id,
                scope.private_space_id,
                self._namespace.stamp.store_id,
                self._namespace.stamp.history_id,
            )
        return self._execute(
            authorization,
            contract,
            store_id,
            history_id,
            lambda _session, _transaction, scope: ManagedProfile(
                scope.principal_id,
                scope.private_space_id,
                self._namespace.stamp.store_id,
                self._namespace.stamp.history_id,
            ),
        )

    def create(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        idempotency_key: str,
    ) -> ManagedConversationCreated:
        def create(session, transaction, scope):
            stamp = self._namespace.stamp
            record, duplicate = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=scope,
                clock=lambda: datetime.fromtimestamp(self._clock(), UTC),
                authority_scope=f"managed:{stamp.store_id}:{stamp.history_id}",
                idempotency_key=idempotency_key,
            )
            return ManagedConversationCreated(_metadata(record), duplicate)

        return self._execute(authorization, contract, store_id, history_id, create)

    def list(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        limit: int,
        include_archived: bool = False,
    ) -> tuple[ManagedConversationMetadata, ...]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ManagedEndpointError("invalid_request")
        if type(include_archived) is not bool:
            raise ManagedEndpointError("invalid_request")
        if _fixed_metadata_eligible(self):
            result = self._inspect(
                kind="list",
                authorization=authorization,
                contract=contract,
                store_id=store_id,
                history_id=history_id,
                limit=limit,
                include_archived=include_archived,
            )
            return tuple(_metadata(record) for record in result.records)
        return self._execute(
            authorization,
            contract,
            store_id,
            history_id,
            lambda session, transaction, scope: tuple(
                _metadata(record)
                for record in list_private_conversations_in_transaction(
                    session=session,
                    transaction_scope=transaction,
                    principal_scope=scope,
                    limit=limit,
                    include_archived=include_archived,
                )
            ),
        )

    def get(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        conversation_id: str,
    ) -> ManagedConversationMetadata:
        if _fixed_metadata_eligible(self):
            result = self._inspect(
                kind="get",
                authorization=authorization,
                contract=contract,
                store_id=store_id,
                history_id=history_id,
                conversation_id=conversation_id,
            )
            if not result.records:
                raise ManagedEndpointError("not_found")
            return _metadata(result.records[0])

        def get(session, transaction, scope):
            record = get_private_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=scope,
                conversation_id=conversation_id,
            )
            if record is None:
                raise ManagedEndpointError("not_found")
            return _metadata(record)

        return self._execute(authorization, contract, store_id, history_id, get)

    def delete(
        self,
        *,
        authorization,
        contract,
        store_id,
        history_id,
        conversation_id,
        idempotency_key,
    ):
        def remove(session, transaction, scope):
            stamp = self._namespace.stamp
            result = delete_owned_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=scope,
                clock=lambda: datetime.fromtimestamp(self._clock(), UTC),
                conversation_id=conversation_id,
                authority_scope=f"managed:{stamp.store_id}:{stamp.history_id}",
                idempotency_key=idempotency_key,
                actor_id=scope.principal_id,
                origin="managed.http",
            )
            return ManagedConversationDeleted(
                conversation_id,
                result.duplicate,
                result.content_cleanup_pending,
            )

        result = self._execute(authorization, contract, store_id, history_id, remove)
        if result.content_cleanup_pending and self._objects is not None:
            try:
                cleanup = self.cleanup(
                    authorization=authorization,
                    contract=contract,
                    store_id=store_id,
                    history_id=history_id,
                    conversation_id=conversation_id,
                )
                return ManagedConversationDeleted(
                    conversation_id,
                    result.duplicate,
                    cleanup.content_cleanup_pending,
                )
            except ManagedEndpointError:
                # Logical deletion is confirmed. Separate cleanup failure,
                # revocation or lost acknowledgement leaves resumable work.
                pass
        return result

    def cleanup(self, *, authorization, contract, store_id, history_id, conversation_id):
        def reconcile(session, transaction, scope):
            if self._objects is None:
                raise AgentSessionUnavailable("Service conversation object custody is unavailable.")
            pending = reconcile_owned_content_deletions_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=scope,
                conversation_id=conversation_id,
                objects=self._objects,
            )
            return ManagedConversationDeleted(conversation_id, False, pending > 0)

        return self._execute(authorization, contract, store_id, history_id, reconcile)

    def history(
        self,
        *,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        conversation_id: str,
        before_sequence: int | None = None,
    ):
        if before_sequence is not None and (
            type(before_sequence) is not int or not 1 <= before_sequence <= 2**63 - 1
        ):
            raise ManagedEndpointError("invalid_request")
        return self._execute(
            authorization,
            contract,
            store_id,
            history_id,
            lambda session, transaction, scope: read_private_history_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=scope,
                conversation_id=conversation_id,
                before_sequence=before_sequence,
                store_id=store_id,
                history_id=history_id,
            ),
        )

    def rename(self, *, conversation_id: str, title: str, idempotency_key: str, **authority):
        return self._mutate_metadata(
            conversation_id=conversation_id,
            title=title,
            archived=None,
            command_name=AGENT_SESSION_RENAME_COMMAND,
            event_type=AGENT_SESSION_RENAMED_EVENT_TYPE,
            idempotency_key=idempotency_key,
            **authority,
        )

    def archive(self, *, conversation_id: str, idempotency_key: str, **authority):
        return self._mutate_metadata(
            conversation_id=conversation_id,
            title=None,
            archived=True,
            command_name=AGENT_SESSION_ARCHIVE_COMMAND,
            event_type=AGENT_SESSION_ARCHIVED_EVENT_TYPE,
            idempotency_key=idempotency_key,
            **authority,
        )

    def restore(self, *, conversation_id: str, idempotency_key: str, **authority):
        return self._mutate_metadata(
            conversation_id=conversation_id,
            title=None,
            archived=False,
            command_name=AGENT_SESSION_RESTORE_COMMAND,
            event_type=AGENT_SESSION_RESTORED_EVENT_TYPE,
            idempotency_key=idempotency_key,
            **authority,
        )

    def _mutate_metadata(
        self,
        *,
        authorization,
        contract,
        store_id,
        history_id,
        conversation_id,
        title,
        archived,
        command_name,
        event_type,
        idempotency_key,
    ):
        def mutate(session, transaction, scope):
            stamp = self._namespace.stamp
            record, duplicate = mutate_owned_conversation_in_transaction(
                session=session,
                transaction_scope=transaction,
                principal_scope=scope,
                clock=lambda: datetime.fromtimestamp(self._clock(), UTC),
                conversation_id=conversation_id,
                title=title,
                archived=archived,
                command_name=command_name,
                event_type=event_type,
                authority_scope=f"managed:{stamp.store_id}:{stamp.history_id}",
                idempotency_key=idempotency_key,
                actor_id=scope.principal_id,
                origin="managed.http",
            )
            return ManagedConversationCreated(_metadata(record), duplicate)

        return self._execute(authorization, contract, store_id, history_id, mutate)

    def _execute(
        self,
        authorization: str,
        contract: str,
        store_id: str,
        history_id: str,
        operation: Callable[
            [ConversationStorageSession, TransactionScope, PrincipalScope], _Result
        ],
    ) -> _Result:
        from branespace.app.services.governance.managed_access.admission import (
            execute_managed_human,
        )

        with _managed_endpoint_errors():
            return execute_managed_human(
                storage=self._storage,
                namespace=self._namespace,
                authentication=self._authentication,
                clock=self._clock,
                authorization=authorization,
                contract=contract,
                expected_contract=MANAGED_CONVERSATION_CONTRACT,
                store_id=store_id,
                history_id=history_id,
                operation=lambda session, transaction, membership, _proof: operation(
                    session, transaction, membership.principal_scope
                ),
            )

    def _inspect(self, *, kind, **authority):
        from branespace.app.services.governance.managed_access.admission import (
            inspect_managed_human,
        )

        with _managed_endpoint_errors():
            try:
                return inspect_managed_human(
                    storage=self._storage,
                    namespace=self._namespace,
                    authentication=self._authentication,
                    expected_contract=MANAGED_CONVERSATION_CONTRACT,
                    kind=kind,
                    **authority,
                )
            except CoreStorageUnavailable:
                raise ManagedEndpointError("unavailable") from None


_ORIGINAL_MANAGED_EXECUTE = ManagedConversationApplication._execute


def _fixed_metadata_eligible(application):
    return (
        type(application) is ManagedConversationApplication
        and application._clock is time.time
        and getattr(application._execute, "__func__", None) is _ORIGINAL_MANAGED_EXECUTE
    )


@contextmanager
def _managed_endpoint_errors():
    try:
        yield
    except ManagedEndpointError:
        raise
    except ManagedAuthenticationError:
        raise ManagedEndpointError("authentication_required") from None
    except ManagedIdentityDenied:
        raise ManagedEndpointError("membership_required") from None
    except TransactionOutcomeUnknownError:
        # Never turn a lost commit acknowledgement into a retryable abort.
        raise ManagedEndpointError("outcome_unknown") from None
    except AgentSessionConflict:
        raise ManagedEndpointError("conflict") from None
    except AgentSessionNotFound:
        raise ManagedEndpointError("not_found") from None
    except (
        ConversationStorageError,
        NamespaceAdmissionError,
        TransactionError,
        ManagedIdentityError,
        ResourceAuthorityError,
        AgentSessionUnavailable,
        BraneValidationError,
        EventValidationError,
        AgentSessionTurnValidationError,
        CommandIdempotencyValidationError,
        ConversationDeletionError,
        AgentRunCompositionPresetValidationError,
        ManagedRuntimeContractsUnavailable,
    ):
        raise ManagedEndpointError("unavailable") from None


def _metadata(record: AgentSessionRecord) -> ManagedConversationMetadata:
    return ManagedConversationMetadata(
        conversation_id=record.conversation_id,
        created_at=record.created_at,
        updated_at=record.updated_at,
        title=record.title_override,
        archived=record.archived,
        revision=record.session_revision,
    )
