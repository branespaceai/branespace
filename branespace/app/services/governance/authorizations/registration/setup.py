"""Compose reviewed client registration with existing runtime, policy and event stores."""

from __future__ import annotations

import secrets
import time
from uuid import uuid4

from branespace.app.runtime.oauth.client_setup_http import PUBLIC_REGISTRATION_POLICY_DIGEST
from branespace.app.runtime.oauth.metadata_http import (
    PUBLIC_METADATA_POLICY_DIGEST,
    OAuthPublicDnsResolver,
)
from branespace.app.runtime.oauth.writer_owner import OAuthWriterBusy, OAuthWriterOwner
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.connections.lifecycle.storage import connection_storage
from branespace.app.services.governance.local_access.web_shell_presenter.client_setup_proof import (
    apply_client_setup_proof,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.external_authorizations.approvals import ExternalApprovalState
from branespace.kernel.domain.external_authorizations.operations import ExternalAuthorizationLease
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.services.commands import CommandPolicy
from branespace.kernel.services.permissions.one_shot import OneShotEffectPolicy, OneShotEffectRule
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistration,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.client_setup import (
    OAUTH_CLIENT_SETUP,
    SETUP_SCHEMA,
    SETUP_SCOPE,
    OAuthClientSetup,
    OAuthClientSetupRequest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata import (
    oauth_metadata_candidate_uri,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from branespace.plugin_api.runtime.connection_authorization_v1.client_metadata import (
    DEFAULT_CLIENT_METADATA_URI,
)
from branespace.plugin_api.runtime.connection_authorization_v1.token import canonical_scopes

from .adapters import (
    adapter_release,
    client_adapter_option,
    current_metadata_adapters,
    validate_registration_documents,
)
from .clients import OAuthClientRegistrationCommands, oauth_callback_uri
from .effect import ClientSetupEffect
from .observation import _observe_oauth_sources
from .sources import resolve_oauth_source_origin

_COMMAND = "connection.authorization.oauth.client.setup"
_POLICY = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, ("local.http",)),))
_RULE = OneShotEffectRule(
    _COMMAND,
    OAUTH_CLIENT_SETUP.provider_id,
    "ai.branespace.core.connections",
    OAUTH_CLIENT_SETUP.capability_name,
    RiskClass.CRITICAL,
    SETUP_SCOPE,
)


def _slot(source_id):
    return value_digest(
        "connection.authorization.oauth.client_registration.slot.v1",
        {
            "origin_class": "local_operator",
            "remote_source_brane_id": source_id,
        },
    )


class OAuthClientSetupCommands:
    def __init__(
        self,
        *,
        home,
        plugin_source_roots,
        mounted_runtime,
        core_port,
        presenter_registry,
        storage_provider,
    ):
        self._storage_provider = connection_storage(storage_provider)
        self.home, self.roots, self.mounted = (
            resolve_home(home),
            tuple(plugin_source_roots),
            mounted_runtime,
        )
        self.port, self.presenters = core_port, presenter_registry
        self.callback = oauth_callback_uri(core_port)
        self.resolver = OAuthPublicDnsResolver()
        runtime = self._runtime()
        publication = None if runtime is None else runtime._publication_metadata
        self._history = None if publication is None else publication.history

    def _writer(self, work):
        with self._storage_provider.session() as storage, storage.transaction() as scope:
            self._require_history(storage, scope)
            result = work(storage, scope, storage.client_setups)
            self._require_history(storage, scope)
            return result

    def _require_history(self, storage, scope=None):
        history = storage.history.require_current(self._history, scope=scope)
        runtime = self._runtime()
        publication = None if runtime is None else runtime._publication_metadata
        if publication is not None and publication.history != history:
            raise ValueError("client_setup_history_changed")
        self._history = history

    def _runtime(self):
        return self.mounted.loading_result_for_host(app_home=self.home, source_roots=self.roots)

    def _origin(self, storage, source_id, revision, connection_id, *, observation=None):
        if observation is None:
            observation = _observe_oauth_sources(
                home=self.home,
                plugin_source_roots=self.roots,
                storage_session=storage,
            )
        return resolve_oauth_source_origin(
            _source_observation=observation,
            storage_session=storage,
            home=self.home,
            plugin_source_roots=self.roots,
            runtime=self._runtime(),
            source_id=source_id,
            revision=revision,
            connection_id=connection_id,
        )

    def _parents(self, storage, origin):
        if origin.allowed_secret_names:
            raise ValueError("public_client_required")
        source = origin.source
        slot = storage.registration_store(require_origin_current=_inspection_only).get_slot(
            _slot(source.source_brane_id)
        )
        runtime = self._runtime()
        route = self._route(runtime)
        return {
            "connection_id": origin.connection_id,
            "connection_revision": origin.connection_revision,
            "connection_digest": origin.connection_digest,
            "source_id": source.source_brane_id,
            "source_revision": source.revision,
            "source_content_digest": source.content.digest,
            "source_relation_digest": source.relation_digest,
            "endpoint": origin.endpoint,
            "callback_uri": self.callback,
            "authorization_profile_id": origin.profile.profile.payload["schema_id"],
            "authorization_profile_digest": origin.profile.profile.digest,
            "activated_manifest_digest": route._activation_snapshot[1],
            "runtime_artifact_revision": route._activation_snapshot[2],
            "registration_slot_revision": slot.revision,
        }

    def _route(self, runtime):
        return _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime,
            provider_id=OAUTH_CLIENT_SETUP.provider_id,
            provider_plugin_id="ai.branespace.core.connections",
            capability_name=OAUTH_CLIENT_SETUP.capability_name,
            risk_class=RiskClass.CRITICAL,
            contract_steward_plugin_id="ai.branespace.core.connections",
            contract_id=OAUTH_CLIENT_SETUP.contract_id,
            contract_digest=OAUTH_CLIENT_SETUP.contract_digest,
            require_context=True,
        )

    def inspect(self, connection_id):
        with self._storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            self._require_history(storage)
            return storage.client_setups.current(connection_id)

    def awaiting_sign_in(self, setup):
        """Project an unused current registration without renewing its old approval."""
        value, parents = setup.payload, setup.payload["parents"]
        if value["state"] != "ready":
            return False
        with self._storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            self._require_history(storage)
            if storage.client_setups.current(parents["connection_id"]) != setup:
                return False
            registrations = storage.registration_store(require_origin_current=_inspection_only)
            registration = registrations.get_current(_slot(parents["source_id"]))
            if (
                registration is None
                or registration.payload["registration_id"] != value["registration_id"]
                or registration.payload["origin"]["command_operation_id"] != value["id"]
            ):
                return False
            # The completed publication advanced this slot once. Every other
            # source, connection, callback and runtime parent must remain exact.
            try:
                current_parents = self._parents(
                    storage,
                    self._origin(
                        storage,
                        parents["source_id"],
                        parents["source_revision"],
                        parents["connection_id"],
                    ),
                )
            except Exception:
                return False
            if current_parents != {
                **parents,
                "registration_slot_revision": parents["registration_slot_revision"] + 1,
            }:
                return False
            snapshot = storage.authorization_ceremony_store(
                require_parents_current=_inspection_only,
                require_presenter_decision=_inspection_only,
                require_coordinator_start=_inspection_only,
            ).get_for_connection(parents["connection_id"], parents["authorization_profile_id"])
            return snapshot is None or not any(
                approval.payload["parents"]["registration_record_digest"] == registration.digest
                for approval in snapshot.approvals
            )

    def prepare(self, *, connection_id, source_id, revision, binding):
        _POLICY.require_allowed(CommandRequest(_COMMAND, "local.http", "local.node.operator"))
        self.recover(connection_id, binding=binding)
        with self.mounted.open_operation_scope() as runtime_scope:

            def prepare(storage, scope, store):
                parents = self._parents(
                    storage, self._origin(storage, source_id, revision, connection_id)
                )
                previous = store.current(connection_id)
                if previous and previous.payload["state"] not in (
                    "ready",
                    "declined",
                    "failed_no_effect",
                ):
                    return previous
                now = time.time_ns() // 1_000_000
                value = OAuthClientSetup(
                    {
                        "schema_id": SETUP_SCHEMA,
                        "id": str(uuid4()),
                        "revision": 1,
                        "parents": parents,
                        "state": "metadata_review",
                        "presenter_session_id": binding.presenter_session_id,
                        "host_generation_id": binding.host_generation_id,
                        "issued_at_epoch_ms": now,
                        "deadline_epoch_ms": now + 120_000,
                        "nonce": secrets.token_hex(32),
                        "metadata": None,
                        "selection": {
                            "issuer": None,
                            "method": None,
                            "client_id": None,
                            "metadata_uri": DEFAULT_CLIENT_METADATA_URI,
                            "scopes": [],
                        },
                        "effects": [],
                        "registration_id": None,
                        "reason": None,
                        "proof_digest": None,
                    }
                )
                return store.publish(scope, previous, value)

            return runtime_scope._run_while_active(lambda: self._writer(prepare))

    def recover(self, connection_id, binding=None):
        current = self.inspect(connection_id)
        if current is None:
            return
        v = current.payload
        parents_changed = False
        if v["state"] in (
            "metadata_review",
            "issuer_selection",
            "client_configuration",
            "registration_review",
        ):
            try:
                self._require_parents(current)
            except Exception:
                # Both review stages precede the registration POST. An edit or
                # unavailable runtime invalidates this review without an effect.
                parents_changed = True
        if v["state"] in ("reading_metadata", "registering") or (
            v["state"]
            in (
                "metadata_review",
                "issuer_selection",
                "client_configuration",
                "registration_review",
            )
            and (
                parents_changed
                or v["deadline_epoch_ms"] <= time.time_ns() // 1_000_000
                or binding is not None
                and v["presenter_session_id"] != binding.presenter_session_id
            )
        ):
            try:
                owner = OAuthWriterOwner(home=self.home, authorization_id=v["id"])
            except OAuthWriterBusy:
                return
            try:
                uncertain = v["state"] == "registering" and any(
                    e["role"] == "registration" for e in v["effects"]
                )
                result = current.transition(
                    "outcome_unknown" if uncertain else "failed_no_effect",
                    reason="registration_unconfirmed"
                    if uncertain
                    else "source_changed"
                    if parents_changed
                    else "expired",
                )
                self._writer(lambda storage, scope, store: store.publish(scope, current, result))
            finally:
                owner.close()

    def decide(self, *, connection_id, request_id, proof, shell_origin):
        current = self.inspect(connection_id)
        if current is None or current.payload["id"] != request_id:
            raise ValueError("client_setup_unavailable")
        if current.payload["state"] not in ("metadata_review", "registration_review"):
            return current
        binding = self._require_presenter(current, shell_origin)
        owner = OAuthWriterOwner(home=self.home, authorization_id=request_id)
        try:
            with self.mounted.open_operation_scope() as runtime_scope:

                def commit(proof_digest, decision):
                    self._require_parents(current)
                    stage = (
                        "reading_metadata"
                        if current.payload["state"] == "metadata_review"
                        else "registering"
                    )
                    result = current.transition(
                        stage if decision == "approve" else "declined",
                        proof_digest=proof_digest,
                        reason=None if decision == "approve" else "declined",
                    )
                    return runtime_scope._run_while_active(
                        lambda: self._writer(
                            lambda storage, scope, store: store.publish(scope, current, result)
                        )
                    )

                value = apply_client_setup_proof(
                    self.presenters,
                    proof=proof,
                    setup=current,
                    shell_origin=shell_origin,
                    approval_cas=commit,
                )
                if value.payload["state"] == "declined":
                    return value
                try:
                    if value.payload["state"] == "reading_metadata":
                        return self._discover(value, runtime_scope, owner, binding)
                    choice = value.payload.get("selection") or {
                        "method": "dynamic",
                        "scopes": value.payload["metadata"]["scopes"],
                    }
                    if choice["method"] == "manual":
                        registration = {"client_id": choice["client_id"]}
                    else:
                        role = (
                            "client_metadata"
                            if choice["method"] == "metadata_document"
                            else "registration"
                        )
                        uri = (
                            choice["metadata_uri"]
                            if role == "client_metadata"
                            else value.payload["metadata"]["registration_endpoint"]
                        )
                        if role == "registration":
                            if not choice.get("adapter"):
                                raise ValueError("client_setup_adapter_required")

                            def current_facet():
                                runtime_scope.ensure_active()
                                return self.current_adapters(value)[0]

                            validate_registration_documents(
                                current_facet(), value, require_current=current_facet
                            )
                        value, registration = self._effect(
                            value,
                            role,
                            uri,
                            {**value.payload["metadata"], "scopes": choice["scopes"]},
                            runtime_scope,
                            owner,
                            binding,
                        )
                        if registration is None:
                            raise ValueError("client_metadata_unavailable")
                    self._require_presenter(value, binding.shell_origin)
                    return self._publish_registration(value, registration, runtime_scope)
                except Exception:
                    value = self.inspect(connection_id)
                    if value.payload["state"] == "ready":
                        return value
                    unknown = value.payload["state"] == "registering" and any(
                        e["role"] == "registration" for e in value.payload["effects"]
                    )
                    result = value.transition(
                        "outcome_unknown" if unknown else "failed_no_effect",
                        reason="registration_unconfirmed"
                        if unknown
                        else (
                            "client_metadata_unavailable"
                            if any(e["role"] == "client_metadata" for e in value.payload["effects"])
                            else "unsupported_metadata"
                        ),
                    )
                    return self._writer(
                        lambda storage, scope, store: store.publish(scope, value, result)
                    )
        finally:
            owner.close()

    def _discover(self, value, runtime_scope, owner, binding):
        p = value.payload["parents"]
        if not value.payload["effects"]:
            uri = oauth_metadata_candidate_uri(p["endpoint"], metadata_role="protected_resource")
            value, resource = self._effect(
                value, "protected_resource", uri, None, runtime_scope, owner, binding
            )
        else:
            resource = value.payload["effects"][0]["public_result"]
        if resource is None:
            raise ValueError("client_setup_metadata_missing")
        choice = value.payload["selection"]
        issuers = resource["authorization_servers"]
        if len(issuers) > 1 and choice["issuer"] is None:
            successor = value.transition("issuer_selection")
            return self._writer(
                lambda storage, scope, store: store.publish(scope, value, successor)
            )
        issuer = choice["issuer"] or issuers[0]
        uri = oauth_metadata_candidate_uri(issuer, metadata_role="authorization_server")
        value, metadata = self._effect(
            value,
            "authorization_server",
            uri,
            {**resource, "selected_issuer": issuer},
            runtime_scope,
            owner,
            binding,
        )
        if metadata is None:
            raise ValueError("client_setup_metadata_missing")
        now = time.time_ns() // 1_000_000
        successor = value.transition(
            "client_configuration",
            metadata=metadata,
            selection={**choice, "issuer": issuer, "scopes": metadata["scopes"]},
            nonce=secrets.token_hex(32),
            issued_at_epoch_ms=now,
            deadline_epoch_ms=now + 120_000,
            proof_digest=None,
        )
        self._require_presenter(value, binding.shell_origin)
        self._require_parents(value)
        return self._writer(lambda storage, scope, store: store.publish(scope, value, successor))

    def configure(self, *, connection_id, request_id, binding, configuration):
        current = self.inspect(connection_id)
        if current is None or current.payload["id"] != request_id:
            raise ValueError("client_setup_unavailable")
        self._require_presenter(current, binding.shell_origin)
        self._require_parents(current)
        state, choice = current.payload["state"], current.payload["selection"]
        if configuration == {"cancel": True} and state in (
            "issuer_selection",
            "client_configuration",
        ):
            successor = current.transition("declined", reason="declined")
            return self._writer(
                lambda storage, scope, store: store.publish(scope, current, successor)
            )
        if state == "issuer_selection":
            if (
                set(configuration) != {"issuer"}
                or configuration["issuer"]
                not in current.payload["effects"][0]["public_result"]["authorization_servers"]
            ):
                raise ValueError("client_setup_issuer_invalid")
            owner = OAuthWriterOwner(home=self.home, authorization_id=request_id)
            try:
                with self.mounted.open_operation_scope() as runtime_scope:
                    successor = current.transition(
                        "reading_metadata", selection={**choice, "issuer": configuration["issuer"]}
                    )
                    value = self._writer(
                        lambda storage, scope, store: store.publish(scope, current, successor)
                    )
                    return self._discover(value, runtime_scope, owner, binding)
            finally:
                owner.close()
        fields = {"method", "client_id", "metadata_uri", "scopes"}
        if state != "client_configuration" or set(configuration) not in (
            fields,
            fields | {"adapter_release"},
        ):
            raise ValueError("client_setup_configuration_invalid")
        metadata, method = current.payload["metadata"], configuration["method"]
        if (
            method == "dynamic"
            and not metadata["registration_endpoint"]
            or method == "metadata_document"
            and not metadata.get("client_metadata_document_supported")
        ):
            raise ValueError("client_setup_method_unavailable")
        if (
            method not in ("dynamic", "metadata_document", "manual")
            or method == "manual"
            and not configuration["client_id"]
        ):
            raise ValueError("client_setup_method_unavailable")
        configuration = dict(configuration)
        selected_release = configuration.pop("adapter_release", None)
        if method == "dynamic":
            facets = self.current_adapters(current, list_adapters=True)
            if selected_release is not None:
                facets = tuple(
                    facet
                    for facet in facets
                    if client_adapter_option(facet)["release_digest"] == selected_release
                )
            if len(facets) != 1:
                raise ValueError("client_setup_adapter_required")
            configuration["adapter"] = adapter_release(facets[0])
        elif selected_release is not None:
            raise ValueError("client_setup_configuration_invalid")
        scopes = canonical_scopes(" ".join(configuration["scopes"]))
        now = time.time_ns() // 1_000_000
        successor = current.transition(
            "registration_review",
            selection={**choice, **configuration, "scopes": scopes},
            nonce=secrets.token_hex(32),
            issued_at_epoch_ms=now,
            deadline_epoch_ms=now + 120_000,
        )
        return self._writer(lambda storage, scope, store: store.publish(scope, current, successor))

    def _checked_parents(self, storage, value, *, list_adapters=False):
        p = value.payload["parents"]
        observation = _observe_oauth_sources(
            home=self.home, plugin_source_roots=self.roots, storage_session=storage
        )
        origin = self._origin(
            storage,
            p["source_id"],
            p["source_revision"],
            p["connection_id"],
            observation=observation,
        )
        if self._parents(storage, origin) != p:
            raise ValueError("client_setup_parents_changed")
        choice = value.payload.get("selection") or {}
        selected = choice.get("adapter")
        if not list_adapters and selected is None:
            if value.payload["state"] == "registration_review" and choice.get("method") in (
                None,
                "dynamic",
            ):
                raise ValueError("client_setup_adapter_required")
            return ()
        runtime = self._runtime()
        try:
            facets = current_metadata_adapters(
                origin,
                runtime,
                observation,
                adapter_id=selected["adapter_id"] if selected is not None else None,
            )
        except ValueError:
            if list_adapters and selected is None:
                return ()
            raise
        if selected is not None and (len(facets) != 1 or adapter_release(facets[0]) != selected):
            raise ValueError("client_setup_adapter_changed")
        if list_adapters and len(facets) > 64:
            return ()
        return facets

    def current_adapters(self, value, *, list_adapters=False):
        with self._storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            self._require_history(storage)
            return self._checked_parents(storage, value, list_adapters=list_adapters)

    def _require_parents(self, value):
        self._writer(lambda storage, scope, store: self._checked_parents(storage, value))

    def _require_presenter(self, value, shell_origin):
        v = value.payload
        binding = self.presenters.resolve_session(
            presenter_session_id=v["presenter_session_id"],
            host_generation_id=v["host_generation_id"],
            shell_origin=shell_origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.home}",
        )
        if binding is None or time.time_ns() // 1_000_000 >= v["deadline_epoch_ms"]:
            raise ValueError("client_setup_presenter_unavailable")
        return binding

    def _effect(self, value, role, uri, metadata, runtime_scope, owner, binding):
        runtime = self._runtime()
        route = self._route(runtime)
        effect_id = str(uuid4())
        scope_value = {
            "operation_id": value.payload["id"],
            "record_digest": value.digest,
            "role": role,
            "uri": uri,
            "metadata": metadata,
            "policy_digest": PUBLIC_REGISTRATION_POLICY_DIGEST
            if role == "registration"
            else PUBLIC_METADATA_POLICY_DIGEST,
        }
        scope_digest = scoped_authority_scope_digest(scope_value)
        request = OAuthClientSetupRequest(
            {
                "schema_version": 1,
                "operation_id": value.payload["id"],
                "effect_kind": "client_setup",
                "authority_scope_digest": scope_digest,
                "operation_seal_digest": value_digest(SETUP_SCOPE, scope_value),
                "deadline_epoch_ms": min(
                    value.payload["deadline_epoch_ms"], time.time_ns() // 1_000_000 + 60_000
                ),
                "nonce": secrets.token_hex(32),
            }
        )
        policy = OneShotEffectPolicy(
            command_policy=_POLICY, active_capabilities=runtime.active_capabilities, rule=_RULE
        )
        active = value

        def require_current():
            owner.require_current()
            if self._require_presenter(active, binding.shell_origin) != binding:
                raise ValueError("client_setup_presenter_unavailable")

            def require():
                _revalidate_exact_provider_runtime_route(runtime_snapshot=runtime, seal=route)
                self._require_parents(active)
                if self.inspect(active.payload["parents"]["connection_id"]) != active:
                    raise ValueError("client_setup_operation_changed")
                if active.payload["proof_digest"] is None:
                    raise ValueError("client_setup_approval_missing")
                policy.require_allowed(
                    command=CommandRequest(_COMMAND, "local.http", "local.node.operator"),
                    provider=route._provider,
                    approval_state=ExternalApprovalState("consumed", 3),
                    lease=ExternalAuthorizationLease(1, active.payload["id"]),
                    operation_id=active.payload["id"],
                    lease_generation=1,
                    authority_scope_schema_id=SETUP_SCOPE,
                    authority_scope=scope_value,
                    authority_scope_digest=scope_digest,
                )

            runtime_scope._run_while_active(require)

        def mark():
            nonlocal active
            require_current()
            successor = active.transition(
                active.payload["state"],
                effects=[
                    *active.payload["effects"],
                    {
                        "id": effect_id,
                        "role": role,
                        "uri": uri,
                        "state": "dispatched",
                        "request": request.payload,
                        "public_result": None,
                    },
                ],
            )
            active = self._writer(
                lambda storage, scope, store: store.publish(scope, active, successor)
            )

        p = value.payload["parents"]
        custody = ClientSetupEffect(
            request=request,
            parameters={
                "role": role,
                "source_uri": uri,
                "endpoint": p["endpoint"],
                "callback_uri": self.callback,
                "metadata": metadata,
            },
            resolver=self.resolver,
            require_current=require_current,
            mark_dispatch=mark,
        )
        try:
            require_current()
            result = custody.finish(route._handler_callable(request, custody))
            effects = [
                dict(e, state="succeeded", public_result=result) if e["id"] == effect_id else e
                for e in active.payload["effects"]
            ]
            successor = active.transition(active.payload["state"], effects=effects)
            active = self._writer(
                lambda storage, scope, store: store.publish(scope, active, successor)
            )
            return active, result
        finally:
            custody.close()

    def _publish_registration(self, value, result, runtime_scope):
        p, m = value.payload["parents"], value.payload["metadata"]
        requested = value.payload.get("selection", {}).get("scopes", m["scopes"])
        granted = result.get("scopes", requested)
        command = OAuthClientRegistrationCommands(
            storage_provider=self._storage_provider,
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            core_port=self.port,
        )
        prepared, expected, _ = command._prepare(
            p["source_id"],
            p["source_revision"],
            {
                "issuer": m["issuer"],
                "protected_resource": m["resource"],
                "client_id": result["client_id"],
                "client_class": "public",
                "token_endpoint_auth_method": "none",
                "default_scopes": granted,
                "allowed_scopes": sorted(
                    set(granted)
                    | ({"offline_access"} if m.get("offline_access_supported") else set())
                ),
                "client_secret_requirement": None,
            },
        )
        registration = OAuthClientRegistration(
            {
                **prepared.payload,
                "origin": {
                    **prepared.payload["origin"],
                    "command_operation_id": value.payload["id"],
                },
            }
        )

        def publish(storage, scope, store):
            self._checked_parents(storage, value)
            if (
                expected.revision != p["registration_slot_revision"]
                or store.current(p["connection_id"]) != value
            ):
                raise ValueError("client_setup_conflict")

            def admit_registration(candidate, candidate_scope):
                storage.require_participants(candidate_scope)
                if candidate_scope is not scope or candidate != registration:
                    raise ValueError("client_setup_registration_changed")

            registrations = storage.registration_store(require_origin_current=admit_registration)
            registrations.publish(
                scope=scope,
                expected=expected,
                registration=registration,
                actor_id="local.node.operator",
            )
            ready = value.transition(
                "ready", registration_id=registration.payload["registration_id"]
            )
            return store.publish(scope, value, ready)

        return runtime_scope._run_while_active(lambda: self._writer(publish))


def _inspection_only(*_args):
    raise ValueError("client_setup_inspection_cannot_publish")
