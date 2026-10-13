from __future__ import annotations

from pathlib import Path

from branespace.app.services.substrate_inspection.branes import BraneListResult, list_branes
from branespace.app.services.substrate_inspection.events import EventListResult, list_events
from branespace.app.services.substrate_inspection.objects import (
    ObjectInspectionResult,
    inspect_object,
)
from branespace.app.services.substrate_inspection.relations import (
    RelationListResult,
    list_relations,
)
from branespace.app.services.substrate_inspection.runtime import (
    JobListResult,
    MoveListResult,
    RunListResult,
    list_jobs,
    list_moves,
    list_runs,
)
from branespace.app.services.substrate_inspection.settings import SettingListResult, list_settings
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.extensions.configuration import PluginConfigurationProvider
from branespace.surfaces.http.features.substrate_inspection.contracts import (
    BraneListProjection,
    BraneProjection,
    EventListProjection,
    EventProjection,
    InvalidEventProjection,
    InvalidRelationProjection,
    JobListProjection,
    JobProjection,
    MoveListProjection,
    MoveProjection,
    ObjectInspectionProjection,
    RelationListProjection,
    RelationParticipantProjection,
    RelationProjection,
    RunListProjection,
    RunProjection,
    SettingListProjection,
    SettingProjection,
)


class AppBraneRegistryReader:
    def __init__(
        self, *, app_home: Path, storage_provider: ConversationStorageProvider | None = None
    ) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider

    def list_branes(self, *, limit: int) -> BraneListProjection:
        return brane_list_projection_from_result(
            list_branes(
                home=self._app_home,
                limit=limit,
                storage_provider=self._storage_provider,
            )
        )


def brane_list_projection_from_result(result: BraneListResult) -> BraneListProjection:
    return BraneListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        limit=result.limit,
        returned_count=result.returned_count,
        branes=tuple(
            BraneProjection(
                id=brane.id,
                brane_type=brane.brane_type,
                source_event_id=brane.source_event_id,
                created_at=brane.created_at,
            )
            for brane in result.branes
        ),
    )


class AppEventLedgerReader:
    def __init__(
        self, *, app_home: Path, storage_provider: ConversationStorageProvider | None = None
    ) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider

    def list_events(self, *, after_sequence: int, limit: int) -> EventListProjection:
        return event_list_projection_from_result(
            list_events(
                home=self._app_home,
                after_sequence=after_sequence,
                limit=limit,
                storage_provider=self._storage_provider,
            )
        )


def event_list_projection_from_result(result: EventListResult) -> EventListProjection:
    return EventListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        after_sequence=result.after_sequence,
        limit=result.limit,
        returned_count=result.returned_count,
        invalid_event_count=result.invalid_event_count,
        events=tuple(
            EventProjection(
                sequence=event.sequence,
                id=event.id,
                event_type=event.event_type,
                actor_id=event.actor_id,
                source=event.source,
                payload=event.payload,
                created_at=event.created_at,
            )
            for event in result.events
        ),
        invalid_events=tuple(
            InvalidEventProjection(
                sequence=event.sequence,
                event_id=event.event_id,
                event_type=event.event_type,
                created_at=event.created_at,
                error=event.error,
            )
            for event in result.invalid_events
        ),
    )


class AppObjectStoreReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def inspect_object(self, *, object_id: str) -> ObjectInspectionProjection:
        return object_inspection_projection_from_result(
            inspect_object(
                home=self._app_home,
                object_id=object_id,
            )
        )


def object_inspection_projection_from_result(
    result: ObjectInspectionResult,
) -> ObjectInspectionProjection:
    return ObjectInspectionProjection(
        object_id=result.object_id,
        exists=result.exists,
        size_bytes=result.size_bytes,
        object_error=result.object_error,
    )


class AppRelationRegistryReader:
    def __init__(
        self, *, app_home: Path, storage_provider: ConversationStorageProvider | None = None
    ) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider

    def list_relations(
        self,
        *,
        target_type: str,
        target_id: str,
        limit: int,
    ) -> RelationListProjection:
        return relation_list_projection_from_result(
            list_relations(
                home=self._app_home,
                target_type=target_type,
                target_id=target_id,
                limit=limit,
                storage_provider=self._storage_provider,
            )
        )


def relation_list_projection_from_result(
    result: RelationListResult,
) -> RelationListProjection:
    return RelationListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        target_type=result.target_type,
        target_id=result.target_id,
        limit=result.limit,
        returned_count=result.returned_count,
        invalid_relation_count=result.invalid_relation_count,
        relations=tuple(
            RelationProjection(
                id=relation.id,
                relation_type=relation.relation_type,
                source_event_id=relation.source_event_id,
                created_at=relation.created_at,
                weight=relation.weight,
                schema_version=relation.schema_version,
                participants=tuple(
                    RelationParticipantProjection(
                        role=participant.role,
                        target_type=participant.target_type,
                        target_id=participant.target_id,
                        position=participant.position,
                    )
                    for participant in relation.participants
                ),
            )
            for relation in result.relations
        ),
        invalid_relations=tuple(
            InvalidRelationProjection(
                relation_id=relation.relation_id,
                relation_type=relation.relation_type,
                source_event_id=relation.source_event_id,
                created_at=relation.created_at,
                error=relation.error,
            )
            for relation in result.invalid_relations
        ),
    )


class AppRuntimeReader:
    def __init__(
        self, *, app_home: Path, storage_provider: ConversationStorageProvider | None = None
    ) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider

    def list_jobs(self, *, limit: int) -> JobListProjection:
        return job_list_projection_from_result(
            list_jobs(
                home=self._app_home,
                limit=limit,
                storage_provider=self._storage_provider,
            )
        )

    def list_runs(self, *, job_id: str, limit: int) -> RunListProjection:
        return run_list_projection_from_result(
            list_runs(
                home=self._app_home,
                job_id=job_id,
                limit=limit,
                storage_provider=self._storage_provider,
            )
        )

    def list_moves(self, *, run_id: str, limit: int) -> MoveListProjection:
        return move_list_projection_from_result(
            list_moves(
                home=self._app_home,
                run_id=run_id,
                limit=limit,
                storage_provider=self._storage_provider,
            )
        )


def job_list_projection_from_result(result: JobListResult) -> JobListProjection:
    return JobListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        limit=result.limit,
        returned_count=result.returned_count,
        jobs=tuple(
            JobProjection(
                id=job.id,
                job_type=job.job_type,
                state=job.state,
                payload_keys=job.payload_keys,
                payload_redacted=job.payload_redacted,
                created_at=job.created_at,
                updated_at=job.updated_at,
            )
            for job in result.jobs
        ),
    )


def run_list_projection_from_result(result: RunListResult) -> RunListProjection:
    return RunListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        job_id=result.job_id,
        limit=result.limit,
        returned_count=result.returned_count,
        runs=tuple(
            RunProjection(
                id=run.id,
                job_id=run.job_id,
                state=run.state,
                created_at=run.created_at,
                updated_at=run.updated_at,
            )
            for run in result.runs
        ),
    )


def move_list_projection_from_result(result: MoveListResult) -> MoveListProjection:
    return MoveListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        run_id=result.run_id,
        limit=result.limit,
        returned_count=result.returned_count,
        moves=tuple(
            MoveProjection(
                id=move.id,
                run_id=move.run_id,
                sequence=move.sequence,
                move_type=move.move_type,
                state=move.state,
                payload_keys=move.payload_keys,
                payload_redacted=move.payload_redacted,
                created_at=move.created_at,
                updated_at=move.updated_at,
            )
            for move in result.moves
        ),
    )


class AppSettingRegistryReader:
    def __init__(self, *, app_home: Path, storage_provider: PluginConfigurationProvider) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider

    def list_settings(
        self,
        *,
        scope_type: str,
        scope_id: str,
        limit: int,
    ) -> SettingListProjection:
        return setting_list_projection_from_result(
            list_settings(
                home=self._app_home,
                storage_provider=self._storage_provider,
                scope_type=scope_type,
                scope_id=scope_id,
                limit=limit,
            )
        )


def setting_list_projection_from_result(
    result: SettingListResult,
) -> SettingListProjection:
    return SettingListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        scope_type=result.scope_type,
        scope_id=result.scope_id,
        limit=result.limit,
        returned_count=result.returned_count,
        settings=tuple(
            SettingProjection(
                scope_type=setting.scope_type,
                scope_id=setting.scope_id,
                key=setting.key,
                value=setting.value,
                created_at=setting.created_at,
                updated_at=setting.updated_at,
            )
            for setting in result.settings
        ),
    )
