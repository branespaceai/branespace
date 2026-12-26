"""Shared setup values and collaborators for this conformance boundary."""

from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from starlette.datastructures import QueryParams

from branespace.app.services.agents.runs.core import bindings
from branespace.app.services.agents.sessions.personal import submission
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionCorpusRevisionProjection,
    AgentSessionEndpointUnavailable,
)
from tests.support.agents.runs.session_facts import begin_canonical_agent_run
from tests.support.http.fakes import StaticStatusService

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

PATH = "/api/v1/agent-sessions"


AUTHORIZATION = {"Authorization": "Bearer local-secret"}


PRESENTER_SESSION_ID = "00000000-0000-4000-8000-000000000a48"


SHELL_ORIGIN = "http://127.0.0.1:5173"


@contextmanager
def _http_service():
    from fastapi.testclient import TestClient

    from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
    from tests.support.agents.runs.session_service import managed_session_service

    with managed_session_service() as (service, preset_id, revision), ExitStack() as clients:

        def open_client(endpoint=None, *, verifier=None):
            if endpoint is None:
                endpoint = AppAgentSessionEndpoint(service=service, worker=None)
            app = route_app(endpoint, verifier=verifier)
            return clients.enter_context(closing(TestClient(app)))

        yield service, {"preset_id": preset_id, "preset_revision": revision}, open_client


def _headers(key: str):
    return {**AUTHORIZATION, "Idempotency-Key": key}


def _create_session(client: TestClient, key: str):
    return client.post(PATH, headers=_headers(key), json={})


def _text_turn(preset, text: str, *, model_id: str | None = None):
    return {
        **preset,
        "model_id": model_id,
        "goal": [{"type": "text", "text": text}],
    }


def submit_historical_artifact_turn(client, path, *, headers, json):
    """Recreate a turn accepted by the former artifact-authoring profile."""
    profile = AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE
    with patch.multiple(
        submission,
        AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE=profile,
        SELECTED_SINGLE_MOVE_PROFILES=(profile,),
    ):
        return client.post(path, headers=headers, json=json)


def begin_historical_artifact_run(**kwargs):
    with patch.object(
        bindings,
        "AGENT_RUN_LIVE_SINGLE_MOVE_EXECUTION_PROFILES",
        {AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE},
    ):
        return begin_canonical_agent_run(**kwargs)


def route_app(endpoint, *, verifier=None, request_drain_signal=None):
    return create_asgi_app(
        services=route_services(
            endpoint,
            verifier=verifier,
            request_drain_signal=request_drain_signal,
        )
    )


def route_services(endpoint, *, verifier=None, request_drain_signal=None):
    return HttpServices(
        status_service=StaticStatusService(
            KernelStatus(
                checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
            )
        ),
        request_drain_signal=request_drain_signal,
        local_http_command_authority_verifier=verifier or _Verifier(True),
        agent_session_endpoint=endpoint,
    )


def append_test_event(
    app_home: Path,
    *,
    event_type: str,
    plugin_id: str,
) -> int:
    activation = event_type in {
        PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    }
    payload = {"plugin_id": plugin_id}
    if activation:
        payload.update(
            version="0.1.0",
            manifest_path="fixture/plugin.json",
            manifest_digest="sha256:" + "1" * 64,
        )
    with closing(connect_database(database_path(app_home))) as connection, connection:
        event = SQLiteEventStore(connection).append(
            event_type=event_type,
            actor_id=None,
            source=PLUGIN_EVENT_SOURCE if activation else "test.corpus_revision",
            payload=payload,
        )
    return event.sequence


class _CorpusRevisionEndpoint:
    def __init__(
        self,
        revisions: list[int] | None = None,
        *,
        error: bool = False,
    ) -> None:
        self._revisions = list(revisions or [0])
        self._error = error
        self.calls = 0

    def open_corpus_revision_wait(self):
        return self

    def changed(self):
        return True

    def close(self):
        pass

    def corpus_revision(self) -> AgentSessionCorpusRevisionProjection:
        self.calls += 1
        if self._error:
            raise AgentSessionEndpointUnavailable("Agent session corpus revision is unavailable.")
        revision = self._revisions.pop(0) if len(self._revisions) > 1 else self._revisions[0]
        return AgentSessionCorpusRevisionProjection(revision=revision)


class _Verifier:
    def __init__(self, allowed: bool) -> None:
        self._allowed = allowed

    @property
    def authority_scope(self) -> str:
        return "test:agent-sessions"

    def verify(self, *, authorization_header: str | None):
        return LocalHttpCommandAuthorityDecision(
            allowed=self._allowed,
            reason="allowed" if self._allowed else "denied",
            authority_scope=self.authority_scope if self._allowed else None,
        )

    def idempotency_key_collides_with_authority(self, *, idempotency_key: str) -> bool:
        return idempotency_key in {"local-secret", "Bearer local-secret"}


class _SequentialControl:
    def __init__(self) -> None:
        self.challenge_ids: dict[str, str] = {}
        self.presenter_available = True
        self.presenter_resolution_calls: list[dict[str, str]] = []

    def resolve_presenter_session_for_turn_submission(
        self,
        *,
        web_presenter_session_id: str,
        shell_origin: str,
        authority_scope: str,
        delegation_lifetime_seconds: int,
    ) -> str | None:
        self.presenter_resolution_calls.append(
            {
                "web_presenter_session_id": web_presenter_session_id,
                "shell_origin": shell_origin,
                "authority_scope": authority_scope,
            }
        )
        return web_presenter_session_id if self.presenter_available else None

    def challenge_id_for_turn(self, *, turn_id: str) -> str | None:
        return self.challenge_ids.get(turn_id)


class _FailIfCalledEndpoint:
    def __init__(self) -> None:
        self.calls = 0

    def __getattr__(self, _name):
        self.calls += 1
        raise AssertionError("endpoint must not be called")


class _RecordingTurnSubmitEndpoint:
    def __init__(self, projection) -> None:
        self._projection = projection
        self.submissions: list[dict[str, object]] = []

    def submit_turn(self, **kwargs):
        self.submissions.append(dict(kwargs))
        return self._projection


class _NeverDisconnectedRequest:
    async def is_disconnected(self) -> bool:
        return False


class _CorpusRevisionDisconnectRequest:
    query_params = QueryParams()

    async def is_disconnected(self) -> bool:
        return True


class _DisconnectAfterSnapshotRequest:
    def __init__(self) -> None:
        self._checks = 0

    async def is_disconnected(self) -> bool:
        self._checks += 1
        return self._checks > 1


class _DisconnectAfterChecksRequest:
    def __init__(self, allowed_checks: int) -> None:
        self._allowed_checks = allowed_checks
        self._checks = 0

    async def is_disconnected(self) -> bool:
        self._checks += 1
        return self._checks > self._allowed_checks
