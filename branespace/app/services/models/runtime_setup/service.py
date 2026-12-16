"""Job-backed, one-use setup reviews shared by trusted local consumers."""

import threading
import time
from dataclasses import asdict
from types import MappingProxyType

from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _require_mounted_runtime_current,
)
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    _matches_loaded_policy_release,
)
from branespace.app.services.governance.capabilities.invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.governance.capabilities.invocations.membrane import (
    _invoke_provider_handler_membrane,
)
from branespace.app.services.onboarding import provider_catalog
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.external_authorizations.approvals import ExternalApprovalState
from branespace.kernel.domain.external_authorizations.operations import ExternalAuthorizationLease
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.commands.policy import CommandPolicy
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from branespace.kernel.services.permissions.one_shot import OneShotEffectPolicy, OneShotEffectRule

from .values import (
    ACTOR,
    CONTRACT_DIGESTS,
    INSPECT_JOB_TYPE,
    JOB_TYPE,
    PLUGIN_ID,
    REVIEW_EVENT,
    SCOPE_ID,
    RuntimeSetupUnavailable,
    model_id,
    validate_plan,
    validate_progress,
)

_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor("onboarding.ollama." + action, ("local.http", "local.cli"))
        for action in ("inspect", "setup")
    )
)


class RuntimeSetupService:
    def __init__(self, *, home, source_roots, storage_provider, mounted_runtime):
        self.home, self.roots = home, tuple(source_roots)
        self.storage, self.mounted = storage_provider, mounted_runtime
        self._lock = threading.RLock()
        self._workers = {}
        self._progress = {}

    def _runtime(self):
        runtime = _require_mounted_runtime_current(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            selected_plugin_ids=(PLUGIN_ID,),
        )
        policy = provider_catalog.onboarding_provider_policy()
        if PLUGIN_ID not in policy.by_plugin_id or not _matches_loaded_policy_release(
            runtime, PLUGIN_ID, policy=policy
        ):
            raise RuntimeSetupUnavailable()
        return runtime

    def _stamp(self, runtime):
        publication = runtime._publication_metadata
        if publication is None or publication.history is None:
            raise RuntimeSetupUnavailable()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.require_current(publication.history)
        releases = [
            item for item in runtime.activated_manifest_digests if item.plugin_id == PLUGIN_ID
        ]
        if len(releases) != 1:
            raise RuntimeSetupUnavailable()
        return {
            "history_digest": scoped_authority_scope_digest(asdict(history)),
            "release": asdict(releases[0]),
        }

    def _read(self, job_id):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            job = session.runtime.get_job(job_id)
        if job is None or job.job_type not in (JOB_TYPE, INSPECT_JOB_TYPE):
            raise RuntimeSetupUnavailable()
        return job

    def _latest(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            latest, after = None, 0
            while True:
                page = session.events.list_events_by_type(
                    event_types=(REVIEW_EVENT,),
                    invocation_id=JOB_TYPE,
                    after_sequence=after,
                    limit=100,
                )
                if not page:
                    break
                latest = page[-1]
                after = latest.sequence
            if latest is None:
                return None
            if (
                latest.actor_id != ACTOR
                or latest.source != SCOPE_ID
                or set(latest.payload) != {"invocation_id", "job_id"}
            ):
                raise RuntimeSetupUnavailable()
            job = session.runtime.get_job(latest.payload["job_id"])
            if job is None or job.job_type != JOB_TYPE:
                raise RuntimeSetupUnavailable()
            return job

    def _create(self, job_type, payload, runtime):
        with self.storage.session() as session, session.transaction() as scope:
            session.history.require_current(runtime._publication_metadata.history, scope=scope)
            service = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            job = service.create_job_in_current_transaction(
                scope=scope, job_type=job_type, payload=payload, actor_id=ACTOR
            )
            if job_type == JOB_TYPE:
                # The ledger, not a wall clock or random Job ID, orders reviews.
                # This correlation commits atomically with the ordinary Job.
                session.events.append(
                    event_type=REVIEW_EVENT,
                    actor_id=ACTOR,
                    source=SCOPE_ID,
                    payload={"invocation_id": JOB_TYPE, "job_id": job.id},
                )
            return job

    def _transition(self, job_id, state, *, expected=None, history=None):
        with self.storage.session() as session, session.transaction() as scope:
            session.history.require_current(history, scope=scope)
            job = session.runtime.get_job(job_id)
            if job is None or expected is not None and job.state != expected:
                raise RuntimeSetupUnavailable()
            return RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            ).transition_job_in_current_transaction(
                scope=scope, job_id=job_id, state=state, actor_id=ACTOR
            )

    def status(self, operation_id=None):
        with self._lock:
            if operation_id is None and self._workers:
                operation_id = next(iter(self._workers))
            job = self._read(operation_id) if operation_id else self._latest()
            if job is None:
                return {
                    "schema_version": 1,
                    "operation_id": None,
                    "state": "idle",
                    "plan": None,
                    "plan_digest": None,
                    "progress": None,
                    "interrupted_previous": False,
                }
            if job.job_type != JOB_TYPE:
                raise RuntimeSetupUnavailable()
            worker = self._workers.get(job.id)
            state = {
                JobState.QUEUED: "review",
                JobState.COMPLETED: "ready",
                JobState.FAILED: "needs_attention",
                JobState.CANCELLED: "cancelled",
                JobState.RUNNING: "outcome_unknown",
            }[job.state]
            if worker is not None:
                state = "cancelling" if worker[1].is_set() else "running"
            if state == "review":
                approved = provider_catalog.onboarding_provider_policy().by_plugin_id.get(PLUGIN_ID)
                if (
                    time.time() >= job.payload["review_expires_at"]
                    or approved is None
                    or job.payload["stamp"]["release"]
                    != {
                        "plugin_id": PLUGIN_ID,
                        "manifest_digest": approved.manifest_contract_digest,
                        "runtime_artifact_revision": approved.runtime_artifact_revision,
                    }
                ):
                    state = "review_expired"
            return {
                "schema_version": 1,
                "operation_id": job.id,
                "state": state,
                "plan": to_json_compatible(job.payload["plan"]),
                "plan_digest": job.payload["plan_digest"],
                "progress": self._progress.get(job.id),
                "interrupted_previous": job.payload["interrupted_previous"],
            }

    def plan(self, *, inference_model, embedding_model):
        request = {
            "inference_model": model_id(inference_model),
            "embedding_model": model_id(embedding_model),
            "include_release": True,
        }
        with self._lock:
            if self._workers:
                return self.status(next(iter(self._workers)))
            runtime = self._runtime()
            stamp = self._stamp(runtime)
            job = self._create(INSPECT_JOB_TYPE, {"request": request, "stamp": stamp}, runtime)
            self._transition(
                job.id,
                JobState.RUNNING,
                expected=JobState.QUEUED,
                history=runtime._publication_metadata.history,
            )
        result = self._invoke(job.id, "inspect", request, runtime, threading.Event())
        if result is None:
            self._transition(job.id, JobState.FAILED, history=runtime._publication_metadata.history)
            raise RuntimeSetupUnavailable()
        plan = validate_plan(result["plan"])
        with self._lock:
            self._transition(
                job.id, JobState.COMPLETED, history=runtime._publication_metadata.history
            )
            if self._stamp(self._runtime()) != stamp:
                raise RuntimeSetupUnavailable()
            if self._workers:
                return self.status(next(iter(self._workers)))
            previous = self._latest()
            review = self._create(
                JOB_TYPE,
                {
                    "invocation_id": JOB_TYPE,
                    "plan": plan,
                    "plan_digest": scoped_authority_scope_digest(plan),
                    "stamp": stamp,
                    "review_expires_at": int(time.time()) + 900,
                    "interrupted_previous": previous is not None
                    and (
                        previous.state == JobState.RUNNING
                        or previous.state != JobState.COMPLETED
                        and previous.payload["interrupted_previous"]
                    ),
                },
                runtime,
            )
            return self.status(review.id)

    def approve(self, *, operation_id, plan_digest, approve, acknowledge_interrupted=False):
        if approve is not True:
            raise RuntimeSetupUnavailable()
        with self._lock:
            job = self._read(operation_id)
            if job.job_type != JOB_TYPE or job.payload["plan_digest"] != plan_digest:
                raise RuntimeSetupUnavailable()
            if job.state != JobState.QUEUED:
                return self.status(
                    job.id
                )  # An acknowledged/uncertain identity never dispatches twice.
            latest = self._latest()
            if latest is None or latest.id != job.id:
                raise RuntimeSetupUnavailable()
            if self._workers or time.time() >= job.payload["review_expires_at"]:
                raise RuntimeSetupUnavailable()
            if job.payload["interrupted_previous"] and acknowledge_interrupted is not True:
                raise RuntimeSetupUnavailable()
            plan = validate_plan(job.payload["plan"])
            if plan["platform"] == "unsupported" or plan["runtime_state"] == "needs_attention":
                raise RuntimeSetupUnavailable()
            runtime = self._runtime()
            if to_json_compatible(job.payload["stamp"]) != self._stamp(runtime):
                raise RuntimeSetupUnavailable()
            stop = threading.Event()
            thread = threading.Thread(
                target=self._run,
                args=(job.id, plan, runtime, stop),
                name="ollama-setup-" + job.id,
                daemon=True,
            )
            # Canonical reservation commits BEFORE thread start/provider entry. A
            # lost commit/start acknowledgement leaves an uncertain, non-replayable Job.
            self._transition(
                job.id,
                JobState.RUNNING,
                expected=JobState.QUEUED,
                history=runtime._publication_metadata.history,
            )
            self._workers[job.id] = (thread, stop)
            try:
                thread.start()
            except BaseException:
                self._workers.pop(job.id, None)
                raise
            return self.status(job.id)

    def cancel(self, *, operation_id):
        with self._lock:
            job = self._read(operation_id)
            if job.job_type != JOB_TYPE:
                raise RuntimeSetupUnavailable()
            if job.state == JobState.QUEUED:
                self._transition(job.id, JobState.CANCELLED, expected=JobState.QUEUED)
            elif job.id in self._workers:
                self._workers[job.id][1].set()
            # Unknown operations cannot be relabelled cancelled after losing custody.
            return self.status(job.id)

    def _run(self, job_id, plan, runtime, stop):
        try:
            result = self._invoke(job_id, "setup", {"plan": plan}, runtime, stop)
            if result is not None:
                state = JobState.COMPLETED if result["state"] == "ready" else JobState.FAILED
                self._transition(job_id, state, history=runtime._publication_metadata.history)
            # No terminal proof leaves RUNNING durable truth, projected as unknown
            # after this worker releases custody. Never pretend cancellation rolls back.
        except Exception:
            pass  # Provider details never enter logs; the durable unresolved Job survives.
        finally:
            with self._lock:
                self._workers.pop(job_id, None)

    def _invoke(self, job_id, action, request, runtime, stop):
        job = self._read(job_id)
        risk = RiskClass.LOW if action == "inspect" else RiskClass.HIGH
        capability, provider = "ollama.runtime." + action, PLUGIN_ID + "." + action
        command = "onboarding.ollama." + action
        route = _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime,
            provider_id=provider,
            provider_plugin_id=PLUGIN_ID,
            capability_name=capability,
            risk_class=risk,
            contract_steward_plugin_id=PLUGIN_ID,
            contract_id=capability + ".v1",
            contract_digest=CONTRACT_DIGESTS[action],
            require_context=True,
        )
        scope = {
            "operation_id": job.id,
            "request": request,
            "stamp": to_json_compatible(job.payload["stamp"]),
        }
        digest = scoped_authority_scope_digest(scope)
        policy = OneShotEffectPolicy(
            command_policy=_POLICY,
            active_capabilities=runtime.active_capabilities,
            rule=OneShotEffectRule(command, provider, PLUGIN_ID, capability, risk, SCOPE_ID),
        )
        last_check = 0.0
        with self.mounted.open_operation_scope() as runtime_scope:

            def current():
                nonlocal last_check
                if stop.is_set():
                    return False
                try:

                    def verify():
                        nonlocal last_check
                        if time.monotonic() - last_check < 0.25:
                            return
                        latest = self._runtime()
                        _revalidate_exact_provider_runtime_route(
                            runtime_snapshot=latest, seal=route
                        )
                        if (
                            self._stamp(latest) != scope["stamp"]
                            or self._read(job.id).state != JobState.RUNNING
                        ):
                            raise RuntimeSetupUnavailable()
                        policy.require_allowed(
                            command=CommandRequest(command, "local.http", ACTOR),
                            provider=route._provider,
                            approval_state=ExternalApprovalState("consumed", 3),
                            lease=ExternalAuthorizationLease(1, job.id),
                            operation_id=job.id,
                            lease_generation=1,
                            authority_scope_schema_id=SCOPE_ID,
                            authority_scope=scope,
                            authority_scope_digest=digest,
                        )
                        last_check = time.monotonic()

                    runtime_scope._run_while_active(verify)
                    return True
                except Exception:
                    return False

            def progress(kind, value):
                value = validate_progress(kind, value)
                with self._lock:
                    self._progress[job.id] = value

            def validate(value):
                if action == "inspect":
                    if set(value) != {"schema_version", "plan"} or value["schema_version"] != 1:
                        raise RuntimeSetupUnavailable()
                    validate_plan(value["plan"])
                    if any(
                        value["plan"][k] != request[k]
                        for k in ("inference_model", "embedding_model")
                    ):
                        raise RuntimeSetupUnavailable()
                elif (
                    set(value) != {"schema_version", "state", "inference_model", "embedding_model"}
                    or value["schema_version"] != 1
                    or value["state"] not in ("ready", "needs_attention")
                    or any(
                        value[k] != request["plan"][k]
                        for k in ("inference_model", "embedding_model")
                    )
                ):
                    raise RuntimeSetupUnavailable()

            envelope = CapabilityInvocationRequestEnvelope(
                invocation_id=job.id,
                command_name=command,
                command_origin="local.http",
                caller_plugin_id=ACTOR,
                capability_name=capability,
                requested_provider_id=provider,
                selected_provider_id=provider,
                selected_provider_plugin_id=PLUGIN_ID,
                selected_capability_name=capability,
                selected_risk_class=risk.value,
                payload=request,
            )
            preparation = CapabilityInvocationEnvelopePreparationResult(
                app_home=self.home,
                command_name=command,
                command_origin="local.http",
                command_allowed=True,
                command_reason="explicit one-use setup action",
                caller_plugin_id=ACTOR,
                capability_name=capability,
                requested_provider_id=provider,
                preparation_state="ready",
                preparation_reason="consumed durable setup action",
                payload_error=None,
                preflight=None,
                request_envelope=envelope,
            )
            result = _invoke_provider_handler_membrane(
                preparation=preparation,
                request_envelope=envelope,
                handler_ref=route._handler,
                plugin_source_roots=self.roots,
                vault=None,
                storage_provider=self.storage,
                operation_binding_context=MappingProxyType(
                    {
                        "schema_id": SCOPE_ID,
                        "operation_id": job.id,
                        "action": action,
                        "authority_scope_digest": digest,
                    }
                ),
                enforce_bound_connection_type=True,
                bound_connection_type_id=None,
                provider_exception_is_outcome_unknown=action == "setup",
                activity_sink=progress,
                pre_handler_check=lambda: None if current() else "authority_denied",
                operation_authority_guard=current,
                response_validator=validate,
            )
            if result.invocation_state == "succeeded" and current():
                return to_json_compatible(result.response_envelope.data)
        return None
