"""One hosted Web turn keeps live consent and execution on its owning thread.

HTTP/application threads exchange bounded snapshots and signed decisions with
this owner. They never acquire Run launch custody or an unbound tool invoker.
Transient progress is not durable truth; all acceptance, cancellation, Run and
terminal records remain in the existing conversation and Agent state machines.
"""

from __future__ import annotations

import hashlib
import time
from concurrent.futures import Future, TimeoutError
from datetime import UTC, datetime
from threading import Condition, Event, Thread, current_thread
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    FunctionToolInitialOwnerOutcomeUnknown,
    function_tool_initial_preparation_transition,
    prepare_function_tool_web_initial_run,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.web_presenter import (
    build_sequential_web_computer_operation_approval_presenter,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.activity import (
    _bind_sequential_agent_activity_sink,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _SequentialAgentRunLiveCancellationControl,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    SequentialRunInitialChallengeStorageBusy,
)
from branespace.app.services.agents.runs.sequential.preparation.session.diagnostics import (
    report_run_failure,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    FunctionToolTurnContextOutcomeUnknown,
    FunctionToolTurnContextPermissionRequired,
    FunctionToolTurnContextStorageBusy,
    prepare_function_tool_web_turn,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionOutcomeUnknown
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_TURN_PROFILE_NAMESPACE,
    AGENT_SESSION_TURN_SUBMIT_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_web_turn,
)
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.app.services.agents.sessions.projections.activity import AgentSessionActivityHub
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_web_turn,
    fail_unpublished_function_tool_turn,
    initial_catalog_failure,
    initial_consumption_failure,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    FunctionToolRunRolesStorageBusy,
    FunctionToolRunRolesToolsChanged,
    prepare_function_tool_web_roles,
)
from branespace.app.services.agents.tools.preparation.storage import (
    profile_read_session,
    runtime_storage_provider,
)
from branespace.app.services.computer_executions.approvals.shell_selection import (
    REVIEW_REQUIRED_REASON,
    ShellReviewRequired,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.connections.catalog.bindings import (
    RemoteFunctionToolPreparationExpired,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterProof,
)
from branespace.app.services.governance.local_access.web_shell_presenter.waiting import ReviewWake
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengePacket,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    AgentSessionTurnState,
    validate_agent_session_turn_attachments,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id

from .function_tool_review import (
    _UNAVAILABLE,
    FunctionToolWebInitialDecisionReceipt,
    FunctionToolWebInitialSnapshot,
    FunctionToolWebTurnDecisionConflict,
    FunctionToolWebTurnOutcomeUnknown,
    FunctionToolWebTurnStorageBusy,
    FunctionToolWebTurnToolsChanged,
    FunctionToolWebTurnUnavailable,
    _FunctionToolInitialApprovalExpired,
    _InitialDecision,
)
from .function_tool_review import FunctionToolWebApprovalClosure as FunctionToolWebApprovalClosure
from .function_tool_wait import submission_receipt

_MAX_WAIT_MS = 30_000
_MAX_WAITERS = 16
_MAX_DECISIONS = 128


class FunctionToolWebTurn:
    """One bounded turn owner retains the queued decision and acknowledges duplicate submissions."""

    def __init__(
        self,
        *,
        home,
        plugin_source_roots,
        mounted_runtime,
        remote_catalog,
        presenter_registry,
        shell_origin,
        authority_scope,
        presenter_session_id,
        session_id,
        preset_id,
        expected_revision,
        text_blocks,
        computer_allowance,
        delegation_lifetime_seconds,
        idempotency_key,
        computer_process_gates,
        activity_hub=None,
        attachments=(),
        attachment_egress_confirmed=False,
        read_requests=(),
        response_construction=None,
        model_input_capture=None,
        _routing_attempt_id=None,
        _routing_parent_key=None,
        app_document=None,
    ):
        self._home = resolve_home(home)
        self._roots, self._mounted = tuple(plugin_source_roots), mounted_runtime
        self._catalog, self._presenters = remote_catalog, presenter_registry
        self._computer_gates = computer_process_gates
        self._model_input_capture = model_input_capture
        self._routing_attempt_id = _routing_attempt_id
        self._routing_parent_key = _routing_parent_key
        self._app_document = app_document
        self._computer_presenter = None
        self._artifact_presenter = None
        self._live_control = None
        self._surface = dict(
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            presenter_session_id=presenter_session_id,
        )
        self._origin = shell_origin
        self._condition, self._stop, self._finished = Condition(), Event(), Event()
        self._wake = ReviewWake(self._condition)
        self._observation_links = []
        self._thread = None
        self._waiters = 0
        self._submitted, self._submission_shutdown = Future(), Future()
        self._pending = None
        self._deciding = False
        self._decisions = {}
        self._initial_owner = self._custody = None
        self._presenter = self._tool_session = None
        self._approval_closure = None
        self._turn = None
        self._snapshot = FunctionToolWebInitialSnapshot(0, "preparing", None)
        self._activity = activity_hub
        try:
            if (
                type(mounted_runtime) is not MountedPluginRuntime
                or type(computer_process_gates) is not ComputerExecutionProcessGates
                or type(presenter_registry) is not InMemoryWebShellPresenterRegistry
                or (activity_hub is not None and type(activity_hub) is not AgentSessionActivityHub)
            ):
                raise ValueError
            self._require_surface(preliminary=True, **self._surface)
            self._session_id = require_correlation_id(session_id)
            self._idempotency_key = validate_idempotency_key(idempotency_key)
            validate_preset_id(preset_id)
            validate_preset_revision(expected_revision)
            if (
                any(
                    type(value) is not int or not 1 <= value <= maximum
                    for value, maximum in (
                        (computer_allowance, MAX_EXACT_INTEGER),
                        (delegation_lifetime_seconds, MAX_EXACT_INTEGER),
                    )
                )
                or type(text_blocks) not in (tuple, list)
                or not 1 <= len(text_blocks) <= 32
                or any(type(block) is not str for block in text_blocks)
                or sum(len(block) for block in text_blocks)
                > SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES
                or len(canonical_json_bytes(list(text_blocks)))
                > SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES
            ):
                raise ValueError
            self._blocks = tuple(text_blocks)
            self._read_requests = bounded_json_value(
                [] if type(read_requests) is tuple and not read_requests else read_requests,
                maximum_bytes=131_072,
            )
            from branespace.kernel.domain.tools.agent.authority.response_construction import (
                construction_selection,
            )

            self._response_construction = (
                None
                if response_construction is None
                else construction_selection(response_construction).payload
            )
            self._attachments = validate_agent_session_turn_attachments(
                tuple(AgentSessionTurnAttachment(**item) for item in attachments),
                attachment_egress_confirmed=attachment_egress_confirmed,
            )
            self._attachment_egress_confirmed = attachment_egress_confirmed
            self._selectors = dict(
                preset_id=preset_id,
                expected_revision=expected_revision,
                predicate_count=1,
                computer_allowance=computer_allowance,
                delegation_lifetime_seconds=delegation_lifetime_seconds,
            )
        except Exception:
            raise FunctionToolWebTurnUnavailable() from None

        self._wake.observe_retirement(self._presenters, presenter_session_id)

    def submit(self, *, _caller_shutdown=None, **surface):
        """Start at most once and return this owner's acceptance receipt."""
        self._require_surface(preliminary=True, **surface)
        with self._condition:
            if (
                self._stop.is_set()
                or self._waiters >= _MAX_WAITERS
                or _caller_shutdown is not None
                and _caller_shutdown.done()
            ):
                raise FunctionToolWebTurnUnavailable()
            self._waiters += 1
            if self._thread is None:
                self._thread = Thread(
                    target=self._serve, name="branespace-function-tool-web-turn", daemon=True
                )
                try:
                    self._thread.start()
                except Exception:
                    self._waiters -= 1
                    self._thread = None
                    self._stop.set()
                    raise FunctionToolWebTurnUnavailable() from None
        try:
            return submission_receipt(self, _caller_shutdown, _MAX_WAIT_MS / 1000, surface)
        except TimeoutError:
            raise FunctionToolWebTurnOutcomeUnknown() from None
        finally:
            with self._condition:
                self._waiters -= 1

    def read_submission(self, *, session_id, **surface):
        """Read this live owner's receipt without starting or repeating submission."""
        self._require_surface(preliminary=True, **surface)
        if require_correlation_id(session_id) != self._session_id:
            raise FunctionToolWebTurnUnavailable()
        with self._condition:
            if self._stop.is_set() or self._thread is None:
                raise FunctionToolWebTurnUnavailable()
            if not self._submitted.done():
                return None
        result = self._submitted.result(timeout=0)
        self._require_surface(preliminary=True, **surface)
        return result

    def subscribe_observation(self, callback):
        return self._wake.subscribe(callback)

    def wait_for_initial(self, *, after_revision=0, wait_ms=0, **surface):
        self._require_surface(preliminary=True, **surface)
        cutoff = self._wait_deadline(wait_ms)
        if type(after_revision) is not int or after_revision < 0:
            raise FunctionToolWebTurnUnavailable()
        if wait_ms == 0:
            with self._condition:
                if after_revision > self._snapshot.revision:
                    raise FunctionToolWebTurnUnavailable()
                result = self._snapshot
            self._require_surface(
                preliminary=result.state != "prepared" or result.revision <= after_revision,
                **surface,
            )
            return result
        with self._condition:
            if after_revision > self._snapshot.revision or self._waiters >= _MAX_WAITERS:
                raise FunctionToolWebTurnUnavailable()
            self._waiters += 1
            try:
                while (
                    self._snapshot.revision == after_revision
                    and not self._finished.is_set()
                    and time.monotonic() < cutoff
                ):
                    self._condition.wait(timeout=max(0, cutoff - time.monotonic()))
                result = self._snapshot
            finally:
                self._waiters -= 1
        self._require_surface(
            preliminary=result.state != "prepared" or result.revision <= after_revision, **surface
        )
        return result

    def decide_initial(
        self,
        *,
        challenge_packet,
        decision,
        presenter_proof,
        idempotency_key,
        wait_ms=_MAX_WAIT_MS,
        **surface,
    ):
        self._require_surface(**surface)
        cutoff = self._wait_deadline(wait_ms)
        try:
            key = validate_idempotency_key(idempotency_key)
            if (
                type(challenge_packet) is not SequentialRunChallengePacket
                or type(decision) is not SequentialRunApprovalDecisionValue
                or type(presenter_proof) is not WebShellPresenterProof
            ):
                raise ValueError
            digest = hashlib.sha256(
                canonical_json_bytes(
                    {
                        "packet": challenge_packet.to_transport_payload(),
                        "decision": decision.value,
                        "proof": presenter_proof.to_payload(),
                    }
                )
            ).hexdigest()
        except Exception:
            raise FunctionToolWebTurnUnavailable() from None
        with self._condition:
            if self._waiters >= _MAX_WAITERS:
                raise FunctionToolWebTurnUnavailable()
            previous = self._decisions.get(key)
            if previous is not None:
                if previous[0] != digest:
                    raise FunctionToolWebTurnDecisionConflict()
                reply = previous[1]
            else:
                if (
                    self._snapshot.state != "prepared"
                    or self._stop.is_set()
                    or self._pending is not None
                    or self._deciding
                    or len(self._decisions) >= _MAX_DECISIONS
                    or self._snapshot.prepare_result.challenge_packet.challenge_id
                    != challenge_packet.challenge_id
                ):
                    raise FunctionToolWebTurnUnavailable()
                reply = Future()
                self._decisions[key] = (digest, reply)
                self._pending = _InitialDecision(challenge_packet, decision, presenter_proof, reply)
                self._wake.signal("publication")
            self._waiters += 1
        try:
            try:
                return reply.result(timeout=max(0, cutoff - time.monotonic()))
            except TimeoutError:
                return FunctionToolWebInitialDecisionReceipt(
                    "pending", challenge_packet.challenge_id
                )
        finally:
            with self._condition:
                self._waiters -= 1

    def tool_presentation(self, *, job_id, **surface):
        """Application-only delivery of the exact live Job key and bounded presenter."""
        self._require_surface(preliminary=True, **surface)
        with self._condition:
            if (
                self._stop.is_set()
                or self._finished.is_set()
                or self._turn is None
                or self._turn.job_id != job_id
                or self._presenter is None
                or self._tool_session is None
            ):
                raise FunctionToolWebTurnUnavailable()
            presenter, session = self._presenter, self._tool_session
        if (
            self._presenters.resolve_tool_operation_session(
                job_id=job_id, presenter_session_id=session.presenter_session_id, preliminary=True
            )
            is None
        ):
            raise FunctionToolWebTurnUnavailable()
        return presenter, session

    def closed_approval_presentation(self, **selectors):
        from .function_tool_closed_presentation import closed_approval_presentation

        return closed_approval_presentation(self, **selectors)

    def _serve(self):
        from .function_tool_preparation import preparation_input_cancellation

        parent_key, self._routing_parent_key = self._routing_parent_key, None
        acceptance_started = False
        started_execution = False
        stage = "initialization"
        try:
            runtime = self._mounted.loading_result
            provider = runtime_storage_provider(self._home, runtime)
            publication = runtime._publication_metadata
            # Keep nested repositories on the mounted history's admitted writer.
            service = AgentSessionService(
                app_home=self._home,
                plugin_source_roots=self._roots,
                storage_provider=provider,
                execution_storage=PersonalExecutionStorage(
                    provider, expected_history=None if publication is None else publication.history
                ),
            )
            generation = str(uuid4())
            stage = "roles"
            with prepare_function_tool_web_roles(
                home=self._home,
                plugin_source_roots=self._roots,
                mounted_runtime=self._mounted,
                remote_catalog=self._catalog,
                presenter_registry=self._presenters,
                verified_authority_scope=self._surface["authority_scope"],
                shell_origin=self._origin,
                presenter_session_id=self._surface["presenter_session_id"],
                _read_cancellation=preparation_input_cancellation(
                    session_id=self._session_id,
                    routing_attempt_id=self._routing_attempt_id,
                    idempotency_key=self._idempotency_key,
                    stop=self._stop,
                ),
                **self._selectors,
            ) as roles:
                if self._stop.is_set():
                    raise FunctionToolWebTurnUnavailable()
                acceptance_started = True
                stage = "submission"
                pending_request = None
                if self._idempotency_key.startswith("pending-input-"):
                    from dataclasses import asdict

                    from branespace.kernel.domain.agents.inputs.tools import FunctionToolCommand
                    from branespace.kernel.domain.substrate.json_values import to_json_compatible

                    pending_request = FunctionToolCommand.from_payload(
                        dict(
                            family="function_tools",
                            surface=self._surface,
                            submission=dict(
                                preset_id=self._selectors["preset_id"],
                                expected_revision=self._selectors["expected_revision"],
                                goal=[dict(type="text", text=text) for text in self._blocks],
                                computer_allowance=self._selectors["computer_allowance"],
                                delegation_lifetime_seconds=self._selectors[
                                    "delegation_lifetime_seconds"
                                ],
                                attachments=[asdict(item) for item in self._attachments],
                                attachment_egress_confirmed=self._attachment_egress_confirmed,
                                read_requests=to_json_compatible(self._read_requests),
                                response_construction=self._response_construction,
                            ),
                        )
                    )
                submitted, claimed = submit_function_tool_web_turn(
                    service=service,
                    roles=roles,
                    session_id=self._session_id,
                    text_blocks=self._blocks,
                    attachments=self._attachments,
                    attachment_egress_confirmed=self._attachment_egress_confirmed,
                    generation_id=generation,
                    idempotency_key=self._idempotency_key,
                    _routing_attempt_id=self._routing_attempt_id,
                    _routing_parent_key=parent_key,
                    _pending_input_request=pending_request,
                )
                self._blocks = None
                with self._condition:
                    self._turn = claimed
                self._publish("preparing", turn_id=submitted.turn.turn_id)
                self._submitted.set_result(submitted)
                if claimed is None:
                    self._publish("finished", turn_id=submitted.turn.turn_id)
                    return
                stage = "context"
                roles, predicate = roles.with_conversation_computer_plan(
                    storage_provider=provider,
                    expected_history=publication.history,
                )
                prepared = prepare_function_tool_web_turn(
                    roles=roles,
                    claimed=claimed,
                    computer_predicates=[predicate],
                    read_requests=self._read_requests,
                    response_construction=self._response_construction,
                )
                stage = "initial"
                # The initial owner reads direct exit authority fresh. Private
                # derivations may cross unchanged stages under their DB proof.
                owner = None
                try:
                    with function_tool_initial_preparation_transition(prepared):
                        owner = prepare_function_tool_web_initial_run(prepared)
                        with self._condition:
                            self._initial_owner = owner
                        stage = "consumption"
                        implicit = owner.can_consume_web_without_effect_delegation()
                        if implicit:
                            # This only resolves the live presenter. The implicit
                            # approval writer below checks that same binding fresh.
                            self._require_surface(preliminary=True, **self._surface)
                            settled = service.settle_requested_cancellation(
                                claimed=claimed, generation_id=claimed.claimed_generation_id
                            )
                            if settled is not None:
                                self._publish("finished")
                                return
                            if self._stop.is_set():
                                raise FunctionToolWebTurnUnavailable()
                            initialized = owner.consume_web_without_effect_delegation()
                    if not implicit:
                        if roles._observations is not None:
                            roles._observations.discard_prompt_facts()
                        # The challenge write may have outlasted the original catalog.
                        self._require_initial_wait_current(owner)
                        self._publish("prepared", prepare_result=owner.prepare_result)
                        initialized = self._await_initial(owner, service, claimed)
                    if initialized is None:
                        return
                    if initialized.state.value != "initialized":
                        challenge = initialized.challenge
                        report_run_failure(
                            turn_id=claimed.turn_id,
                            challenge_id=challenge.challenge_id if challenge else None,
                            stage=stage,
                        )
                        self._fail_unpublished_turn(
                            service,
                            claimed,
                            unknown=initialized.state.value == "outcome_unknown",
                            initial_tool_failure=initial_consumption_failure(initialized),
                            shell_review_required=(
                                initialized.failure_code == REVIEW_REQUIRED_REASON
                            ),
                            initial_storage_check_failed=(
                                initialized.failure_code == "initial_storage_check_failed"
                            ),
                        )
                        self._publish(
                            "outcome_unknown"
                            if initialized.state.value == "outcome_unknown"
                            else "finished"
                        )
                        return
                    custody = initialized.custody
                    with self._condition:
                        self._custody, self._turn = custody, custody._turn
                    if self._stop.is_set():
                        custody.close()
                        self._fail_unpublished_turn(service, claimed, unknown=True)
                        self._publish("outcome_unknown")
                        return
                    self._publish("running")
                    started_execution = True
                    stage = "execution"
                    activity = _bind_sequential_agent_activity_sink(
                        None
                        if self._activity is None
                        else self._activity.sink_for(
                            session_id=self._session_id,
                            turn_id=claimed.turn_id,
                            default_source_class="core",
                        )
                    )
                    terminal = execute_function_tool_web_turn(
                        custody,
                        **({"app_document": self._app_document} if self._app_document else {}),
                        accepted_submission=submitted,
                        presenter_ready=self._presenter_ready,
                        artifact_presenter_ready=self._artifact_presenter_ready,
                        activity_sink=activity,
                        answer_snapshot_publisher=(
                            None
                            if self._activity is None
                            else self._activity.answer_snapshot_publisher_for(
                                session_id=self._session_id, turn_id=claimed.turn_id
                            )
                        ),
                        computer_process_gates=self._computer_gates,
                        computer_presenter_factory=self._computer_presenter_factory,
                        live_control_ready=self._live_control_ready,
                        model_input_capture=self._model_input_capture,
                    )
                    self._publish(
                        "outcome_unknown"
                        if terminal.state is AgentSessionTurnState.OUTCOME_UNKNOWN
                        else "finished"
                    )
                finally:
                    if owner is not None:
                        owner.close()
        except BaseException as error:
            unknown = (
                started_execution
                or not isinstance(error, Exception)
                or isinstance(
                    error,
                    (
                        FunctionToolInitialOwnerOutcomeUnknown,
                        FunctionToolTurnContextOutcomeUnknown,
                        AgentSessionOutcomeUnknown,
                        FunctionToolWebTurnOutcomeUnknown,
                    ),
                )
            )
            refusal = None
            if not self._submitted.done():
                # This owner's preparation precedes submission. Check prior owners
                # of the same logical key before publishing a definite refusal.
                if not acceptance_started and not unknown:
                    if isinstance(error, FunctionToolRunRolesToolsChanged):
                        refusal = FunctionToolWebTurnToolsChanged()
                    elif isinstance(error, FunctionToolRunRolesStorageBusy):
                        refusal = FunctionToolWebTurnStorageBusy()
                if refusal is not None and not self._submission_key_is_unreserved():
                    refusal = None
                    unknown = True
                self._submitted.set_exception(
                    FunctionToolWebTurnOutcomeUnknown()
                    if unknown
                    else refusal or FunctionToolWebTurnUnavailable()
                )
            if not isinstance(refusal, FunctionToolWebTurnToolsChanged):
                report_run_failure(
                    turn_id=None if self._turn is None else self._turn.turn_id,
                    stage=stage,
                    error=error,
                )
            if self._turn is not None:
                try:
                    self._fail_unpublished_turn(
                        service,
                        self._turn,
                        unknown=unknown,
                        initial_approval_expired=isinstance(
                            error, _FunctionToolInitialApprovalExpired
                        ),
                        catalog_deadline=isinstance(
                            error.__cause__, RemoteFunctionToolPreparationExpired
                        ),
                        context_permission_required=isinstance(
                            error, FunctionToolTurnContextPermissionRequired
                        ),
                        shell_review_required=isinstance(error, ShellReviewRequired),
                        context_storage_busy=stage == "context"
                        and type(error) is FunctionToolTurnContextStorageBusy,
                        initial_storage_busy=stage == "initial"
                        and type(error) is SequentialRunInitialChallengeStorageBusy,
                        initial_tool_failure=(
                            initial_catalog_failure(error)
                            if stage in ("context", "initial")
                            else None
                        ),
                    )
                except Exception:
                    unknown = True
            self._publish("outcome_unknown" if unknown else "unavailable")
        finally:
            for resource in (
                self._computer_presenter,
                self._artifact_presenter,
                self._presenter,
                self._custody,
                self._initial_owner,
            ):
                if resource is not None:
                    try:
                        resource.close()
                    except Exception:
                        self._publish("outcome_unknown")
            from .function_tool_closed_presentation import retain_approval_closure

            retain_approval_closure(self)
            with self._condition:
                self._blocks = self._pending = self._tool_session = None
                self._initial_owner = self._custody = self._presenter = None
                self._live_control = None
                for _, reply in self._decisions.values():
                    if not reply.done():
                        reply.set_exception(FunctionToolWebTurnOutcomeUnknown())
                self._finished.set()
                self._wake.signal("publication")
            for remove in self._observation_links:
                remove()
            self._observation_links.clear()
            self._wake.close()

    def _submission_key_is_unreserved(self):
        """Inspect the existing submission scope only on a known preparation failure."""
        try:
            with profile_read_session(self._home, self._mounted.loading_result) as storage:
                record = storage.agent_profile_presets.get(self._selectors["preset_id"])
                if record is None or record.revision != self._selectors["expected_revision"]:
                    return False
                scope = CommandIdempotencyScope(
                    command_name=AGENT_SESSION_TURN_SUBMIT_COMMAND,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=f"app_home:{self._home}",
                    profile_namespace=AGENT_SESSION_TURN_PROFILE_NAMESPACE,
                    requested_provider_id=record.document.agent_provider_id,
                )
                return (
                    storage.idempotency.get(scope=scope, idempotency_key=self._idempotency_key)
                    is None
                )
        except Exception:
            return False

    def _await_initial(self, owner, service, claimed):
        from .function_tool_wait import await_initial

        return await_initial(self, owner, service, claimed)

    def _require_initial_wait_current(self, owner):
        from .function_tool_wait import require_current_deadlines

        # Waiting admits no action. The decision and consumption paths retain
        # their full Profile/authority joins; idle wakeups check only liveness
        # and the preparation's fixed deadlines, without renewing either clock.
        owner._require_ready()
        self._require_surface(preliminary=True, **self._surface)
        require_current_deadlines(owner._prepared, datetime.now(UTC))

    def _live_control_ready(self, control):
        with self._condition:
            if (
                type(control) is not _SequentialAgentRunLiveCancellationControl
                or self._live_control is not None
                or self._turn is None
                or (control.job_id, control.run_id) != (self._turn.job_id, self._turn.run_id)
            ):
                raise FunctionToolWebTurnUnavailable()
            self._live_control = control
            self._wake.signal("publication")

    def notify_durable_cancellation_request(self):
        """The existing cancellation broker rechecks the canonical turn before CAS."""
        with self._condition:
            control, presenter = self._live_control, self._computer_presenter
            approvals = (self._presenter, self._artifact_presenter)
            self._wake.signal("cancellation")
        for approval in approvals:
            if approval is not None:
                approval.notify_cancellation()
        if control is None:
            return
        result = control.cancel(reason_code="operator_cancelled")
        if result.state != "revoked" or presenter is None:
            return
        try:
            presenter.notify_durable_run_cancellation(
                expected_delegation_revision=result.delegation_revision
            )
        except Exception:
            presenter.close()
            raise FunctionToolWebTurnOutcomeUnknown() from None

    def _computer_presenter_factory(self, prepared, identity):
        with self._condition:
            if self._stop.is_set() or self._custody is None or self._computer_presenter is not None:
                raise FunctionToolWebTurnUnavailable()
            exact = self._custody._prepared
            presenter = build_sequential_web_computer_operation_approval_presenter(
                challenge_id=exact.prepare_result.plan.payload["challenge_id"],
                identity=identity,
                computer=exact.computer,
                computer_plan=prepared.computer_plan,
            )
            self._computer_presenter = presenter
            return presenter

    def computer_presentation(self):
        """The composition host routes the existing authenticated computer controls."""
        with self._condition:
            return (
                None if self._stop.is_set() or self._finished.is_set() else self._computer_presenter
            )

    def _artifact_presenter_ready(self, *, presenter):
        with self._condition:
            if self._stop.is_set() or self._artifact_presenter is not None:
                raise FunctionToolWebTurnUnavailable()
            self._artifact_presenter = presenter
        self._observation_links.append(
            presenter._wake.subscribe(
                lambda: self._wake.signal("publication"),
            )
        )
        self._wake.signal("publication")

    def artifact_presentation(self, *, job_id, **surface):
        _, session = self.tool_presentation(job_id=job_id, **surface)
        with self._condition:
            # A live supported channel may not have been composed yet, or this
            # exact profile/provider has no optional acquisition declaration.
            return self._artifact_presenter, session

    def _presenter_ready(self, *, presenter, session):
        with self._condition:
            if self._stop.is_set() or self._presenter is not None:
                raise FunctionToolWebTurnUnavailable()
            self._presenter, self._tool_session = presenter, session
        self._observation_links.append(
            presenter._wake.subscribe(
                lambda: self._wake.signal("publication"),
            )
        )
        self._publish("running")

    def _fail_unpublished_turn(
        self,
        service,
        claimed,
        *,
        unknown,
        initial_approval_expired=False,
        catalog_deadline=False,
        context_permission_required=False,
        shell_review_required=False,
        context_storage_busy=False,
        initial_storage_check_failed=False,
        initial_storage_busy=False,
        initial_tool_failure=None,
    ):
        with self._condition:
            unapproved_expiry = (
                initial_approval_expired
                and not unknown
                and not self._decisions
                and not self._deciding
                and self._custody is None
            )
            if unapproved_expiry:
                # This owner alone can consume the initial decision. Close
                # admission before releasing the lock for the durable failure.
                self._publish("unavailable")
                if catalog_deadline:
                    initial_tool_failure = "function_tool_initial_catalog_expired"
        return fail_unpublished_function_tool_turn(
            service,
            claimed,
            unknown=unknown,
            initial_approval_expired=unapproved_expiry and not catalog_deadline,
            context_permission_required=context_permission_required,
            shell_review_required=shell_review_required,
            context_storage_busy=context_storage_busy,
            initial_storage_check_failed=initial_storage_check_failed,
            initial_storage_busy=initial_storage_busy,
            initial_tool_failure=initial_tool_failure,
        )

    def _publish(self, state, *, prepare_result=None, turn_id=None):
        with self._condition:
            turn = self._turn
            self._snapshot = FunctionToolWebInitialSnapshot(
                self._snapshot.revision + 1,
                state,
                turn_id if turn is None else turn.turn_id,
                prepare_result,
                None if turn is None else turn.job_id,
                None if turn is None else turn.run_id,
                state == "running" and self._tool_session is not None,
            )
            self._wake.signal("publication")

    def _require_surface(
        self, *, authority_scope, shell_origin, presenter_session_id, preliminary=False
    ):
        try:
            if (
                authority_scope != f"app_home:{self._home}"
                or dict(
                    authority_scope=authority_scope,
                    shell_origin=shell_origin,
                    presenter_session_id=presenter_session_id,
                )
                != self._surface
            ):
                raise ValueError
            current = self._presenters.resolve_active_successor(
                preliminary=preliminary,
                presenter_session_id=presenter_session_id,
                shell_origin=shell_origin,
                actor_id="local.node.operator",
                authority_scope=authority_scope,
                host_generation_id=self._mounted.computer_resources.host_generation_id,
            )
            if current is None:
                raise ValueError
        except Exception:
            raise FunctionToolWebTurnUnavailable() from None

    @staticmethod
    def _wait_deadline(wait_ms):
        if type(wait_ms) is not int or not 0 <= wait_ms <= _MAX_WAIT_MS:
            raise FunctionToolWebTurnUnavailable()
        return time.monotonic() + wait_ms / 1000

    def control_identity(self):
        """Content-free application coordinates for the bounded composition host."""
        with self._condition:
            return (
                self._session_id,
                self._snapshot.turn_id,
                self._snapshot.job_id,
                self._finished.is_set(),
            )

    def begin_shutdown(self):
        self._stop.set()
        with self._condition:
            if not self._submission_shutdown.done():
                self._submission_shutdown.set_result(None)
            custody, presenter, computer = self._custody, self._presenter, self._computer_presenter
            if self._thread is None:
                self._blocks = None
                self._finished.set()
            self._wake.signal("publication")
        if self._thread is None:
            self._wake.close()
        # This revokes local custody; it does not assert cancellation or undo
        # an already-dispatched external effect. The worker records its result.
        if presenter is not None:
            presenter.close()
        if computer is not None:
            computer.close()
        if custody is not None:
            custody.close()

    def close(self, *, wait_seconds=5.0):
        if type(wait_seconds) is not float or not 0.0 <= wait_seconds <= 5.0:
            raise FunctionToolWebTurnUnavailable()
        self.begin_shutdown()
        with self._condition:
            thread = self._thread
        if thread is not None and thread is not current_thread():
            thread.join(timeout=wait_seconds)
            if thread.is_alive():
                raise FunctionToolWebTurnUnavailable()

    def __repr__(self):
        return "<private hosted function-tool Web turn>"

    def __copy__(self):
        raise TypeError(_UNAVAILABLE)

    def __deepcopy__(self, memo):
        raise TypeError(_UNAVAILABLE)

    def __reduce_ex__(self, protocol):
        raise TypeError(_UNAVAILABLE)
