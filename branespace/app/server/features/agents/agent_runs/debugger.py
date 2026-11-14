"""Authenticated local inspection of saved Profiles and passive request captures."""

from __future__ import annotations

import json
from contextlib import contextmanager

from branespace.app.services.agents.debugging.history import (
    profile_model_round,
    recent_profile_runs,
)
from branespace.app.services.agents.debugging.projection import configured_graph, request_graph
from branespace.app.services.agents.debugging.values import bounded_json_value
from branespace.app.services.agents.sequential_presets.queries import preset_result
from branespace.bootstrap.home.paths import resolve_home
from branespace.surfaces.http.features.agents.agent_debugger.contracts import (
    AgentDebuggerNotFound,
    AgentDebuggerRejected,
    AgentDebuggerStale,
    AgentDebuggerUnavailable,
)

_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_HISTORY_LIMIT = 20
_ERRORS = (
    AgentDebuggerNotFound,
    AgentDebuggerRejected,
    AgentDebuggerStale,
    AgentDebuggerUnavailable,
)


class AppAgentDebuggerEndpoint:
    def __init__(
        self,
        *,
        app_home,
        capture_store,
        presenter_registry,
        shell_origin,
        mounted_runtime,
        storage_provider,
        expected_history=None,
    ):
        if storage_provider is None:
            raise TypeError("Debugger requires selected storage.")
        self._storage = storage_provider
        self._history = expected_history
        self._home = resolve_home(app_home)
        self._captures = capture_store
        self._presenters = presenter_registry
        self._origin = shell_origin
        self._mounted = mounted_runtime

    def require_surface(self, *, authority_scope, shell_origin, presenter_session_id):
        """Resolve only the authenticated presenter's exact host and origin."""
        with _errors():
            origin = self._origin if shell_origin is None else shell_origin
            if (
                origin is None
                or origin != self._origin
                or authority_scope != f"app_home:{self._home}"
                or self._presenters is None
                or self._mounted is None
                or self._presenters.resolve_active_successor(
                    preliminary=True,
                    presenter_session_id=presenter_session_id,
                    shell_origin=origin,
                    actor_id="local.node.operator",
                    authority_scope=authority_scope,
                    host_generation_id=self._mounted.computer_resources.host_generation_id,
                )
                is None
            ):
                raise AgentDebuggerUnavailable()
            return dict(
                authority_scope=authority_scope,
                shell_origin=origin,
                presenter_session_id=presenter_session_id,
            )

    def inspect_profile(self, *, preset_id, expected_revision, **surface):
        with _errors():
            surface, profile = self._begin(preset_id, expected_revision, surface)
            history = recent_profile_runs(
                self._home,
                preset_id,
                limit=_HISTORY_LIMIT,
                storage_provider=self._storage,
                expected_history=self._history,
            )
            snapshots = {item["move_id"]: item for item in self._captures.snapshots(preset_id)}
            runs = []
            for run in history:
                rounds = []
                for item in run["rounds"]:
                    snapshot = _matching_snapshot(
                        preset_id, run, item, snapshots.get(item["move_id"])
                    )
                    state, reason = _capture_state(snapshot)
                    rounds.append(
                        {
                            "move_id": item["move_id"],
                            "ordinal": item["ordinal"],
                            "created_at": item["created_at"],
                            "capture_state": state,
                            "reason": reason,
                        }
                    )
                runs.append(
                    {
                        **{
                            key: run[key]
                            for key in (
                                "run_id",
                                "job_id",
                                "session_id",
                                "turn_id",
                                "profile_revision",
                                "created_at",
                                "rounds_limited",
                            )
                        },
                        "rounds": rounds,
                    }
                )
            return self._finish(
                {
                    "schema_version": 1,
                    "profile": {
                        "preset_id": profile.preset_id,
                        "revision": profile.revision,
                        "display_name": profile.display_name,
                        "execution_profile": profile.execution_profile,
                    },
                    "capture": self._captures.describe(preset_id, expected_revision),
                    "configured_graph": configured_graph(profile),
                    "history_limit": _HISTORY_LIMIT,
                    "runs": runs,
                },
                preset_id,
                expected_revision,
                surface,
            )

    def inspect_request(self, *, preset_id, expected_revision, move_id, **surface):
        with _errors():
            surface, _ = self._begin(preset_id, expected_revision, surface)
            record = profile_model_round(
                self._home,
                preset_id,
                move_id,
                storage_provider=self._storage,
                expected_history=self._history,
            )
            if record is None:
                raise AgentDebuggerNotFound()
            item = record["round"]
            if item["move_id"] != move_id:
                raise AgentDebuggerUnavailable()
            snapshot = _matching_snapshot(preset_id, record, item, self._captures.snapshot(move_id))
            state, reason = _capture_state(snapshot)
            return self._finish(
                {
                    "schema_version": 1,
                    "preset_id": preset_id,
                    **{
                        key: record[key]
                        for key in (
                            "profile_revision",
                            "run_id",
                            "job_id",
                            "session_id",
                            "turn_id",
                        )
                    },
                    "move_id": move_id,
                    "ordinal": item["ordinal"],
                    "prepared_at": None if snapshot is None else snapshot["captured_at"],
                    "expires_at": None if snapshot is None else snapshot["expires_at"],
                    "capture_state": state,
                    "reason": reason,
                    "graph": request_graph(item, snapshot),
                },
                preset_id,
                expected_revision,
                surface,
            )

    def set_capture(self, *, preset_id, expected_revision, enabled, **surface):
        with _errors():
            if type(enabled) is not bool:
                raise AgentDebuggerRejected()
            surface, _ = self._begin(preset_id, expected_revision, surface)
            method = self._captures.enable if enabled else self._captures.disable
            capture = method(preset_id, expected_revision)
            try:
                return self._finish(
                    _capture_result(preset_id, expected_revision, capture),
                    preset_id,
                    expected_revision,
                    surface,
                )
            except Exception:
                if enabled:
                    # A rejected enable must not leave future callbacks eligible.
                    self._captures.disable(preset_id, expected_revision)
                raise

    def clear_capture(self, *, preset_id, expected_revision, **surface):
        with _errors():
            surface, _ = self._begin(preset_id, expected_revision, surface)
            self._captures.clear(preset_id)
            return self._finish(
                _capture_result(
                    preset_id,
                    expected_revision,
                    self._captures.describe(preset_id, expected_revision),
                ),
                preset_id,
                expected_revision,
                surface,
            )

    def _begin(self, preset_id, expected_revision, surface):
        surface = self.require_surface(**surface)
        return surface, self._profile(preset_id, expected_revision)

    def _profile(self, preset_id, expected_revision):
        if type(expected_revision) is not str or not expected_revision:
            raise AgentDebuggerRejected()
        with self._storage.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.require_current(self._history)
            record = storage.agent_profile_presets.get(preset_id)
            if record is None:
                raise AgentDebuggerNotFound()
            profile = preset_result(record)
            storage.history.require_current(history)
        if profile.status != "active":
            raise AgentDebuggerNotFound()
        if profile.preset_id != preset_id:
            raise AgentDebuggerUnavailable()
        if profile.revision != expected_revision:
            raise AgentDebuggerStale()
        return profile

    def _finish(self, value, preset_id, expected_revision, surface):
        # Bound and detach before the last authority/current-Profile fence.
        raw = json.dumps(
            bounded_json_value(value, [_MAX_RESPONSE_BYTES]),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(raw) >= _MAX_RESPONSE_BYTES:
            raise AgentDebuggerUnavailable()
        detached = json.loads(raw)
        self.require_surface(**surface)
        self._profile(preset_id, expected_revision)
        return detached


def _matching_snapshot(preset_id, run, item, snapshot):
    if snapshot is None:
        return None
    expected = {
        "preset_id": preset_id,
        "preset_revision": run["profile_revision"],
        "move_id": item["move_id"],
        "callback_ordinal": item["sequence"],
        **{key: run[key] for key in ("run_id", "job_id", "session_id", "turn_id")},
        **{
            key: item["metadata"][key]
            for key in (
                "execution_profile",
                "binding_digest",
                "model_provider_id",
                "model_provider_plugin_id",
                "model_id",
            )
        },
        **{
            key: item["selection"][key] for key in ("agent_provider_id", "agent_provider_plugin_id")
        },
    }
    if any(snapshot.get(key) != value for key, value in expected.items()):
        raise AgentDebuggerUnavailable()
    if snapshot.get("stage") != "prepared_not_sent":
        raise AgentDebuggerUnavailable()
    return snapshot


def _capture_state(snapshot):
    if snapshot is None:
        return "not_captured", "request_not_retained"
    state = snapshot["payload_state"]
    if state not in {"captured", "omitted"}:
        raise AgentDebuggerUnavailable()
    return state, snapshot["omission_reason"]


def _capture_result(preset_id, revision, capture):
    return {
        "schema_version": 1,
        "preset_id": preset_id,
        "profile_revision": revision,
        "capture": capture,
    }


@contextmanager
def _errors():
    try:
        yield
    except _ERRORS:
        raise
    except Exception:
        raise AgentDebuggerUnavailable() from None
