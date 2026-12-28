"""Transport-neutral composition of durable operator intent and existing turn owners."""

import hashlib
import json
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import replace
from uuid import UUID

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.sessions.contracts.errors import (
    COMPUTER_OPERATION_STOP_REASONS,
    INITIAL_TOOL_STOP_REASONS,
)
from branespace.app.services.agents.sessions.personal.storage import (
    personal_turn_session,
    select_personal_execution_storage,
)
from branespace.kernel.domain.agents.inputs.ordinary import selected_text_command
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    ACTIVE_INPUT_STATES,
    MAX_PENDING_INPUTS,
    MAX_STEERING_BYTES,
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.steering_input_content import SteeringInputCommand
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.ports.agents.personal_pending_inputs import PersonalQueueControl
from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead

STEER_PROFILES = frozenset(
    {
        FUNCTION_TOOLS_PROFILE,
        CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        UNIFIED_FUNCTION_TOOLS_PROFILE,
    }
)
TERMINAL = frozenset({"completed", "failed", "cancelled", "outcome_unknown"})
ROUTING_HOLD_DETAILS = frozenset(
    {
        "routing_catalog_tools_changed",
        "routing_catalog_authorization_required",
        "routing_catalog_unavailable",
        "routing_catalog_preparation_expired",
        "routing_target_authorization_required",
        "routing_target_authorization_unavailable",
        "routing_target_files_unsupported",
        "routing_target_file_required",
        "routing_classifier_max_output_tokens",
        "routing_classifier_unavailable",
        "routing_storage_busy",
        "routing_target_storage_busy",
        "routing_unavailable",
    }
)


class PendingInputs:
    def __init__(self, home, *, execution=None):
        self.home = home
        self._owns_execution = execution is None
        self._closed = False
        self.execution = select_personal_execution_storage(home) if execution is None else execution

    def close(self):
        self._closed = True
        if self._owns_execution:
            self.execution.close()

    @contextmanager
    def transaction(self, *, readonly=False, wait_for_locks=True):
        with self.content_transaction(readonly=readonly, wait_for_locks=wait_for_locks) as (
            _context,
            store,
        ):
            yield store

    @contextmanager
    def content_transaction(
        self, *, readonly=False, wait_for_locks=True, atomic=False, private_read=None
    ):
        """Bind private records and their content to one selected snapshot/writer."""
        if self._closed:
            raise PendingInputConflict("Pending input service is closed.")
        with personal_turn_session(
            self.execution,
            readonly=readonly,
            wait_for_locks=wait_for_locks,
            admitted_writer=True,
            atomic=atomic,
            private_read=private_read,
        ) as context:
            if readonly:
                with context.session.personal_inputs.reader(context.principal_scope) as reader:
                    yield context, reader
            else:
                yield (
                    context,
                    context.session.personal_inputs.bound(context.principal_scope, context.scope),
                )

    def command(self, record, *, store=None, content=None):
        if store is None:
            with self.content_transaction(readonly=True) as (context, current):
                return self.command(
                    record, store=current, content=context.session.structured_content
                )
        if content is None:
            raise PendingInputConflict("Pending input content requires the caller's snapshot.")
        checked = getattr(type(store), "checked_command", None)
        if checked is not None:
            return checked(store, record)
        if store.get(record.input_id) != record:
            raise PendingInputConflict("Pending input changed before content access.")
        if record.mode == "steer":
            return store.steering_command(record).payload()
        return store.command(record)

    def _commands_for(self, records, *, store, content):
        if not records:
            return ()
        batch = getattr(type(store), "checked_commands", None)
        if (
            batch is not None
            and getattr(self.command, "__func__", None) is _COMMAND_READER
            and content is not None
        ):
            return batch(store, records)
        return tuple(self.command(record, store=store, content=content) for record in records)

    @staticmethod
    def _content(command):
        if command.get("family") == "steer":
            SteeringInputCommand.from_payload(command)
        raw = canonical_json_bytes(command)
        if len(raw) > 2_000_000:
            raise PendingInputConflict("Pending input exceeds its size limit.")
        return raw

    def snapshot(self, session_id, *, require_surface=None):
        private = PersonalConversationRead(session_id, queue="inventory")
        gate = plugin_runtime_callback_gate if require_surface is not None else nullcontext
        # A tool approval holds presenter custody while acquiring storage. Take
        # its gate before checking out a connection for the live presenter check.
        with ExitStack() as read:
            with gate():
                context, store = read.enter_context(
                    self.content_transaction(readonly=True, private_read=private)
                )
                if require_surface is not None:
                    require_surface(context.session)
            # Ordinary queue polls can read their own snapshots concurrently.
            facts = store.snapshot_facts(session_id)
            _, changes, pause = self._reconciliation(facts)
            if not changes and pause is None:
                return self._snapshot(context, store, facts)
        # The observed need to reconcile is not permission to apply stale facts.
        # Reopen the writer and derive every transition from its current snapshot.
        with gate(), self.content_transaction(private_read=private) as (context, store):
            if require_surface is not None:
                require_surface(context.session)
            facts = self._reconcile_facts(store, store.snapshot_facts(session_id))
            return self._snapshot(context, store, facts)

    def _snapshot(self, context, store, facts, *, published=None):
        # A fresh enqueue can echo its own canonical bytes once. A duplicate
        # reads the original command, including its originally captured surface.
        known = {} if published is None else {published[0]: published[1]}
        missing = tuple(record for record in facts.inputs if record not in known)
        commands = self._commands_for(
            missing, store=store, content=context.session.structured_content
        )
        known.update(zip(missing, commands, strict=True))
        turns = dict(facts.turns)
        active = turns.get(facts.session.active_turn_id)
        return dict(
            control=facts.control.payload(),
            steering_turn_id=(
                active.turn_id
                if active
                and active.state == "running"
                and active.execution_profile in STEER_PROFILES
                else None
            ),
            items=[
                self._project_input(
                    context,
                    store,
                    record,
                    facts.latest_route,
                    command=known[record],
                    turn=turns.get(record.turn_id),
                )
                for record in facts.inputs
            ],
        )

    @staticmethod
    def routing_hold_reason(state, reason):
        # Catalog uncertainty precedes target submission. Other unknowns may include a turn.
        if state == "outcome_unknown" and reason == "routing_catalog_outcome_unknown":
            return reason
        return (
            reason if state == "failed" and reason in ROUTING_HOLD_DETAILS else "routing_" + state
        )

    def _project_input(self, context, store, record, route=None, *, command=None, turn=None):
        if command is None:
            command = self.command(record, store=store, content=context.session.structured_content)
        payload = record.payload()
        if (
            record.state == "held"
            and record.reason == "turn_failed"
            and turn is not None
            and turn.turn_id == record.turn_id
            and turn.conversation_id == record.session_id
            and turn.state == "failed"
            and (
                turn.reason_code in COMPUTER_OPERATION_STOP_REASONS
                or turn.reason_code in INITIAL_TOOL_STOP_REASONS
                or turn.reason_code
                in {"function_tool_initial_approval_expired", "function_tool_initial_storage_busy"}
            )
        ):
            payload["reason"] = turn.reason_code
        if (
            record.state == "held"
            and record.reason in {"routing_failed", "routing_outcome_unknown"}
            and command["family"] == "routing"
        ):
            digest = (
                "sha256:"
                + hashlib.sha256(
                    canonical_json_bytes("pending-input-" + record.input_id)
                ).hexdigest()
            )
            if (
                route is not None
                and route.session_id == record.session_id
                and route.request_key_digest == digest
                and record.reason == "routing_" + route.state
                and route.turn_id is None
                and route.router_profile_id == command["submission"]["router_profile_id"]
                and route.router_profile_revision == command["submission"]["expected_revision"]
            ):
                # Old holds remain canonical and unchanged. Their exact routing
                # receipt supplies a read-only explanation in this same snapshot.
                # The snapshot already read this route; never query per held row.
                payload["reason"] = self.routing_hold_reason(route.state, route.reason_code)
        return dict(**payload, command=command["submission"])

    def enqueue(
        self, *, session_id, input_id, mode, command, target_turn_id=None, _return_snapshot=False
    ):
        if str(UUID(input_id)) != input_id or mode not in {"queue", "steer"}:
            raise PendingInputConflict("Invalid pending input identity or mode.")
        submission = command["submission"]
        selected_steering = (
            mode == "steer"
            and command.get("family") == "steer"
            and isinstance(submission, dict)
            and set(submission) == {"text"}
        )
        if not selected_text_command(command) and not selected_steering:
            # Selected steering supplies text to an already admitted exact turn;
            # it never extends the queue's supported execution families.
            self.execution.require_legacy()
        text = (
            submission["text"]
            if mode == "steer"
            else "\n".join(b["text"] for b in submission["goal"])
        )
        if not text.strip() or len(text.encode("utf-8")) > MAX_STEERING_BYTES:
            raise PendingInputConflict("A prompt must contain at most 16,384 UTF-8 bytes.")
        # Presenter rotation changes liveness evidence, not the operator intent.
        scope = {k: v for k, v in command.get("surface", {}).items() if k != "presenter_session_id"}
        digest = hashlib.sha256(
            canonical_json_bytes(
                dict(
                    session_id=session_id,
                    mode=mode,
                    family=command["family"],
                    submission=submission,
                    scope=scope,
                    target_turn_id=target_turn_id,
                )
            )
        ).hexdigest()
        raw = self._content(command)
        content_id = ObjectId.from_bytes(raw).value
        private = PersonalConversationRead(session_id, queue="inventory", input_id=input_id)
        with self.content_transaction(atomic=True, private_read=private) as (context, store):
            acquire = getattr(type(store), "snapshot_for_enqueue", None)
            if acquire is None:
                facts, previous = store.snapshot_facts(session_id), store.get(input_id)
            else:
                facts, previous = acquire(store, session_id, input_id)
            session = facts.session
            if previous is not None:
                if previous.session_id != session_id or previous.request_digest != digest:
                    raise PendingInputConflict("This request identity was already used.")
                return self._enqueue_result(context, store, previous, _return_snapshot, facts=facts)
            facts = self._reconcile_facts(store, facts)
            records = facts.inputs
            if len(records) >= MAX_PENDING_INPUTS:
                raise PendingInputConflict("The queue is full (16 inputs).")
            if mode == "steer":
                self._require_steering(store, session, target_turn_id, command)
            elif target_turn_id is not None:
                raise PendingInputConflict("A queued prompt cannot target a running turn.")
            record = store.put(
                PendingInput(
                    input_id=input_id,
                    session_id=session_id,
                    mode=mode,
                    revision=1,
                    state="pending",
                    position=max((r.position for r in records), default=0) + 1,
                    command_object_id=content_id,
                    request_digest=digest,
                    target_turn_id=target_turn_id,
                ),
                content=raw,
            )
            facts = replace(facts, inputs=(*facts.inputs, record))
            if (
                _return_snapshot
                and record.command_object_id == content_id
                and (getattr(self.command, "__func__", None) is _COMMAND_READER)
            ):
                return self._snapshot(context, store, facts, published=(record, json.loads(raw)))
            return self._enqueue_result(context, store, record, _return_snapshot, facts=facts)

    def _enqueue_result(self, context, store, record, return_snapshot, *, facts):
        if not return_snapshot:
            return record
        # The HTTP response describes this acknowledged write. It does not
        # need a second acquisition racing the independent handoff worker.
        facts = self._reconcile_facts(store, facts)
        return self._snapshot(context, store, facts)

    def _require_steering(self, store, session, target_turn_id, command):
        turn = None if target_turn_id is None else store.get_turn(target_turn_id)
        if (
            turn is None
            or turn.turn_id != session.active_turn_id
            or turn.state != "running"
            or turn.execution_profile not in STEER_PROFILES
        ):
            raise PendingInputConflict("This turn does not currently support steering.")
        text = command["submission"]["text"]
        if not text.strip() or len(text.encode("utf-8")) > MAX_STEERING_BYTES:
            raise PendingInputConflict("An update must contain at most 16,384 UTF-8 bytes.")
        # Bound retained overlays, including already delivered updates.
        if store.steering_count(target_turn_id) >= MAX_PENDING_INPUTS:
            raise PendingInputConflict("This turn already has 16 operator updates.")

    def edit(self, *, session_id, input_id, revision, action, text=None):
        with self.content_transaction() as (context, store):
            store.latest_turn(session_id)
            item = store.get(input_id)
            if item is None or item.session_id != session_id or item.revision != revision:
                raise PendingInputConflict("This input changed. Refresh before editing.")
            if action == "remove" and item.state in {"pending", "held"}:
                return store.advance(item, state="removed")
            if item.state != "pending":
                raise PendingInputConflict("Only pending inputs can be changed.")
            if action == "edit":
                if (
                    not isinstance(text, str)
                    or not text.strip()
                    or len(text.encode()) > MAX_STEERING_BYTES
                ):
                    raise PendingInputConflict(
                        "The edited prompt must be between 1 and 16,384 bytes."
                    )
                command = self.command(
                    item, store=store, content=context.session.structured_content
                )
                if item.mode == "steer":
                    command["submission"]["text"] = text
                else:
                    command["submission"]["goal"] = [{"type": "text", "text": text}]
                raw = self._content(command)
                return store.advance(
                    item, command_object_id=ObjectId.from_bytes(raw).value, content=raw
                )
            if action not in {"earlier", "later"} or item.mode != "queue":
                raise PendingInputConflict("Invalid queue action.")
            candidates = [
                r for r in store.list(session_id) if r.mode == "queue" and r.state == "pending"
            ]
            index = candidates.index(item) + (-1 if action == "earlier" else 1)
            if 0 <= index < len(candidates):
                other = candidates[index]
                store.advance(other, position=item.position)
                return store.advance(item, position=other.position)
            return item

    def control(self, *, session_id, revision, paused, presenter_surface=None):
        with self.content_transaction() as (context, store):
            session = store.latest_turn(session_id)
            if not paused and presenter_surface is not None:
                for item in store.list(session_id):
                    if item.mode != "queue" or item.state != "pending":
                        continue
                    command = self.command(
                        item, store=store, content=context.session.structured_content
                    )
                    prior = command["surface"]
                    if any(
                        prior[key] != presenter_surface[key]
                        for key in ("authority_scope", "shell_origin")
                    ):
                        raise PendingInputConflict(
                            "The captured conversation surface changed. Submit a new prompt."
                        )
                    if prior["presenter_session_id"] != presenter_surface["presenter_session_id"]:
                        command["surface"] = dict(presenter_surface)
                        raw = self._content(command)
                        store.advance(
                            item, command_object_id=ObjectId.from_bytes(raw).value, content=raw
                        )
            return store.set_control(
                session_id,
                expected_revision=revision,
                paused=paused,
                reviewed_turn_id=(
                    session.latest_turn_id
                    if session.latest_turn_state in TERMINAL - {"completed"}
                    else store.control(session_id)["reviewed_turn_id"]
                ),
            )

    @staticmethod
    def _reconciliation(facts):
        session, records = facts.session, facts.inputs
        turns = dict(facts.turns)
        changes = []
        for item in records:
            target = item.turn_id if item.mode == "queue" else item.target_turn_id
            turn = turns.get(target)
            if turn is not None and turn.state in TERMINAL:
                if item.state in {"running", "applied"}:
                    changes.append(
                        (
                            item,
                            dict(
                                state="completed" if turn.state == "completed" else "held",
                                reason=None if turn.state == "completed" else "turn_" + turn.state,
                            ),
                        )
                    )
                elif item.mode == "steer" and item.state == "pending":
                    changes.append((item, dict(state="held", reason="update_not_delivered")))
        control = facts.control.payload()
        route = facts.route_since_control
        if (
            session.latest_turn_state in TERMINAL - {"completed"}
            and control["reviewed_turn_id"] != session.latest_turn_id
            or route is not None
            and route.state in {"failed", "cancelled", "outcome_unknown"}
        ) and not control["paused"]:
            return records, changes, control
        return records, changes, None

    def _reconcile_facts(self, store, facts):
        _, changes, pause = self._reconciliation(facts)
        if not changes and pause is None:
            return facts
        replacements = {item.input_id: store.advance(item, **change) for item, change in changes}
        inputs = tuple(replacements.get(item.input_id, item) for item in facts.inputs)
        control = (
            facts.control
            if pause is None
            else PersonalQueueControl(
                **store.set_control(
                    facts.session.conversation_id, expected_revision=pause["revision"], paused=True
                )
            )
        )
        # These writes change inputs/control only. Turn and ownership facts stay
        # inside this writer; each returned replacement is its canonical receipt.
        return replace(
            facts,
            inputs=tuple(item for item in inputs if item.state in ACTIVE_INPUT_STATES),
            control=control,
        )

    def routing_receipts(self, store, items, *, content):
        pending = tuple(item for item in items if item.state == "dispatching")
        commands = PendingInputs._commands_for(self, pending, store=store, content=content)
        routing = tuple(
            item
            for item, command in zip(pending, commands, strict=True)
            if command["family"] == "routing"
        )
        if not routing:
            return ()
        digests = tuple(
            "sha256:"
            + hashlib.sha256(canonical_json_bytes("pending-input-" + item.input_id)).hexdigest()
            for item in routing
        )
        read = getattr(type(store), "routes_by_requests", None)
        routes = (
            read(store, digests)
            if read is not None
            else tuple(store.route_by_request(digest) for digest in digests)
        )
        return tuple(zip(routing, routes, strict=True))

    def _settle_routing_inputs(self, store, items, *, content, control=None):
        replacements = {}
        for item, route in self.routing_receipts(store, items, content=content):
            if route is None:
                continue
            if route.state == "submitted":
                replacements[item.input_id] = store.advance(
                    item, state="running", turn_id=route.turn_id
                )
            elif route.state in {"failed", "cancelled", "outcome_unknown"}:
                replacements[item.input_id] = store.advance(
                    item,
                    state="held",
                    reason=self.routing_hold_reason(route.state, route.reason_code),
                )
                if control is None:
                    control = PersonalQueueControl(**store.control(item.session_id))
                if not control.paused:
                    control = PersonalQueueControl(
                        **store.set_control(
                            item.session_id, expected_revision=control.revision, paused=True
                        )
                    )
        # No turn or route is changed here. Every replacement is the ordinary
        # store writer's checked canonical receipt, retained only in this writer.
        return tuple(replacements.get(item.input_id, item) for item in items), control

    def settle_routing(self, session_id, *, store, content):
        """Return the same writer's complete handoff inventory after settlement."""
        items, _ = self._settle_routing_inputs(store, store.list(session_id), content=content)
        return items

    def claim(
        self,
        session_id,
        *,
        wait_for_locks=True,
        store=None,
        _return_command=False,
        content=None,
        _settle_routing=False,
        _terminal_offer=None,
    ):
        if store is None:
            private = PersonalConversationRead(
                session_id, queue="claim" if _return_command else "inventory"
            )
            with self.content_transaction(
                wait_for_locks=wait_for_locks, atomic=True, private_read=private
            ) as (context, current):
                return self.claim(
                    session_id,
                    store=current,
                    _return_command=_return_command,
                    content=context.session.structured_content,
                    _settle_routing=_settle_routing,
                    _terminal_offer=_terminal_offer,
                )
        # A routing settlement may already own this principal-bound writer.
        # The store enforces its scope; no claim escapes before its owner commits.
        snapshot = getattr(type(store), "snapshot_for_claim", None) if _return_command else None
        facts = (
            store.snapshot_facts(session_id) if snapshot is None else snapshot(store, session_id)
        )
        if _terminal_offer is not None and len(facts.inputs) == 1 and facts.latest_route is None:
            item = facts.inputs[0]
            turn = dict(facts.turns).get(item.turn_id)
            if (
                item.mode == "queue"
                and item.state == "running"
                and item.session_id == session_id
                and (item.input_id, item.revision, item.turn_id) == _terminal_offer
                and facts.session.active_turn_id is None
                and facts.session.latest_turn_id == item.turn_id
                and turn is not None
                and turn.turn_id == item.turn_id
                and turn.state == "completed"
            ):
                # The independently admitted writer owns the whole inventory.
                # Its only action is settlement of this exact acknowledged input.
                expected = item.advance(state="completed", reason=None)
                if store.advance(item, state="completed", reason=None) != expected:
                    raise PendingInputConflict(
                        "Completed input receipt differs from its linked turn."
                    )
                return None
        if _settle_routing:
            items, control = self._settle_routing_inputs(
                store, facts.inputs, content=content, control=facts.control
            )
            turns = dict(facts.turns)
            for item in items:
                if item.turn_id is not None and item.turn_id not in turns:
                    turns[item.turn_id] = store.get_turn(item.turn_id)
            facts = replace(facts, inputs=items, control=control, turns=tuple(turns.items()))
        facts = self._reconcile_facts(store, facts)
        session, items = facts.session, facts.inputs
        if (
            session.active_turn_id
            or facts.control.paused
            or any(r.state in {"dispatching", "running"} for r in items)
        ):
            return None
        item = next((r for r in items if r.mode == "queue" and r.state == "pending"), None)
        if item is None or store.active_route(session_id):
            return None
        # Capture the checked immutable intent in the same pre-write cut. The
        # transition changes only state/revision, and its canonical readback
        # remains mandatory. Its owner publishes neither value until commit and
        # cleanup acknowledge; the accepting owner freshly admits the command.
        command = self.command(item, store=store, content=content) if _return_command else None
        claimed = store.advance(item, state="dispatching")
        return (claimed, command) if _return_command else claimed

    def claim_work_available(self, session_id, *, store):
        """Read-only scheduling hint; a later writer still reconciles and claims.

        Active or paused conversations need no writer until a relevant fact
        changes. Reconciliation and pause transitions themselves count as work.
        """
        facts = store.snapshot_facts(session_id)
        items, changes, pause = self._reconciliation(facts)
        if changes or pause is not None:
            return True
        if (
            facts.session.active_turn_id
            or facts.control.paused
            or any(item.state in {"dispatching", "running"} for item in items)
        ):
            return False
        return (
            any(item.mode == "queue" and item.state == "pending" for item in items)
            and store.active_route(session_id) is None
        )

    def hold(self, item, reason):
        with self.transaction() as store:
            current = store.get(item.input_id)
            if current is not None and current.state == "dispatching":
                store.advance(current, state="held", reason=reason)
                control = store.control(item.session_id)
                if not control["paused"]:
                    store.set_control(
                        item.session_id, expected_revision=control["revision"], paused=True
                    )

    def acknowledge(self, item, turn_id):
        with self.transaction() as store:
            current = store.get(item.input_id)
            if current is None or current.session_id != item.session_id:
                return False
            if current == item and current.state == "dispatching":
                current = store.advance(current, state="running", turn_id=turn_id)
            return current.turn_id == turn_id and current.state in ({"running"} | TERMINAL)

    def sessions(self, *, wait_for_locks=True):
        # Inventory's managed-origin validation requires the current writer.
        # Do it once; a preliminary inventory read duplicates the same facts.
        # The later claim still revalidates before accepting any work.
        with self.transaction(wait_for_locks=wait_for_locks) as store:
            return store.sessions()

    def poll_sessions(self):
        """Local worker hint only; positive work uses the full current authority path."""
        if self._closed:
            raise PendingInputConflict("Pending input service is closed.")
        if self.execution.provider.pending_input_work_available() is False:
            return ()
        return self.sessions(wait_for_locks=False)

    def recover(self):
        # An unacknowledged handoff is not permission to execute again.
        # Complete the canonical inventory once under readonly custody. Its
        # acknowledged cleanup can publish the immutable inventory prefix;
        # recovery actions still acquire their own current writer below.
        try:
            with self.transaction(readonly=True) as store:
                sessions = store.sessions()
        except Exception:
            # Managed origin classification and substituted readers may need
            # their ordinary writer. No read result grants recovery authority.
            sessions = self.sessions()
        for session_id in sessions:
            with self.transaction() as store:
                items = store.list(session_id)
                control = store.control(session_id)
                if (
                    any(item.state == "pending" and item.mode == "queue" for item in items)
                    and not control["paused"]
                ):
                    store.set_control(
                        session_id, expected_revision=control["revision"], paused=True
                    )
            for item in items:
                if item.state == "dispatching":
                    with self.transaction() as store:
                        digest = (
                            "sha256:"
                            + hashlib.sha256(
                                canonical_json_bytes("pending-input-" + item.input_id)
                            ).hexdigest()
                        )
                        route = store.route_by_request(digest)
                    if route is not None and route.turn_id is not None:
                        self.acknowledge(item, route.turn_id)
                    else:
                        self.hold(item, "handoff_interrupted")

    def model_updates(self, *, run_id, invocation_id):
        with self.content_transaction() as (context, store):
            return self.model_updates_in_current_transaction(
                store=store,
                content=context.session.structured_content,
                run_id=run_id,
                invocation_id=invocation_id,
            )

    def model_updates_in_current_transaction(self, *, store, content, run_id, invocation_id):
        """Use the exact principal- and scope-bound pending-input participant."""
        turn = store.turn_for_run(run_id)
        if turn is None or turn.state != "running" or turn.execution_profile not in STEER_PROFILES:
            return ()
        items = [
            r
            for r in store.list(turn.conversation_id)
            if r.mode == "steer"
            and r.target_turn_id == turn.turn_id
            and r.state in {"pending", "applied"}
        ]
        texts = tuple(
            "User update submitted during this job:\n"
            + self.command(r, store=store, content=content)["submission"]["text"]
            for r in items
        )
        for item in items:
            if item.state == "pending":
                store.advance(item, state="applied", turn_id=turn.turn_id)
        if items:
            store.record_model_context(
                turn_id=turn.turn_id,
                run_id=run_id,
                invocation_id=invocation_id,
                input_ids=tuple(r.input_id for r in items),
            )
        return texts


_COMMAND_READER = PendingInputs.command
