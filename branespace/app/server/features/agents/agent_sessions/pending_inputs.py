"""Bounded Core ownership of pending handoffs, independent of browser visibility."""

from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from threading import Condition, Event, Thread
from typing import NamedTuple

from branespace.app.services.agents.sessions.inputs.admission import (
    PersonalPendingInputAdmission,
)
from branespace.app.services.agents.sessions.inputs.service import TERMINAL, PendingInputs
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.inputs.ordinary import selected_text_command
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.agents.sessions.session_turns import (
    TERMINAL_AGENT_SESSION_TURN_STATES,
)
from branespace.kernel.ports.agents.personal_turns import AgentWorkAvailability
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionAttachmentSelection,
    AgentSessionEndpointSkillRejected,
)
from branespace.surfaces.http.features.agents.agent_sessions.function_tool_contracts import (
    FunctionToolWebEndpointStorageBusy,
)

from .composition import acknowledge_submission
from .function_tools import submit_claimed_tool_turn


class _HandoffReadback(NamedTuple):
    settle: bool
    release: bool
    busy: bool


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
        self._submission_shutdown = Future()
        self._condition = Condition()
        self._starting = self._startup_failed = self._polling = False
        self._update_pause: object | None = None
        self._owned_sessions: set[str] = set()
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="pending-input")
        self._futures = {}
        self._thread = None
        self._retry_offered_work = False
        self._inventory_requested = False
        self._claim_requested = False
        self._linked_turns = {}
        self._terminal_inputs = {}
        self._early_terminals = {}
        self._offered_sessions = {}
        self._scan_all_sessions = False
        self._last_pending_revision = None
        self._wake = Event()
        provider = self.service.execution.provider
        changes = provider.local_changes if hasattr(type(provider), "local_changes") else None
        self._command_needs_wake = changes is None
        self._unsubscribe = (
            getattr(changes, "subscribe_agent_work", changes.subscribe)(self._signal)
            if work_poll is None and changes is not None
            else None
        )

    def _signal(self):
        self._wake.set()
        if self._work_poll is not None:
            self._work_poll.wake()

    def _wake_after_command(self, *, claim=False, session_id=None, terminal=None):
        # Shared owners already publish their commits. Standalone providers
        # still need a local hint; claiming and authority remain fresh reads.
        if claim or self._command_needs_wake:
            with self._condition:
                if terminal is not None and self._terminal_inputs.get(session_id) != terminal:
                    return
                self._inventory_requested = True
                self._claim_requested |= claim
                if claim:
                    if session_id is None or len(self._offered_sessions) >= 32:
                        self._scan_all_sessions = True
                    elif terminal is not None or session_id not in self._offered_sessions:
                        self._offered_sessions[session_id] = terminal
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
                    self.session._service.terminal_turn_listener = self.offer_terminal_turn
                    self.session._service.queued_answer_owner = self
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
            self._inventory_requested = True
            self._signal()

    def _require_update_pause(self, hold):
        if self._stop.is_set() or hold is None or hold is not self._update_pause:
            raise RuntimeError("Pending input update pause is unavailable.")

    def require_surface(self, **surface):
        return self.tools.require_surface(**surface)

    def snapshot(self, *, session_id, surface=None):
        return self.service.snapshot(
            session_id,
            require_surface=None
            if surface is None
            else lambda session: self.tools.require_surface(**surface, _storage_session=session),
        )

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
        self._wake_after_command(claim=mode == "queue", session_id=session_id)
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
        self._wake_after_command(claim=not kwargs["paused"], session_id=kwargs["session_id"])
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
        requested = False
        try:
            # Update draining retains settlement custody even while the shared
            # observation owner is paused. It cannot admit another handoff.
            observed = (
                None
                if self._work_poll is None
                or self._update_pause is not None
                or self._retry_offered_work
                or self._inventory_requested
                else self._work_poll.read()
            )
            if (
                self._inventory_requested
                and self._work_poll is not None
                and self._update_pause is None
                and not self._retry_offered_work
                and hasattr(type(self._work_poll), "read_nowait")
            ):
                observed = self._work_poll.read_nowait()
            with self._condition:
                completed = tuple(
                    (key, future) for key, future in self._futures.items() if future.done()
                )
                for key, _ in completed:
                    del self._futures[key]
            for session_id, future in completed:
                try:
                    linked = future.result()
                except Exception:
                    continue
                if linked is True:
                    # The accepting writer acknowledged this exact dispatch.
                    # During an update drain, keep the handoff owned until the
                    # draining reader confirms that no dispatch is unresolved.
                    with self._condition:
                        if self._update_pause is None and not self._stop.is_set():
                            self._owned_sessions.discard(session_id)
            incremental = getattr(type(self._work_poll), "incremental_pending_session", None)
            locator = incremental(self._work_poll, observed) if callable(incremental) else None
            with self._condition:
                draining = self._stop.is_set() or self._update_pause is not None
                requested, self._inventory_requested = self._inventory_requested, False
                busy_hint = False
                if (
                    type(observed) is AgentWorkAvailability
                    and observed.pending_revision is not None
                ):
                    previous = self._last_pending_revision
                    self._last_pending_revision = observed.pending_revision
                    incremental_session = locator is not None and (
                        previous is None or observed.pending_revision >= previous
                    )
                    revision_advanced = (
                        previous is not None and observed.pending_revision > previous
                    )
                    if (
                        not draining
                        and observed.pending_inputs
                        and (incremental_session or revision_advanced)
                        and len(self._futures) < 4
                    ):
                        # A committed input, terminal turn or other queue-relevant change
                        # already offers a scan. Settle and select in one fresh writer.
                        # All current candidate heads and projections identify one
                        # conversation. Its running handoff already owns the slot.
                        busy_hint = (
                            incremental_session
                            and locator in self._futures
                            and self._owned_sessions.issubset(self._futures)
                            and not requested
                            and not self._retry_offered_work
                        )
                        if not busy_hint:
                            self._claim_requested = True
                            if incremental_session and not self._retry_offered_work:
                                if len(self._offered_sessions) < 32:
                                    self._offered_sessions.setdefault(locator, None)
                                else:
                                    self._scan_all_sessions = True
                            elif not requested:
                                self._scan_all_sessions = True
            if busy_hint:
                return
            if draining:
                self._settle_owned_handoffs()
                return
            if (
                self._work_poll is not None
                and observed is None
                and not requested
                and not self._retry_offered_work
            ):
                # A finished handoff wakes only its retained custody. With no
                # new shared observation there is no new inventory hint. Read
                # its settlement fresh; a concurrent enqueue still publishes
                # another pending observation (or requests a fallback scan).
                self._settle_owned_handoffs()
                return
            available = (
                requested
                or self._retry_offered_work
                or (
                    self.service.execution.provider.pending_input_work_available()
                    if observed is None
                    else observed.pending_inputs
                )
            )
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
                    claimed = (
                        first_claim
                        if session_id == first
                        else self._settle_routing(session_id, claim=True)
                    )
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
            if requested:
                with self._condition:
                    self._inventory_requested = True
            return False
        finally:
            with self._condition:
                self._polling = False
                self._condition.notify_all()

    def _take_custody(self, session_id, *, settled_in_writer=()):
        with self._condition:
            if (
                self._stop.is_set()
                or self._update_pause is not None
                or len(self._futures) >= 4
                or session_id in self._futures
                or session_id in self._owned_sessions
                and session_id not in settled_in_writer
            ):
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
        with self._condition:
            offered, self._claim_requested = self._claim_requested, False
            hints, self._offered_sessions = self._offered_sessions, {}
            scan_all, self._scan_all_sessions = self._scan_all_sessions, False
            # The storage commit can wake the poller before its application
            # callback. Both routes name the same link; only the writer decides
            # whether it has actually completed.
            acknowledged = {}
        try:
            try:
                # An acknowledged enqueue/resume already offers possible work.
                # It is only a scheduling hint: the writer still reads the full
                # current inventory and makes every settlement/claim decision.
                # Ordinary polls retain the read-only no-op and prefix path.
                with (
                    nullcontext(None)
                    if offered
                    else self.service.content_transaction(readonly=True)
                ) as current:
                    if current is None:
                        settling, candidate, released = False, True, ()
                    else:
                        settling, candidate, released = self._inventory_work(current)
            except Exception:
                # Managed origin classification still requires its ordinary
                # writer. An incomplete read retires the prefix; the writer
                # performs the original inventory and decides authority.
                pass
            else:
                if not settling and not candidate:
                    # Canonical receipts release only local custody after the
                    # read and cleanup confirm. If another input needs a writer,
                    # retain custody until that writer rereads the handoff too.
                    with self._condition:
                        self._owned_sessions.difference_update(released)
                    # A clean read may avoid a writer with no possible effect.
                    # New work retains its ordinary revision wake; claims
                    # still require the current writer.
                    return (), None, None
            from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead

            hinted = offered and not scan_all and len(hints) == 1
            private = PersonalConversationRead(next(iter(hints)), queue="claim") if hinted else None
            with self.service.content_transaction(
                wait_for_locks=False,
                atomic=True,
                **({"private_read": private} if private is not None else {}),
            ) as current:
                # This writer owns both exact receipt settlement and the normal
                # selection below. Other conversations, failures, queue control
                # and successors are still reconciled on this same pass.
                global_scan = not (offered and hints and not scan_all)
                inventory = current[1].sessions() if global_scan else tuple(hints)
                read_signal = getattr(type(current[1]), "pending_signal_at_entry", None)
                signal = read_signal(current[1]) if read_signal is not None else None
                with self._condition:
                    # Storage can grant the writer after the dispatch future or
                    # terminal callback publishes its receipt. Read the locators
                    # here, while the work to reconcile is already identified.
                    terminals = {
                        session_id: (*receipt, turn_id)
                        for (session_id, turn_id), receipt in self._linked_turns.items()
                        if session_id in inventory
                    }
                    terminals.update(self._terminal_inputs)
                settle = getattr(type(current[1]), "settle_linked_input", None)
                drained = set()
                if settle is not None:
                    for key, locators in terminals.items():
                        outcome = settle(current[1], key, *locators)
                        if outcome is not NotImplemented:
                            acknowledged[key] = locators
                            if outcome[1]:
                                drained.add(key)
                with self._condition:
                    owned = tuple(key for key in self._owned_sessions if key not in self._futures)
                readbacks = {
                    key: self._settle_routing(key, _current=current, _return_readback=True)
                    for key in owned
                    if key not in drained
                }
                settled = (*drained, *(key for key, value in readbacks.items() if value.release))
                busy = {key for key, value in readbacks.items() if value.busy}
                # An acknowledged command supplies the conversation locator only.
                # The writer below still acquires the current queue and makes the claim.
                # Unclassified revisions, recovery and periodic reconciliation enumerate all.
                # Every owned handoff was reconciled above. Include each released
                # conversation in FIFO selection alongside the new explicit locators.
                candidates = tuple(dict.fromkeys((*inventory, *settled)))
                sessions = tuple(
                    key for key in candidates if key not in busy and key not in drained
                )
                first = next(
                    (key for key in sessions if self._take_custody(key, settled_in_writer=settled)),
                    None,
                )
                if first is None:
                    claimed = None
                elif first in terminals and first not in acknowledged:
                    claimed = self._settle_routing(
                        first, claim=True, _current=current, _terminal_offer=terminals[first]
                    )
                else:
                    claimed = self._settle_routing(first, claim=True, _current=current)
        except TransactionAdmissionBusy:
            # The writer never started. Keep the original conversation hints and
            # any newer offers. A periodic inventory still keeps its global scope.
            with self._condition:
                self._claim_requested |= offered
                self._scan_all_sessions |= scan_all
                for key, receipt in hints.items():
                    self._offered_sessions.setdefault(key, receipt)
                if len(self._offered_sessions) > 32:
                    self._offered_sessions.clear()
                    self._scan_all_sessions = True
            raise
        except Exception:
            if offered:
                with self._condition:
                    self._claim_requested = True
                    self._scan_all_sessions = True
            if not sessions:
                raise
            # The first claim retains custody, including an uncertain commit.
            # This inventory is only a hint for other independent conversations;
            # each still claims in its own new writer, never from these facts.
            self._retry_offered_work = True
            return sessions, None, None
        with self._condition:
            for key, receipt in acknowledged.items():
                if self._terminal_inputs.get(key) == receipt:
                    del self._terminal_inputs[key]
                if self._linked_turns.get((key, receipt[2])) == receipt[:2]:
                    del self._linked_turns[key, receipt[2]]
                if self._offered_sessions.get(key) == receipt:
                    del self._offered_sessions[key]
                    if (
                        not self._offered_sessions
                        and not self._scan_all_sessions
                        and not self._command_needs_wake
                    ):
                        self._claim_requested = self._inventory_requested = False
            # Release settlement custody only after this writer acknowledges it.
            # A failed/unknown commit leaves every handoff owned and unreplayed.
            self._owned_sessions.difference_update(
                key for key in settled if key != first or claimed is None
            )
        # A committed claim occupies the sole conversation's queue slot. The
        # same wake revision cannot produce another claim until a turn settles,
        # queue control changes, or a full reconciliation inspects other writers.
        if (
            type(signal) is AgentWorkAvailability
            and signal.pending_session is not None
            and (
                signal.pending_session in drained
                or claimed is not None
                and signal.pending_session == first
            )
        ):
            acknowledge = getattr(type(self._work_poll), "acknowledge_pending", None)
            if acknowledge is not None:
                acknowledge(self._work_poll, signal)
        return sessions, first, claimed

    def _inventory_work(self, current):
        observed = current[1].sessions()
        with self._condition:
            owned = self._owned_sessions.difference(self._futures)
            futures, full = set(self._futures), len(self._futures) >= 4
        readbacks = {key: self._settlement_needed(key, current) for key in owned}
        released = tuple(key for key, value in readbacks.items() if value.release)
        busy = {key for key, value in readbacks.items() if value.busy}
        candidates = (
            ()
            if full
            else tuple(
                key
                for key in observed
                if key not in futures and key not in busy and (key not in owned or key in released)
            )
        )
        return (
            any(value.settle for value in readbacks.values()),
            any(self.service.claim_work_available(key, store=current[1]) for key in candidates),
            released,
        )

    def _settle_owned_handoffs(self):
        with self._condition:
            sessions = tuple(
                session for session in self._owned_sessions if session not in self._futures
            )
        if not sessions:
            return
        try:
            with self.service.content_transaction(readonly=True) as current:
                readbacks = {key: self._settlement_needed(key, current) for key in sessions}
        except Exception:
            # A failed hint never releases custody or suppresses the ordinary
            # writer's readback, including after an uncertain handoff.
            pass
        else:
            with self._condition:
                self._owned_sessions.difference_update(
                    key for key, value in readbacks.items() if value.release
                )
            sessions = tuple(key for key, value in readbacks.items() if value.settle)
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

    def _settlement_needed(self, session_id, current, *, items=None):
        """Classify canonical handoff receipts within one current read cut."""
        context, store = current
        items = store.list(session_id) if items is None else items
        pending = tuple(item for item in items if item.state == "dispatching")
        if not pending:
            # A complete canonical inventory proves that no unacknowledged
            # handoff remains. Running receipts still block a new claim until
            # their exact linked turn finishes; this is only a scheduling hint.
            ids = tuple(
                dict.fromkeys(
                    item.turn_id if item.mode == "queue" else item.target_turn_id
                    for item in items
                    if item.state in {"running", "applied"}
                )
            )
            read = getattr(type(store), "turns_for_receipts", None)
            turns = (
                read(store, session_id, ids)
                if ids and read is not None
                else tuple(store.get_turn(identity) for identity in ids)
            )
            return _HandoffReadback(
                False, True, any(turn and turn.state not in TERMINAL for turn in turns)
            )
        from branespace.app.services.agents.sessions.inputs.service import PendingInputs

        for _, route in PendingInputs.routing_receipts(
            self.service,
            store,
            pending,
            content=context.session.structured_content,
        ):
            if route is not None and route.state in {
                "submitted",
                "failed",
                "cancelled",
                "outcome_unknown",
            }:
                return _HandoffReadback(True, False, False)
        return _HandoffReadback(False, False, True)

    def _acknowledge(self, item, result):
        if not acknowledge_submission(self.service, item, result):
            return False
        key = item.session_id, result.turn.turn_id
        with self._condition:
            self._linked_turns[key] = (item.input_id, item.revision + 1)
            if len(self._linked_turns) > 128:
                del self._linked_turns[next(iter(self._linked_turns))]
            early = self._early_terminals.pop(key, False)
        if early or result.turn.state in TERMINAL_AGENT_SESSION_TURN_STATES:
            if isinstance(early, PendingInput):
                self.offer_terminal_turn(*key, settled=early)
            else:
                self.offer_terminal_turn(*key)
        return True

    def linked_input_for_answer(self, session_id, turn_id):
        with self._condition:
            return self._linked_turns.get((session_id, turn_id))

    def offer_terminal_turn(self, session_id, turn_id, *, settled=None):
        """Schedule the exact linked input's ordinary reconciliation after terminal commit."""
        with self._condition:
            key = session_id, turn_id
            if self._stop.is_set():
                return
            if key not in self._linked_turns:
                if session_id in self._owned_sessions:
                    if (
                        isinstance(settled, PendingInput)
                        and (settled.session_id, settled.turn_id) == key
                        and settled.mode == "queue"
                        and settled.state == "completed"
                    ):
                        self._early_terminals[key] = settled
                    else:
                        self._early_terminals.setdefault(key, True)
                    if len(self._early_terminals) > 128:
                        del self._early_terminals[next(iter(self._early_terminals))]
                return
            identity, revision = self._linked_turns[key]
            published = (
                settled is not None
                and settled.session_id == session_id
                and settled.turn_id == turn_id
                and settled.input_id == identity
                and settled.revision == revision + 1
                and settled.mode == "queue"
                and settled.state == "completed"
            )
            terminal = (identity, revision, turn_id)
            if published:
                del self._linked_turns[key]
                if self._terminal_inputs.get(session_id) == terminal:
                    del self._terminal_inputs[session_id]
                if self._offered_sessions.get(session_id) == terminal:
                    del self._offered_sessions[session_id]
                # The committed input change wakes ordinary FIFO selection for
                # any successor. Preserve unrelated offers and update-drain custody.
            else:
                if self._terminal_inputs.get(session_id) == terminal:
                    return
                self._terminal_inputs[session_id] = terminal
                if len(self._terminal_inputs) > 128:
                    del self._terminal_inputs[next(iter(self._terminal_inputs))]
        if published and self._work_poll is not None:
            self._signal()
        else:
            self._wake_after_command(
                claim=True, session_id=session_id, terminal=None if published else terminal
            )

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
                result = self.routing.submit(
                    **common,
                    **surface,
                    **body,
                    _pending_input_admission=PersonalPendingInputAdmission(
                        self.service.execution,
                        item,
                        lambda storage: self.require_surface(
                            **command["surface"], _storage_session=storage
                        ),
                    ),
                )
                if result["state"] == "submitted":
                    return self._acknowledge(item, result["submission"])
                elif result["state"] in {"failed", "cancelled", "outcome_unknown"}:
                    self.service.hold(
                        item,
                        self.service.routing_hold_reason(
                            result["state"], result.get("reason_code")
                        ),
                    )
            elif command["family"] == "function_tools":
                try:
                    result = submit_claimed_tool_turn(
                        self.tools, self._submission_shutdown, **common, **surface, **body
                    )
                except FunctionToolWebEndpointStorageBusy:
                    self.service.hold(item, "profile_preparation_storage_busy")
                    return
                return self._acknowledge(item, result)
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
                            lambda storage: self.require_surface(
                                **command["surface"], _storage_session=storage
                            ),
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
                return self._acknowledge(item, result)
        except AgentSessionEndpointSkillRejected:
            self.service.hold(item, "skill_reference_invalid")
        except Exception:
            # A turn accepted before a lost response is already linked atomically
            # by the ordinary admission transaction. Never replay an uncertain call.
            self.service.hold(item, "handoff_needs_review")

    def _settle_routing(
        self,
        session_id,
        *,
        claim=False,
        _current=None,
        _return_readback=False,
        _terminal_offer=None,
    ):
        # A poll may defer before admission. Waiting on the writer while owning
        # a scarce storage slot can otherwise starve the active turn's reads.
        # Existing custody/readback keeps an uncertain handoff from replaying.
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead

        private = (
            PersonalConversationRead(session_id, queue="claim")
            if _current is None and claim
            else None
        )
        with (
            self.service.content_transaction(
                wait_for_locks=False, atomic=True, private_read=private
            )
            if _current is None
            else nullcontext(_current)
        ) as (context, store):
            if claim:
                # Carry detached intent after this writer acknowledges the claim.
                # The accepting owner still rereads its exact claim and command
                # in its own fresh admission; this is never effect authority.
                return self.service.claim(
                    session_id,
                    store=store,
                    _return_command=True,
                    content=context.session.structured_content,
                    _settle_routing=True,
                    _terminal_offer=_terminal_offer,
                )
            items = self.service.settle_routing(
                session_id, store=store, content=context.session.structured_content
            )
            pending = any(item.state == "dispatching" for item in items)
            if _return_readback:
                if pending:
                    # Every dispatching route was checked above. An unresolved
                    # handoff retains custody; no second lookup can authorize a
                    # retry, and a later wake reads its receipt afresh.
                    return _HandoffReadback(False, False, True)
                return self._settlement_needed(session_id, (context, store), items=items)
            return pending

    def close(self):
        with self._condition:
            self._stop.set()
            if not self._submission_shutdown.done():
                self._submission_shutdown.set_result(None)
            if (
                getattr(self.session._service, "terminal_turn_listener", None)
                == self.offer_terminal_turn
            ):
                self.session._service.terminal_turn_listener = None
            if getattr(self.session._service, "queued_answer_owner", None) is self:
                self.session._service.queued_answer_owner = None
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
