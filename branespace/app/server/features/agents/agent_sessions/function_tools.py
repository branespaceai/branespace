"""Bound hosted Run admission and project only its authenticated Web controls."""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import asdict
from threading import Event, RLock

from branespace.app.services.agents.runs.sequential.preparation.initial.presenter import (
    render_sequential_run_initial_challenge,
)
from branespace.app.services.agents.sessions.context.app_conversation import (
    WorkspaceConversationMismatch,
)
from branespace.app.services.agents.sessions.runtime.function_tool_web import (
    FunctionToolWebTurn,
    FunctionToolWebTurnDecisionConflict,
    FunctionToolWebTurnOutcomeUnknown,
    FunctionToolWebTurnSkillRejected,
    FunctionToolWebTurnStorageBusy,
    FunctionToolWebTurnToolsChanged,
    FunctionToolWebTurnUnavailable,
)
from branespace.app.services.agents.tools.artifact_approvals.owner import (
    ComputerArtifactApprovalOutcomeUnknown,
    ComputerArtifactApprovalUnavailable,
)
from branespace.app.services.agents.tools.authority.consent_management import (
    RememberedConsentManagementOutcomeUnknown,
    RememberedConsentManagementUnavailable,
    RememberedToolConsentService,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
    PluginLifecycleUpdatePaused,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProof,
)
from branespace.app.services.governance.local_access.web_shell_presenter.artifact_proof import (
    ComputerArtifactPresenterProof,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_delivery import (
    FunctionToolApprovalSnapshot,
    FunctionToolPresenterUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_proof import (
    ToolOperationPresenterProof,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    parse_sequential_run_challenge_packet,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.command_idempotency import validate_idempotency_key
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionEndpointSkillRejected,
)
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointConflict,
    FunctionToolWebEndpointOutcomeUnknown,
    FunctionToolWebEndpointStorageBusy,
    FunctionToolWebEndpointToolsChanged,
    FunctionToolWebEndpointUnavailable,
    WorkspaceConversationUnavailable,
)

from .composition import _submission_projection

_MAX_HOSTED_TURNS = 16
_LIVE_TURN = FunctionToolWebTurn


class AppFunctionToolWebEndpoint:
    """At most sixteen retained owners; completed owners may be evicted.

    A new owner after eviction still uses canonical submission idempotency and
    cannot claim a duplicate turn. No HTTP request receives live launch custody.
    """

    def __init__(
        self,
        *,
        app_home,
        plugin_source_roots,
        mounted_runtime,
        remote_catalog,
        presenter_registry,
        shell_origin,
        computer_process_gates,
        storage_provider,
        expected_history=None,
        activity_hub=None,
        lifecycle_admission=None,
        model_input_capture=None,
    ):
        self._lifecycle_admission = lifecycle_admission or PluginLifecycleAdmission()
        self._home = resolve_home(app_home)
        self._mounted, self._presenters = mounted_runtime, presenter_registry
        self._origin = shell_origin
        self._consents = RememberedToolConsentService(
            storage_provider=storage_provider, expected_history=expected_history
        )
        self._configuration = dict(
            home=self._home,
            plugin_source_roots=tuple(plugin_source_roots),
            mounted_runtime=mounted_runtime,
            remote_catalog=remote_catalog,
            presenter_registry=presenter_registry,
            computer_process_gates=computer_process_gates,
            activity_hub=activity_hub,
            model_input_capture=model_input_capture,
        )
        self._lock, self._closed = RLock(), Event()
        self._owners = OrderedDict()
        self.scheduled_owners = lambda: ()
        from .app_documents import WorkspaceDocuments

        self._documents = WorkspaceDocuments(self, storage_provider)

    def require_surface(
        self, *, authority_scope, shell_origin, presenter_session_id, _storage_session=None
    ):
        """Check real presenter authority before a route reads a command body."""
        with _errors():
            # Same-Origin GET requests may omit Origin. Mutations require it
            # at the inbound surface before this configured-origin resolution.
            origin = self._origin if shell_origin is None else shell_origin
            # A presented queue or router can already own a storage session.
            # Owner creation needs storage too; liveness only needs this flag.
            if self._closed.is_set():
                raise FunctionToolWebEndpointUnavailable()
            if (
                origin is None
                or origin != self._origin
                or authority_scope != f"app_home:{self._home}"
                or self._presenters is None
                or self._mounted is None
                or self._presenters.resolve_active_successor(
                    preliminary=True,
                    storage_session=_storage_session,
                    presenter_session_id=presenter_session_id,
                    shell_origin=origin,
                    actor_id="local.node.operator",
                    authority_scope=authority_scope,
                    host_generation_id=self._mounted.computer_resources.host_generation_id,
                )
                is None
            ):
                raise FunctionToolWebEndpointUnavailable()
            return dict(
                authority_scope=authority_scope,
                shell_origin=origin,
                presenter_session_id=presenter_session_id,
            )

    def open_workspace_conversation(self, **inputs):
        with _errors():
            return self._documents.open_conversation(**inputs)

    def workspace_document(self, **inputs):
        with _errors():
            return self._documents.action(**inputs)

    def submit(
        self,
        *,
        session_id,
        preset_id,
        expected_revision,
        text_blocks,
        computer_allowance,
        delegation_lifetime_seconds,
        idempotency_key,
        attachments=(),
        attachment_egress_confirmed=False,
        read_requests=(),
        response_construction=None,
        _routing_attempt_id=None,
        _routing_parent_key=None,
        _caller_shutdown=None,
        app_document_grant=None,
        **surface,
    ):
        with _errors(), self._lifecycle_admission.agent_activity():
            surface = self.require_surface(**surface)
            key = validate_idempotency_key(idempotency_key)
            command = dict(
                session_id=require_correlation_id(session_id),
                preset_id=preset_id,
                expected_revision=expected_revision,
                text_blocks=list(text_blocks),
                attachments=[dict(item) for item in attachments],
                attachment_egress_confirmed=attachment_egress_confirmed,
                read_requests=list(read_requests),
                **(
                    {"response_construction": response_construction}
                    if response_construction is not None
                    else {}
                ),
                computer_allowance=computer_allowance,
                delegation_lifetime_seconds=delegation_lifetime_seconds,
                idempotency_key=key,
                **surface,
            )
            if _routing_attempt_id is not None:
                command["_routing_attempt_id"] = require_correlation_id(_routing_attempt_id)
            if app_document_grant is not None:
                command["app_document_grant"] = require_correlation_id(app_document_grant)
            digest = hashlib.sha256(canonical_json_bytes(command)).digest()
            with self._lock:
                if self._closed.is_set():
                    raise FunctionToolWebEndpointUnavailable()
                previous = self._owners.get(key)
                if previous is not None:
                    if previous[0] != digest:
                        raise FunctionToolWebEndpointConflict()
                    owner = previous[1]
                else:
                    if len(self._owners) >= _MAX_HOSTED_TURNS:
                        for old_key, (_, old_owner) in tuple(self._owners.items()):
                            if old_owner.control_identity()[3]:
                                del self._owners[old_key]
                                break
                    if len(self._owners) >= _MAX_HOSTED_TURNS:
                        raise FunctionToolWebEndpointUnavailable()
                    if _routing_parent_key is not None and FunctionToolWebTurn is _LIVE_TURN:
                        # A locator for this live owner never contributes to durable idempotency.
                        command["_routing_parent_key"] = _routing_parent_key
                    if _routing_attempt_id is None:
                        self._documents.require_history(
                            session_id,
                            surface,
                            preset_id,
                            expected_revision,
                            computer_allowance,
                            delegation_lifetime_seconds,
                        )
                    if app_document_grant is not None:
                        identity = (
                            session_id,
                            surface["presenter_session_id"],
                            surface["authority_scope"],
                            surface["shell_origin"],
                        )
                        grant = self._documents.get(command.pop("app_document_grant"), identity)
                        if (
                            grant.review["profile"] != preset_id
                            or grant.review["revision"] != expected_revision
                        ):
                            raise FunctionToolWebEndpointUnavailable()
                        command["app_document"] = grant
                    owner = FunctionToolWebTurn(**self._configuration, **command)
                    self._owners[key] = (digest, owner)
            if _caller_shutdown is not None and type(owner) is _LIVE_TURN:
                return _submission_projection(
                    owner.submit(_caller_shutdown=_caller_shutdown, **surface)
                )
            return _submission_projection(owner.submit(**surface))

    def read_submission(self, *, session_id, idempotency_key, **surface):
        """Recover an acknowledgement only from its retained, exact live owner."""
        with _errors():
            surface = self.require_surface(**surface)
            key = validate_idempotency_key(idempotency_key)
            require_correlation_id(session_id)
            with self._lock:
                if self._closed.is_set() or (entry := self._owners.get(key)) is None:
                    raise FunctionToolWebEndpointUnavailable()
                owner = entry[1]
            submitted = owner.read_submission(session_id=session_id, **surface)
            return None if submitted is None else _submission_projection(submitted)

    def initial(self, *, session_id, turn_id, after_revision, wait_ms, **surface):
        with _errors():
            surface = self.require_surface(**surface)
            owner = self._owner(session_id=session_id, turn_id=turn_id)
            snapshot = owner.wait_for_initial(
                after_revision=after_revision, wait_ms=wait_ms, **surface
            )
            prepared = snapshot.prepare_result
            return {
                "revision": snapshot.revision,
                "state": snapshot.state,
                "session_id": session_id,
                "turn_id": snapshot.turn_id,
                "job_id": snapshot.job_id,
                "run_id": snapshot.run_id,
                "tool_presenter_ready": snapshot.tool_presenter_ready,
                "prepare_result": None
                if prepared is None
                else to_json_compatible(prepared.to_transport_payload()),
                "rendering": None
                if prepared is None
                else render_sequential_run_initial_challenge(prepared)[0].decode("ascii"),
            }

    def decide_initial(
        self,
        *,
        session_id,
        turn_id,
        challenge_id,
        challenge_packet,
        decision,
        presenter_proof,
        idempotency_key,
        wait_ms,
        **surface,
    ):
        with _errors():
            surface = self.require_surface(**surface)
            packet = parse_sequential_run_challenge_packet(challenge_packet)
            if packet.challenge_id != require_correlation_id(challenge_id):
                raise FunctionToolWebEndpointUnavailable()
            receipt = self._owner(session_id=session_id, turn_id=turn_id).decide_initial(
                challenge_packet=packet,
                decision=SequentialRunApprovalDecisionValue(decision),
                presenter_proof=WebShellPresenterProof.from_payload(presenter_proof),
                idempotency_key=idempotency_key,
                wait_ms=wait_ms,
                **surface,
            )
            return asdict(receipt)

    def tool_session(self, *, job_id, **surface):
        with _errors():
            surface = self.require_surface(**surface)
            owner = self._owner(job_id=job_id)
            _, session = owner.tool_presentation(job_id=job_id, **surface)
            registry = getattr(owner, "presentation_registry", self._presenters)
            metadata = registry.describe_tool_operation_session(
                job_id=job_id, presenter_session_id=session.presenter_session_id
            )
            if metadata is None:
                raise FunctionToolWebEndpointUnavailable()
            return dict(job_id=job_id, session=metadata)

    def retire_tool_session(self, *, job_id, tool_presenter_session_id, **surface):
        with _errors():
            surface = self.require_surface(**surface)
            owner = self._owner(job_id=job_id)
            _, session = owner.tool_presentation(job_id=job_id, **surface)
            if session.presenter_session_id != tool_presenter_session_id:
                raise FunctionToolWebEndpointUnavailable()
            registry = getattr(owner, "presentation_registry", self._presenters)
            retired = registry.retire_tool_operation_session(
                job_id=job_id, presenter_session_id=tool_presenter_session_id
            )
            return dict(
                job_id=job_id, presenter_session_id=tool_presenter_session_id, retired=retired
            )

    def subscribe_observation(
        self,
        callback,
        *,
        observation,
        session_id=None,
        turn_id=None,
        job_id=None,
        tool_presenter_session_id=None,
        **surface,
    ):
        """Subscribe to hints only; every delivered snapshot checks authority afresh."""
        with _errors():
            surface = self.require_surface(**surface)
            owner = self._owner(session_id=session_id, turn_id=turn_id, job_id=job_id)
            if observation == "initial":
                return owner.subscribe_observation(callback)
            if observation not in ("tool", "artifact"):
                raise FunctionToolWebEndpointUnavailable()
            try:
                presenter = (
                    self._tool_presenter if observation == "tool" else self._artifact_presenter
                )(
                    job_id,
                    tool_presenter_session_id,
                    surface,
                )
            except FunctionToolWebTurnUnavailable:
                # A new wait may start after the live presenter retired. Only
                # the exact parent's retained closure can admit that read.
                owner.closed_approval_presentation(
                    job_id=job_id,
                    tool_presenter_session_id=tool_presenter_session_id,
                    artifact=observation == "artifact",
                    after_revision=0,
                    wait_ms=0,
                    **surface,
                )
                return owner.subscribe_observation(callback)
            if presenter is None:
                return owner.subscribe_observation(callback)
            return presenter._wake.subscribe(callback)

    def tool_approval(
        self, *, job_id, tool_presenter_session_id, after_revision, wait_ms, **surface
    ):
        with _errors():
            surface = self.require_surface(**surface)
            try:
                presenter = self._tool_presenter(job_id, tool_presenter_session_id, surface)
                snapshot = presenter.wait_for_approval(
                    job_id=job_id,
                    presenter_session_id=tool_presenter_session_id,
                    shell_origin=surface["shell_origin"],
                    after_revision=after_revision,
                    wait_ms=wait_ms,
                    command_origin="local.http",
                )
            except FunctionToolWebTurnUnavailable, FunctionToolPresenterUnavailable:
                closed = self._owner(job_id=job_id).closed_approval_presentation(
                    job_id=job_id,
                    tool_presenter_session_id=tool_presenter_session_id,
                    after_revision=after_revision,
                    wait_ms=wait_ms,
                    **surface,
                )
                snapshot = FunctionToolApprovalSnapshot(closed.revision, closed.state, None, None)
            review = snapshot.review
            return dict(
                job_id=job_id,
                presenter_session_id=tool_presenter_session_id,
                state=snapshot.state,
                approval_revision=snapshot.approval_revision,
                approval_id=snapshot.approval_id,
                approval=None if review is None else to_json_compatible(review.approval.payload),
                rendering=None if review is None else review.rendering,
                remember_scopes=[] if review is None else list(review.remember_scopes),
            )

    def decide_tool(
        self,
        *,
        job_id,
        tool_presenter_session_id,
        approval_id,
        decision,
        presenter_proof,
        **command,
    ):
        with _errors():
            surface = self.require_surface(
                **{
                    name: command.pop(name)
                    for name in ("authority_scope", "shell_origin", "presenter_session_id")
                }
            )
            presenter = self._tool_presenter(job_id, tool_presenter_session_id, surface)
            proof = ToolOperationPresenterProof(presenter_proof)
            if proof.payload["decision"] != decision or proof.payload["approval_id"] != approval_id:
                raise FunctionToolWebEndpointUnavailable()
            return asdict(
                presenter.submit_decision(
                    job_id=job_id,
                    presenter_session_id=tool_presenter_session_id,
                    shell_origin=surface["shell_origin"],
                    approval_id=approval_id,
                    proof=proof,
                    command_origin="local.http",
                    **command,
                )
            )

    def _tool_presenter(self, job_id, session_id, surface):
        presenter, session = self._owner(job_id=job_id).tool_presentation(job_id=job_id, **surface)
        if session.presenter_session_id != session_id:
            raise FunctionToolWebEndpointUnavailable()
        return presenter

    def artifact_approval(
        self, *, job_id, tool_presenter_session_id, after_revision, wait_ms, **surface
    ):
        with _errors():
            surface = self.require_surface(**surface)
            try:
                presenter = self._artifact_presenter(job_id, tool_presenter_session_id, surface)
                if presenter is None:
                    tool_owner = self._tool_presenter(
                        job_id, tool_presenter_session_id, surface
                    )._owner
                    return dict(
                        schema_id="agent.run.computer_artifact_approval_inspection.v1",
                        schema_version=1,
                        job_id=job_id,
                        run_id=tool_owner._admission._run_id,
                        worker_generation=tool_owner._admission._worker_generation,
                        presenter_session_id=tool_presenter_session_id,
                        state="idle",
                        approval_revision=0,
                        approval_id=None,
                        review=None,
                    )
                snapshot = presenter.wait_for_approval(
                    job_id=job_id,
                    presenter_session_id=tool_presenter_session_id,
                    shell_origin=surface["shell_origin"],
                    after_revision=after_revision,
                    wait_ms=wait_ms,
                    command_origin="local.http",
                )
                review = snapshot.review
                return dict(
                    schema_id="agent.run.computer_artifact_approval_inspection.v1",
                    schema_version=1,
                    job_id=job_id,
                    run_id=presenter._owner._run_id,
                    worker_generation=presenter._owner._worker_generation,
                    presenter_session_id=tool_presenter_session_id,
                    state=snapshot.state,
                    approval_revision=snapshot.approval_revision,
                    approval_id=snapshot.approval_id,
                    review=None
                    if review is None
                    else {
                        "approval": to_json_compatible(review.approval.payload),
                        "rendering": review.rendering,
                    },
                )
            except FunctionToolWebTurnUnavailable, ComputerArtifactApprovalUnavailable:
                closed = self._owner(job_id=job_id).closed_approval_presentation(
                    job_id=job_id,
                    tool_presenter_session_id=tool_presenter_session_id,
                    artifact=True,
                    after_revision=after_revision,
                    wait_ms=wait_ms,
                    **surface,
                )
                return dict(
                    schema_id="agent.run.computer_artifact_approval_inspection.v1",
                    schema_version=1,
                    job_id=job_id,
                    run_id=closed.run_id,
                    worker_generation=closed.worker_generation,
                    presenter_session_id=tool_presenter_session_id,
                    state=closed.state,
                    approval_revision=closed.revision,
                    approval_id=None,
                    review=None,
                )

    def decide_artifact(
        self, *, job_id, tool_presenter_session_id, approval_id, presenter_proof, **command
    ):
        with _errors():
            surface = self.require_surface(
                **{
                    name: command.pop(name)
                    for name in ("authority_scope", "shell_origin", "presenter_session_id")
                }
            )
            presenter = self._artifact_presenter(job_id, tool_presenter_session_id, surface)
            if presenter is None:
                raise FunctionToolWebEndpointConflict()
            proof = ComputerArtifactPresenterProof(presenter_proof)
            if proof.payload["approval_id"] != approval_id:
                raise FunctionToolWebEndpointUnavailable()
            receipt = presenter.submit_decision(
                job_id=job_id,
                presenter_session_id=tool_presenter_session_id,
                shell_origin=surface["shell_origin"],
                approval_id=approval_id,
                proof=proof,
                command_origin="local.http",
                **command,
            )
            return dict(
                schema_id="agent.run.computer_artifact_approval_decision.v1",
                schema_version=1,
                job_id=job_id,
                **asdict(receipt),
            )

    def _artifact_presenter(self, job_id, session_id, surface):
        presenter, session = self._owner(job_id=job_id).artifact_presentation(
            job_id=job_id, **surface
        )
        if session.presenter_session_id != session_id:
            raise FunctionToolWebEndpointUnavailable()
        return presenter

    def _control_owners(self):
        return tuple(owner for _, owner in self._owners.values()) + tuple(self.scheduled_owners())

    def notify_durable_cancellation_request(self, *, session_id, turn_id):
        with self._lock:
            owners = self._control_owners()
        for owner in owners:
            session, turn, _, finished = owner.control_identity()
            if (session, turn) == (session_id, turn_id) and not finished:
                owner.notify_durable_cancellation_request()
                return

    def computer_presenter_for_challenge(self, challenge_id):
        require_correlation_id(challenge_id)
        with self._lock:
            if self._closed.is_set():
                return None
            for owner in self._control_owners():
                presenter = owner.computer_presentation()
                if presenter is not None and presenter.challenge_id == challenge_id:
                    return presenter
        return None

    def challenge_id_for_turn(self, *, turn_id):
        require_correlation_id(turn_id)
        with self._lock:
            if self._closed.is_set():
                return None
            for owner in self._control_owners():
                if owner.control_identity()[1] == turn_id:
                    presenter = owner.computer_presentation()
                    return None if presenter is None else presenter.challenge_id
        return None

    def _owner(self, *, session_id=None, turn_id=None, job_id=None):
        for identity in (session_id, turn_id, job_id):
            if identity is not None:
                require_correlation_id(identity)
        with self._lock:
            if self._closed.is_set():
                raise FunctionToolWebEndpointUnavailable()
            for owner in self._control_owners():
                session, turn, job, _ = owner.control_identity()
                if (
                    job_id is not None
                    and job_id == job
                    or job_id is None
                    and session_id == session
                    and turn_id == turn
                ):
                    return owner
        raise FunctionToolWebEndpointUnavailable()

    def close(self):
        self._documents.close()
        with self._lock:
            self._closed.set()
            owners = tuple(owner for _, owner in self._owners.values())
        for owner in owners:
            owner.begin_shutdown()
        deadline = time.monotonic() + 5
        incomplete = False
        for owner in owners:
            try:
                owner.close(wait_seconds=max(0.0, deadline - time.monotonic()))
            except Exception:
                incomplete = True
        if incomplete:
            raise FunctionToolWebEndpointUnavailable()
        with self._lock:
            self._owners.clear()

    def remembered_consents(self, *, profile_id, after_id=None, **surface):
        with _errors():
            self.require_surface(**surface)
            return self._consents.list(profile_id=profile_id, after_id=after_id)

    def revoke_remembered_consent(self, *, profile_id, consent_id, expected_revision, **surface):
        with _errors():
            self.require_surface(**surface)
            return self._consents.revoke(
                profile_id=profile_id,
                consent_id=consent_id,
                expected_revision=expected_revision,
                command_origin="local.http",
            )


_HOST_SUBMIT = AppFunctionToolWebEndpoint.submit


def submit_claimed_tool_turn(endpoint, caller_shutdown, **command):
    """Only the local hosted endpoint receives the dispatcher's shutdown signal."""
    submit = endpoint.submit
    if (
        type(endpoint) is AppFunctionToolWebEndpoint
        and getattr(submit, "__func__", None) is _HOST_SUBMIT
        and submit.__self__ is endpoint
    ):
        return submit(_caller_shutdown=caller_shutdown, **command)
    return submit(**command)


@contextmanager
def _errors():
    try:
        yield
    except (
        FunctionToolWebTurnOutcomeUnknown,
        RememberedConsentManagementOutcomeUnknown,
        ComputerArtifactApprovalOutcomeUnknown,
    ):
        raise FunctionToolWebEndpointOutcomeUnknown() from None
    except WorkspaceConversationMismatch:
        raise WorkspaceConversationUnavailable() from None
    except FunctionToolWebTurnSkillRejected:
        raise AgentSessionEndpointSkillRejected() from None
    except FunctionToolWebTurnToolsChanged:
        raise FunctionToolWebEndpointToolsChanged() from None
    except FunctionToolWebTurnStorageBusy:
        raise FunctionToolWebEndpointStorageBusy() from None
    except FunctionToolWebTurnDecisionConflict:
        raise FunctionToolWebEndpointConflict() from None
    except (
        FunctionToolWebTurnUnavailable,
        PluginLifecycleUpdatePaused,
        FunctionToolPresenterUnavailable,
        RememberedConsentManagementUnavailable,
        ComputerArtifactApprovalUnavailable,
        ValueError,
        TypeError,
    ):
        raise FunctionToolWebEndpointUnavailable() from None
