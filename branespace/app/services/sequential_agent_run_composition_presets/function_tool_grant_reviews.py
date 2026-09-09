"""Bounded Web grant reviews keep exact role custody on one owning thread.

The surface supplies authenticated home/Origin and host presenter selectors.
Clients select a saved revision and explicit computer limits, never grant keys.
Idle expiry and shutdown revoke preparation; neither path creates a Run.
"""

from __future__ import annotations

import math
import time
from concurrent.futures import Future
from contextlib import ExitStack
from dataclasses import dataclass, field
from queue import Empty, Queue
from threading import Event, Lock, Thread, current_thread

from branespace.app.services.agent_sessions.function_tool_preparation import (
    PreparedFunctionToolRunRoles,
    prepare_function_tool_web_roles,
)
from branespace.app.services.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
)
from branespace.app.services.sequential_agent_run_composition_presets.function_tool_authority import (
    FunctionToolAuthorityUnavailable,
    FunctionToolGrantInspection,
    FunctionToolProfileAuthority,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agent_tools.primitives import require_correlation_id

_UNAVAILABLE = "function_tool_grant_review_unavailable"
_MAX_REVIEWS = 16


@dataclass(frozen=True, slots=True)
class FunctionToolGrantReview:
    inspection: FunctionToolGrantInspection
    computer_selection_id: str
    computer_resource_reference: str
    computer_display_label: str
    computer_allowance: int
    delegation_lifetime_seconds: int
    predicate_count: int = 1
    computer_approval_class: str = "per_operation"


@dataclass(slots=True, repr=False)
class _Review:
    resources: ExitStack
    roles: PreparedFunctionToolRunRoles
    authority: FunctionToolProfileAuthority
    result: FunctionToolGrantReview
    presenter_session_id: str
    deadline: float


@dataclass(frozen=True, slots=True, repr=False)
class _Call:
    action: str
    values: dict = field(repr=False)
    reply: Future = field(repr=False)


class FunctionToolGrantReviews:
    """At most one active request and sixteen 60-second live review snapshots."""

    def __init__(
        self,
        *,
        home,
        plugin_source_roots,
        mounted_runtime,
        remote_catalog,
        presenter_registry,
        shell_origin,
        monotonic=time.monotonic,
    ):
        self._clock = monotonic
        self._home = resolve_home(home)
        self._roots = tuple(plugin_source_roots)
        self._mounted = mounted_runtime
        self._catalog = remote_catalog
        self._presenters, self._origin = presenter_registry, shell_origin
        self._reviews: dict[str, _Review] = {}
        self._queue: Queue[_Call] = Queue(maxsize=1)
        self._lock, self._stopping, self._stopped = Lock(), Event(), Event()
        self._thread: Thread | None = None
        self._busy = False
        self._cleanup_failed = False

    def inspect(self, **values) -> FunctionToolGrantReview:
        return self._call("inspect", values)

    def authorize_all(self, **values):
        return self._call("authorize_all", values)

    def revoke(self, **values):
        return self._call("revoke", values)

    def _call(self, action, values):
        with self._lock:
            if (
                self._stopping.is_set()
                or self._busy
                or type(self._presenters) is not InMemoryWebShellPresenterRegistry
                or type(self._origin) is not str
            ):
                raise FunctionToolAuthorityUnavailable(_UNAVAILABLE)
            self._busy = True
            try:
                if self._thread is None:
                    thread = Thread(
                        target=self._serve,
                        name="branespace-function-tool-grant-review",
                        daemon=True,
                    )
                    thread.start()
                    self._thread = thread
                call = _Call(action, dict(values), Future())
                self._queue.put_nowait(call)
            except BaseException:
                self._busy = False
                self._stopping.set()
                raise FunctionToolAuthorityUnavailable(_UNAVAILABLE) from None
        try:
            return call.reply.result()
        finally:
            with self._lock:
                self._busy = False

    def _serve(self):
        try:
            while not self._stopping.is_set():
                self._expire()
                try:
                    call = self._queue.get(timeout=0.25)
                except Empty:
                    continue
                try:
                    if self._stopping.is_set():
                        raise FunctionToolAuthorityUnavailable(_UNAVAILABLE)
                    result = self._dispatch(call.action, call.values)
                except BaseException as error:
                    call.reply.set_exception(
                        error
                        if isinstance(error, FunctionToolAuthorityUnavailable)
                        else FunctionToolAuthorityUnavailable(_UNAVAILABLE)
                    )
                    if not isinstance(error, Exception):
                        self._stopping.set()
                else:
                    call.reply.set_result(result)
        except BaseException:
            self._cleanup_failed = True
        finally:
            self._stopping.set()
            for review in self._reviews.values():
                try:
                    review.resources.close()
                except Exception:
                    self._cleanup_failed = True
            self._reviews.clear()
            try:
                call = self._queue.get_nowait()
            except Empty:
                pass
            else:
                call.reply.set_exception(FunctionToolAuthorityUnavailable(_UNAVAILABLE))
            self._stopped.set()

    def _dispatch(self, action, values):
        values = dict(values)
        authority_scope = values.pop("authority_scope")
        origin = values.pop("shell_origin")
        presenter = values.pop("presenter_session_id")
        self._require_presenter(authority_scope, origin, presenter, mutation=action != "inspect")
        if action == "inspect":
            return self._inspect(presenter=presenter, **values)
        preset_id = values.pop("preset_id")
        if action == "authorize_all":
            review = self._reviews.get(values.get("grant_requirements_snapshot_id"))
        elif action == "revoke":
            requirement_id = values.get("requirement_id")
            require_correlation_id(requirement_id)
            review = next(
                (
                    item
                    for item in self._reviews.values()
                    if any(
                        requirement.requirement_id == requirement_id
                        for requirement in item.result.inspection.requirements
                    )
                ),
                None,
            )
        else:
            raise FunctionToolAuthorityUnavailable(_UNAVAILABLE)
        if (
            review is None
            or self._now() >= review.deadline
            or review.presenter_session_id != presenter
            or review.result.inspection.preset_id != preset_id
        ):
            raise FunctionToolAuthorityUnavailable(_UNAVAILABLE)
        if action == "authorize_all":
            review.roles.require_current()
            return review.authority.authorize_all(command_origin="local.http", **values)
        # Revocation deliberately permits stale Profile/provider preparation;
        # it can only withdraw the captured exact key, never derive a new one.
        return review.authority.revoke(command_origin="local.http", **values)

    def _inspect(
        self,
        *,
        presenter,
        preset_id,
        expected_revision,
        computer_allowance,
        delegation_lifetime_seconds,
    ):
        if len(self._reviews) >= _MAX_REVIEWS:
            raise FunctionToolAuthorityUnavailable("function_tool_grant_review_capacity")
        with ExitStack() as resources:
            roles = resources.enter_context(
                prepare_function_tool_web_roles(
                    home=self._home,
                    plugin_source_roots=self._roots,
                    mounted_runtime=self._mounted,
                    remote_catalog=self._catalog,
                    preset_id=preset_id,
                    expected_revision=expected_revision,
                    predicate_count=1,
                    computer_allowance=computer_allowance,
                    delegation_lifetime_seconds=delegation_lifetime_seconds,
                    verified_authority_scope=f"app_home:{self._home}",
                    shell_origin=self._origin,
                    presenter_registry=self._presenters,
                    presenter_session_id=presenter,
                )
            )
            authority = FunctionToolProfileAuthority(
                profile=roles.profile,
                computer=roles.computer,
                memory=roles.memory,
                monotonic=self._clock,
            )
            resources.callback(authority.close)
            inspection = authority.inspect()
            result = FunctionToolGrantReview(
                inspection,
                roles.profile.record.document.computer_selection_id.value,
                roles.profile.computer_resource_reference,
                roles.computer.safe_resource_descriptor["display_label"],
                computer_allowance,
                delegation_lifetime_seconds,
            )
            self._reviews[inspection.grant_requirements_snapshot_id] = _Review(
                resources.pop_all(),
                roles,
                authority,
                result,
                presenter,
                self._now() + inspection.expires_in_seconds,
            )
            return result

    def _require_presenter(self, authority_scope, origin, presenter, *, mutation):
        if authority_scope != f"app_home:{self._home}" or (
            origin != self._origin if mutation else origin is not None and origin != self._origin
        ):
            raise FunctionToolAuthorityUnavailable(_UNAVAILABLE)
        require_correlation_id(presenter)
        if (
            self._presenters.resolve_active_successor(
                presenter_session_id=presenter,
                shell_origin=self._origin,
                actor_id="local.node.operator",
                authority_scope=authority_scope,
                host_generation_id=self._mounted.computer_resources.host_generation_id,
            )
            is None
        ):
            raise FunctionToolAuthorityUnavailable(_UNAVAILABLE)

    def _now(self):
        value = self._clock()
        if type(value) not in {float, int} or not math.isfinite(value):
            raise FunctionToolAuthorityUnavailable(_UNAVAILABLE)
        return float(value)

    def _expire(self):
        for identity, review in tuple(self._reviews.items()):
            if self._now() >= review.deadline:
                review.resources.close()
                del self._reviews[identity]

    def close(self):
        with self._lock:
            self._stopping.set()
            thread = self._thread
        if thread is not None:
            if thread is current_thread():
                raise FunctionToolAuthorityUnavailable(_UNAVAILABLE)
            thread.join()
        else:
            self._stopped.set()
        if self._cleanup_failed:
            raise FunctionToolAuthorityUnavailable("function_tool_grant_review_cleanup_unavailable")

    def __repr__(self):
        return "<private function-tool grant review owner>"
