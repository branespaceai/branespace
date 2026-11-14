"""Bounded Web grant reviews retain data, not idle Run preparation custody.

The surface supplies authenticated home/Origin and host presenter selectors.
Clients select a saved revision and explicit computer limits, never grant keys.
Preparation is scoped to inspection or authorization; neither creates a Run.
"""

from __future__ import annotations

import math
import time
from concurrent.futures import Future
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, field
from queue import Empty, Queue
from threading import Event, Lock, Thread, current_thread

from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityCatalogExpired,
    FunctionToolAuthorityOutcomeUnknown,
    FunctionToolAuthorityToolsChanged,
    FunctionToolAuthorityUnavailable,
    FunctionToolGrantInspection,
    FunctionToolProfileAuthority,
    _DetachedFunctionToolGrantReview,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    FunctionToolRunRolesCatalogExpired,
    FunctionToolRunRolesToolsChanged,
    prepare_function_tool_web_roles,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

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


@dataclass(frozen=True, slots=True, repr=False)
class _Review:
    metadata: _DetachedFunctionToolGrantReview
    result: FunctionToolGrantReview
    presenter_session_id: str
    deadline: float


@dataclass(frozen=True, slots=True, repr=False)
class _Call:
    action: str
    values: dict = field(repr=False)
    reply: Future = field(repr=False)


class FunctionToolGrantReviews:
    """One active request, one waiting read, and sixteen detached review snapshots."""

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
        self._queue: Queue[_Call] = Queue(maxsize=2)
        self._lock, self._stopping, self._stopped = Lock(), Event(), Event()
        self._thread: Thread | None = None
        self._pending = 0
        self._cleanup_failed = False

    def inspect(self, **values) -> FunctionToolGrantReview:
        return self._call("inspect", values)

    def inspect_status(self, **values) -> FunctionToolGrantReview:
        """Read current requirements without retaining an actionable review."""
        return self._call("inspect_status", values)

    def release_review(self, **values):
        """Discard this presenter's consumed detached review; durable command facts remain."""
        return self._call("release_review", values)

    def authorize_all(self, **values):
        return self._call("authorize_all", values)

    def revoke(self, **values):
        return self._call("revoke", values)

    def _call(self, action, values):
        with self._lock:
            if (
                self._stopping.is_set()
                or self._pending >= (2 if action in {"inspect", "inspect_status"} else 1)
                or type(self._presenters) is not InMemoryWebShellPresenterRegistry
                or type(self._origin) is not str
            ):
                raise FunctionToolAuthorityUnavailable(_UNAVAILABLE)
            self._pending += 1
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
                self._pending -= 1
                self._stopping.set()
                raise FunctionToolAuthorityUnavailable(_UNAVAILABLE) from None
        try:
            return call.reply.result()
        finally:
            with self._lock:
                self._pending -= 1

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
                        FunctionToolAuthorityToolsChanged("profile_tools_changed")
                        if isinstance(error, FunctionToolRunRolesToolsChanged)
                        else FunctionToolAuthorityCatalogExpired("profile_catalog_expired")
                        if isinstance(error, FunctionToolRunRolesCatalogExpired)
                        else error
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
            self._reviews.clear()
            while True:
                try:
                    call = self._queue.get_nowait()
                except Empty:
                    break
                call.reply.set_exception(FunctionToolAuthorityUnavailable(_UNAVAILABLE))
            self._stopped.set()

    def _dispatch(self, action, values):
        values = dict(values)
        authority_scope = values.pop("authority_scope")
        origin = values.pop("shell_origin")
        presenter = values.pop("presenter_session_id")
        self._require_presenter(
            authority_scope,
            origin,
            presenter,
            mutation=action not in {"inspect", "inspect_status", "release_review"},
        )
        if action == "release_review":
            snapshot_id = values.get("grant_requirements_snapshot_id")
            require_correlation_id(snapshot_id)
            review = self._reviews.get(snapshot_id)
            if review is not None and review.presenter_session_id == presenter:
                del self._reviews[snapshot_id]
            return None
        if action in {"inspect", "inspect_status"}:
            return self._inspect(presenter=presenter, retain_review=action == "inspect", **values)
        preset_id = values.pop("preset_id")
        require_review_current = values.pop("require_review_current", None)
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
        with closing(
            FunctionToolProfileAuthority._from_detached_review(
                review.metadata, monotonic=self._clock
            )
        ) as captured:
            if action == "revoke":
                # Stale Profile/provider state cannot prevent old-key revocation.
                return captured.revoke(command_origin="local.http", **values)
            duplicate = captured._completed_authorize_all(command_origin="local.http", **values)
            if duplicate is not None:
                return duplicate
        result = review.result
        with self._prepared_authority(
            presenter=presenter,
            preset_id=preset_id,
            expected_revision=result.inspection.preset_revision,
            computer_allowance=result.computer_allowance,
            delegation_lifetime_seconds=result.delegation_lifetime_seconds,
            mutation=True,
        ) as (_, authority):
            authority._adopt_review(review.metadata)
            return authority.authorize_all(
                command_origin="local.http", **values, require_review_current=require_review_current
            )

    def _inspect(
        self,
        *,
        presenter,
        preset_id,
        expected_revision,
        computer_allowance,
        delegation_lifetime_seconds,
        retain_review=True,
    ):
        if retain_review and len(self._reviews) >= _MAX_REVIEWS:
            raise FunctionToolAuthorityUnavailable("function_tool_grant_review_capacity")
        with self._prepared_authority(
            presenter=presenter,
            preset_id=preset_id,
            expected_revision=expected_revision,
            computer_allowance=computer_allowance,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
        ) as (roles, authority):
            inspection = authority.inspect()
            result = FunctionToolGrantReview(
                inspection,
                roles.profile.record.document.computer_selection_id.value,
                roles.profile.computer_resource_reference,
                roles.computer.safe_resource_descriptor["display_label"],
                computer_allowance,
                delegation_lifetime_seconds,
            )
            metadata = (
                authority._detach_review(inspection.grant_requirements_snapshot_id)
                if retain_review
                else None
            )
        # Publish only after all operation-local preparation has been released.
        if metadata is not None:
            self._reviews[inspection.grant_requirements_snapshot_id] = _Review(
                metadata, result, presenter, metadata.snapshot.deadline
            )
        return result

    @contextmanager
    def _prepared_authority(
        self,
        *,
        presenter,
        preset_id,
        expected_revision,
        computer_allowance,
        delegation_lifetime_seconds,
        mutation=False,
    ):
        if self._cleanup_failed:
            raise FunctionToolAuthorityUnavailable("function_tool_grant_review_cleanup_unavailable")
        resources = ExitStack()
        try:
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
                    _grant_review_only=True,
                )
            )
            authority = FunctionToolProfileAuthority.from_prepared_roles(
                roles, monotonic=self._clock
            )
            resources.callback(authority.close)
            yield roles, authority
        except BaseException:
            try:
                resources.close()
            except BaseException:
                self._cleanup_failed = True
            # In particular, never overwrite an uncertain grant-write outcome.
            raise
        else:
            try:
                resources.close()
            except BaseException as error:
                self._cleanup_failed = True
                if not isinstance(error, Exception):
                    raise
                if mutation:
                    raise FunctionToolAuthorityOutcomeUnknown(
                        "function_tool_grant_review_cleanup_unavailable"
                    ) from None
                raise FunctionToolAuthorityUnavailable(
                    "function_tool_grant_review_cleanup_unavailable"
                ) from None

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
