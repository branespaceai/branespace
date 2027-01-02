"""One routed submission owns classification, then ordinary target acceptance."""

import logging
import time
from contextlib import ExitStack, contextmanager, nullcontext, suppress
from dataclasses import asdict
from threading import Event, RLock, Thread
from uuid import UUID, uuid4, uuid5

from branespace.app.runtime.agent_worker.diagnostic_capture import failure_diagnostic_extra
from branespace.app.runtime.agent_worker.diagnostics import (
    capture_host_exception_families,
    capture_host_failure,
)
from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.routing.catalog_readiness import (
    RoutingCatalogPreflightFailed,
    refresh_routed_catalogs,
)
from branespace.app.services.agents.routing.inspection import inspect_router_binding
from branespace.app.services.agents.routing.request import routing_digest as _digest
from branespace.app.services.agents.routing.request import routing_request, text_only_image_handoff
from branespace.app.services.agents.routing.storage import routing_session
from branespace.app.services.agents.routing.submission_context import routing_context
from branespace.app.services.agents.routing.target_authority import (
    RoutingTargetAuthorityRequired,
    RoutingTargetAuthorityUnavailable,
    require_routed_destination_authority,
)
from branespace.app.services.agents.sessions.personal.projections import require_session
from branespace.app.services.extensions.management.lifecycle.activity import (
    selected_agent_activity_reader,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ACTIVE_STATES,
    RoutingAttempt,
    RoutingAttemptConflict,
    RoutingTarget,
)
from branespace.kernel.domain.governance.command_idempotency import validate_idempotency_key
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.scopes import (
    function_tool_profile_accepts_artifacts,
)
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionAttachmentSelection,
    AgentSessionEndpointRejected,
    AgentSessionEndpointSkillRejected,
    AgentSessionTurnSubmissionProjection,
)
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointConflict,
    FunctionToolWebEndpointOutcomeUnknown,
    FunctionToolWebEndpointStorageBusy,
    FunctionToolWebEndpointToolsChanged,
)
from branespace.surfaces.http.features.agents.agent_sessions.routing_contracts import (
    RoutingSubmissionNotFound,
    RoutingSubmissionRejected,
    RoutingSubmissionUnavailable,
)

from .composition import AppAgentSessionEndpoint, acknowledged_route
from .function_tools import AppFunctionToolWebEndpoint

_LOGGER = logging.getLogger(__name__)
_SESSION_SUBMIT = AppAgentSessionEndpoint.submit_turn
_TOOL_SUBMIT = AppFunctionToolWebEndpoint.submit


class AppRoutingSessionEndpoint:
    def __init__(
        self,
        *,
        app_home,
        execution,
        plugin_source_roots,
        mounted_runtime,
        session_endpoint,
        function_tool_endpoint,
        vault=None,
        remote_catalog=None,
        _recover_on_start=True,
        lifecycle_admission=None,
    ):
        if execution is None or execution.provider is None:
            raise TypeError("Routing submissions require a storage composition.")
        self._execution, self._storage = execution, execution.provider
        self._home = resolve_home(app_home)
        self._roots, self._mounted = tuple(plugin_source_roots), mounted_runtime
        self._sessions, self._tools, self._vault = session_endpoint, function_tool_endpoint, vault
        self._catalog = remote_catalog
        self._lifecycle_admission = lifecycle_admission or PluginLifecycleAdmission(
            has_pending_activity=selected_agent_activity_reader(
                self._home, storage_provider=self._storage
            ),
        )
        self._lock, self._owners, self._closed = RLock(), {}, Event()
        if _recover_on_start:
            self._recover()

    def require_surface(self, **surface):
        try:
            # A caller can already own a database snapshot. A routing writer
            # can hold the owner lock until that snapshot releases its read.
            if self._closed.is_set():
                raise RoutingSubmissionUnavailable()
            return self._tools.require_surface(**surface)
        except Exception as error:
            raise RoutingSubmissionUnavailable() from error

    def _transaction(self, callback):
        with routing_session(self._execution) as (store, context):
            return callback(store, context)

    def _read(self, attempt_id):
        with routing_session(self._execution, readonly=True) as (store, _):
            return store.get(attempt_id)

    def _profile(self, profile_id, revision, *, storage_session=None):
        from branespace.app.services.agents.routing_profiles.service import RoutingProfiles

        profile = RoutingProfiles(
            home=self._home,
            plugin_source_roots=self._roots,
            mounted_runtime=self._mounted,
            storage_provider=self._storage,
        ).get(profile_id, session=storage_session)
        if profile.revision != revision or profile.status != "active":
            raise RoutingSubmissionRejected()
        return profile

    def submit(
        self,
        *,
        session_id,
        router_profile_id,
        expected_revision,
        text_blocks,
        idempotency_key,
        attachments=(),
        attachment_egress_confirmed=False,
        computer_allowance,
        delegation_lifetime_seconds,
        read_requests=(),
        response_construction=None,
        _pending_input_admission=None,
        **surface,
    ):
        surface = self.require_surface(**surface)
        with ExitStack() as admission:
            try:
                admission.enter_context(self._lifecycle_admission.agent_activity())
                session_id = require_correlation_id(session_id)
                key = validate_idempotency_key(idempotency_key)
                command = routing_request(
                    session_id=session_id,
                    router_profile_id=router_profile_id,
                    expected_revision=expected_revision,
                    text_blocks=list(text_blocks),
                    attachments=[dict(item) for item in attachments],
                    attachment_egress_confirmed=attachment_egress_confirmed,
                    computer_allowance=computer_allowance,
                    delegation_lifetime_seconds=delegation_lifetime_seconds,
                    read_requests=list(read_requests),
                    response_construction=response_construction,
                )
                fingerprint = _digest(command)
                with plugin_runtime_callback_gate(), self._lock:
                    if self._closed.is_set():
                        raise RoutingSubmissionUnavailable()
                    record = RoutingAttempt(
                        attempt_id=str(uuid4()),
                        session_id=session_id,
                        router_profile_id=router_profile_id,
                        router_profile_revision=expected_revision,
                        request_key_digest=_digest(key),
                        request_digest=fingerprint,
                        submitted_content_object_id=ObjectId.from_bytes(
                            message_content_bytes_from_text_blocks(tuple(text_blocks))
                        ).value,
                    )

                    def reserve(store, context):
                        if _pending_input_admission is not None:
                            _pending_input_admission.require_routing(
                                self._execution, context, request=command, idempotency_key=key
                            )
                        previous = store.by_request(record.request_key_digest)
                        if previous is not None:
                            return previous, False, None
                        profile = self._profile(
                            router_profile_id, expected_revision, storage_session=context.session
                        )
                        session = require_session(context, session_id)
                        if session is None or session.archived:
                            raise RoutingSubmissionRejected()
                        if context.session.turns.active_for_conversation(session_id) is not None:
                            raise RoutingSubmissionRejected()
                        reserved, created = store.reserve(record)
                        return reserved, created, profile

                    try:
                        record, created, profile = self._transaction(reserve)
                    except TransactionOutcomeUnknownError:
                        # No provider was entered. Only exact canonical readback can
                        # close a reservation whose local acknowledgement was lost.
                        def close_unstarted(store, _):
                            if store.get(record.attempt_id) == record:
                                store.advance(
                                    record, state="failed", reason_code="routing_start_unavailable"
                                )

                        with suppress(Exception):
                            self._transaction(close_unstarted)
                        raise
                    if not created:
                        # This writer only observed the existing reservation. Finish it
                        # before rejecting a conflicting replay, so a read-only decision
                        # cannot invalidate preparation for the already accepted turn.
                        if record.request_digest != fingerprint or record.session_id != session_id:
                            raise RoutingSubmissionRejected()
                        return self._projection(record, surface)
                    cancellation = Event()
                    deadline = (
                        time.monotonic_ns()
                        + profile.document.preparation_timeout_seconds * 1_000_000_000
                    )
                    # Transfer process custody before returning HTTP acceptance.
                    # The destination may enter this same gate later; a busy update
                    # probe must leave that admitted continuation usable.
                    admitted = admission.pop_all()
                    try:
                        thread = Thread(
                            target=self._serve_admitted,
                            args=(
                                admitted,
                                record,
                                profile,
                                command,
                                surface,
                                cancellation,
                                deadline,
                                key,
                            ),
                            name="branespace-profile-routing",
                            daemon=True,
                        )
                        self._owners[record.attempt_id] = (cancellation, thread, deadline)
                        thread.start()
                    except Exception:
                        try:
                            self._owners.pop(record.attempt_id, None)
                            self._finish(record.attempt_id, "failed", "routing_start_unavailable")
                        finally:
                            admitted.close()
                        raise
                # Newly reserved acceptance is already acknowledged. Progress
                # belongs to subsequent observations, not another read racing
                # the worker while still returning this reserved revision.
                self.require_surface(**surface)
                return self._project_record(record, submission=None, progress=None)
            except RoutingSubmissionRejected, RoutingSubmissionUnavailable:
                raise
            except RoutingAttemptConflict as error:
                raise RoutingSubmissionRejected() from error
            except Exception as error:
                raise RoutingSubmissionUnavailable() from error

    def read_submission(self, *, session_id, idempotency_key, **surface):
        surface = self.require_surface(**surface)
        try:
            digest = _digest(validate_idempotency_key(idempotency_key))
            record, progress = self._read_progress(
                session_id, lambda store: store.by_request(digest)
            )
            expired = False
            with self._lock:
                owner = self._owners.get(record.attempt_id)
                if owner is not None and time.monotonic_ns() >= owner[2]:
                    owner[0].set()
                    if record.state in ROUTING_ACTIVE_STATES:
                        expired = True
                        record = self._finish(
                            record.attempt_id, state=None, reason="routing_deadline_exceeded"
                        )
            if expired:
                return self._projection(record, surface)
            return self._observed_projection(record, progress, surface)
        except RoutingSubmissionNotFound:
            raise
        except Exception as error:
            raise RoutingSubmissionUnavailable() from error

    def for_turn(self, *, session_id, turn_id, **surface):
        surface = self.require_surface(**surface)
        try:
            record, progress = self._read_progress(
                session_id, lambda store: store.for_turn(turn_id)
            )
            return self._observed_projection(record, progress, surface)
        except RoutingSubmissionNotFound:
            raise
        except Exception as error:
            raise RoutingSubmissionUnavailable() from error

    def cancel(self, *, session_id, attempt_id, idempotency_key, **surface):
        surface = self.require_surface(**surface)
        validate_idempotency_key(idempotency_key)

        def change(store, _connection):
            current = store.get(attempt_id)
            if current is None or current.session_id != session_id:
                raise RoutingSubmissionNotFound()
            if current.state in {"reserved", "selected", "dispatching"}:
                return store.advance(
                    current,
                    state="cancelled",
                    cancellation_requested=True,
                    reason_code="operator_cancelled",
                )
            if current.state == "classifying" and not current.cancellation_requested:
                return store.advance(current, cancellation_requested=True)
            return current

        try:
            record = self._transaction(change)
            with self._lock:
                owner = self._owners.get(attempt_id)
                if owner is not None:
                    owner[0].set()
            if record.state == "submitted":
                self._sessions.cancel_turn(
                    session_id=session_id,
                    turn_id=record.turn_id,
                    authority_scope=surface["authority_scope"],
                    idempotency_key=idempotency_key,
                )
            return self._projection(record, surface)
        except RoutingSubmissionNotFound:
            raise
        except Exception as error:
            raise RoutingSubmissionUnavailable() from error

    def _advance(self, attempt_id, *, _surface=None, **changes):
        def advance(store, context):
            if _surface is not None:
                self.require_surface(**_surface, _storage_session=context.session)
            return self._advance_in_session(store, attempt_id, **changes)

        if _surface is not None:
            # Serialize the presented transition with reservation and shutdown.
            with plugin_runtime_callback_gate(), self._lock:
                return self._transaction(advance)
        return self._transaction(advance)

    @staticmethod
    def _advance_in_session(store, attempt_id, **changes):
        current = store.get(attempt_id)
        if current is None:
            raise RoutingSubmissionUnavailable()
        if current.state not in ROUTING_ACTIVE_STATES:
            return current
        if current.cancellation_requested:
            return store.advance(current, state="cancelled", reason_code="operator_cancelled")
        return store.advance(current, **changes)

    def _finish(self, attempt_id, state, reason):
        """For an interruption without a known outcome, classify the current writer state."""

        def change(store, _):
            current = store.get(attempt_id)
            if current is None or current.state not in ROUTING_ACTIVE_STATES:
                return current
            outcome = state
            if outcome is None:
                outcome = (
                    "outcome_unknown"
                    if current.state in {"classifying", "dispatching"}
                    else "failed"
                )
            return store.advance(current, state=outcome, reason_code=reason)

        return self._transaction(change)

    def _serve_admitted(self, admitted, *args):
        with admitted:
            self._serve(*args)

    def _serve(self, record, profile, command, surface, cancellation, deadline, parent_key=None):
        lifetime = ExitStack()
        try:
            from branespace.app.services.agents.routing.invocation import invoke_profile_route
            from branespace.app.services.agents.routing_profiles.candidates import (
                resolve_routing_candidates,
            )

            invocation_id = str(uuid4())

            def prepare_classification(attempts, storage):
                self.require_surface(**surface, _storage_session=storage.session)
                current = attempts.get(record.attempt_id)
                if current is None:
                    raise RoutingSubmissionUnavailable()
                if current.state not in ROUTING_ACTIVE_STATES:
                    return current, None, None, None
                if current.cancellation_requested:
                    return (
                        attempts.advance(
                            current, state="cancelled", reason_code="operator_cancelled"
                        ),
                        None,
                        None,
                        None,
                    )
                binding = inspect_router_binding(
                    self._home,
                    profile.document.router_provider_id,
                    plugin_source_roots=self._roots,
                    mounted_runtime=self._mounted,
                    storage_provider=self._storage,
                    storage_session=storage.session,
                    transaction_scope=storage.scope,
                )
                from branespace.app.services.agents.tools.preparation.observations import (
                    PreparationObservations,
                )

                def require_local():
                    if cancellation.is_set() or time.monotonic_ns() >= deadline:
                        raise RoutingSubmissionUnavailable()

                observed = None
                if binding.classifier is not None and self._execution.expected_history is not None:
                    observed = lifetime.enter_context(
                        PreparationObservations(
                            provider=self._execution.provider,
                            history=self._execution.expected_history,
                            require_local=require_local,
                        )
                    )
                context, previous_alias = routing_context(
                    home=self._home,
                    execution=self._execution,
                    record=record,
                    prompt_observations=observed,
                    profile=profile,
                    binding=binding,
                    generation_id=(
                        None
                        if binding.classifier is None
                        else self._mounted.computer_resources.host_generation_id
                    ),
                    _storage_context=(attempts, storage),
                )
                current = attempts.advance(
                    current,
                    state="classifying",
                    router_invocation_id=invocation_id,
                    classifier_invocation_id=(
                        None
                        if binding.classifier is None
                        else str(uuid5(UUID(invocation_id), "classifier"))
                    ),
                )
                return current, binding, context, previous_alias

            # These are host-owned facts only. Provider invocation starts after
            # this writer acknowledges classification custody and closes.
            with plugin_runtime_callback_gate(), self._lock:
                record, binding, context, previous_alias = self._transaction(prepare_classification)
            if record.state != "classifying":
                return
            result = invoke_profile_route(
                app_home=self._home,
                mounted_runtime=self._mounted,
                plugin_source_roots=self._roots,
                vault=self._vault,
                profile=profile,
                task_text_blocks=tuple(command["text_blocks"]),
                context_source=context,
                previous_target_alias=previous_alias,
                attachments=tuple(
                    {"media_type": item["media_type"], "size_bytes": item["size_bytes"]}
                    for item in command["attachments"]
                ),
                deadline_ns=deadline,
                cancellation=cancellation,
                invocation_id=invocation_id,
                storage_provider=self._storage,
                _binding=binding,
            )
            if result.state not in {"selected", "uncertain"}:
                self._finish(
                    record.attempt_id,
                    "outcome_unknown"
                    if result.state == "outcome_unknown"
                    else "cancelled"
                    if result.state == "cancelled"
                    else "failed",
                    result.reason_code or "routing_failed",
                )
                return
            alias = (
                result.target_alias
                if result.state == "selected"
                else profile.document.fallback_alias
            )
            from branespace.app.services.agents.routing_profiles.authority import (
                require_routing_profile_authority,
            )

            def select_and_inspect(attempts, context):
                # The classifier has returned. Read cancellation and change the
                # exact current attempt together in the selection writer.
                current = attempts.get(record.attempt_id)
                if current is None:
                    raise RoutingSubmissionUnavailable()
                if current.state not in ROUTING_ACTIVE_STATES:
                    return current, None, None
                if cancellation.is_set() or current.cancellation_requested:
                    return (
                        attempts.advance(
                            current, state="cancelled", reason_code="operator_cancelled"
                        ),
                        None,
                        None,
                    )
                expired = time.monotonic_ns() >= deadline
                if expired or alias is None:
                    reason = (
                        "routing_deadline_exceeded" if expired else "routing_selection_unresolved"
                    )
                    return attempts.advance(current, state="failed", reason_code=reason), None, None
                candidate = next(
                    item for item in profile.document.candidates if item.alias == alias
                )
                target = RoutingTarget(
                    alias, candidate.family, candidate.preset_id, candidate.preset_revision
                )
                current = attempts.advance(
                    current,
                    state="selected",
                    selected_target=target,
                    used_fallback=result.state == "uncertain",
                )
                try:
                    self._profile(
                        current.router_profile_id,
                        current.router_profile_revision,
                        storage_session=context.session,
                    )
                    selected = resolve_routing_candidates((candidate,), session=context.session)[0]
                    binding = inspect_router_binding(
                        self._home,
                        profile.document.router_provider_id,
                        plugin_source_roots=self._roots,
                        mounted_runtime=self._mounted,
                        storage_provider=self._storage,
                        storage_session=context.session,
                        transaction_scope=context.scope,
                    )
                    require_routing_profile_authority(
                        context.session.scoped_permissions, record=profile, binding=binding
                    )
                    return current, selected, None
                except Exception as error:
                    # Selection remains its own acknowledged transition even
                    # when subsequent host metadata cannot admit the target.
                    # No provider callback or target effect runs in this writer.
                    return current, None, error

            record, selected, selection_error = self._transaction(select_and_inspect)
            if record.state != "selected":
                return
            if selection_error is not None:
                raise selection_error
            target = record.selected_target
            handoff_reason = None
            if target.family == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY:
                has_files = bool(command["attachments"])
                if not function_tool_profile_accepts_artifacts(
                    selected.execution_profile, has_files
                ):
                    reduced = text_only_image_handoff(command) if has_files else None
                    if reduced is None:
                        reason = (
                            "routing_target_files_unsupported"
                            if has_files
                            else "routing_target_file_required"
                        )
                        self._finish(record.attempt_id, "failed", reason)
                        return
                    command = reduced
                    handoff_reason = "routing_images_omitted"
            if target.family == "agent.run.composition_preset.model_only.v1" and (
                command["read_requests"] or command["response_construction"] is not None
            ):
                raise ValueError("Selected controls require an Agent Profile.")
            if (
                target.family == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5
                and command["read_requests"]
            ):
                raise ValueError("Selected read delegation requires a function-tool Agent Profile.")
            try:
                require_routed_destination_authority(
                    home=self._home,
                    plugin_source_roots=self._roots,
                    mounted_runtime=self._mounted,
                    storage_provider=self._storage,
                    selected=selected,
                    has_attachments=bool(command["attachments"]),
                )
            except RoutingTargetAuthorityRequired:
                self._finish(record.attempt_id, "failed", "routing_target_authorization_required")
                return
            except RoutingTargetAuthorityUnavailable:
                self._finish(
                    record.attempt_id, "failed", "routing_target_authorization_unavailable"
                )
                return
            if cancellation.is_set() or time.monotonic_ns() >= deadline:
                self._finish(record.attempt_id, "failed", "routing_dispatch_expired")
                return
            record = self._advance(
                record.attempt_id, state="dispatching", reason_code=handoff_reason, _surface=surface
            )
            if record.state != "dispatching":
                return
            if target.family == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY:
                candidate = next(
                    item for item in profile.document.candidates if item.alias == target.alias
                )
                try:
                    self._prepare_catalogs(
                        record, profile, candidate, selected, surface, cancellation, deadline
                    )
                except RoutingCatalogPreflightFailed as error:
                    # Only this closed preflight result proves ordinary target
                    # submission has not begun. Generic dispatch errors remain unknown.
                    self._finish(record.attempt_id, error.state, error.reason_code)
                    return
            submitted = None
            try:
                dispatch = self._dispatch
                if (
                    getattr(dispatch, "__func__", None) is _HOST_DISPATCH
                    and dispatch.__self__ is self
                ):
                    submitted = dispatch(record, selected, command, surface, parent_key=parent_key)
                else:
                    dispatch(record, selected, command, surface)
            except FunctionToolWebEndpointOutcomeUnknown:
                self._observe_target_receipt(record, surface, cancellation, deadline)
            except FunctionToolWebEndpointToolsChanged, AgentSessionEndpointSkillRejected:
                raise  # Handle these proofs identically on dispatch and late receipt.
            except AgentSessionEndpointRejected, FunctionToolWebEndpointConflict:
                self._finish(record.attempt_id, "failed", "routing_target_rejected")
                return
            # Ordinary acceptance commits its route linkage in the same transaction.
            if (
                not acknowledged_route(submitted, record)
                and self._read(record.attempt_id).state != "submitted"
            ):
                raise RuntimeError("Routing target acceptance was not proven.")
        except FunctionToolWebEndpointToolsChanged:
            # The target proves this key was never accepted. This can arrive
            # in the first response or when observing that same owner's receipt.
            self._finish(record.attempt_id, "failed", "routing_catalog_tools_changed")
        except AgentSessionEndpointSkillRejected:
            self._finish(record.attempt_id, "failed", "routing_target_rejected")
        except FunctionToolWebEndpointStorageBusy:
            self._finish(record.attempt_id, "failed", "routing_target_storage_busy")
        except Exception as error:
            with suppress(BaseException):
                sites, database_errors = capture_host_failure(error)
                _LOGGER.warning(
                    "routing_submission_failure attempt=%s stage=%s "
                    "host_sites=%s database_errors=%s",
                    record.attempt_id,
                    record.state,
                    sites,
                    database_errors,
                    extra=failure_diagnostic_extra(
                        "routing",
                        attempt_id=record.attempt_id,
                        stage=record.state,
                        host_sites=sites,
                        database_errors=database_errors,
                        exception_families=capture_host_exception_families(error),
                    ),
                )
            with suppress(Exception):
                self._finish(record.attempt_id, state=None, reason="routing_execution_unavailable")
        finally:
            lifetime.close()
            command.clear()
            with self._lock:
                self._owners.pop(record.attempt_id, None)

    def _observe_target_receipt(self, record, surface, cancellation, deadline):
        """Observe the already dispatched owner; never start another submission."""
        while True:
            current = self._read(record.attempt_id)
            if current is not None and current.state == "submitted":
                return
            remaining = (deadline - time.monotonic_ns()) / 1_000_000_000
            if (
                current is None
                or current.state != "dispatching"
                or cancellation.is_set()
                or remaining <= 0
            ):
                raise FunctionToolWebEndpointOutcomeUnknown()
            receipt = self._tools.read_submission(
                session_id=record.session_id,
                idempotency_key=record.target_idempotency_key,
                **surface,
            )
            if receipt is not None:
                return  # The caller still requires the atomically linked canonical receipt.
            cancellation.wait(min(0.1, remaining))

    def _prepare_catalogs(
        self, record, profile, candidate, selected, surface, cancellation, deadline
    ):
        from branespace.app.services.agents.routing_profiles.authority import (
            require_routing_profile_authority,
        )
        from branespace.app.services.agents.routing_profiles.candidates import (
            resolve_routing_candidates,
        )
        from branespace.app.services.agents.routing_profiles.errors import RoutingProfileConflict
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        observations = None

        def require_local():
            if self._closed.is_set() or cancellation.is_set():
                raise RoutingCatalogPreflightFailed("cancelled")
            if time.monotonic_ns() >= deadline:
                raise RoutingCatalogPreflightFailed("preparation_expired")

        @contextmanager
        def current_snapshot(*, after_wait=False):
            require_local()
            if after_wait and observations is not None:
                # Waiting for a different refresh owner starts a new observation.
                observations.discard_prompt_facts()
            with ExitStack() as transaction:
                try:
                    with plugin_runtime_callback_gate():
                        attempts, context = transaction.enter_context(
                            routing_session(self._execution, readonly=True)
                        )
                        require_local()
                        session = context.session
                        self.require_surface(**surface, _storage_session=session)
                    # Cancellation and target authority belong to this same fresh snapshot.
                    current = attempts.get(record.attempt_id)
                    if current is not None and current.cancellation_requested:
                        raise RoutingCatalogPreflightFailed("cancelled")
                    if (
                        current is None
                        or current.state != "dispatching"
                        or current.selected_target != record.selected_target
                    ):
                        raise RoutingCatalogPreflightFailed("unavailable")
                    profile_current = (
                        self._profile(
                            record.router_profile_id,
                            record.router_profile_revision,
                            storage_session=session,
                        )
                        == profile
                    )
                    selected_current = resolve_routing_candidates((candidate,), session=session)[0]
                    if not profile_current or selected_current != selected:
                        raise RoutingCatalogPreflightFailed("tools_changed")
                    binding = inspect_router_binding(
                        self._home,
                        profile.document.router_provider_id,
                        plugin_source_roots=self._roots,
                        mounted_runtime=self._mounted,
                        storage_provider=self._storage,
                        storage_session=session,
                    )
                    require_routing_profile_authority(
                        session.scoped_permissions,
                        record=profile,
                        binding=binding,
                    )
                except RoutingSubmissionRejected, RoutingProfileConflict:
                    raise RoutingCatalogPreflightFailed("tools_changed") from None
                yield session
            # Closing the snapshot can block. Fence discovery after releasing it.
            require_local()

        def require_current():
            with current_snapshot(after_wait=True):
                pass

        @contextmanager
        def read_stage():
            nonlocal observations
            with current_snapshot() as session:
                # A provider supplied without a pinned history owns an ordinary
                # snapshot. Only an admitted phase can witness reusable reads.
                if observations is None and self._execution.expected_history is not None:
                    observations = lifetime.enter_context(
                        PreparationObservations(
                            provider=self._execution.provider,
                            history=self._execution.expected_history,
                            require_local=require_local,
                        )
                    )
                with nullcontext() if observations is None else observations.bind_session(session):
                    yield session

        with ExitStack() as lifetime:
            refresh_routed_catalogs(
                self._catalog,
                profile=selected.record,
                attempt_id=record.attempt_id,
                deadline_ns=deadline,
                require_current=require_current,
                read_stage=read_stage,
                _review_provider=self._execution.provider,
            )
        require_local()

    def _dispatch(self, record, selected, command, surface, *, parent_key=None):
        target = record.selected_target
        common = dict(
            session_id=record.session_id,
            preset_id=target.preset_id,
            text_blocks=tuple(command["text_blocks"]),
            attachment_egress_confirmed=command["attachment_egress_confirmed"],
            idempotency_key=record.target_idempotency_key,
            _routing_attempt_id=record.attempt_id,
        )
        # Only the ordinary host acceptance path receives the original request
        # key. A replacement endpoint keeps its existing target-scoped inputs.
        if target.family == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY:
            endpoint, submit, original = self._tools, self._tools.submit, _TOOL_SUBMIT
            endpoint_type = AppFunctionToolWebEndpoint
        else:
            endpoint, submit, original = self._sessions, self._sessions.submit_turn, _SESSION_SUBMIT
            endpoint_type = AppAgentSessionEndpoint
        host = (
            type(endpoint) is endpoint_type
            and getattr(submit, "__func__", None) is original
            and submit.__self__ is endpoint
        )
        if host:
            common["_routing_parent_key"] = parent_key
        if target.family == "agent.run.composition_preset.model_only.v1":
            if command["read_requests"] or command["response_construction"] is not None:
                raise ValueError("Selected controls require an Agent Profile.")
            submitted = submit(
                **common,
                preset_revision=target.preset_revision,
                model_id=selected.record.document.model_id,
                attachments=tuple(
                    AgentSessionAttachmentSelection(**item) for item in command["attachments"]
                ),
                authority_scope=surface["authority_scope"],
            )
        elif target.family == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5:
            companion = selected.conversation_companion
            construction = command["response_construction"]
            operators = (
                None
                if construction is None
                else AgentRunSequentialResponseConstructionSelection(
                    construction
                ).operator_provider_ids
            )
            submitted = submit(
                **(common | {"preset_id": companion.preset_id}),
                preset_revision=companion.revision,
                sequential_preset_id=target.preset_id,
                sequential_preset_revision=target.preset_revision,
                model_id=selected.record.document.model_id,
                attachments=tuple(
                    AgentSessionAttachmentSelection(**item) for item in command["attachments"]
                ),
                run_defaults=dict(
                    computer_allowance=command["computer_allowance"],
                    delegation_lifetime_seconds=command["delegation_lifetime_seconds"],
                    response_operators=None if operators is None else list(operators),
                ),
                web_presenter_session_id=surface["presenter_session_id"],
                shell_origin=surface["shell_origin"],
                authority_scope=surface["authority_scope"],
            )
        else:
            submitted = submit(
                **common,
                expected_revision=target.preset_revision,
                attachments=command["attachments"],
                computer_allowance=command["computer_allowance"],
                delegation_lifetime_seconds=command["delegation_lifetime_seconds"],
                read_requests=command["read_requests"],
                response_construction=command["response_construction"],
                **surface,
            )
        return submitted if host else None

    def _projection(self, record, surface):
        if record is None:
            raise RoutingSubmissionNotFound()
        current, progress = self._read_progress(
            record.session_id, lambda store: store.get(record.attempt_id)
        )
        return self._observed_projection(current, progress, surface)

    def _read_progress(self, session_id, lookup):
        from branespace.app.services.models.context.progress import routing_context_progress

        with routing_session(self._execution, readonly=True) as (attempts, context):
            record = lookup(attempts)
            if record is None or record.session_id != require_correlation_id(session_id):
                raise RoutingSubmissionNotFound()
            progress = routing_context_progress(context.session, context.principal_scope, record)
        return record, progress

    def _observed_projection(self, record, progress, surface):
        submission = None
        if record.turn_id is not None:
            turn = self._sessions.get_turn(session_id=record.session_id, turn_id=record.turn_id)
            submission = AgentSessionTurnSubmissionProjection(turn=turn, duplicate=True)
        self.require_surface(**surface)
        return self._project_record(record, submission=submission, progress=progress)

    @staticmethod
    def _project_record(record, *, submission, progress):
        return dict(
            schema_id="conversation.routing_submission.v1",
            schema_version=1,
            attempt_id=record.attempt_id,
            session_id=record.session_id,
            router_profile_id=record.router_profile_id,
            router_profile_revision=record.router_profile_revision,
            revision=record.revision,
            state=record.state,
            reason_code=record.reason_code,
            selected_target=None
            if record.selected_target is None
            else asdict(record.selected_target),
            router_invocation_id=record.router_invocation_id,
            classifier_invocation_id=record.classifier_invocation_id,
            context_compaction=progress,
            submission=submission,
        )

    def _recover(self):
        while True:

            def recover(store, _):
                pending = store.pending()
                for record in pending:
                    store.advance(
                        record,
                        state="outcome_unknown"
                        if record.state in {"classifying", "dispatching"}
                        else "failed",
                        reason_code="routing_runtime_restarted",
                    )
                return bool(pending)

            if not self._transaction(recover):
                return

    def close(self):
        with self._lock:
            self._closed.set()
            for cancellation, _thread, _deadline in self._owners.values():
                cancellation.set()


_HOST_DISPATCH = AppRoutingSessionEndpoint._dispatch
