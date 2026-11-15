"""Bounded Core ownership of pending handoffs, independent of browser visibility."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, suppress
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
        self._retry_offered_work = False
        self._wake = Event()
        provider = self.service.execution.provider
        changes = provider.local_changes if hasattr(type(provider), "local_changes") else None
        self._command_needs_wake = changes is None
        self._unsubscribe = (changes.subscribe(self._signal)
                             if work_poll is None and changes is not None else None)

    def _signal(self):
        self._wake.set()
        if self._work_poll is not None:
            self._work_poll.wake()

    def _wake_after_command(self):
        # Shared owners already publish their commits. Standalone providers
        # still need a local hint; claiming and authority remain fresh reads.
        if self._command_needs_wake:
            self._signal()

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
            self._signal()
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
            self._signal()

    def _require_update_pause(self, hold):
        if self._stop.is_set() or hold is None or hold is not self._update_pause:
            raise RuntimeError("Pending input update pause is unavailable.")

    def require_surface(self, **surface):
        return self.tools.require_surface(**surface)

    def snapshot(self, *, session_id, surface=None):
        return self.service.snapshot(session_id, require_surface=None if surface is None else
            lambda session: self.tools.require_surface(**surface, _storage_session=session))

    def enqueue(self, *, session_id, input_id, mode, family, submission, target_turn_id, surface):
        surface = self.require_surface(**surface)
        result = self.service.enqueue(
            session_id=session_id,
            input_id=input_id,
            mode=mode,
            target_turn_id=target_turn_id,
            command=dict(family=family, submission=submission, surface=surface),
            _return_snapshot=True,
        )
        self._wake_after_command()
        return result

    def edit(self, **kwargs):
        self.service.edit(**kwargs)
        self._wake_after_command()
        return self.snapshot(session_id=kwargs["session_id"])

    def control(self, *, surface, **kwargs):
        # Resume validates a currently authenticated presenter, but does not
        # replace the exact captured submission selection or grant new authority.
        verified = self.require_surface(**surface)
        self.service.control(**kwargs, presenter_surface=verified)
        self._wake_after_command()
        return self.snapshot(session_id=kwargs["session_id"])

    def _run(self):
        with self._condition:
            self._condition.wait_for(lambda: not self._starting or self._stop.is_set())
        while not self._stop.is_set():
            self._wake.clear()
            if self._poll_once() is False or self._retry_offered_work:
                # Contention/unavailable reads retry; a successful handoff never
                # pays a fixed delay and an uncertain claim is never replayed.
                self._stop.wait(0.1)
            elif self._work_poll is None or self._update_pause is not None:
                # Without the shared observer, local commits/future completion
                # wake immediately; only cross-process reconciliation is timed.
                self._wake.wait(10.0)

    def _poll_once(self):
        with self._condition:
            if self._stop.is_set() or self._starting or self._startup_failed or self._polling:
                return
            if self._update_pause is not None and not self._futures and not self._owned_sessions:
                return
            self._polling = True
        try:
            # Update draining retains settlement custody even while the shared
            # observation owner is paused. It cannot admit another handoff.
            observed = (None if self._work_poll is None or self._update_pause is not None
                        or self._retry_offered_work
                        else self._work_poll.read())
            with self._condition:
                completed = tuple(
                    (key, future) for key, future in self._futures.items() if future.done()
                )
                for key, _ in completed:
                    del self._futures[key]
            for _, future in completed:
                with suppress(Exception):
                    future.result()
            with self._condition:
                draining = self._stop.is_set() or self._update_pause is not None
            if draining:
                self._settle_owned_handoffs()
                return
            available = (self._retry_offered_work or (
                self.service.execution.provider.pending_input_work_available()
                if observed is None else observed.pending_inputs))
            if not available:
                self._settle_owned_handoffs()
                return
            self._retry_offered_work = False
            try:
                sessions, first, first_claim = self._claim_inventory()
            except Exception:
                self._retry_offered_work = True
                raise
            for session_id in sessions:
                if session_id != first and not self._take_custody(session_id):
                    continue
                try:
                    claimed = (first_claim if session_id == first
                               else self._settle_routing(session_id, claim=True))
                    if claimed is not None:
                        item, command = claimed
                        future = self._executor.submit(self._dispatch, item, command=command)
                        with self._condition:
                            self._futures[session_id] = future
                        future.add_done_callback(lambda _future: self._signal())
                    else:
                        with self._condition:
                            self._owned_sessions.discard(session_id)
                except Exception:
                    # Independent conversations can proceed. This claim remains
                    # owned until durable readback confirms it is settled.
                    self._retry_offered_work = True
                    continue
        except Exception:
            # Storage unavailability admits no new effects. Polling reads may
            # recover; a previously claimed handoff is never resubmitted.
            return False
        finally:
            with self._condition:
                self._polling = False
                self._condition.notify_all()

    def _take_custody(self, session_id, *, settled_in_writer=()):
        with self._condition:
            if (self._stop.is_set() or self._update_pause is not None
                    or len(self._futures) >= 4 or session_id in self._futures
                    or session_id in self._owned_sessions and session_id not in settled_in_writer):
                return False
            # Keep custody even if the claim's commit acknowledgement is lost.
            self._owned_sessions.add(session_id)
            return True

    def _claim_inventory(self):
        """Warm the immutable prefix; select and claim in one current writer.

        The readonly inventory can publish its verified immutable prefix after
        cleanup. Claims never inherit its authority or retain writer observations.
        Dispatch receives results only after commit/cleanup acknowledges them.
        """
        sessions = ()
        try:
            try:
                with self.service.content_transaction(readonly=True) as current:
                    observed = current[1].sessions()
                    with self._condition:
                        owned = self._owned_sessions.difference(self._futures)
                        candidates = (() if len(self._futures) >= 4 else tuple(
                            key for key in observed
                            if key not in self._futures and key not in self._owned_sessions
                        ))
                    settling = any(self._settlement_needed(key, current) for key in owned)
                    candidate = any(self.service.claim_work_available(key, store=current[1])
                                    for key in candidates)
            except Exception:
                # Managed origin classification still requires its ordinary
                # writer. An incomplete read retires the prefix; the writer
                # performs the original inventory and decides authority.
                pass
            else:
                if not settling and not candidate:
                    # A clean read may avoid a writer with no possible effect.
                    # New work retains its ordinary revision wake; claims and
                    # custody release still require the current writer.
                    return (), None, None
            with self.service.content_transaction(wait_for_locks=False) as current:
                with self._condition:
                    owned = tuple(key for key in self._owned_sessions if key not in self._futures)
                settled = tuple(key for key in owned
                    if not self._settle_routing(key, _current=current))
                sessions = current[1].sessions()
                first = next((key for key in sessions
                              if self._take_custody(key, settled_in_writer=settled)), None)
                claimed = (None if first is None else
                           self._settle_routing(first, claim=True, _current=current))
        except Exception:
            if not sessions:
                raise
            # The first claim retains custody, including an uncertain commit.
            # This inventory is only a hint for other independent conversations;
            # each still claims in its own new writer, never from these facts.
            self._retry_offered_work = True
            return sessions, None, None
        with self._condition:
            # Release settlement custody only after this writer acknowledges it.
            # A failed/unknown commit leaves every handoff owned and unreplayed.
            self._owned_sessions.difference_update(
                key for key in settled if key != first or claimed is None
            )
        return sessions, first, claimed

    def _settle_owned_handoffs(self):
        with self._condition:
            sessions = tuple(
                session for session in self._owned_sessions if session not in self._futures
            )
        if not sessions:
            return
        try:
            with self.service.content_transaction(readonly=True) as current:
                sessions = tuple(key for key in sessions if self._settlement_needed(key, current))
        except Exception:
            # A failed hint never releases custody or suppresses the ordinary
            # writer's readback, including after an uncertain handoff.
            pass
        for session_id in sessions:
            try:
                pending = self._settle_routing(session_id)
                if not pending:
                    with self._condition:
                        self._owned_sessions.discard(session_id)
            except Exception:
                # A completed future or failed close is not a settlement receipt.
                # Keep uncertain handoffs busy without retrying their effects.
                continue

    def _settlement_needed(self, session_id, current):
        """Skip a no-op writer while retaining custody of an active handoff."""
        context, store = current
        pending = tuple(item for item in store.list(session_id) if item.state == "dispatching")
        if not pending:
            # Only the writer's confirmed readback can release owned custody.
            return True
        for item in pending:
            command = self.service.command(item, store=store, content=context.session.structured_content)
            if command["family"] != "routing":
                continue
            digest = "sha256:" + hashlib.sha256(canonical_json_bytes("pending-input-" + item.input_id)).hexdigest()
            route = store.route_by_request(digest)
            if route is not None and route.state in {"submitted", "failed", "cancelled", "outcome_unknown"}:
                return True
        return False

    def _dispatch(self, item, *, command=None):
        try:
            if command is None:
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
                            lambda storage: self.require_surface(**command["surface"], _storage_session=storage),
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

    def _settle_routing(self, session_id, *, claim=False, _current=None):
        # A poll may defer before admission. Waiting on the writer while owning
        # a scarce storage slot can otherwise starve the active turn's reads.
        # Existing custody/readback keeps an uncertain handoff from replaying.
        with (self.service.content_transaction(wait_for_locks=False) if _current is None
              else nullcontext(_current)) as (context, store):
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
            if claim:
                item = self.service.claim(session_id, store=store)
                # Carry detached intent after this writer acknowledges the claim.
                # The accepting owner still rereads its exact claim and command
                # in its own fresh admission; this is never effect authority.
                return None if item is None else (item, self.service.command(
                    item, store=store, content=context.session.structured_content,
                ))
            return any(item.state == "dispatching" for item in store.list(session_id))

    def close(self):
        with self._condition:
            self._stop.set()
            self._signal()
            self._condition.notify_all()
            while self._starting or self._polling:
                self._condition.wait()
            thread = self._thread
        if thread is not None:
            thread.join()
        # The worker/runtime closes after this owner. Drain already claimed
        # admission custody before allowing that generation to be retired.
        self._executor.shutdown(wait=True, cancel_futures=True)
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
