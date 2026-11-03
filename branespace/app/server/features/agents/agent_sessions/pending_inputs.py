"""Bounded Core ownership of pending handoffs, independent of browser visibility."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from threading import Condition, Event, Thread

from branespace.app.services.agents.sessions.inputs.admission import (
    PersonalPendingInputAdmission,
)
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.inputs.ordinary import selected_text_command
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionAttachmentSelection,
)


class AppPendingInputEndpoint:
    def __init__(self, *, home, session, function_tools, routing, execution=None, work_poll=None):
        if resolve_home(Path(home)) != session._service.app_home:
            raise ValueError("Pending inputs and their turn owner must share one object home.")
        selected = session._service._execution
        if execution is not None and execution is not selected:
            raise ValueError("Pending inputs and their turn owner must share one selection.")
        self.service = PendingInputs(home, execution=selected)
        self._work_poll = work_poll
        self.session, self.tools, self.routing = session, function_tools, routing
        self._stop = Event()
        self._condition = Condition()
        self._starting = self._startup_failed = self._polling = False
        self._update_pause: object | None = None
        self._owned_sessions: set[str] = set()
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="pending-input")
        self._futures = {}
        self._thread = None

    def start(self):
        with self._condition:
            if self._thread is not None or self._starting or self._stop.is_set():
                raise RuntimeError("Pending input owner already started or closed.")
            if self._update_pause is not None:
                raise RuntimeError("Pending input owner is paused for an update.")
            self._starting = True
        try:
            self.service.recover()
            with self._condition:
                if not self._stop.is_set():
                    thread = Thread(target=self._run, name="pending-input-poll", daemon=True)
                    thread.start()
                    self._thread = thread
                self._startup_failed = False
        except BaseException:
            with self._condition:
                self._startup_failed = True
            raise
        finally:
            with self._condition:
                self._starting = False
                self._condition.notify_all()

    def pause_for_update(self) -> object:
        """Stop new claims while admitted handoffs settle through their owners."""
        with self._condition:
            if self._stop.is_set() or self._update_pause is not None:
                raise RuntimeError("Pending input update pause is unavailable.")
            self._update_pause = hold = object()
            return hold

    def update_pause_settled(self, hold: object) -> bool:
        with self._condition:
            self._require_update_pause(hold)
            return not (
                self._starting
                or self._startup_failed
                or self._polling
                or self._futures
                or self._owned_sessions
            )

    def resume_after_update(self, hold: object) -> None:
        with self._condition:
            self._require_update_pause(hold)
            self._update_pause = None

    def _require_update_pause(self, hold):
        if self._stop.is_set() or hold is None or hold is not self._update_pause:
            raise RuntimeError("Pending input update pause is unavailable.")

    def require_surface(self, **surface):
        return self.tools.require_surface(**surface)

    def snapshot(self, *, session_id):
        return self.service.snapshot(session_id)

    def enqueue(self, *, session_id, input_id, mode, family, submission, target_turn_id, surface):
        surface = self.require_surface(**surface)
        self.service.enqueue(
            session_id=session_id,
            input_id=input_id,
            mode=mode,
            target_turn_id=target_turn_id,
            command=dict(family=family, submission=submission, surface=surface),
        )
        return self.snapshot(session_id=session_id)

    def edit(self, **kwargs):
        self.service.edit(**kwargs)
        return self.snapshot(session_id=kwargs["session_id"])

    def control(self, *, surface, **kwargs):
        # Resume validates a currently authenticated presenter, but does not
        # replace the exact captured submission selection or grant new authority.
        verified = self.require_surface(**surface)
        self.service.control(**kwargs, presenter_surface=verified)
        return self.snapshot(session_id=kwargs["session_id"])

    def _run(self):
        while not self._stop.wait(0.5):
            self._poll_once()

    def _poll_once(self):
        with self._condition:
            if self._stop.is_set() or self._starting or self._startup_failed or self._polling:
                return
            if self._update_pause is not None and not self._futures and not self._owned_sessions:
                return
            self._polling = True
        try:
            with self._condition:
                completed = tuple(
                    (key, future) for key, future in self._futures.items() if future.done()
                )
                for key, _ in completed:
                    del self._futures[key]
            for _, future in completed:
                with suppress(Exception):
                    future.result()
            self._settle_owned_handoffs()
            with self._condition:
                if self._stop.is_set() or self._update_pause is not None:
                    return
            if self._work_poll is None:
                sessions = self.service.poll_sessions()
            else:
                sessions = self.service.sessions() if self._work_poll.read().pending_inputs else ()
            for session_id in sessions:
                with self._condition:
                    if (
                        self._stop.is_set()
                        or self._update_pause is not None
                        or len(self._futures) >= 4
                    ):
                        break
                    if session_id in self._futures or session_id in self._owned_sessions:
                        continue
                    # Take custody before a claim can persist or lose its acknowledgement.
                    self._owned_sessions.add(session_id)
                try:
                    self._settle_routing(session_id)
                    item = self.service.claim(session_id)
                    if item is not None:
                        future = self._executor.submit(self._dispatch, item)
                        with self._condition:
                            self._futures[session_id] = future
                    else:
                        with self._condition:
                            self._owned_sessions.discard(session_id)
                except Exception:
                    # Independent conversations can proceed. This claim remains
                    # owned until durable readback confirms it is settled.
                    continue
        except Exception:
            # Storage unavailability admits no new effects. Polling reads may
            # recover; a previously claimed handoff is never resubmitted.
            pass
        finally:
            with self._condition:
                self._polling = False
                self._condition.notify_all()

    def _settle_owned_handoffs(self):
        with self._condition:
            sessions = tuple(
                session for session in self._owned_sessions if session not in self._futures
            )
        for session_id in sessions:
            try:
                self._settle_routing(session_id)
                with self.service.transaction(readonly=True) as store:
                    pending = any(item.state == "dispatching" for item in store.list(session_id))
                if not pending:
                    with self._condition:
                        self._owned_sessions.discard(session_id)
            except Exception:
                # A completed future or failed close is not a settlement receipt.
                # Keep uncertain handoffs busy without retrying their effects.
                continue

    def _dispatch(self, item):
        try:
            command = self.service.command(item)
            if not selected_text_command(command):
                self.service.execution.require_legacy()
            surface = self.require_surface(**command["surface"])
            body = dict(command["submission"])
            body["text_blocks"] = tuple(block["text"] for block in body.pop("goal"))
            key = "pending-input-" + item.input_id
            common = dict(session_id=item.session_id, idempotency_key=key)
            if command["family"] == "routing":
                result = self.routing.submit(**common, **surface, **body)
                if result["state"] == "submitted":
                    self.service.acknowledge(item, result["submission"].turn.turn_id)
                elif result["state"] in {"failed", "cancelled", "outcome_unknown"}:
                    self.service.hold(item, "routing_" + result["state"])
            elif command["family"] == "function_tools":
                result = self.tools.submit(**common, **surface, **body)
                self.service.acknowledge(item, result.turn.turn_id)
            else:
                body.setdefault("model_id", None)
                attachments = tuple(
                    AgentSessionAttachmentSelection(**a) for a in body.pop("attachments", [])
                )
                result = self.session.submit_turn(
                    **common,
                    **body,
                    attachments=attachments,
                    authority_scope=surface["authority_scope"],
                    _pending_input_admission=(
                        PersonalPendingInputAdmission(
                            self.service.execution,
                            item,
                            lambda: self.require_surface(**command["surface"]),
                        )
                        if selected_text_command(command)
                        else None
                    ),
                    **(
                        {
                            "shell_origin": surface["shell_origin"],
                            "web_presenter_session_id": surface["presenter_session_id"],
                        }
                        if body.get("sequential_preset_id") is not None
                        else {}
                    ),
                )
                self.service.acknowledge(item, result.turn.turn_id)
        except Exception:
            # A turn accepted before a lost response is already linked atomically
            # by the ordinary admission transaction. Never replay an uncertain call.
            self.service.hold(item, "handoff_needs_review")

    def _settle_routing(self, session_id):
        with self.service.content_transaction() as (context, store):
            items = store.list(session_id)
            for item in items:
                if (
                    item.state != "dispatching"
                    or self.service.command(
                        item, store=store, content=context.session.structured_content
                    )["family"]
                    != "routing"
                ):
                    continue
                digest = (
                    "sha256:"
                    + hashlib.sha256(
                        canonical_json_bytes("pending-input-" + item.input_id)
                    ).hexdigest()
                )
                route = store.route_by_request(digest)
                if route is None:
                    continue
                if route.state == "submitted":
                    store.advance(item, state="running", turn_id=route.turn_id)
                elif route.state in {"failed", "cancelled", "outcome_unknown"}:
                    store.advance(item, state="held", reason="routing_" + route.state)
                    control = store.control(session_id)
                    if not control["paused"]:
                        store.set_control(
                            session_id, expected_revision=control["revision"], paused=True
                        )

    def close(self):
        with self._condition:
            self._stop.set()
            while self._starting or self._polling:
                self._condition.wait()
            thread = self._thread
        if thread is not None:
            thread.join()
        # The worker/runtime closes after this owner. Drain already claimed
        # admission custody before allowing that generation to be retired.
        self._executor.shutdown(wait=True, cancel_futures=True)
