from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from branespace.kernel.domain.extensions.registry_sources import (
    MAX_ACTIVE_PLUGIN_REGISTRY_SOURCES,
    PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,
    PLUGIN_REGISTRY_SOURCE_DELETED_EVENT_TYPE,
    PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
    PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,
    PluginRegistrySourceDocument,
    PluginRegistrySourceRecord,
    PluginRegistrySourceStatus,
    new_plugin_registry_source_revision,
    plugin_registry_source_event_payload,
    validate_plugin_registry_command_origin,
    validate_plugin_registry_source_id,
    validate_plugin_registry_source_revision,
    validate_plugin_registry_timestamp,
)
from branespace.kernel.domain.substrate.events import validate_optional_actor_id
from branespace.kernel.ports.extensions.plugin_registry_sources import (
    PluginRegistrySourceStore,
    PluginRegistrySourceStoreRevisionConflict,
    PluginRegistrySourceStoreUniquenessConflict,
)
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import TransactionManager


class PluginRegistrySourceError(RuntimeError):
    """Base error for registry-source lifecycle commands."""


class PluginRegistrySourceNotFound(PluginRegistrySourceError):
    pass


class PluginRegistrySourceRevisionConflict(PluginRegistrySourceError):
    pass


class PluginRegistrySourceDeleted(PluginRegistrySourceError):
    pass


class PluginRegistrySourceIdentityChanged(PluginRegistrySourceError):
    pass


class PluginRegistrySourceUniquenessConflict(PluginRegistrySourceError):
    pass


class PluginRegistrySourceCapacityExceeded(PluginRegistrySourceError):
    pass


@dataclass(frozen=True, slots=True)
class PluginRegistrySourceMutationResult:
    record: PluginRegistrySourceRecord
    changed: bool


class PluginRegistrySourceService:
    def __init__(
        self,
        *,
        sources: PluginRegistrySourceStore,
        events: EventAppender,
        transactions: TransactionManager,
        revision_factory: Callable[[], str] = new_plugin_registry_source_revision,
    ) -> None:
        self._sources = sources
        self._events = events
        self._transactions = transactions
        self._revision_factory = revision_factory

    def create(
        self,
        *,
        source_id: str,
        document: PluginRegistrySourceDocument,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> PluginRegistrySourceMutationResult:
        source_id = validate_plugin_registry_source_id(source_id)
        timestamp = validate_plugin_registry_timestamp(timestamp)
        command_origin = validate_plugin_registry_command_origin(command_origin)
        validate_optional_actor_id(actor_id)
        with self._transactions.transaction():
            existing = self._sources.get(source_id)
            if existing is not None:
                if (
                    existing.status is PluginRegistrySourceStatus.ACTIVE
                    and existing.document == document
                ):
                    return PluginRegistrySourceMutationResult(record=existing, changed=False)
                if existing.status is PluginRegistrySourceStatus.DELETED:
                    raise PluginRegistrySourceDeleted(
                        "registry source id was deleted and cannot be reused."
                    )
                raise PluginRegistrySourceRevisionConflict(
                    "registry source id already identifies another document."
                )
            active_sources = self._sources.list_records(
                limit=MAX_ACTIVE_PLUGIN_REGISTRY_SOURCES + 1,
                after_source_id=None,
                include_deleted=False,
            )
            if len(active_sources) >= MAX_ACTIVE_PLUGIN_REGISTRY_SOURCES:
                raise PluginRegistrySourceCapacityExceeded(
                    "at most 100 non-deleted registry sources may be configured."
                )
            prospective = PluginRegistrySourceRecord(
                source_id=source_id,
                document=document,
                revision=self._new_revision(),
                status=PluginRegistrySourceStatus.ACTIVE,
                created_at=timestamp,
                updated_at=timestamp,
            )
            self._append_event(
                event_type=PLUGIN_REGISTRY_SOURCE_CREATED_EVENT_TYPE,
                record=prospective,
                previous_revision=None,
                command_origin=command_origin,
                actor_id=actor_id,
            )
            try:
                projected = self._sources.create(record=prospective)
            except PluginRegistrySourceStoreUniquenessConflict as exc:
                raise PluginRegistrySourceUniquenessConflict(
                    "an active registry source already reserves this registry id or base URL."
                ) from exc
            self._require_matching_projection(projected, prospective)
            return PluginRegistrySourceMutationResult(record=projected, changed=True)

    def replace(
        self,
        *,
        source_id: str,
        expected_revision: str,
        document: PluginRegistrySourceDocument,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> PluginRegistrySourceMutationResult:
        source_id = validate_plugin_registry_source_id(source_id)
        expected_revision = validate_plugin_registry_source_revision(expected_revision)
        timestamp = validate_plugin_registry_timestamp(timestamp)
        command_origin = validate_plugin_registry_command_origin(command_origin)
        validate_optional_actor_id(actor_id)
        with self._transactions.transaction():
            existing = self._required_active(source_id)
            self._require_revision(existing, expected_revision)
            if existing.document.immutable_identity() != document.immutable_identity():
                raise PluginRegistrySourceIdentityChanged(
                    "registry identity, endpoints, protocol, access, or trusted keys changed; "
                    "create a new source id."
                )
            if existing.document == document:
                return PluginRegistrySourceMutationResult(record=existing, changed=False)
            self._require_monotonic_timestamp(existing, timestamp)
            prospective = PluginRegistrySourceRecord(
                source_id=source_id,
                document=document,
                revision=self._new_revision(),
                status=PluginRegistrySourceStatus.ACTIVE,
                created_at=existing.created_at,
                updated_at=timestamp,
            )
            self._append_event(
                event_type=PLUGIN_REGISTRY_SOURCE_REPLACED_EVENT_TYPE,
                record=prospective,
                previous_revision=existing.revision,
                command_origin=command_origin,
                actor_id=actor_id,
            )
            try:
                projected = self._sources.replace(
                    record=prospective,
                    expected_revision=existing.revision,
                )
            except PluginRegistrySourceStoreRevisionConflict as exc:
                raise PluginRegistrySourceRevisionConflict(
                    "registry source revision changed."
                ) from exc
            self._require_matching_projection(projected, prospective)
            return PluginRegistrySourceMutationResult(record=projected, changed=True)

    def delete(
        self,
        *,
        source_id: str,
        expected_revision: str,
        timestamp: str,
        command_origin: str,
        actor_id: str | None,
    ) -> PluginRegistrySourceMutationResult:
        source_id = validate_plugin_registry_source_id(source_id)
        expected_revision = validate_plugin_registry_source_revision(expected_revision)
        timestamp = validate_plugin_registry_timestamp(timestamp)
        command_origin = validate_plugin_registry_command_origin(command_origin)
        validate_optional_actor_id(actor_id)
        with self._transactions.transaction():
            existing = self._sources.get(source_id)
            if existing is None:
                raise PluginRegistrySourceNotFound("registry source was not found.")
            self._require_revision(existing, expected_revision)
            if existing.status is PluginRegistrySourceStatus.DELETED:
                return PluginRegistrySourceMutationResult(record=existing, changed=False)
            self._require_monotonic_timestamp(existing, timestamp)
            prospective = PluginRegistrySourceRecord(
                source_id=source_id,
                document=existing.document,
                revision=self._new_revision(),
                status=PluginRegistrySourceStatus.DELETED,
                created_at=existing.created_at,
                updated_at=timestamp,
                deleted_at=timestamp,
            )
            self._append_event(
                event_type=PLUGIN_REGISTRY_SOURCE_DELETED_EVENT_TYPE,
                record=prospective,
                previous_revision=existing.revision,
                command_origin=command_origin,
                actor_id=actor_id,
            )
            try:
                projected = self._sources.mark_deleted(
                    record=prospective,
                    expected_revision=existing.revision,
                )
            except PluginRegistrySourceStoreRevisionConflict as exc:
                raise PluginRegistrySourceRevisionConflict(
                    "registry source revision changed."
                ) from exc
            self._require_matching_projection(projected, prospective)
            return PluginRegistrySourceMutationResult(record=projected, changed=True)

    def _required_active(self, source_id: str) -> PluginRegistrySourceRecord:
        record = self._sources.get(source_id)
        if record is None:
            raise PluginRegistrySourceNotFound("registry source was not found.")
        if record.status is PluginRegistrySourceStatus.DELETED:
            raise PluginRegistrySourceDeleted("registry source was deleted.")
        return record

    def _append_event(
        self,
        *,
        event_type: str,
        record: PluginRegistrySourceRecord,
        previous_revision: str | None,
        command_origin: str,
        actor_id: str | None,
    ) -> None:
        self._events.append(
            event_type=event_type,
            actor_id=actor_id,
            source=PLUGIN_REGISTRY_SOURCE_EVENT_SOURCE,
            payload=plugin_registry_source_event_payload(
                record,
                previous_revision=previous_revision,
                command_origin=command_origin,
            ),
        )

    def _new_revision(self) -> str:
        return validate_plugin_registry_source_revision(self._revision_factory())

    @staticmethod
    def _require_revision(record: PluginRegistrySourceRecord, expected_revision: str) -> None:
        if record.revision != expected_revision:
            raise PluginRegistrySourceRevisionConflict("registry source revision changed.")

    @staticmethod
    def _require_monotonic_timestamp(
        record: PluginRegistrySourceRecord,
        timestamp: str,
    ) -> None:
        if timestamp < record.updated_at:
            raise PluginRegistrySourceRevisionConflict(
                "registry source mutation timestamp precedes its current revision."
            )

    @staticmethod
    def _require_matching_projection(
        projected: PluginRegistrySourceRecord,
        prospective: PluginRegistrySourceRecord,
    ) -> None:
        if projected != prospective:
            raise PluginRegistrySourceError(
                "registry source projection diverged from its canonical event."
            )
