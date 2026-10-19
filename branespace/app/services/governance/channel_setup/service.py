"""Trusted Shell setup for exact channel routes; providers retain native behavior."""

from collections.abc import Mapping
from pathlib import Path

from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _local_http_surface,
)
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileToolsChanged,
    FunctionToolProfileToolsExpired,
    FunctionToolProfileUnavailable,
)
from branespace.app.services.governance.permissions.commands import (
    _grant_permission_through_lifecycle,
)
from branespace.app.services.governance.remote_channels.commands import _ChannelRouteTransport
from branespace.app.services.governance.remote_channels.queries import (
    _channel_provider,
    _channel_records,
)
from branespace.app.services.governance.remote_channels.setup import (
    channel_provider_calls,
    inspect_channel_destinations,
    pair_channel,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.channel_contracts import (
    channel_settings,
    validate_channel_payload,
)
from branespace.kernel.domain.governance.channel_setup_contracts import (
    CHANNEL_SETUP_ACTION_CAPABILITY,
    CHANNEL_SETUP_INSPECT_CAPABILITY,
    CHANNEL_SETUP_RISKS,
)
from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_INSPECT_CAPABILITY,
    CHANNEL_RECEIVE_CAPABILITY,
    CHANNEL_SEND_CAPABILITY,
    CHANNEL_TRANSPORT_CAPABILITIES,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.remote_channels import (
    ChannelHostPolicy,
    RemoteChannelUnavailable,
    require_identity,
)
from branespace.kernel.services.commands import CommandPolicy

from . import journal
from .profile import catalog, derive_policy, prepared_grants
from .reviews import ChannelSetupConflict, ChannelSetupUnavailable, Reviews, value

_OPERATIONS = frozenset(
    (
        "inspect_native",
        "review_native_action",
        "review_inspect",
        "review_pair",
        "review_enable",
        "pause",
        "revoke",
        "review_test",
        "confirm",
    )
)
_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor("kernel.channel_setup." + name, ("local.http",)) for name in _OPERATIONS
    )
)
_TEST_TEXT = "[Branespace] Your channel is connected. Send a message to start a conversation."
_SELF_TEST_TEXT = (
    "[Branespace] Your channel is connected. Send !brane Hello to start a conversation."
)


def _exact(payload, keys):
    if not isinstance(payload, Mapping) or set(payload) != set(keys):
        raise ValueError("invalid_channel_setup_request")


def _item(label, item):
    return {"label": label, "value": str(item)}


def _pairing_profile_failure(error):
    if isinstance(error, FunctionToolProfileToolsExpired):
        message = (
            "The selected Agent's MCP tool check expired. Review pairing again to refresh "
            "tools using existing access. If it still fails, open System → Settings → "
            "Connections → Setup → Tools and choose Discover tools."
        )
    elif isinstance(error, FunctionToolProfileToolsChanged):
        message = (
            "The selected Agent's tool definitions changed. Review and save its tools in "
            "System → Settings → Profiles, then refresh this connection and review pairing again."
        )
    else:
        message = (
            "The selected Agent Profile is unavailable. Check its model, computer and tool "
            "connections in System → Settings → Profiles, then refresh this connection "
            "and review pairing again."
        )
    return {"status": "failed", "message": message}


class ChannelSetupService:
    def __init__(
        self,
        *,
        home,
        roots,
        mounted,
        supervisor,
        presenter_registry,
        shell_origin,
        storage_provider,
    ):
        self.home = resolve_home(Path(home))
        self.roots = tuple(Path(root).resolve() for root in roots)
        self.mounted, self.supervisor = mounted, supervisor
        self.storage_provider = storage_provider
        self.presenters, self.origin = presenter_registry, shell_origin
        self.reviews = Reviews()

    def _presenter(self, scope, presenter, origin):
        if scope != f"app_home:{self.home}" or origin != self.origin or self.presenters is None:
            raise ChannelSetupUnavailable("channel_setup_local_authority_required")
        require_identity(presenter)
        if (
            self.presenters.resolve_active_successor(
                presenter_session_id=presenter,
                shell_origin=self.origin,
                actor_id="local.node.operator",
                authority_scope=scope,
                host_generation_id=self.mounted.computer_resources.host_generation_id,
            )
            is None
        ):
            raise ChannelSetupUnavailable("channel_setup_presenter_unavailable")
        return True

    def _surface(self, presenter):
        return _local_http_surface(
            verified_authority_scope=f"app_home:{self.home}",
            shell_origin=self.origin,
            presenter_registry=self.presenters,
            presenter_session_id=presenter,
            computer_predicates=(),
        )

    def _calls(self, plugin_id):
        calls = channel_provider_calls(
            home=self.home, roots=self.roots, mounted=self.mounted, plugin_id=plugin_id
        )
        # Catalog eligibility is the complete exact Core contract set, not a plugin name.
        for capability in CHANNEL_TRANSPORT_CAPABILITIES:
            _channel_provider(calls.runtime, plugin_id, capability)
        return calls

    def catalog(self):
        try:
            runtime = self.mounted.loading_result_for_host(
                app_home=self.home, source_roots=self.roots
            )
            if runtime is None:
                raise ChannelSetupUnavailable("channel_setup_runtime_unavailable")
            candidates = runtime._published_activation_candidates or ()
            names = {item.plugin_id: item.manifest.name for item in candidates if item.manifest}
            modules = []
            for plugin_id in sorted(
                {
                    p.provider_plugin_id
                    for p in runtime.provider_contract_sidecars
                    if p.capability_name == CHANNEL_RECEIVE_CAPABILITY
                }
            ):
                try:
                    calls = self._calls(plugin_id)
                    provider = _channel_provider(
                        calls.runtime, plugin_id, CHANNEL_RECEIVE_CAPABILITY
                    )
                    for capability in CHANNEL_SETUP_RISKS:
                        _channel_provider(calls.runtime, plugin_id, capability)
                except Exception:
                    continue
                modules.append(
                    {
                        "plugin_id": plugin_id,
                        "title": names.get(plugin_id, plugin_id),
                        "provider_id": provider.provider_id,
                        "runtime_revision": provider.runtime_artifact_revision,
                        "manifest_digest": provider.activated_manifest_digest,
                    }
                )
            profiles, after = [], None
            with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
                session.require_coherent_read()
                for _ in range(2):
                    page = session.agent_profile_presets.list_records(
                        limit=min(100, 128 - len(profiles)),
                        after_preset_id=after,
                        include_deleted=False,
                        function_tools_only=True,
                    )
                    profiles.extend(
                        {
                            "profile_id": item.preset_id,
                            "revision": item.revision,
                            "title": item.document.display_name,
                        }
                        for item in page
                    )
                    if not page or len(profiles) >= 128:
                        break
                    after = page[-1].preset_id
            with _channel_records(self.storage_provider) as (authority, _):
                routes, before = [], None
                while True:
                    page = authority.routes(limit=100, before=before)
                    if not page:
                        break
                    routes.extend(route for route in page if route.state != "revoked")
                    event = authority.events.get_event(page[-1].source_event_id)
                    if event is None:
                        raise ChannelSetupUnavailable("channel_routes_unavailable")
                    before = event.sequence
                routes.sort(
                    key=lambda route: {"enabled": 0, "paused": 1, "inactive": 2}[route.state]
                )
                routes = routes[:256]
            return {
                "modules": modules,
                "profiles": profiles,
                "routes": [self._route_value(route) for route in routes],
            }
        except ChannelSetupUnavailable:
            raise
        except Exception:
            raise ChannelSetupUnavailable("channel_setup_catalog_unavailable") from None

    def command(
        self,
        *,
        operation,
        action_id,
        plugin_id=None,
        route_id=None,
        payload,
        authority_scope,
        presenter_session_id,
        request_origin,
    ):
        if operation not in _OPERATIONS:
            raise ValueError("invalid_channel_setup_operation")
        validate_idempotency_key(action_id)
        _POLICY.require_allowed(CommandRequest("kernel.channel_setup." + operation, "local.http"))
        self._presenter(authority_scope, presenter_session_id, request_origin)
        if not isinstance(payload, Mapping) or len(canonical_json_bytes(payload)) > 48 * 1024:
            raise ValueError("invalid_channel_setup_request")
        try:
            with self.mounted.open_operation_scope():
                if operation == "confirm":
                    _exact(payload, ("review_id",))
                    reservation = journal.reserve(
                        self.home,
                        storage_provider=self.storage_provider,
                        action_id=action_id,
                        operation=operation,
                        payload=dict(payload),
                    )
                    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                        return self._duplicate(reservation)
                    reviewed = self.reviews.take(payload["review_id"], presenter_session_id)
                    calls = self._calls(reviewed.plugin_id)
                    if self._runtime(calls) != reviewed.runtime_revision:
                        raise ChannelSetupConflict("channel_setup_runtime_changed")
                    result = self._confirm(
                        calls,
                        reviewed,
                        action_id,
                        presenter_session_id,
                        authority_scope,
                        request_origin,
                    )
                    if result["status"] != "outcome_unknown":
                        journal.finish(
                            self.home, reservation, storage_provider=self.storage_provider
                        )
                    return result
                if operation in ("pause", "revoke", "review_enable", "review_test"):
                    _exact(payload, ("expected_revision",))
                    route = self._route(route_id, payload["expected_revision"])
                    if plugin_id is not None and route.configuration.plugin_id != plugin_id:
                        raise ChannelSetupConflict("channel_setup_route_changed")
                    plugin_id = route.configuration.plugin_id
                calls = self._calls(plugin_id)
                if operation == "inspect_native":
                    _exact(payload, ())
                    return {
                        "status": "ok",
                        "message": "Host computer setup checked.",
                        "native": self._native(calls),
                    }
                if operation in ("pause", "revoke"):
                    reservation = journal.reserve(
                        self.home,
                        storage_provider=self.storage_provider,
                        action_id=action_id,
                        operation=operation,
                        payload={"route_id": route_id, **dict(payload)},
                    )
                    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                        return self._duplicate(reservation)
                    self._presenter(authority_scope, presenter_session_id, request_origin)
                    changed = self._transition(
                        route, "paused" if operation == "pause" else "revoked"
                    )
                    self.supervisor.stop_route(route_id)
                    journal.finish(self.home, reservation, storage_provider=self.storage_provider)
                    return {
                        "status": "ok",
                        "message": "Channel " + changed.state + ".",
                        "route": self._route_value(changed),
                    }
                return self._review(calls, operation, route_id, payload, presenter_session_id)
        except ChannelSetupUnavailable as exc:
            if str(exc) == "channel_profile_advertised_shell_unavailable":
                return {
                    "status": "failed",
                    "message": (
                        "The selected Agent needs an available computer resource with a declared shell. "
                        "Review the Agent Profile first."
                    ),
                }
            raise
        except ValueError:
            raise
        except Exception:
            raise ChannelSetupUnavailable("channel_setup_operation_unavailable") from None

    def _review(self, calls, operation, route_id, payload, presenter):
        facts, items = {}, []
        if operation == "review_native_action":
            _exact(payload, ("action_id", "settings_json"))
            native = self._native(calls)
            selected = [
                a for a in native["actions"] if a["id"] == payload["action_id"] and a["available"]
            ]
            if len(selected) != 1 or payload["settings_json"] != native["settings_json"]:
                raise ChannelSetupConflict("channel_native_setup_changed")
            title = selected[0]["title"]
            facts = {"action": selected[0], "settings_json": native["settings_json"]}
            items = [
                _item("Action", selected[0]["description"]),
                _item("Permission", "Perform this local native setup action once."),
            ]
        elif operation == "review_inspect":
            _exact(payload, ("settings_json", "direction"))
            channel_settings(payload["settings_json"])
            self._identified_settings(calls, payload["settings_json"])
            if payload["direction"] not in ("incoming", "self"):
                raise ValueError("invalid_channel_direction")
            title = "Read available conversations"
            items = [
                _item("Access", "Read direct conversation metadata; no message bodies."),
                _item("Direction", payload["direction"]),
            ]
        elif operation == "review_pair":
            _exact(
                payload,
                (
                    "destination",
                    "settings_json",
                    "profile_id",
                    "profile_revision",
                    "allow_submit",
                    "allow_reply",
                    "allow_review",
                ),
            )
            validate_channel_payload(
                CHANNEL_INSPECT_CAPABILITY,
                {"schema_version": 1, "destinations": [payload["destination"]]},
                response=True,
            )
            channel_settings(payload["settings_json"])
            self._identified_settings(calls, payload["settings_json"])
            if any(
                type(payload[key]) is not bool
                for key in ("allow_submit", "allow_reply", "allow_review")
            ):
                raise ValueError("invalid_channel_consent")
            if not payload["allow_submit"] or not payload["allow_reply"]:
                return {
                    "status": "failed",
                    "message": (
                        "Remote conversation requires permission to submit requests and send replies. "
                        "Approval details remain optional."
                    ),
                }
            self._destination(calls, payload, presenter)
            try:
                with catalog(calls) as remote:
                    policy, profile_title, computer_title = derive_policy(
                        calls, payload["profile_id"], payload["profile_revision"], remote
                    )
            except FunctionToolProfileUnavailable as error:
                return _pairing_profile_failure(error)
            facts = {"policy": policy.payload()}
            title = "Pair this conversation"
            items = [
                _item("Conversation", payload["destination"]["label"]),
                _item("Account", payload["destination"]["account_id"]),
                _item("Agent", profile_title),
                _item("Computer", computer_title),
                *self._policy_items(policy),
                _item("Submit requests", payload["allow_submit"]),
                _item("Send replies", payload["allow_reply"]),
                _item("Send approval details", payload["allow_review"]),
            ]
            if payload["destination"]["direction"] == "self":
                items.append(
                    _item(
                        "Self conversation",
                        "Every device signed in to this account can send !brane commands.",
                    )
                )
        elif operation in ("review_enable", "review_test"):
            route = self._route(route_id, payload["expected_revision"])
            facts = {"route": value(route)}
            if operation == "review_enable":
                if route.state not in ("inactive", "paused"):
                    raise ChannelSetupConflict("channel_route_not_enableable")
                if not route.configuration.allow_submit or not route.configuration.allow_reply:
                    return {
                        "status": "failed",
                        "message": (
                            "Pair this conversation again with permission to submit requests and send replies "
                            "before enabling it."
                        ),
                    }
                with prepared_grants(calls, route, self._surface(presenter)) as (_, _, grants):
                    facts["grants"] = grants
                title = "Enable remote conversation"
                items = [
                    _item("Conversation", route.configuration.participant_id),
                    _item(
                        "Listener",
                        "Receive new messages while Core is running, including after restart.",
                    ),
                    _item(
                        "Transport",
                        "Read this conversation and send locally authorized replies and reviews.",
                    ),
                    *self._policy_items(route.configuration.host_policy),
                ]
                for grant in grants["requirements"]:
                    items.append(
                        _item(
                            grant["role"],
                            f"{grant['destination']}; {grant['effect_class']}; "
                            f"egress: {grant['data_egress_class']}; grant: {grant['grant_status']}",
                        )
                    )
            else:
                if route.state != "enabled" or not route.configuration.allow_reply:
                    raise ChannelSetupConflict("channel_test_unavailable")
                title = "Send a test message"
                items = [
                    _item("Conversation", route.configuration.participant_id),
                    _item(
                        "Message",
                        _SELF_TEST_TEXT if route.configuration.direction == "self" else _TEST_TEXT,
                    ),
                ]
        else:
            raise ValueError("invalid_channel_setup_operation")
        return self.reviews.issue(
            operation=operation,
            plugin_id=calls.plugin_id,
            route_id=route_id,
            presenter=presenter,
            runtime_revision=self._runtime(calls),
            payload=payload,
            facts=facts,
            title=title,
            items=items,
        )

    def _confirm(self, calls, review, action_id, presenter, scope, origin):
        data = review.payload

        def current():
            return self._presenter(scope, presenter, origin)

        current()
        if review.operation == "review_native_action":
            native = self._native(calls)
            selected = [
                a for a in native["actions"] if a["id"] == data["action_id"] and a["available"]
            ]
            if len(selected) != 1 or value(review.facts) != {
                "action": selected[0],
                "settings_json": native["settings_json"],
            }:
                raise ChannelSetupConflict("channel_native_setup_changed")
            current()
            self._grant(calls, CHANNEL_SETUP_ACTION_CAPABILITY)
            result = calls.invoke(
                CHANNEL_SETUP_ACTION_CAPABILITY,
                {"schema_version": 1, **dict(data)},
                command_origin="local.http",
                require_authority=current,
            )
            return {
                "status": {
                    "completed": "ok",
                    "failed": "failed",
                    "outcome_unknown": "outcome_unknown",
                }[result["state"]],
                "message": result["message"],
            }
        if review.operation == "review_inspect":
            self._identified_settings(calls, data["settings_json"])
            current()
            self._grant(calls, CHANNEL_INSPECT_CAPABILITY)
            current()
            try:
                destinations = inspect_channel_destinations(
                    calls,
                    settings=channel_settings(data["settings_json"]),
                    direction=data["direction"],
                    command_origin="local.http",
                    require_authority=current,
                )
            except RemoteChannelUnavailable:
                return {
                    "status": "failed",
                    "message": (
                        "The conversation list could not be read. No message was sent. "
                        "Go Back to check the host computer's read access and channel helper, "
                        "then choose a conversation again."
                    ),
                }
            return {
                "status": "ok",
                "message": "Choose a direct conversation.",
                "destinations": value(destinations),
            }
        if review.operation == "review_pair":
            self._identified_settings(calls, data["settings_json"])
            try:
                with catalog(calls) as remote:
                    policy, _, _ = derive_policy(
                        calls, data["profile_id"], data["profile_revision"], remote
                    )
                    if policy.payload() != value(review.facts["policy"]):
                        raise ChannelSetupConflict("channel_profile_policy_changed")
                    current()
                    paired = pair_channel(
                        calls,
                        destination=data["destination"],
                        inspection_settings=channel_settings(data["settings_json"]),
                        profile_id=data["profile_id"],
                        profile_revision=data["profile_revision"],
                        allow_submit=data["allow_submit"],
                        allow_reply=data["allow_reply"],
                        allow_review=data["allow_review"],
                        remote_catalog=remote,
                        command_origin="local.http",
                        host_policy=policy,
                        require_authority=current,
                    )
            except FunctionToolProfileUnavailable as error:
                # Profile preparation precedes session/route creation in pair_channel.
                return _pairing_profile_failure(error)
            return {
                "status": "ok",
                "message": "Conversation paired. Review permissions to enable it.",
                "route": self._route_value(paired),
            }
        route = self._route(review.route_id, data["expected_revision"])
        if value(route) != value(review.facts["route"]):
            raise ChannelSetupConflict("channel_setup_route_changed")
        if review.operation == "review_enable":
            with prepared_grants(calls, route, self._surface(presenter)) as (
                authority,
                snapshot,
                facts,
            ):
                if facts != value(review.facts["grants"]):
                    raise ChannelSetupConflict("channel_profile_grants_changed")
                current()
                authority.authorize_all(
                    grant_requirements_snapshot_id=snapshot.grant_requirements_snapshot_id,
                    expected_preset_revision=snapshot.preset_revision,
                    idempotency_key=action_id,
                    command_origin="local.http",
                )
            for name in (CHANNEL_RECEIVE_CAPABILITY, CHANNEL_SEND_CAPABILITY):
                current()
                self._grant(calls, name)
            current()
            enabled = self._transition(route, "enabled")
            self.supervisor.start_route(review.route_id, expected_revision=enabled.revision)
            with _channel_records(self.storage_provider) as (records, _):
                enabled = records.route(review.route_id)
            listener = self.supervisor.status(review.route_id)
            return {
                "status": "ok" if listener.state == "listening" else "failed",
                "message": "Channel enabled. Core manages the listener."
                if listener.state == "listening"
                else "The listener could not start. Review channel setup before enabling again.",
                "route": self._route_value(enabled),
            }
        if review.operation == "review_test":
            transport = _ChannelRouteTransport(calls, review.route_id)
            try:
                current()
                delivery = transport.send(
                    source_event_id=route.source_event_id,
                    purpose="status",
                    text=_SELF_TEST_TEXT if route.configuration.direction == "self" else _TEST_TEXT,
                )
            finally:
                transport.close()
            return {
                "status": "ok" if delivery.state == "accepted" else "outcome_unknown",
                "message": (
                    "The native helper accepted the test message. Check your phone."
                    if delivery.state == "accepted"
                    else "The test result is uncertain. Check your phone before any new send."
                ),
            }
        raise ChannelSetupUnavailable("channel_setup_review_unavailable")

    def _native(self, calls):
        return value(
            calls.invoke(
                CHANNEL_SETUP_INSPECT_CAPABILITY,
                {"schema_version": 1},
                command_origin="local.http",
                require_authority=lambda: True,
            )
        )

    def _identified_settings(self, calls, settings_json):
        native = self._native(calls)
        if (
            native["helper_state"] != "identified"
            or not settings_json
            or native["settings_json"] != settings_json
        ):
            raise ChannelSetupConflict("channel_native_helper_changed")

    def _grant(self, calls, capability):
        provider = _channel_provider(calls.runtime, calls.plugin_id, capability)
        risk = CHANNEL_SETUP_RISKS.get(capability, "high")
        descriptors = [
            p
            for p in calls.runtime.active_capabilities.descriptors_for(capability)
            if p.provider_id == provider.provider_id and p.risk_class.value == risk
        ]
        if len(descriptors) != 1:
            raise ChannelSetupUnavailable("channel_setup_grant_unavailable")
        _grant_permission_through_lifecycle(
            home=self.home,
            storage_provider=self.storage_provider,
            caller_plugin_id=calls.plugin_id,
            capability_name=capability,
            risk_class=risk,
            actor_id="local.node.operator",
        )

    def _runtime(self, calls):
        return _channel_provider(
            calls.runtime, calls.plugin_id, CHANNEL_RECEIVE_CAPABILITY
        ).runtime_artifact_revision

    def _destination(self, calls, data, presenter):
        found = inspect_channel_destinations(
            calls,
            settings=channel_settings(data["settings_json"]),
            direction=data["destination"]["direction"],
            command_origin="local.http",
            require_authority=lambda: self._presenter(
                f"app_home:{self.home}", presenter, self.origin
            ),
        )
        if sum(value(item) == value(data["destination"]) for item in found) != 1:
            raise ChannelSetupConflict("channel_destination_changed")

    def _route(self, route_id, revision):
        require_identity(route_id)
        if type(revision) is not int or revision < 1:
            raise ValueError("invalid_channel_revision")
        with _channel_records(self.storage_provider) as (authority, _):
            route = authority.route(route_id)
        if route.revision != revision:
            raise ChannelSetupConflict("channel_setup_route_changed")
        return route

    def _transition(self, route, state):
        with (
            _channel_records(self.storage_provider, readonly=False) as (authority, tx),
            tx.transaction() as scope,
        ):
            return authority.transition_route(
                route.configuration.route_id,
                expected_revision=route.revision,
                state=state,
                actor_id="local.node.operator",
                scope=scope,
            )

    def _route_value(self, route):
        config = route.configuration
        status = self.supervisor.status(config.route_id)
        messages = {
            "listening": "Listening while Core is running.",
            "stopping": "Stopping listener.",
            "needs_attention": "Listener stopped. Review the channel before enabling again.",
            "needs_setup": "Pair this conversation through setup to enable managed listening.",
            "stopped": "Listener is stopped.",
        }
        return {
            "route_id": config.route_id,
            "revision": route.revision,
            "state": route.state,
            "plugin_id": config.plugin_id,
            "profile_id": config.profile_id,
            "profile_revision": config.profile_revision,
            "chat_label": config.participant_id,
            "direction": config.direction,
            "allow_submit": config.allow_submit,
            "allow_reply": config.allow_reply,
            "allow_review": config.allow_review,
            "listener": {
                "state": status.state,
                "message": messages.get(status.state, "Listener status unavailable."),
            },
        }

    def _policy_items(self, policy):
        if type(policy) is not ChannelHostPolicy:
            raise ChannelSetupUnavailable("channel_host_policy_missing")
        return [
            _item("Computer commands", "Every action needs a single-use phone approval."),
            _item("Shell", policy.computer_predicates[0]["executable"]),
            _item("Actions per request", policy.computer_allowance),
            _item("Authority lifetime (seconds)", policy.lifetime_seconds),
        ]

    def _duplicate(self, reservation):
        complete = reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED
        return {
            "status": "ok" if complete else "outcome_unknown",
            "message": "This action was already handled. Refresh the channel status; it was not repeated."
            if complete
            else "This action may have started. Inspect the result; it was not repeated.",
        }

    def close(self):
        self.reviews.close()


__all__ = ("ChannelSetupService", "ChannelSetupConflict", "ChannelSetupUnavailable")
