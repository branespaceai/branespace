"""One claimed occurrence; private presentation custody never borrows a browser key."""

from dataclasses import asdict
from time import monotonic

from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict

from ..agent_sessions.function_tools import AppFunctionToolWebEndpoint, submit_claimed_tool_turn
from ..agent_sessions.routing import AppRoutingSessionEndpoint


class ScheduledExecution:
    def __init__(self, scheduler, occurrence):
        self.scheduler, self.occurrence = scheduler, occurrence
        self.definition = scheduler.service.definition(occurrence.definition_id)
        self._closed, self._submitted = False, None
        public = scheduler.tools
        self.presentation_registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=public._mounted.computer_resources.host_generation_id,
            shell_origin=public._origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{scheduler.home}",
        )
        registry = self.presentation_registry
        self._session = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(registry.handoff_code),
            shell_origin=public._origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{scheduler.home}",
            host_generation_id=public._mounted.computer_resources.host_generation_id,
        )
        self._surface = dict(
            authority_scope=f"app_home:{scheduler.home}",
            shell_origin=public._origin,
            presenter_session_id=self._session.presenter_session_id,
        )
        configuration = dict(public._configuration)
        configuration["app_home"] = configuration.pop("home")
        configuration["presenter_registry"] = registry
        self.tools = AppFunctionToolWebEndpoint(
            **configuration,
            storage_provider=public._consents.provider,
            expected_history=public._consents._history,
            shell_origin=public._origin,
            lifecycle_admission=public._lifecycle_admission,
        )
        self.routing = None
        if self.definition["family"] == "routing":
            parent = scheduler.routing
            self.routing = AppRoutingSessionEndpoint(
                app_home=scheduler.home,
                plugin_source_roots=parent._roots,
                mounted_runtime=parent._mounted,
                session_endpoint=scheduler.sessions,
                function_tool_endpoint=self.tools,
                vault=parent._vault,
                remote_catalog=parent._catalog,
                _recover_on_start=False,
                execution=parent._execution,
                lifecycle_admission=public._lifecycle_admission,
            )

    def dispatch(self):
        if self._closed or self.scheduler._stop.is_set():
            raise ScheduleConflict("Scheduled execution is stopping.")
        service, occurrence = self.scheduler.service, self.occurrence
        with service.transaction() as store:
            if (
                store.occurrence(occurrence.occurrence_id) != occurrence
                or occurrence.state != "claimed"
            ):
                raise ScheduleConflict("Scheduled occurrence is no longer claimed.")
            task = store.schedule_for_definition(occurrence.definition_id)
            session_id = (
                task.conversation_id if self.definition["conversation_mode"] == "reuse" else None
            )
        if session_id is None:
            created = self.scheduler.sessions.create(
                authority_scope=self._surface["authority_scope"],
                idempotency_key="schedule-session-" + occurrence.occurrence_id,
            )
            session_id = created.session.session_id
        occurrence = service.bind_session(occurrence, session_id)
        self.occurrence = occurrence
        body = dict(self.definition["submission"])
        body["text_blocks"] = tuple(block["text"] for block in body.pop("goal"))
        common = dict(
            session_id=session_id, idempotency_key="scheduled-" + occurrence.occurrence_id
        )
        if self.routing is not None:
            self.routing.submit(**common, **body, **self._surface)
        elif self.definition["family"] == "function_tools":
            self._accept(
                submit_claimed_tool_turn(
                    self.tools,
                    self.scheduler._submission_shutdown,
                    **common,
                    **body,
                    **self._surface,
                )
            )
        else:
            body.setdefault("model_id", None)
            self._accept(
                self.scheduler.sessions.submit_turn(
                    **common, **body, authority_scope=self._surface["authority_scope"]
                )
            )

    def _accept(self, submission):
        self.occurrence = self.scheduler.service.acknowledge(
            self.occurrence.occurrence_id, submission.turn.turn_id
        )
        self._submitted = submission

    def poll(self):
        if self.routing is not None and self._submitted is None:
            result = self.routing.read_submission(
                session_id=self.occurrence.session_id,
                idempotency_key="scheduled-" + self.occurrence.occurrence_id,
                **self._surface,
            )
            if result["state"] == "submitted":
                self._accept(result["submission"])
            elif result["state"] in {"failed", "cancelled", "outcome_unknown"}:
                self.scheduler.service.fail(self.occurrence.occurrence_id, "Routing needs review.")

    def owners(self):
        with self.tools._lock:
            return tuple(
                ScheduledPresentation(self, owner) for _, owner in self.tools._owners.values()
            )

    def claim_presentation(self, session_id, turn_id):
        if self._closed or session_id != self.occurrence.session_id:
            raise ScheduleConflict("This scheduled presentation is unavailable.")
        if self._submitted is None:
            # Turn acceptance links the occurrence atomically, before the
            # dispatch/routing acknowledgement reaches this live owner. Report
            # that exact handoff without publishing a key or acknowledging it.
            with self.scheduler.service.transaction(readonly=True) as store:
                current = store.occurrence(self.occurrence.occurrence_id)
            if (
                not self._closed
                and current is not None
                and current.state == "running"
                and (current.session_id, current.turn_id) == (session_id, turn_id)
            ):
                return dict(
                    state="pending",
                    occurrence_id=current.occurrence_id,
                    session_id=session_id,
                    turn_id=turn_id,
                )
            raise ScheduleConflict("This scheduled presentation is unavailable.")
        if turn_id != self._submitted.turn.turn_id:
            raise ScheduleConflict("This scheduled presentation is unavailable.")
        # This is a per-occurrence rendezvous credential, not a browser binding.
        # Its registry is reachable by precisely one admitted execution owner.
        return dict(
            occurrence_id=self.occurrence.occurrence_id,
            presenter=self._session.to_payload(),
            submission=asdict(self._submitted),
            limits={
                k: v
                for k, v in self.definition["submission"].items()
                if k
                in {
                    "computer_allowance",
                    "delegation_lifetime_seconds",
                    "read_requests",
                    "response_construction",
                }
            },
        )

    def close(self):
        self._closed = True
        if self.routing is not None:
            self.routing.close()
            with self.routing._lock:
                threads = tuple(thread for _, thread, _ in self.routing._owners.values())
            deadline = monotonic() + 5
            for thread in threads:
                thread.join(max(0, deadline - monotonic()))
            if any(thread.is_alive() for thread in threads):
                raise RuntimeError("Scheduled routing has not settled.")
        self.tools.close()
        self.presentation_registry.close()


class ScheduledPresentation:
    """Translate an already authenticated operator read into exact occurrence custody.

    Only the public endpoint verifies the current real browser. This adapter
    cannot submit work or change authority; it forwards fixed control methods
    to the one private owner with its original finite presentation identity.
    """

    def __init__(self, execution, owner):
        self.execution, self.owner = execution, owner
        self.presentation_registry = execution.presentation_registry

    def _call(self, method, **kwargs):
        for key in self.execution._surface:
            kwargs.pop(key, None)
        return method(**kwargs, **self.execution._surface)

    def control_identity(self):
        return self.owner.control_identity()

    def subscribe_observation(self, callback):
        return self.owner.subscribe_observation(callback)

    def wait_for_initial(self, **kwargs):
        return self._call(self.owner.wait_for_initial, **kwargs)

    def decide_initial(self, **kwargs):
        return self._call(self.owner.decide_initial, **kwargs)

    def tool_presentation(self, **kwargs):
        return self._call(self.owner.tool_presentation, **kwargs)

    def artifact_presentation(self, **kwargs):
        return self._call(self.owner.artifact_presentation, **kwargs)

    def closed_approval_presentation(self, **kwargs):
        return self._call(self.owner.closed_approval_presentation, **kwargs)

    def computer_presentation(self):
        return self.owner.computer_presentation()

    def notify_durable_cancellation_request(self):
        return self.owner.notify_durable_cancellation_request()
