from __future__ import annotations

from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse

from branespace import __version__
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.substrate_inspection.schemas import (
    AboutResponse,
    BraneListResponse,
    CoreStorageResponse,
    EventListResponse,
    JobListResponse,
    KernelStatusResponse,
    MoveListResponse,
    ObjectInspectionResponse,
    RelationListResponse,
    RunListResponse,
    SettingListResponse,
)
from branespace.surfaces.http.transport.query_validation import require_unpadded_query_string

branes_router = APIRouter(prefix="/api/v1", tags=["branes"])


@branes_router.get("/branes", response_model=BraneListResponse)
def get_branes(
    services: Annotated[HttpServices, Depends(get_http_services)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> BraneListResponse:
    reader = services.brane_registry_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Brane registry service was not configured.",
        )
    return BraneListResponse.from_projection(reader.list_branes(limit=limit))


events_router = APIRouter(prefix="/api/v1", tags=["events"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
DEFAULT_AFTER_SEQUENCE = 0
DEFAULT_EVENT_LIMIT = 50
MAX_EVENT_LIMIT = 100
MAX_SQLITE_INTEGER = 2**63 - 1


@events_router.get("/events", response_model=EventListResponse)
def get_events(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    after_sequence = require_query_integer(
        request,
        field_name="after_sequence",
        default=DEFAULT_AFTER_SEQUENCE,
        minimum=0,
        maximum=MAX_SQLITE_INTEGER,
    )
    limit = require_query_integer(
        request,
        field_name="limit",
        default=DEFAULT_EVENT_LIMIT,
        minimum=1,
        maximum=MAX_EVENT_LIMIT,
    )
    reader = services.event_ledger_reader
    if reader is None:
        raise_http_error(503, "Event ledger service was not configured.")
    response = EventListResponse.from_projection(
        reader.list_events(after_sequence=after_sequence, limit=limit)
    )
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers=NO_STORE_HEADERS,
    )


def require_authority(services: HttpServices, authorization: list[str] | None) -> str:
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise_http_error(
            503,
            "Local HTTP command authority verifier was not configured.",
        )
    if type(authorization) is not list or len(authorization) != 1:
        raise_http_error(401, "Exactly one Authorization header is required.")
    authorization_header = authorization[0]
    if type(authorization_header) is not str:
        raise_http_error(401, "Exactly one Authorization header is required.")
    try:
        authority = verifier.verify(authorization_header=authorization_header)
    except Exception:
        raise_http_error(503, "Local HTTP command authority verifier is unavailable.")
    if not authority.allowed:
        raise_http_error(401, authority.reason)
    if authority.authority_scope is None:
        raise_http_error(
            503,
            "Local HTTP command authority scope was not configured.",
        )
    return authority.authority_scope


def require_query_integer(
    request: Request,
    *,
    field_name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    raw_values = request.query_params.getlist(field_name)
    if not raw_values:
        return default
    if len(raw_values) != 1:
        raise_http_error(422, f"{field_name} must be supplied at most once.")
    raw_value = raw_values[0]
    if not raw_value or len(raw_value) > 19 or not raw_value.isascii() or not raw_value.isdecimal():
        raise_http_error(422, f"{field_name} must be an integer.")
    value = int(raw_value)
    if not minimum <= value <= maximum:
        raise_http_error(
            422,
            f"{field_name} must be between {minimum} and {maximum}.",
        )
    return value


def raise_http_error(status_code: int, detail: str) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail=detail,
        headers=NO_STORE_HEADERS,
    )


objects_router = APIRouter(prefix="/api/v1", tags=["objects"])

SHA256_OBJECT_ID_PATTERN = r"^[0-9a-f]{64}$"


@objects_router.get("/objects/{object_id}", response_model=ObjectInspectionResponse)
def get_object(
    object_id: Annotated[str, Path(pattern=SHA256_OBJECT_ID_PATTERN)],
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> ObjectInspectionResponse:
    reader = services.object_store_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Object store service was not configured.",
        )
    return ObjectInspectionResponse.from_projection(reader.inspect_object(object_id=object_id))


relations_router = APIRouter(prefix="/api/v1", tags=["relations"])


@relations_router.get("/relations", response_model=RelationListResponse)
def get_relations(
    services: Annotated[HttpServices, Depends(get_http_services)],
    target_type: Annotated[RelationTargetType, Query()],
    target_id: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> RelationListResponse:
    reader = services.relation_registry_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Relation registry service was not configured.",
        )
    normalized_target_id = require_unpadded_query_string("target_id", target_id)
    return RelationListResponse.from_projection(
        reader.list_relations(
            target_type=target_type.value,
            target_id=normalized_target_id,
            limit=limit,
        )
    )


runtime_router = APIRouter(prefix="/api/v1", tags=["runtime"])


@runtime_router.get("/jobs", response_model=JobListResponse)
def get_jobs(
    services: Annotated[HttpServices, Depends(get_http_services)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> JobListResponse:
    reader = services.runtime_job_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Runtime job service was not configured.",
        )
    return JobListResponse.from_projection(reader.list_jobs(limit=limit))


@runtime_router.get("/runs", response_model=RunListResponse)
def get_runs(
    services: Annotated[HttpServices, Depends(get_http_services)],
    job_id: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> RunListResponse:
    reader = services.runtime_run_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Runtime run service was not configured.",
        )
    normalized_job_id = require_unpadded_query_string("job_id", job_id)
    return RunListResponse.from_projection(
        reader.list_runs(
            job_id=normalized_job_id,
            limit=limit,
        )
    )


@runtime_router.get("/moves", response_model=MoveListResponse)
def get_moves(
    services: Annotated[HttpServices, Depends(get_http_services)],
    run_id: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> MoveListResponse:
    reader = services.runtime_move_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Runtime move service was not configured.",
        )
    normalized_run_id = require_unpadded_query_string("run_id", run_id)
    return MoveListResponse.from_projection(
        reader.list_moves(
            run_id=normalized_run_id,
            limit=limit,
        )
    )


settings_router = APIRouter(prefix="/api/v1", tags=["settings"])


@settings_router.get("/settings", response_model=SettingListResponse)
def get_settings(
    services: Annotated[HttpServices, Depends(get_http_services)],
    scope_type: Annotated[str, Query(min_length=1)],
    scope_id: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> SettingListResponse:
    reader = services.setting_registry_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Setting registry service was not configured.",
        )
    normalized_scope_type = require_unpadded_query_string("scope_type", scope_type)
    normalized_scope_id = require_unpadded_query_string("scope_id", scope_id)
    return SettingListResponse.from_projection(
        reader.list_settings(
            scope_type=normalized_scope_type,
            scope_id=normalized_scope_id,
            limit=limit,
        )
    )


status_router = APIRouter(prefix="/api/v1", tags=["status"])


@status_router.get("/about", response_model=AboutResponse)
def get_about(
    response: Response, services: Annotated[HttpServices, Depends(get_http_services)]
) -> AboutResponse:
    response.headers.update(NO_STORE_HEADERS)
    return AboutResponse(version=__version__, package_version=services.installed_package_version)


@status_router.get("/status", response_model=KernelStatusResponse)
def get_status(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> KernelStatusResponse:
    return KernelStatusResponse.from_domain(services.status_service.status())


core_storage_router = APIRouter(prefix="/api/v1", tags=["core-storage"])


@core_storage_router.get("/core-storage", response_model=CoreStorageResponse)
def get_core_storage(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[list[str] | None, Header(alias="Authorization")] = None,
) -> JSONResponse:
    require_authority(services, authorization)
    if request.query_params:
        raise_http_error(422, "Storage inspection does not accept destination selectors.")
    reader = services.core_storage_reader
    if reader is None:
        raise_http_error(503, "Core storage inspection is unavailable.")
    try:
        response = CoreStorageResponse.from_projection(reader.inspect())
    except Exception:
        raise_http_error(503, "Core storage details could not be verified.")
    return JSONResponse(content=response.model_dump(mode="json"), headers=NO_STORE_HEADERS)
