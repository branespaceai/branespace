"""Transport-neutral composition of durable operator intent and existing turn owners."""

import hashlib
import json
from contextlib import closing, contextmanager
from uuid import UUID

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.pending_inputs.store import SQLitePendingInputStore
from branespace.data_layer.sqlite.agents.routing.attempts import SQLiteRoutingAttemptStore
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_SOURCE,
    MAX_PENDING_INPUTS,
    MAX_STEERING_BYTES,
    PendingInput,
    PendingInputConflict,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)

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


class PendingInputs:
    def __init__(self, home):
        self.home = home
        self.objects = LocalObjectStore(root=home / "objects")

    @contextmanager
    def transaction(self):
        with (
            closing(connect_database(database_path(self.home))) as db,
            SQLiteUnitOfWork(db).transaction(),
        ):
            yield SQLitePendingInputStore(db)

    def command(self, record):
        raw = self.objects.get_bounded(ObjectId(record.command_object_id), max_bytes=2_000_000)
        if raw is None:
            raise PendingInputConflict("Pending input content is unavailable.")
        return json.loads(raw)

    def _object(self, command):
        raw = canonical_json_bytes(command)
        if len(raw) > 2_000_000:
            raise PendingInputConflict("Pending input exceeds its size limit.")
        return self.objects.put(raw).object_id.value

    def snapshot(self, session_id):
        with self.transaction() as store:
            session = store.latest_turn(session_id)
            records = self._reconcile(store, session)
            active = (
                None
                if session.active_turn_id is None
                else SQLiteAgentSessionTurnStore(store.db).get(session.active_turn_id)
            )
            return dict(
                control=store.control(session_id),
                steering_turn_id=(
                    active.turn_id
                    if active
                    and active.state == "running"
                    and active.execution_profile in STEER_PROFILES
                    else None
                ),
                items=[
                    dict(**record.payload(), command=self.command(record)["submission"])
                    for record in records
                ],
            )

    def enqueue(self, *, session_id, input_id, mode, command, target_turn_id=None):
        if str(UUID(input_id)) != input_id or mode not in {"queue", "steer"}:
            raise PendingInputConflict("Invalid pending input identity or mode.")
        submission = command["submission"]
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
        with self.transaction() as store:
            session = store.latest_turn(session_id)
            previous = store.get(input_id)
            if previous is not None:
                if previous.session_id != session_id or previous.request_digest != digest:
                    raise PendingInputConflict("This request identity was already used.")
                return previous
            records = self._reconcile(store, session)
            if len(records) >= MAX_PENDING_INPUTS:
                raise PendingInputConflict("The queue is full (16 inputs).")
            if mode == "steer":
                self._require_steering(store, session, target_turn_id, command)
            elif target_turn_id is not None:
                raise PendingInputConflict("A queued prompt cannot target a running turn.")
            return store.put(
                PendingInput(
                    input_id=input_id,
                    session_id=session_id,
                    mode=mode,
                    revision=1,
                    state="pending",
                    position=max((r.position for r in records), default=0) + 1,
                    command_object_id=self._object(command),
                    request_digest=digest,
                    target_turn_id=target_turn_id,
                )
            )

    def _require_steering(self, store, session, target_turn_id, command):
        turn = (
            None
            if target_turn_id is None
            else SQLiteAgentSessionTurnStore(store.db).get(target_turn_id)
        )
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
        with self.transaction() as store:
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
                command = self.command(item)
                if item.mode == "steer":
                    command["submission"]["text"] = text
                else:
                    command["submission"]["goal"] = [{"type": "text", "text": text}]
                return store.advance(item, command_object_id=self._object(command))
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
        with self.transaction() as store:
            session = store.latest_turn(session_id)
            if not paused and presenter_surface is not None:
                for item in store.list(session_id):
                    if item.mode != "queue" or item.state != "pending":
                        continue
                    command = self.command(item)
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
                        store.advance(item, command_object_id=self._object(command))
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

    def _reconcile(self, store, session):
        records = store.list(session.conversation_id)
        turns = SQLiteAgentSessionTurnStore(store.db)
        for item in records:
            target = item.turn_id if item.mode == "queue" else item.target_turn_id
            turn = None if target is None else turns.get(target)
            if turn is not None and turn.state in TERMINAL:
                if item.state in {"running", "applied"}:
                    store.advance(
                        item,
                        state="completed" if turn.state == "completed" else "held",
                        reason=None if turn.state == "completed" else "turn_" + turn.state,
                    )
                elif item.mode == "steer" and item.state == "pending":
                    store.advance(item, state="held", reason="update_not_delivered")
        control = store.control(session.conversation_id)
        route = store.routing_since_control(session.conversation_id)
        if (
            (
                session.latest_turn_state in TERMINAL - {"completed"}
                and control["reviewed_turn_id"] != session.latest_turn_id
                or route is not None and route.state in {"failed", "cancelled", "outcome_unknown"}
            )
            and not control["paused"]
        ):
            store.set_control(
                session.conversation_id, expected_revision=control["revision"], paused=True
            )
        return store.list(session.conversation_id)

    def claim(self, session_id):
        with self.transaction() as store:
            session = store.latest_turn(session_id)
            items = self._reconcile(store, session)
            if (
                session.active_turn_id
                or store.control(session_id)["paused"]
                or SQLiteRoutingAttemptStore(store.db).active_for_conversation(session_id)
                or any(r.state in {"dispatching", "running"} for r in items)
            ):
                return None
            item = next((r for r in items if r.mode == "queue" and r.state == "pending"), None)
            return None if item is None else store.advance(item, state="dispatching")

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
            if current.state == "dispatching":
                store.advance(current, state="running", turn_id=turn_id)

    def sessions(self):
        with self.transaction() as store:
            return store.sessions()

    def recover(self):
        # An unacknowledged handoff is not permission to execute again.
        for session_id in self.sessions():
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
                        route = SQLiteRoutingAttemptStore(store.db).by_request(digest)
                    if route is not None and route.turn_id is not None:
                        self.acknowledge(item, route.turn_id)
                    else:
                        self.hold(item, "handoff_interrupted")

    def model_updates(self, *, run_id, invocation_id):
        with self.transaction() as store:
            turn = store.turn_for_run(run_id)
            if (
                turn is None
                or turn.state != "running"
                or turn.execution_profile not in STEER_PROFILES
            ):
                return ()
            items = [
                r
                for r in store.list(turn.conversation_id)
                if r.mode == "steer"
                and r.target_turn_id == turn.turn_id
                and r.state in {"pending", "applied"}
            ]
            texts = tuple(
                "User update submitted during this job:\n" + self.command(r)["submission"]["text"]
                for r in items
            )
            for item in items:
                if item.state == "pending":
                    store.advance(item, state="applied", turn_id=turn.turn_id)
            if items:
                store.events.append(
                    event_type="kernel.conversation_inputs.model_context.selected",
                    actor_id="local.node.operator",
                    source=INPUT_SOURCE,
                    payload=dict(
                        turn_id=turn.turn_id,
                        run_id=run_id,
                        invocation_id=invocation_id,
                        input_ids=[r.input_id for r in items],
                    ),
                )
            return texts
