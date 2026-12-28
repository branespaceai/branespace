from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck
from branespace.surfaces.http.features.substrate_inspection.contracts import (
    BraneListProjection,
    BraneProjection,
    CoreStorageProjection,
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


class BraneResponse(BaseModel):
    id: str
    brane_type: str
    source_event_id: str
    created_at: str

    @classmethod
    def from_projection(cls, brane: BraneProjection) -> BraneResponse:
        return cls(**{name: getattr(brane, name) for name in BraneResponse.model_fields})


class BraneListResponse(BaseModel):
    app_home: str
    database_error: str | None
    limit: int
    returned_count: int
    branes: tuple[BraneResponse, ...]

    @classmethod
    def from_projection(cls, projection: BraneListProjection) -> BraneListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            limit=projection.limit,
            returned_count=projection.returned_count,
            branes=tuple(BraneResponse.from_projection(brane) for brane in projection.branes),
        )


class EventResponse(BaseModel):
    sequence: int
    id: str
    event_type: str
    actor_id: str | None
    source: str
    payload: dict[str, Any]
    created_at: str

    @classmethod
    def from_projection(cls, event: EventProjection) -> EventResponse:
        return cls(
            sequence=event.sequence,
            id=event.id,
            event_type=event.event_type,
            actor_id=event.actor_id,
            source=event.source,
            payload=plain_payload(event.payload),
            created_at=event.created_at,
        )


class InvalidEventResponse(BaseModel):
    sequence: int
    event_id: str
    event_type: str
    created_at: str
    error: str

    @classmethod
    def from_projection(cls, event: InvalidEventProjection) -> InvalidEventResponse:
        return cls(**{name: getattr(event, name) for name in InvalidEventResponse.model_fields})


class EventListResponse(BaseModel):
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    returned_count: int
    invalid_event_count: int
    events: tuple[EventResponse, ...]
    invalid_events: tuple[InvalidEventResponse, ...]

    @classmethod
    def from_projection(cls, projection: EventListProjection) -> EventListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            after_sequence=projection.after_sequence,
            limit=projection.limit,
            returned_count=projection.returned_count,
            invalid_event_count=projection.invalid_event_count,
            events=tuple(EventResponse.from_projection(event) for event in projection.events),
            invalid_events=tuple(
                InvalidEventResponse.from_projection(event) for event in projection.invalid_events
            ),
        )


def plain_payload(payload: Any) -> dict[str, Any]:
    compatible = to_json_compatible(payload)
    if not isinstance(compatible, dict):
        raise ValueError("event payload must be a JSON object.")
    return compatible


class ObjectInspectionResponse(BaseModel):
    object_id: str
    exists: bool
    size_bytes: int | None
    object_error: str | None

    @classmethod
    def from_projection(
        cls,
        projection: ObjectInspectionProjection,
    ) -> ObjectInspectionResponse:
        return cls(
            **{name: getattr(projection, name) for name in ObjectInspectionResponse.model_fields}
        )


class RelationParticipantResponse(BaseModel):
    role: str
    target_type: str
    target_id: str
    position: int

    @classmethod
    def from_projection(
        cls,
        participant: RelationParticipantProjection,
    ) -> RelationParticipantResponse:
        return cls(
            **{
                name: getattr(participant, name)
                for name in RelationParticipantResponse.model_fields
            }
        )


class RelationResponse(BaseModel):
    id: str
    relation_type: str
    source_event_id: str
    created_at: str
    weight: float
    schema_version: int
    participants: tuple[RelationParticipantResponse, ...]

    @classmethod
    def from_projection(cls, relation: RelationProjection) -> RelationResponse:
        return cls(
            id=relation.id,
            relation_type=relation.relation_type,
            source_event_id=relation.source_event_id,
            created_at=relation.created_at,
            weight=relation.weight,
            schema_version=relation.schema_version,
            participants=tuple(
                RelationParticipantResponse.from_projection(participant)
                for participant in relation.participants
            ),
        )


class InvalidRelationResponse(BaseModel):
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    error: str

    @classmethod
    def from_projection(
        cls,
        relation: InvalidRelationProjection,
    ) -> InvalidRelationResponse:
        return cls(
            **{name: getattr(relation, name) for name in InvalidRelationResponse.model_fields}
        )


class RelationListResponse(BaseModel):
    app_home: str
    database_error: str | None
    target_type: str
    target_id: str
    limit: int
    returned_count: int
    invalid_relation_count: int
    relations: tuple[RelationResponse, ...]
    invalid_relations: tuple[InvalidRelationResponse, ...]

    @classmethod
    def from_projection(cls, projection: RelationListProjection) -> RelationListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            target_type=projection.target_type,
            target_id=projection.target_id,
            limit=projection.limit,
            returned_count=projection.returned_count,
            invalid_relation_count=projection.invalid_relation_count,
            relations=tuple(
                RelationResponse.from_projection(relation) for relation in projection.relations
            ),
            invalid_relations=tuple(
                InvalidRelationResponse.from_projection(relation)
                for relation in projection.invalid_relations
            ),
        )


class JobResponse(BaseModel):
    id: str
    job_type: str
    state: str
    payload_keys: tuple[str, ...]
    payload_redacted: bool
    created_at: str
    updated_at: str

    @classmethod
    def from_projection(cls, job: JobProjection) -> JobResponse:
        return cls(**{name: getattr(job, name) for name in JobResponse.model_fields})


class JobListResponse(BaseModel):
    app_home: str
    database_error: str | None
    limit: int
    returned_count: int
    jobs: tuple[JobResponse, ...]

    @classmethod
    def from_projection(cls, projection: JobListProjection) -> JobListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            limit=projection.limit,
            returned_count=projection.returned_count,
            jobs=tuple(JobResponse.from_projection(job) for job in projection.jobs),
        )


class RunResponse(BaseModel):
    id: str
    job_id: str
    state: str
    created_at: str
    updated_at: str

    @classmethod
    def from_projection(cls, run: RunProjection) -> RunResponse:
        return cls(**{name: getattr(run, name) for name in RunResponse.model_fields})


class RunListResponse(BaseModel):
    app_home: str
    database_error: str | None
    job_id: str
    limit: int
    returned_count: int
    runs: tuple[RunResponse, ...]

    @classmethod
    def from_projection(cls, projection: RunListProjection) -> RunListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            job_id=projection.job_id,
            limit=projection.limit,
            returned_count=projection.returned_count,
            runs=tuple(RunResponse.from_projection(run) for run in projection.runs),
        )


class MoveResponse(BaseModel):
    id: str
    run_id: str
    sequence: int
    move_type: str
    state: str
    payload_keys: tuple[str, ...]
    payload_redacted: bool
    created_at: str
    updated_at: str

    @classmethod
    def from_projection(cls, move: MoveProjection) -> MoveResponse:
        return cls(**{name: getattr(move, name) for name in MoveResponse.model_fields})


class MoveListResponse(BaseModel):
    app_home: str
    database_error: str | None
    run_id: str
    limit: int
    returned_count: int
    moves: tuple[MoveResponse, ...]

    @classmethod
    def from_projection(cls, projection: MoveListProjection) -> MoveListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            run_id=projection.run_id,
            limit=projection.limit,
            returned_count=projection.returned_count,
            moves=tuple(MoveResponse.from_projection(move) for move in projection.moves),
        )


class SettingResponse(BaseModel):
    scope_type: str
    scope_id: str
    key: str
    value: Any
    created_at: str
    updated_at: str

    @classmethod
    def from_projection(cls, setting: SettingProjection) -> SettingResponse:
        return cls(
            scope_type=setting.scope_type,
            scope_id=setting.scope_id,
            key=setting.key,
            value=to_json_compatible(setting.value),
            created_at=setting.created_at,
            updated_at=setting.updated_at,
        )


class SettingListResponse(BaseModel):
    app_home: str
    database_error: str | None
    scope_type: str
    scope_id: str
    limit: int
    returned_count: int
    settings: tuple[SettingResponse, ...]

    @classmethod
    def from_projection(cls, projection: SettingListProjection) -> SettingListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            scope_type=projection.scope_type,
            scope_id=projection.scope_id,
            limit=projection.limit,
            returned_count=projection.returned_count,
            settings=tuple(
                SettingResponse.from_projection(setting) for setting in projection.settings
            ),
        )


class StatusCheckResponse(BaseModel):
    name: str
    state: str
    detail: str

    @classmethod
    def from_domain(cls, check: StatusCheck) -> StatusCheckResponse:
        return cls(name=check.name, state=check.state.value, detail=check.detail)


class AboutResponse(BaseModel):
    version: str
    package_version: str | None


class KernelStatusResponse(BaseModel):
    healthy: bool
    checks: tuple[StatusCheckResponse, ...]

    @classmethod
    def from_domain(cls, status: KernelStatus) -> KernelStatusResponse:
        return cls(
            healthy=status.healthy,
            checks=tuple(StatusCheckResponse.from_domain(check) for check in status.checks),
        )


class CoreStorageDetailResponse(BaseModel):
    model_config = {"from_attributes": True}

    label: str
    value: str
    help: str


class CoreStorageResponse(BaseModel):
    engine: str
    provider_id: str
    profile: str
    available: bool
    home: str
    store_id: str
    history_id: str
    selection_revision: int
    details: tuple[CoreStorageDetailResponse, ...]

    @classmethod
    def from_projection(cls, projection: CoreStorageProjection) -> CoreStorageResponse:
        return cls.model_validate(projection, from_attributes=True)
