"""Canonical route, admission and no-retry delivery transitions (ADR-170).

This service supplies no provider invoker. Host composition must additionally
prove registered capability policy and live Profile authority before effects.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID, uuid5

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.channel_transport import (
    ChannelIncomingText,
    require_channel_message,
)
from branespace.kernel.domain.governance.remote_channels import (
    CHANNEL_CONTROL_EVENT_TYPE,
    CHANNEL_EVENT_SOURCE,
    CHANNEL_EVENT_TYPE,
    CHANNEL_LOCAL_ACTOR,
    CHANNEL_ROUTE_STATES,
    REMOTE_CHANNEL_COMMAND_ORIGIN,
    ChannelDelivery,
    ChannelDispatchIntent,
    ChannelRoute,
    ChannelRouteConfiguration,
    RemoteActionBinding,
    RemoteChannelUnavailable,
    RemoteRouteBinding,
    parse_remote_input,
    require_identity,
    text_commitment,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.governance.remote_channels import RemoteChannelRecords
from branespace.kernel.ports.substrate.branes import BraneStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.relations import RelationStore
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)

_NAMESPACE = UUID("d1b77a3c-240c-408d-bfa2-e1efcc007acf")
_ENVELOPE = {"schema_version", "record_id", "kind", "revision", "value"}


def _key(kind, *parts):
    return str(uuid5(_NAMESPACE, kind + ":" + canonical_json_bytes(list(parts)).decode("utf-8")))


def _record(event: Event, *, record_id: str, kind: str) -> dict:
    if (
        type(event) is not Event
        or event.event_type != CHANNEL_EVENT_TYPE
        or event.source != CHANNEL_EVENT_SOURCE
        or set(event.payload) != _ENVELOPE
        or type(event.payload["schema_version"]) is not int
        or event.payload["schema_version"] != 1
        or event.payload["record_id"] != record_id
        or event.payload["kind"] != kind
        or type(event.payload["revision"]) is not int
        or event.payload["revision"] < 1
        or not isinstance(event.payload["value"], Mapping)
    ):
        raise RemoteChannelUnavailable("channel_record_unavailable")
    return event.payload["value"]


def _route(event):
    value = _record(event, record_id=event.payload.get("record_id"), kind="route")
    try:
        if set(value) != {"configuration", "state"}:
            raise ValueError
        configuration = ChannelRouteConfiguration(**value["configuration"])
        if configuration.route_id != event.payload["record_id"]:
            raise ValueError
        return ChannelRoute(configuration, event.payload["revision"], value["state"], event.id)
    except TypeError, ValueError, KeyError:
        raise RemoteChannelUnavailable("channel_route_unavailable") from None


def _delivery(event):
    value = _record(event, record_id=event.payload.get("record_id"), kind="delivery")
    try:
        delivery = ChannelDelivery(**value, event_id=event.id)
        if delivery.delivery_id != event.payload["record_id"]:
            raise ValueError
        return delivery
    except TypeError, ValueError, KeyError:
        raise RemoteChannelUnavailable("channel_delivery_unavailable") from None


@dataclass
class RemoteChannelAuthority:
    records: RemoteChannelRecords
    events: EventAppender
    branes: BraneStore
    relations: RelationStore
    transactions: ScopedTransactionManager

    def create_route(
        self,
        configuration: ChannelRouteConfiguration,
        *,
        actor_id: str,
        scope: TransactionScope,
    ) -> ChannelRoute:
        self.transactions.require_active(scope)
        self._local(actor_id)
        if type(configuration) is not ChannelRouteConfiguration:
            raise ValueError("invalid_channel_configuration")
        current = self.records.latest(configuration.route_id)
        if current is not None:
            route = _route(current)
            if route.configuration != configuration:
                raise RemoteChannelUnavailable("channel_pairing_conflict")
            return route
        # Pairing must name existing canonical objects. The application owner
        # separately ensures the session is fresh and the Profile current.
        if self.branes.get_brane(configuration.session_id) is None:
            raise RemoteChannelUnavailable("channel_pairing_target_unavailable")
        profile = self.records.profile_event(
            configuration.profile_id, configuration.profile_revision
        )
        if profile is None:
            raise RemoteChannelUnavailable("channel_pairing_profile_unavailable")
        event = self._append(
            configuration.route_id,
            "route",
            1,
            {"configuration": configuration.payload(), "state": "inactive"},
            actor_id,
        )
        self._brane(configuration.route_id, "channel.route", event)
        self._link(configuration.route_id, configuration.session_id, "conversation", event)
        self._link(
            configuration.route_id,
            profile.id,
            "profile",
            event,
            target_type=RelationTargetType.EVENT,
        )
        return _route(event)

    def route(self, route_id: str) -> ChannelRoute:
        require_identity(route_id)
        event = self.records.latest(route_id)
        if event is None:
            raise RemoteChannelUnavailable("channel_route_unavailable")
        return _route(event)

    def routes(self, *, limit=50, before=None) -> tuple[ChannelRoute, ...]:
        return tuple(
            _route(event) for event in self.records.route_events(limit=limit, before=before)
        )

    def transition_route(
        self,
        route_id: str,
        *,
        expected_revision: int,
        state: str,
        actor_id: str,
        scope: TransactionScope,
    ) -> ChannelRoute:
        self.transactions.require_active(scope)
        self._local(actor_id)
        route = self.route(route_id)
        if (
            type(expected_revision) is not int
            or route.revision != expected_revision
            or type(state) is not str
            or state not in CHANNEL_ROUTE_STATES
            or route.state == "revoked"
            or state == "inactive"
        ):
            raise RemoteChannelUnavailable("channel_transition_conflict")
        if state == route.state:
            return route
        if state == "enabled" and not (
            route.configuration.allow_submit and route.configuration.allow_reply
        ):
            raise RemoteChannelUnavailable("channel_authorization_required")
        if state == "enabled":
            config = route.configuration
            other = self.records.enabled_destination(
                config.plugin_id, config.account_id, config.chat_id
            )
            if other is not None and other.payload["record_id"] != route_id:
                raise RemoteChannelUnavailable("channel_destination_already_paired")
            if self.records.profile_event(config.profile_id, config.profile_revision) is None:
                raise RemoteChannelUnavailable("channel_pairing_profile_unavailable")
        return _route(
            self._append(
                route_id,
                "route",
                route.revision + 1,
                {"configuration": route.configuration.payload(), "state": state},
                actor_id,
            )
        )

    def require_active(self, route_id: str, revision: int) -> ChannelRoute:
        route = self.route(route_id)
        if type(revision) is not int or route.revision != revision or route.state != "enabled":
            raise RemoteChannelUnavailable("channel_route_not_current")
        config = route.configuration
        if self.records.profile_event(config.profile_id, config.profile_revision) is None:
            raise RemoteChannelUnavailable("channel_pairing_profile_unavailable")
        return route

    def replace_session(self, binding, *, session_id, message_id, scope):
        """Revision-fenced /new only; the original session owner creates its fresh target."""
        from dataclasses import replace

        self.transactions.require_active(scope)
        route = self.require_active(binding.route_id, binding.revision)
        receipt = self.admission(binding.route_id, message_id)
        event = None if receipt is None else self.records.event(receipt["result_event_id"])
        if (
            route.configuration.binding(
                revision=route.revision, host_generation=binding.host_generation
            )
            != binding
            or event is None
            or event.event_type != CHANNEL_CONTROL_EVENT_TYPE
            or event.actor_id != binding.actor_id
            or event.payload.get("kind") != "new"
            or event.payload.get("conversation_id") != binding.session_id
            or receipt["route_revision"] != binding.revision
            or receipt["host_generation"] != binding.host_generation
            or session_id == binding.session_id
            or self.branes.get_brane(session_id) is None
        ):
            raise RemoteChannelUnavailable("channel_new_conversation_unavailable")
        configuration = replace(route.configuration, session_id=session_id)
        recorded = self._append(
            binding.route_id,
            "route",
            route.revision + 1,
            {"configuration": configuration.payload(), "state": route.state},
            binding.actor_id,
        )
        self._link(binding.route_id, session_id, "conversation", recorded)
        return _route(recorded)

    def pause_failed_route(self, route_id, *, expected_revision, scope):
        """Host failure may reduce authority; it can never enable or re-pair."""
        self.transactions.require_active(scope)
        route = self.route(route_id)
        if route.revision != expected_revision or route.state != "enabled":
            return route
        return _route(
            self._append(
                route_id,
                "route",
                route.revision + 1,
                {"configuration": route.configuration.payload(), "state": "paused"},
                CHANNEL_EVENT_SOURCE,
            )
        )

    def admission(self, route_id: str, message_id: str):
        """Use inside the acceptance transaction before creating another turn."""
        require_identity(route_id)
        require_identity(message_id)
        key = _key("admission", route_id, message_id)
        event = self.records.latest(key)
        if event is None:
            return None
        value = _record(event, record_id=key, kind="admission")
        if (
            set(value)
            != {
                "route_id",
                "route_revision",
                "host_generation",
                "message_created_at",
                "message_commitment",
                "result_event_id",
            }
            or value["route_id"] != route_id
        ):
            raise RemoteChannelUnavailable("channel_admission_unavailable")
        if self.records.event(value["result_event_id"]) is None:
            raise RemoteChannelUnavailable("channel_admission_result_unavailable")
        return value

    def record_admission(
        self,
        binding: RemoteRouteBinding,
        message: ChannelIncomingText,
        *,
        not_before,
        now,
        result_event_id: str,
        scope: TransactionScope,
    ) -> str:
        """Commit with the original session/control event on the same connection."""
        self.transactions.require_active(scope)
        if type(binding) is not RemoteRouteBinding:
            raise RemoteChannelUnavailable("channel_admission_binding_unavailable")
        route_id = binding.route_id
        route = self.require_active(route_id, binding.revision)
        if (
            route.configuration.binding(
                revision=route.revision, host_generation=binding.host_generation
            )
            != binding
        ):
            raise RemoteChannelUnavailable("channel_admission_binding_unavailable")
        require_channel_message(
            message,
            binding,
            direction=route.configuration.direction,
            not_before=not_before,
            now=now,
        )
        require_identity(result_event_id)
        message_id = message.external_id
        commitment = text_commitment(message.text)
        previous = self.admission(route_id, message_id)
        if previous is not None:
            if (
                previous["message_commitment"] != commitment
                or previous["result_event_id"] != result_event_id
                or previous["route_revision"] != binding.revision
                or previous["host_generation"] != binding.host_generation
                or previous["message_created_at"] != message.created_at
            ):
                raise RemoteChannelUnavailable("channel_admission_conflict")
            return result_event_id
        original = self.records.event(result_event_id)
        if (
            original is None
            or not route.configuration.allow_submit
            or original.actor_id != binding.actor_id
            or original.payload.get("conversation_id") != binding.session_id
            or original.payload.get("command_origin") != REMOTE_CHANNEL_COMMAND_ORIGIN
        ):
            raise RemoteChannelUnavailable("channel_admission_target_unavailable")
        # Source-specific session/approval owners remain responsible for the
        # exact event's semantics. Channel admission never fabricates their facts.
        key = _key("admission", route_id, message_id)
        event = self._append(
            key,
            "admission",
            1,
            {
                "route_id": route_id,
                "route_revision": binding.revision,
                "host_generation": binding.host_generation,
                "message_created_at": message.created_at,
                "message_commitment": commitment,
                "result_event_id": result_event_id,
            },
            self._actor(route_id),
        )
        self._brane(key, "channel.admission", event)
        self._link(key, route_id, "route", event)
        self._link(key, result_event_id, "result", event, target_type=RelationTargetType.EVENT)
        return result_event_id

    def record_control(self, binding, message, *, action, not_before, now, scope, rejection=None):
        """Commit an exact control receipt with admission, never an action approval.

        Status/cancel/new owners call this inside their own transition transaction.
        An approval owner separately consumes this receipt in its original CAS.
        """
        self.transactions.require_active(scope)
        control = parse_remote_input(message.text)
        if (
            (control.kind == "message" and rejection not in ("busy", "unavailable"))
            or (control.kind != "message" and rejection is not None)
            or (
                control.kind in ("approve", "deny")
                and (type(action) is not RemoteActionBinding or action.route != binding)
            )
            or (control.kind not in ("approve", "deny") and action is not None)
        ):
            raise RemoteChannelUnavailable("channel_control_unavailable")
        value = {
            "schema_version": 1,
            "conversation_id": binding.session_id,
            "command_origin": REMOTE_CHANNEL_COMMAND_ORIGIN,
            "route_id": binding.route_id,
            "route_revision": binding.revision,
            "host_generation": binding.host_generation,
            "kind": control.kind,
            "message_commitment": text_commitment(message.text),
            "action": None if action is None else self._action_value(action),
        }
        if rejection is not None:
            value["rejection"] = rejection
        previous = self.admission(binding.route_id, message.external_id)
        if previous is not None:
            event = self.records.event(previous["result_event_id"])
            if event.payload != value or event.event_type != CHANNEL_CONTROL_EVENT_TYPE:
                raise RemoteChannelUnavailable("channel_control_conflict")
        else:
            event = self.events.append(
                event_type=CHANNEL_CONTROL_EVENT_TYPE,
                source=CHANNEL_EVENT_SOURCE,
                actor_id=binding.actor_id,
                payload=value,
            )
            key = _key("control", binding.route_id, message.external_id)
            self._brane(key, "channel.control", event)
            self._link(key, binding.route_id, "route", event)
        self.record_admission(
            binding,
            message,
            not_before=not_before,
            now=now,
            result_event_id=event.id,
            scope=scope,
        )
        return event, previous is None

    def require_control_decision(
        self,
        action,
        *,
        message_id,
        decision,
        message_commitment,
        scope,
    ) -> str:
        """Recheck a received decision in the original action's active transaction."""
        self.transactions.require_active(scope)
        if type(action) is not RemoteActionBinding or decision not in ("approve", "deny"):
            raise RemoteChannelUnavailable("channel_decision_unavailable")
        binding = action.route
        route = self.require_active(binding.route_id, binding.revision)
        if (
            not route.configuration.allow_review
            or route.configuration.binding(
                revision=route.revision,
                host_generation=binding.host_generation,
            )
            != binding
        ):
            raise RemoteChannelUnavailable("channel_decision_unavailable")
        admission = self.admission(binding.route_id, message_id)
        if admission is None:
            raise RemoteChannelUnavailable("channel_decision_unavailable")
        event = self.records.event(admission["result_event_id"])
        expected = {
            "schema_version": 1,
            "conversation_id": binding.session_id,
            "command_origin": REMOTE_CHANNEL_COMMAND_ORIGIN,
            "route_id": binding.route_id,
            "route_revision": binding.revision,
            "host_generation": binding.host_generation,
            "kind": decision,
            "message_commitment": message_commitment,
            "action": self._action_value(action),
        }
        if (
            event.event_type != CHANNEL_CONTROL_EVENT_TYPE
            or event.source != CHANNEL_EVENT_SOURCE
            or event.actor_id != binding.actor_id
            or event.payload != expected
            or admission["message_commitment"] != message_commitment
            or admission["route_revision"] != binding.revision
            or admission["host_generation"] != binding.host_generation
        ):
            raise RemoteChannelUnavailable("channel_decision_unavailable")
        return text_commitment(
            canonical_json_bytes(
                {
                    "schema_id": "channel.control_decision.v1",
                    "event_id": event.id,
                    "receipt": expected,
                }
            ).decode("utf-8")
        )

    @staticmethod
    def _action_value(action):
        return {
            "turn_id": action.turn_id,
            "run_id": action.run_id,
            "operation_id": action.operation_id,
            "review_commitment": action.review_commitment,
            "route": action.route.approval_context(action.turn_id),
        }

    def record_review(self, action, *, source_event_id, scope):
        """Commit a content-free review binding before disclosing the exact host rendering."""
        self.transactions.require_active(scope)
        if type(action) is not RemoteActionBinding:
            raise RemoteChannelUnavailable("channel_review_unavailable")
        route = self.require_active(action.route.route_id, action.route.revision)
        source = self.records.event(source_event_id)
        if (
            not route.configuration.allow_review
            or route.configuration.binding(
                revision=route.revision, host_generation=action.route.host_generation
            )
            != action.route
            or source is None
            or source.actor_id != action.route.actor_id
            or source.payload.get("conversation_id") != action.route.session_id
            or source.payload.get("turn_id") != action.turn_id
        ):
            raise RemoteChannelUnavailable("channel_review_unavailable")
        key = _key("review", action.route.route_id, action.run_id, action.operation_id)
        value = {"action_binding": self._action_value(action), "source_event_id": source_event_id}
        previous = self.records.latest(key)
        if previous is not None:
            if previous.payload["value"] != value:
                raise RemoteChannelUnavailable("channel_review_conflict")
            return previous
        event = self._append(key, "review", 1, value, action.route.actor_id)
        self._brane(key, "channel.review", event)
        self._link(key, action.route.route_id, "route", event)
        self._link(key, source_event_id, "source", event, target_type=RelationTargetType.EVENT)
        return event

    def begin_delivery(
        self,
        route_id: str,
        *,
        expected_revision: int,
        source_event_id: str,
        purpose: str,
        chunk: int,
        content: str,
        scope: TransactionScope,
    ) -> ChannelDispatchIntent:
        """Only a fresh intent returned from an acknowledged commit may dispatch."""
        self.transactions.require_active(scope)
        route = self.require_active(route_id, expected_revision)
        require_identity(source_event_id)
        if (
            purpose not in ("answer", "approval", "status")
            or type(chunk) is not int
            or not 0 <= chunk < 64
            or type(content) is not str
            or not content
            or len(content.encode("utf-8")) > 16_384
        ):
            raise ValueError("invalid_channel_delivery")
        authorized = (
            route.configuration.allow_review
            if purpose == "approval"
            else route.configuration.allow_reply
        )
        if not authorized or self.records.event(source_event_id) is None:
            raise RemoteChannelUnavailable("channel_disclosure_unavailable")
        key = _key("delivery", route_id, source_event_id, purpose, chunk)
        current = self.records.latest(key)
        if current is not None:
            delivery = _delivery(current)
            if delivery.content_commitment != text_commitment(content):
                raise RemoteChannelUnavailable("channel_delivery_conflict")
            return ChannelDispatchIntent(delivery, fresh=False)
        if chunk:
            previous = self.records.latest(
                _key("delivery", route_id, source_event_id, purpose, chunk - 1)
            )
            if previous is None or _delivery(previous).state != "accepted":
                raise RemoteChannelUnavailable("channel_previous_chunk_not_accepted")
        value = {
            "delivery_id": key,
            "route_id": route_id,
            "route_revision": route.revision,
            "source_event_id": source_event_id,
            "content_commitment": text_commitment(content),
            "purpose": purpose,
            "chunk": chunk,
            "state": "dispatching",
        }
        event = self._append(key, "delivery", 1, value, self._actor(route_id))
        self._brane(key, "channel.delivery", event)
        self._link(key, route_id, "route", event)
        self._link(key, source_event_id, "source", event, target_type=RelationTargetType.EVENT)
        return ChannelDispatchIntent(_delivery(event), fresh=True)

    def finish_delivery(
        self,
        delivery_id: str,
        *,
        state: str,
        scope: TransactionScope,
    ) -> ChannelDelivery:
        self.transactions.require_active(scope)
        if state not in ("accepted", "outcome_unknown"):
            raise ValueError("invalid_channel_delivery_outcome")
        current = self.records.latest(delivery_id)
        if current is None:
            raise RemoteChannelUnavailable("channel_delivery_unavailable")
        delivery = _delivery(current)
        if delivery.state != "dispatching":
            if delivery.state != state:
                raise RemoteChannelUnavailable("channel_delivery_outcome_conflict")
            return delivery
        value = dict(current.payload["value"])
        value["state"] = state
        # Record even after route revocation: an already dispatched send still
        # has an independent outcome, never evidence to reactivate the route.
        return _delivery(
            self._append(
                delivery_id,
                "delivery",
                current.payload["revision"] + 1,
                value,
                self._actor(delivery.route_id),
            )
        )

    def _append(self, record_id, kind, revision, value, actor_id):
        return self.events.append(
            event_type=CHANNEL_EVENT_TYPE,
            source=CHANNEL_EVENT_SOURCE,
            actor_id=actor_id,
            payload={
                "schema_version": 1,
                "record_id": record_id,
                "kind": kind,
                "revision": revision,
                "value": value,
            },
        )

    def _brane(self, brane_id, brane_type, event):
        self.branes.create_brane(brane_id=brane_id, brane_type=brane_type, source_event_id=event.id)

    def _link(self, owner, target, role, event, *, target_type=RelationTargetType.BRANE):
        self.relations.create_relation(
            relation_id=_key("relation", owner, target, role),
            relation_type="channel." + role,
            source_event_id=event.id,
            participants=(
                RelationParticipant("channel_record", RelationTargetType.BRANE, owner, 1),
                RelationParticipant(role, target_type, target, 2),
            ),
        )

    @staticmethod
    def _actor(route_id):
        return "remote.channel:" + text_commitment(route_id)[7:]

    @staticmethod
    def _local(actor_id):
        if type(actor_id) is not str or actor_id != CHANNEL_LOCAL_ACTOR:
            raise RemoteChannelUnavailable("channel_local_operator_required")
