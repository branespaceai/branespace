from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionDefaultRecord,
    ConnectionOrigin,
    ConnectionRecord,
    ConnectionStatus,
    ConnectionValidationError,
    connection_created_payload,
    connection_default_set_payload,
    connection_deleted_payload,
    connection_disabled_payload,
    connection_updated_payload,
    validate_connection_id,
)
from branespace.kernel.domain.substrate.events import (
    EventValidationError,
    require_non_empty,
)
from branespace.kernel.ports.substrate.connections import ConnectionStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import TransactionManager


@dataclass(frozen=True)
class ConnectionDisableResult:
    record: ConnectionRecord | None
    connection_found: bool
    already_disabled: bool
    already_deleted: bool


@dataclass(frozen=True)
class ConnectionDeleteResult:
    record: ConnectionRecord | None
    connection_found: bool
    already_deleted: bool


class ConnectionLifecycleService:
    def __init__(
        self,
        *,
        connections: ConnectionStore,
        events: EventAppender,
        transactions: TransactionManager,
    ) -> None:
        self._connections = connections
        self._events = events
        self._transactions = transactions

    def create(
        self,
        *,
        connection_id: str,
        display_name: str,
        connection_type_id: str,
        declaring_plugin_id: str,
        connection_type_digest: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
        origin: ConnectionOrigin,
        actor_id: str | None,
    ) -> ConnectionRecord:
        self._validate_actor_id(actor_id)
        payload = connection_created_payload(
            connection_id=connection_id,
            display_name=display_name,
            connection_type_id=connection_type_id,
            declaring_plugin_id=declaring_plugin_id,
            connection_type_digest=connection_type_digest,
            settings=settings,
            secret_refs=secret_refs,
            origin=origin,
        )

        with self._transactions.transaction():
            return self._create_payload_in_current_transaction(payload=payload, actor_id=actor_id)

    def create_in_current_transaction(
        self,
        *,
        connection_id: str,
        display_name: str,
        connection_type_id: str,
        declaring_plugin_id: str,
        connection_type_digest: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
        origin: ConnectionOrigin,
        actor_id: str | None,
    ) -> ConnectionRecord:
        self._validate_actor_id(actor_id)
        payload = connection_created_payload(
            connection_id=connection_id,
            display_name=display_name,
            connection_type_id=connection_type_id,
            declaring_plugin_id=declaring_plugin_id,
            connection_type_digest=connection_type_digest,
            settings=settings,
            secret_refs=secret_refs,
            origin=origin,
        )
        return self._create_payload_in_current_transaction(payload=payload, actor_id=actor_id)

    def update(
        self,
        *,
        connection_id: str,
        display_name: str,
        connection_type_id: str,
        declaring_plugin_id: str,
        connection_type_digest: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
        origin: ConnectionOrigin,
        actor_id: str | None,
    ) -> ConnectionRecord:
        self._validate_actor_id(actor_id)
        payload = connection_updated_payload(
            connection_id=connection_id,
            display_name=display_name,
            connection_type_id=connection_type_id,
            declaring_plugin_id=declaring_plugin_id,
            connection_type_digest=connection_type_digest,
            settings=settings,
            secret_refs=secret_refs,
            origin=origin,
        )

        with self._transactions.transaction():
            existing = self._required_record(connection_id)
            if existing.status is ConnectionStatus.DELETED:
                raise ConnectionValidationError("connection is deleted.")
            if existing.connection_type_id != payload["connection_type_id"]:
                raise ConnectionValidationError("connection type mismatch.")
            if existing.declaring_plugin_id != payload["declaring_plugin_id"]:
                raise ConnectionValidationError("declaring plugin mismatch.")

            record = self._connections.update(
                connection_id=payload["connection_id"],
                display_name=payload["display_name"],
                connection_type_id=payload["connection_type_id"],
                declaring_plugin_id=payload["declaring_plugin_id"],
                connection_type_digest=payload["connection_type_digest"],
                settings=payload["settings"],
                secret_refs=payload["secret_refs"],
            )
            self._events.append(
                event_type=CONNECTION_UPDATED_EVENT_TYPE,
                actor_id=actor_id,
                source=CONNECTION_EVENT_SOURCE,
                payload=payload,
            )
            return record

    def disable(
        self,
        *,
        connection_id: str,
        origin: ConnectionOrigin,
        actor_id: str | None,
    ) -> ConnectionDisableResult:
        self._validate_actor_id(actor_id)
        payload = connection_disabled_payload(connection_id=connection_id, origin=origin)

        with self._transactions.transaction():
            existing = self._connections.get(validate_connection_id(connection_id))
            if existing is None:
                return ConnectionDisableResult(
                    record=None,
                    connection_found=False,
                    already_disabled=False,
                    already_deleted=False,
                )
            if existing.status is ConnectionStatus.DISABLED:
                return ConnectionDisableResult(
                    record=existing,
                    connection_found=True,
                    already_disabled=True,
                    already_deleted=False,
                )
            if existing.status is ConnectionStatus.DELETED:
                return ConnectionDisableResult(
                    record=existing,
                    connection_found=True,
                    already_disabled=False,
                    already_deleted=True,
                )

            record = self._connections.mark_disabled(connection_id=connection_id)
            self._events.append(
                event_type=CONNECTION_DISABLED_EVENT_TYPE,
                actor_id=actor_id,
                source=CONNECTION_EVENT_SOURCE,
                payload=payload,
            )
            return ConnectionDisableResult(
                record=record,
                connection_found=True,
                already_disabled=False,
                already_deleted=False,
            )

    def delete(
        self,
        *,
        connection_id: str,
        origin: ConnectionOrigin,
        actor_id: str | None,
    ) -> ConnectionDeleteResult:
        self._validate_actor_id(actor_id)
        payload = connection_deleted_payload(connection_id=connection_id, origin=origin)

        with self._transactions.transaction():
            return self._delete_payload_in_current_transaction(payload=payload, actor_id=actor_id)

    def delete_in_current_transaction(
        self,
        *,
        connection_id: str,
        origin: ConnectionOrigin,
        actor_id: str | None,
    ) -> ConnectionDeleteResult:
        self._validate_actor_id(actor_id)
        payload = connection_deleted_payload(connection_id=connection_id, origin=origin)
        return self._delete_payload_in_current_transaction(payload=payload, actor_id=actor_id)

    def set_global_default(
        self,
        *,
        connection_type_id: str,
        connection_id: str,
        origin: ConnectionOrigin,
        actor_id: str | None,
    ) -> ConnectionDefaultRecord:
        self._validate_actor_id(actor_id)
        payload = connection_default_set_payload(
            connection_type_id=connection_type_id,
            connection_id=connection_id,
            origin=origin,
        )

        with self._transactions.transaction():
            return self._set_global_default_payload_in_current_transaction(
                payload=payload,
                actor_id=actor_id,
            )

    def set_global_default_in_current_transaction(
        self,
        *,
        connection_type_id: str,
        connection_id: str,
        origin: ConnectionOrigin,
        actor_id: str | None,
    ) -> ConnectionDefaultRecord:
        self._validate_actor_id(actor_id)
        payload = connection_default_set_payload(
            connection_type_id=connection_type_id,
            connection_id=connection_id,
            origin=origin,
        )
        return self._set_global_default_payload_in_current_transaction(
            payload=payload,
            actor_id=actor_id,
        )

    def _create_payload_in_current_transaction(
        self,
        *,
        payload: Mapping[str, Any],
        actor_id: str | None,
    ) -> ConnectionRecord:
        if self._connections.get(payload["connection_id"]) is not None:
            raise ConnectionValidationError("connection already exists.")

        record = self._connections.create(
            connection_id=payload["connection_id"],
            display_name=payload["display_name"],
            connection_type_id=payload["connection_type_id"],
            declaring_plugin_id=payload["declaring_plugin_id"],
            connection_type_digest=payload["connection_type_digest"],
            settings=payload["settings"],
            secret_refs=payload["secret_refs"],
        )
        self._events.append(
            event_type=CONNECTION_CREATED_EVENT_TYPE,
            actor_id=actor_id,
            source=CONNECTION_EVENT_SOURCE,
            payload=payload,
        )
        return record

    def _set_global_default_payload_in_current_transaction(
        self,
        *,
        payload: Mapping[str, Any],
        actor_id: str | None,
    ) -> ConnectionDefaultRecord:
        existing = self._required_record(payload["connection_id"])
        if existing.status is not ConnectionStatus.ACTIVE:
            raise ConnectionValidationError("default connection is unavailable.")
        if existing.connection_type_id != payload["connection_type_id"]:
            raise ConnectionValidationError("connection type mismatch.")

        record = self._connections.set_global_default(
            connection_type_id=payload["connection_type_id"],
            connection_id=payload["connection_id"],
        )
        self._events.append(
            event_type=CONNECTION_DEFAULT_SET_EVENT_TYPE,
            actor_id=actor_id,
            source=CONNECTION_EVENT_SOURCE,
            payload=payload,
        )
        return record

    def _delete_payload_in_current_transaction(
        self,
        *,
        payload: Mapping[str, Any],
        actor_id: str | None,
    ) -> ConnectionDeleteResult:
        connection_id = payload["connection_id"]
        existing = self._connections.get(connection_id)
        if existing is None:
            return ConnectionDeleteResult(
                record=None,
                connection_found=False,
                already_deleted=False,
            )
        if existing.status is ConnectionStatus.DELETED:
            return ConnectionDeleteResult(
                record=existing,
                connection_found=True,
                already_deleted=True,
            )

        record = self._connections.mark_deleted(connection_id=connection_id)
        self._events.append(
            event_type=CONNECTION_DELETED_EVENT_TYPE,
            actor_id=actor_id,
            source=CONNECTION_EVENT_SOURCE,
            payload=payload,
        )
        return ConnectionDeleteResult(
            record=record,
            connection_found=True,
            already_deleted=False,
        )

    def _required_record(self, connection_id: str) -> ConnectionRecord:
        record = self._connections.get(validate_connection_id(connection_id))
        if record is None:
            raise ConnectionValidationError(f"connection not found: {connection_id}.")
        return record

    def _validate_actor_id(self, actor_id: str | None) -> None:
        if actor_id is None:
            return
        try:
            require_non_empty("actor_id", actor_id)
        except EventValidationError as exc:
            raise ConnectionValidationError(str(exc)) from exc
