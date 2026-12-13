"""Shared setup values and collaborators for this conformance boundary."""

from __future__ import annotations

import importlib.util
import sqlite3
import subprocess
import sys
import uuid
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.spatial_semantic_neighborhoods import (
    AppSpatialSemanticNeighborhoodEndpoint,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.loading.dtos import ActivatedPluginManifestDigest
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialSemanticNeighborhoodService,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    SpatialSemanticCandidateRecord,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
)
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import StaticStatusService
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT

LOCAL_LEXICAL_FIXTURE_DIRECTORY = CONFORMANCE_PLUGIN_SOURCE_ROOT / "spatial.local_lexical"


LOCAL_LEXICAL_RUNTIME_PATH = LOCAL_LEXICAL_FIXTURE_DIRECTORY / "local_lexical_provider.py"


CORE_PLUGIN_SOURCE_ROOT = Path(__file__).resolve().parents[3] / "plugins"


SPATIAL_QUERY_PATH = "/api/v1/spatial-semantic-neighborhoods/query"


AUTHORIZATION = {"Authorization": "Bearer spatial-test"}


class _ProviderRequest:
    def __init__(self, payload: object) -> None:
        self.payload = payload


class _AuthorityVerifier:
    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        allowed = authorization_header == AUTHORIZATION["Authorization"]
        return LocalHttpCommandAuthorityDecision(
            allowed=allowed,
            reason="allowed" if allowed else "denied",
            authority_scope="test:spatial" if allowed else None,
        )


class _RegistrationProbe:
    def __init__(self) -> None:
        self.providers: list[dict[str, object]] = []
        self.contracts: list[dict[str, object]] = []

    def provide_capability(self, **kwargs: object) -> None:
        self.providers.append(dict(kwargs))

    def declare_provider_contract(self, **kwargs: object) -> None:
        self.contracts.append(dict(kwargs))


def _load_conformance_provider():
    spec = importlib.util.spec_from_file_location(
        "branespace_conformance_local_lexical_provider",
        LOCAL_LEXICAL_RUNTIME_PATH,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("local lexical conformance provider is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _provider_item(
    message_identity: int,
    session_identity: int,
    text: str,
) -> dict[str, object]:
    return {
        "message_id": _id(message_identity),
        "session_id": _id(session_identity),
        "text": text,
    }


def _provider_payload(
    *,
    focus_items: tuple[dict[str, object], ...],
    candidate_items: tuple[dict[str, object], ...],
    max_neighbors: int = 24,
    focus_turn_id: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
        "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
        "focus_session_id": _id(900),
        "max_neighbors": max_neighbors,
        "focus_items": list(focus_items),
        "candidate_items": list(candidate_items),
    }
    if focus_turn_id is not None:
        payload["focus_turn_id"] = focus_turn_id
    return payload


def _provider_invoking_runtime(runtime, *, payloads: list[object]):
    def invoke(**kwargs: object) -> CapabilityProviderInvocationResult:
        payloads.append(kwargs["payload"])
        response = runtime.handle_semantic_neighborhood_rank(_ProviderRequest(kwargs["payload"]))
        return _provider_invocation_result(kwargs, response)

    return invoke


def _provider_invocation_result(
    kwargs: dict[str, object],
    response: object,
) -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=None,
        command_name="branespace spatial semantic-neighborhood query",
        command_origin=str(kwargs["command_origin"]),
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=str(kwargs["caller_plugin_id"]),
        capability_name=str(kwargs["capability_name"]),
        requested_provider_id=str(kwargs["provider_id"]),
        invocation_state="succeeded",
        invocation_reason="provider handler returned a JSON object.",
        preparation=None,
        request_envelope=None,
        response_envelope=SimpleNamespace(
            provider_plugin_id="ai.branespace.spatial.local_lexical",
            data=response,
        ),
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def _spatial_http_client(endpoint: AppSpatialSemanticNeighborhoodEndpoint) -> TestClient:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return TestClient(
        create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=_AuthorityVerifier(),
                spatial_semantic_neighborhood_endpoint=endpoint,
            )
        )
    )


def _all_mapping_keys(value: object) -> tuple[str, ...]:
    keys: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            keys.append(str(key))
            keys.extend(_all_mapping_keys(child))
    elif isinstance(value, list):
        for child in value:
            keys.extend(_all_mapping_keys(child))
    return tuple(keys)


def _request_payload(
    *,
    focus_session_id: str,
    focus_turn_id: str,
    focus_items: tuple[dict[str, object], ...],
    candidate_items: tuple[dict[str, object], ...] = (),
    max_neighbors: int = 12,
) -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
        "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
        "focus_session_id": focus_session_id,
        "focus_turn_id": focus_turn_id,
        "max_neighbors": max_neighbors,
        "focus_items": list(focus_items),
        "candidate_items": list(candidate_items),
    }


def _response_payload(
    *relations: tuple[object, object, object, object],
) -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
        "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
        "neighbors": [
            {
                "source_message_id": source_id,
                "target_session_id": target_session_id,
                "target_message_id": target_id,
                "score_micros": score_micros,
            }
            for source_id, target_session_id, target_id, score_micros in relations
        ],
    }


def _item(
    identity: int,
    session_id: str,
    _turn_id: str,
    text: str,
) -> dict[str, object]:
    return {
        "message_id": _id(identity),
        "session_id": session_id,
        "text": text,
    }


def _provider_returning(
    *relations: tuple[object, object, object, object],
    provider_plugin_id: str | None = "ai.branespace.spatial.local_lexical",
):
    def invoke(**kwargs: object) -> CapabilityProviderInvocationResult:
        return CapabilityProviderInvocationResult(
            app_home=None,
            command_name="branespace spatial semantic-neighborhood query",
            command_origin=str(kwargs["command_origin"]),
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id=str(kwargs["caller_plugin_id"]),
            capability_name=str(kwargs["capability_name"]),
            requested_provider_id=str(kwargs["provider_id"]),
            invocation_state="succeeded",
            invocation_reason="provider handler returned a JSON object.",
            preparation=None,
            request_envelope=None,
            response_envelope=SimpleNamespace(
                provider_plugin_id=provider_plugin_id,
                data=_response_payload(*relations),
            ),
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

    return invoke


@contextmanager
def _activated_local_lexical_runtime(app_home: Path):
    source_roots = (CORE_PLUGIN_SOURCE_ROOT, CONFORMANCE_PLUGIN_SOURCE_ROOT)
    initialize_selected_core(app_home)
    install_plugin(
        home=app_home,
        plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
        plugin_source_roots=source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activated = activate_plugin(
        home=app_home,
        plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
        plugin_source_roots=source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    if not activated.activated:
        raise AssertionError(activated.failure_detail)
    with load_plugin_runtime_providers(home=app_home, plugin_source_roots=source_roots) as runtime:
        yield source_roots, runtime


_ADMITTED_TEST_IDENTITY = ActivatedPluginManifestDigest(
    plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
    manifest_digest="sha256:" + ("1" * 64),
    runtime_artifact_revision="sha256:" + ("2" * 64),
)


_ADMITTED_TEST_RUNTIME = replace(
    PluginRuntimeLoadingResult.empty(),
    activated_manifest_digests=(_ADMITTED_TEST_IDENTITY,),
)


def _admitted_test_provider_preflight(
    **kwargs: object,
) -> CapabilityInvocationPreflightInspectionResult:
    supplied_runtime = kwargs["runtime_loading_result"]
    runtime = _ADMITTED_TEST_RUNTIME if supplied_runtime is None else supplied_runtime
    if type(runtime) is not PluginRuntimeLoadingResult:
        raise AssertionError("test provider runtime snapshot is unavailable")
    return CapabilityInvocationPreflightInspectionResult(
        app_home=Path(str(kwargs["home"])),
        command_name="kernel.capability_invocations.invoke",
        command_origin=str(kwargs["command_origin"]),
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id="ai.branespace.spatial.local_lexical",
        capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
        requested_provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
        preflight_state="ready",
        preflight_reason="provider route is ready.",
        admission_state="ready",
        admission_reason="provider route is ready.",
        database_error=None,
        grant_read_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=0,
        runtime_failed_entrypoint_count=0,
        runtime_failed_provider_validation_count=0,
        source_error_count=0,
        source_conflict_count=0,
        route_state="routed",
        route_reason="exact provider selected.",
        provider_count=1,
        provider_omitted_count=0,
        selected_provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
        selected_provider_plugin_id="ai.branespace.spatial.local_lexical",
        selected_capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
        selected_risk_class="low",
        permission_allowed=True,
        permission_reason="capability risk does not require a grant.",
        caller_active=True,
        caller_declares_capability=True,
        providers=(),
        provider_handler_count=1,
        selected_provider_handler_registered=True,
        selected_provider_handler_accepts_context=False,
        handler_ready=True,
        runtime_loading_result=runtime,
    )


def _seal_admitted_test_provider_route(**kwargs: object) -> object:
    runtime = kwargs["runtime_snapshot"]
    if type(runtime) is not PluginRuntimeLoadingResult:
        raise AssertionError("test provider runtime route is unavailable")
    return runtime


def _revalidate_admitted_test_provider_route(**kwargs: object) -> None:
    if kwargs["seal"] is not kwargs["runtime_snapshot"]:
        raise AssertionError("test provider runtime route drifted")


def _inspect_admitted_test_provider_lifecycle(**kwargs: object) -> object:
    if kwargs["plugin_id"] != SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID:
        return None
    return _ADMITTED_TEST_IDENTITY


def _service_with_admitted_test_provider(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    provider_invoker: object,
    provider_deadline_seconds: float | None = None,
) -> SpatialSemanticNeighborhoodService:
    service_kwargs: dict[str, object] = {}
    if provider_deadline_seconds is not None:
        service_kwargs["provider_deadline_seconds"] = provider_deadline_seconds
    return SpatialSemanticNeighborhoodService(
        storage_provider=_spatial_storage(app_home, None),
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        provider_invoker=provider_invoker,
        provider_preflight_inspector=_admitted_test_provider_preflight,
        provider_runtime_route_sealer=_seal_admitted_test_provider_route,
        provider_runtime_route_revalidator=_revalidate_admitted_test_provider_route,
        provider_durable_lifecycle_inspector=(_inspect_admitted_test_provider_lifecycle),
        **service_kwargs,
    )


def _run_branespace_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        (sys.executable, "-m", "branespace", *arguments),
        cwd=CORE_PLUGIN_SOURCE_ROOT.parent,
        check=False,
        capture_output=True,
        text=True,
        timeout=15.0,
    )
    if completed.returncode != 0:
        raise AssertionError(
            "out-of-process branespace command failed: "
            f"stdout={completed.stdout!r}, stderr={completed.stderr!r}"
        )
    return completed


@contextmanager
def _projected_snapshot(service, snapshot, *updates):
    """Provide synthetic conversation facts only. Keep the service's runtime storage."""
    from unittest.mock import patch

    from branespace.app.services.relevance.spatial_neighborhoods.candidates import (
        SpatialCandidateAccess,
    )
    from tests.support.conversations.fixtures import ProjectionOnlyStorage

    home = service._storage.home
    records = (*snapshot.focus_records, *snapshot.candidate_records)
    storage = ProjectionOnlyStorage({r.session_id for r in records}, home=home, records=records)
    projection = SpatialCandidateAccess(home=home, provider=storage)
    reads = {"side_effect": (snapshot, *updates)} if updates else {"return_value": snapshot}
    with (
        patch.object(service, "_read_snapshot", **reads),
        patch.object(service._storage, "message_content", projection.message_content),
        patch.object(service._storage, "require_disclosure", projection.require_disclosure),
    ):
        yield


def _stored_record(
    app_home: Path,
    *,
    identity: int,
    session_id: str,
    submitted_text: str,
    output_text: str,
) -> SpatialSemanticCandidateRecord:
    object_root = app_home / "objects"
    object_root.mkdir(parents=True, exist_ok=True)
    store = LocalObjectStore(root=object_root)
    submitted = store.put(message_content_bytes_from_text(submitted_text))
    output = store.put(message_content_bytes_from_text(output_text))
    return SpatialSemanticCandidateRecord(
        session_id=session_id,
        session_title=f"Session {identity}",
        session_updated_at="2026-08-24T12:00:00.000Z",
        turn_id=_id(identity),
        submitted_message_id=_id(identity + 1),
        submitted_content_object_id=submitted.object_id.value,
        output_message_id=_id(identity + 2),
        output_content_object_id=output.object_id.value,
        submitted_at="2026-08-24T12:00:00.000Z",
        output_at="2026-08-24T12:00:01.000Z",
        accepted_event_sequence=identity + 1,
        completed_event_sequence=identity + 2,
    )


def _create_candidate_store_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE branes (
            id TEXT PRIMARY KEY,
            brane_type TEXT NOT NULL
        );
        CREATE TABLE conversation_agent_sessions (
            conversation_id TEXT PRIMARY KEY,
            title_override TEXT,
            archived INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE conversation_agent_turns (
            turn_id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            state TEXT NOT NULL,
            submitted_message_id TEXT NOT NULL,
            submitted_content_object_id TEXT NOT NULL,
            output_message_id TEXT,
            output_content_object_id TEXT,
            created_at TEXT NOT NULL,
            terminal_at TEXT,
            updated_at TEXT NOT NULL,
            accepted_event_sequence INTEGER NOT NULL,
            latest_event_sequence INTEGER NOT NULL
        );
        """
    )


def _insert_session(
    connection: sqlite3.Connection,
    session_id: str,
    *,
    archived: bool,
    sequence: int,
) -> None:
    connection.execute(
        "INSERT INTO branes (id, brane_type) VALUES (?, 'core.conversation')",
        (session_id,),
    )
    connection.execute(
        """
        INSERT INTO conversation_agent_sessions (
            conversation_id, title_override, archived, updated_at
        ) VALUES (?, ?, ?, ?)
        """,
        (
            session_id,
            f"Session {sequence}",
            int(archived),
            f"2026-08-24T12:00:{sequence:02d}.000Z",
        ),
    )


def _insert_candidate_turn(
    connection: sqlite3.Connection,
    *,
    session_id: str,
    identity: int,
    state: str,
) -> None:
    connection.execute(
        """
        INSERT INTO conversation_agent_turns (
            turn_id,
            conversation_id,
            state,
            submitted_message_id,
            submitted_content_object_id,
            output_message_id,
            output_content_object_id,
            created_at,
            terminal_at,
            updated_at,
            accepted_event_sequence,
            latest_event_sequence
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            _id(identity),
            session_id,
            state,
            _id(identity + 1),
            f"{identity:064x}",
            _id(identity + 2),
            f"{identity + 1:064x}",
            "2026-08-24T12:00:00.000Z",
            "2026-08-24T12:00:01.000Z",
            "2026-08-24T12:00:01.000Z",
            identity + 1,
            identity + 2,
        ),
    )


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


def _spatial_storage(home, runtime=None):
    """The explicit native test profile, retaining any published runtime provider."""
    from branespace.app.services.extensions.runtime import current_runtime_loading_result
    from tests.support.substrate.home import sqlite_storage_provider

    snapshot = None if runtime is None else current_runtime_loading_result(runtime)
    publication = None if snapshot is None else snapshot._publication_metadata
    return sqlite_storage_provider(home) if publication is None else publication.storage_provider
