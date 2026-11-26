"""One proactive same-generation refresh, with private custody and no reactive replay."""

import secrets
import time
from contextlib import ExitStack, contextmanager, nullcontext
from uuid import uuid4

from branespace.app.runtime.oauth.metadata_http import (
    OAuthPublicDnsResolver,
    OAuthTokenHttpTransport,
)
from branespace.app.runtime.oauth.writer_owner import OAuthWriterOwner
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
)
from branespace.app.services.governance.authorizations.ceremony.exchange import (
    _candidate_entry,
    _settle_failure,
)
from branespace.app.services.governance.authorizations.ceremony.review import (
    prepare_refresh_environment,
    require_saved_ceremony_inputs,
)
from branespace.app.services.governance.authorizations.ceremony.sources import (
    inspect_oauth_discovery_source,
    resolve_oauth_discovery_source,
)
from branespace.app.services.governance.authorizations.ceremony.token_diagnostics import (
    report_token_failure,
)
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialSecrets,
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.custody.token import OAuthTokenCustody
from branespace.app.services.governance.authorizations.lifecycle.refresh_credentials import (
    read_refresh_client_secret,
)
from branespace.app.services.governance.connections.lifecycle.storage import connection_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.permissions import (
    PermissionGrant,
    PermissionRequest,
    RiskClass,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.capabilities.registry import ActivePluginDescriptor
from branespace.kernel.services.permissions.broker import PermissionBroker
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_STEWARD_PLUGIN_ID,
    OAUTH_TOKEN_REFRESH,
    OAuthTokenRefreshResponse,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    BUNDLE_METADATA_SCHEMA_ID,
    POINTER_SCHEMA_ID,
    OAuthCredentialBundleMetadata,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh_commands import (
    DispatchRefresh,
    PublishRefreshCandidate,
    ReadRefreshCurrent,
    RecordRefreshCustody,
    ReserveRefresh,
    TraceRefresh,
    ValidateRefreshCandidate,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    operation_authority,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import OAuthPrivateTokenParameters


class OAuthRefreshUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_refresh_unavailable")


class OAuthRefreshOutcomeUnknown(OAuthRefreshUnavailable):
    def __init__(self):
        RuntimeError.__init__(self, "oauth_refresh_outcome_unknown")


def refresh_oauth_authorization(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    connection_id,
    expected_pointer_digest,
    operation_deadline_epoch_ms,
    vault=None,
    storage_provider,
):
    """An admitted host operation supplies its deadline. Readiness itself never calls this."""
    attempt = _RefreshAttempt(
        home,
        plugin_source_roots,
        mounted_runtime,
        connection_id,
        expected_pointer_digest,
        operation_deadline_epoch_ms,
        vault=vault,
        storage_provider=storage_provider,
    )
    with mounted_runtime.open_operation_scope() as scope:
        attempt._runtime_scope = scope
        return mounted_runtime._oauth_refresh_coordinator.run(
            connection_id=connection_id,
            pointer_digest=expected_pointer_digest,
            deadline_epoch_ms=operation_deadline_epoch_ms,
            owner=lambda: scope._run_while_active(attempt.run),
            reread=lambda: scope._run_while_active(attempt.inspect_finished),
        )


def resume_refresh_attempt(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    runtime_scope,
    snapshot,
    validation,
    storage_provider,
):
    """Restore only local completion state; this entry never builds or invokes a token transport."""
    operation = next(
        o
        for o in snapshot.operations
        if o.record.payload["operation_id"] == validation.payload["operation_id"]
    )
    attempt = _RefreshAttempt(
        home,
        plugin_source_roots,
        mounted_runtime,
        operation.record.payload["connection_id"],
        None,
        None,
        storage_provider=storage_provider,
    )
    attempt._before, attempt._operation = snapshot, operation.record
    attempt._runtime_scope = runtime_scope
    attempt._effect = next(
        e for e in snapshot.effects if e.record.digest == validation.payload["invocation_digest"]
    )
    attempt._invocation = attempt._effect.record
    attempt._approval = next(
        a for a in snapshot.approvals if a.digest == validation.payload["approval_record_digest"]
    )
    attempt._ceremony_operation = next(
        o
        for o in snapshot.operations
        if o.record.payload["operation_id"] == attempt._approval.payload["operation_id"]
    )
    attempt._ceremony_effect = next(
        e
        for e in snapshot.effects
        if e.pending is not None
        and e.record.payload["operation_id"] == attempt._approval.payload["operation_id"]
        and e.record.kind == "code_exchange"
    )
    attempt._owner = OAuthWriterOwner(
        home=attempt._home, authorization_id=snapshot.authorization_id
    )
    try:
        p = OAUTH_TOKEN_REFRESH
        attempt._runtime = mounted_runtime.loading_result_for_host(
            app_home=attempt._home, source_roots=plugin_source_roots
        )
        attempt._route = _seal_exact_provider_runtime_route(
            runtime_snapshot=attempt._runtime,
            provider_id=p.provider_id,
            provider_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            capability_name=p.capability_name,
            risk_class=RiskClass(p.risk_class),
            contract_steward_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            contract_id=p.contract_id,
            contract_digest=p.contract_digest,
            require_context=True,
        )
        if attempt._route._activation_snapshot[1:] != tuple(
            attempt._invocation.payload[k]
            for k in ("activated_manifest_digest", "runtime_artifact_revision")
        ):
            raise OAuthRefreshUnavailable
        return attempt
    except BaseException:
        attempt.close()
        raise


class _RefreshAttempt:
    def __init__(
        self,
        home,
        roots,
        mounted,
        connection_id,
        pointer_digest,
        dependent_deadline,
        *,
        vault=None,
        storage_provider,
    ):
        self._home, self._roots, self._mounted = resolve_home(home), roots, mounted
        self._connection_id, self._expected_pointer = connection_id, pointer_digest
        self._dependent_deadline = dependent_deadline
        self._vault = vault
        self._operation = self._invocation = self._effect = self._before = self._route = None
        self._runtime = self._runtime_scope = self._validated_result = None
        self._source_reference = self._environment = None
        self._closed = self._uncertain = False
        self._end = None
        self._owner = None
        self._provider = connection_storage(storage_provider)
        self._resources = ExitStack()
        self._phase_reader = self._confirmation_reader = None
        self._closed_storage = self._closed_read_storage = None
        self._closed_history = None
        self._planned_operation_id, self._planned_effect_id = str(uuid4()), str(uuid4())

    @property
    def operation_id(self):
        return self._operation.payload["operation_id"]

    def close(self):
        self._closed = True
        self._resources.close()
        self._closed_storage = self._closed_read_storage = None
        if self._owner is not None:
            self._owner.close()
            self._owner = None

    def inspect_finished(self):
        def denied(*args):
            raise OAuthRefreshUnavailable

        with self._provider.session(readonly=True) as storage, storage.read_snapshot():
            store = storage.authorization_ceremony_store(
                require_parents_current=denied,
                require_presenter_decision=denied,
                require_coordinator_start=denied,
            )
            current = store.get_current_for_connection(
                self._connection_id, OAUTH_AUTHORIZATION_PROFILE_ID
            )
            if (
                current is None
                or current.lifecycle.state != "ready"
                or current.pointer is None
                or current.lease.operation_id is not None
                or current.lease.unresolved
            ):
                raise OAuthRefreshUnavailable
            validation = next(
                v
                for v in current.validations
                if v.digest == current.pointer["validation_fact_digest"]
            )
            if (
                validation.payload["candidate_metadata"]["expires_at_epoch_ms"]
                <= self._dependent_deadline + 60000
            ):
                raise OAuthRefreshUnavailable
            return current

    @contextmanager
    def _phase(self, *, writer, live):
        if live:
            self._runtime_current()
            if self._runtime is None:
                self._runtime = self._mounted.loading_result_for_host(
                    app_home=self._home, source_roots=self._roots
                )
        if self._confirmation_reader is None:
            self._confirmation_reader = self._provider.preparation_reader()
            self._resources.callback(self._confirmation_reader.close)
        source_fence = (
            _borrow_observed_runtime_sources(
                home=self._home,
                plugin_source_roots=self._roots,
                mounted_runtime=self._mounted,
                runtime=self._runtime,
            )
            if live
            else nullcontext(None)
        )
        with (
            self._provider.phase_session(readonly=not writer) as owner,
            source_fence as source_inputs,
        ):
            facts = None

            def acquire(storage, scope):
                nonlocal facts
                if self._phase_reader is None:
                    self._phase_reader = storage.oauth_refresh_reader()
                observation, facts = self._phase_reader.acquire(
                    storage,
                    connection_id=self._connection_id,
                    profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
                    operation_id=None if self._operation is None else self.operation_id,
                    plugin_ids=() if source_inputs is None else source_inputs.plugin_ids,
                    runtime_cursor=None if source_inputs is None else source_inputs.cursor,
                    live=live,
                    planned_operation_id=self._planned_operation_id
                    if self._operation is None
                    else None,
                    planned_effect_id=self._planned_effect_id if self._operation is None else None,
                    fresh_after_epoch_ms=(
                        self._dependent_deadline + 60000
                        if self._operation is None and type(self._dependent_deadline) is int
                        else None
                    ),
                )
                if facts.source_reference is not None:
                    self._source_reference = facts.source_reference
                return observation, facts

            def confirm(cursor):
                if source_inputs is not None:
                    source_inputs.require_current()
                current = self._confirmation_reader.observe_phase(facts.confirmation, cursor=cursor)
                if not facts.frontier.same_dependencies(current):
                    raise OAuthRefreshUnavailable
                if live:
                    self._runtime_current()
                    source_inputs.require_current()
                if self._owner is not None:
                    self._owner.require_current()
                return current.storage_observation

            with owner.observation_phase(acquire, confirm, writer=writer) as (
                storage,
                scope,
                admitted_facts,
            ):
                yield (
                    storage,
                    scope,
                    admitted_facts,
                    None if source_inputs is None else source_inputs.source_inputs,
                )

    def _writer(self, work, *, live=True, result_commitment=None):
        def execute():
            if self._operation is not None:
                if self._owner is None:
                    raise OAuthRefreshUnavailable
                self._owner.require_current()
            with self._phase(writer=True, live=live) as (storage, scope, facts, source_inputs):

                def resolve():
                    approval, source = self._approval, self._source_reference
                    if source is None or facts.inputs is None:
                        raise OAuthRefreshUnavailable
                    return resolve_oauth_discovery_source(
                        storage_session=storage,
                        scope=scope,
                        home=self._home,
                        plugin_source_roots=self._roots,
                        runtime=self._runtime,
                        source_id=source["source_id"],
                        revision=source["source_revision"],
                        consumer_class=source["consumer_class"],
                        connection_id=approval.payload["parents"]["connection_id"],
                        callback_uri=approval.payload["parents"]["registration_record"][
                            "callback_uri"
                        ],
                        _source_inputs=source_inputs,
                        _current_inputs=facts.inputs,
                        _activation_facts=facts.activations,
                    )

                def parents(operation, approval, participant_scope):
                    storage.require_active(participant_scope)
                    if (
                        participant_scope is not scope
                        or operation != self._operation
                        or approval != self._approval
                    ):
                        raise OAuthRefreshUnavailable
                    self._runtime_current()
                    require_saved_ceremony_inputs(
                        inputs=resolve(),
                        operation=self._ceremony_operation.record,
                        approval=approval,
                        pending=self._ceremony_effect.pending,
                    )
                    store.require_recipient_current(self._before.pointer["binding_digest"])
                    if self._invocation is not None:
                        store.require_refresh_grant(
                            authority=self._invocation.payload["authority_scope"],
                            revision=self._invocation.payload["grant_event_revision"],
                        )

                def prohibited(*args):
                    raise OAuthRefreshUnavailable

                store = storage.authorization_ceremony_store(
                    require_parents_current=parents,
                    require_presenter_decision=prohibited,
                    require_coordinator_start=prohibited,
                )

                def current(invocation, operation, approval, lease, participant_scope):
                    if invocation != self._invocation or lease.operation_id != self.operation_id:
                        raise OAuthRefreshUnavailable
                    self._require_policy()

                def result(invocation, trace, participant_scope):
                    storage.require_active(participant_scope)
                    if self._validated_result != (
                        invocation.digest,
                        trace["private_result_commitment_digest"],
                    ):
                        raise OAuthRefreshUnavailable

                with store.observe_current_facts(facts.ceremony) as observed:
                    required_result = result
                    if result_commitment is not None:
                        if self._validated_result != (self._invocation.digest, result_commitment):
                            raise OAuthRefreshUnavailable
                        required_result = observed.result_evidence(
                            self._invocation, result_commitment
                        )
                    effects = store.metadata_effects(
                        require_effect_current=current, require_result=required_result
                    )
                    return work(store, effects, observed, scope, resolve)

        try:
            return self._runtime_scope._run_while_active(execute) if live else execute()
        except TransactionOutcomeUnknownError:
            self._uncertain = True
            raise OAuthRefreshOutcomeUnknown from None

    def _runtime_current(self):
        if (
            self._closed
            or self._uncertain
            or (self._end is not None and time.monotonic() >= self._end)
        ):
            raise OAuthRefreshUnavailable
        if self._route is not None:
            _revalidate_exact_provider_runtime_route(
                runtime_snapshot=self._runtime, seal=self._route
            )

    def _require_policy(self):
        # Only the exact five-field grant admitted above can enter this local broker.
        p = OAUTH_TOKEN_REFRESH
        decision = PermissionBroker(
            active_capabilities=self._runtime.active_capabilities,
            grants=(
                PermissionGrant(
                    OAUTH_STEWARD_PLUGIN_ID, p.capability_name, RiskClass(p.risk_class)
                ),
            ),
        ).decide_for_provider(
            PermissionRequest(OAUTH_STEWARD_PLUGIN_ID, p.capability_name), self._route._provider
        )
        if not decision.allowed:
            raise OAuthRefreshUnavailable

    def _require_custody_active(self):
        """Check the local protocol lifetime; this does not admit an external effect.

        Private reads/writes and each transport boundary acquire current durable
        authority through their own coordinator callbacks. Request comparison,
        form encoding and result commitment only need the still-live exact
        runtime, owner and deadline. They must not reopen the database graph.
        """

        def inspect():
            self._runtime_current()
            self._owner.require_current()
            self._require_policy()

        self._runtime_scope._run_while_active(inspect)

    def _current(self, store):
        snapshot = store.get_current_operation(self.operation_id)
        if snapshot is None or snapshot.authorization_id != self._before.authorization_id:
            raise OAuthRefreshUnavailable
        operation = next((o for o in snapshot.operations if o.record == self._operation), None)
        if (
            operation is None
            or operation.state.stage != "refreshing"
            or snapshot.lease.operation_id != self.operation_id
            or snapshot.lease.unresolved
        ):
            raise OAuthRefreshUnavailable
        return (
            snapshot,
            operation,
            operation_authority(snapshot.approvals, operation, snapshot.binding),
        )

    def _closed_owner(self, *, readonly):
        attribute = "_closed_read_storage" if readonly else "_closed_storage"
        owner = getattr(self, attribute)
        if owner is None:
            owner = self._resources.enter_context(
                self._provider.oauth_refresh_session(
                    readonly=readonly,
                    expected_history=self._closed_history,
                )
            )
            setattr(self, attribute, owner)
            if not readonly and self._closed_read_storage is not None:
                owner.share_oauth_refresh_selectors(self._closed_read_storage)
        return owner

    @contextmanager
    def _closed_sources(self):
        self._runtime_current()
        if self._runtime is None:
            self._runtime = self._mounted.loading_result_for_host(
                app_home=self._home, source_roots=self._roots
            )
        with _borrow_observed_runtime_sources(
            home=self._home,
            plugin_source_roots=self._roots,
            mounted_runtime=self._mounted,
            runtime=self._runtime,
        ) as borrowed:
            if self._closed_history is not None and self._closed_history != borrowed.history:
                raise OAuthRefreshUnavailable
            self._closed_history = borrowed.history
            yield borrowed
            borrowed.require_current()
            if self._owner is not None:
                self._owner.require_current()

    @contextmanager
    def _closed_facts(self):
        with self._closed_sources() as borrowed:
            initial = self._operation is None
            result = self._closed_owner(readonly=True).read_oauth_refresh_current(
                ReadRefreshCurrent(
                    connection_id=self._connection_id,
                    profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
                    operation_id=None if initial else self.operation_id,
                    plugin_ids=borrowed.plugin_ids,
                    runtime_cursor=borrowed.cursor,
                    planned_operation_id=self._planned_operation_id if initial else None,
                    planned_effect_id=self._planned_effect_id if initial else None,
                    fresh_after_epoch_ms=self._dependent_deadline + 60000 if initial else None,
                    expected_effect=None if initial else self._effect,
                    expected_operation=None if initial else self._operation,
                )
            )
            if result.facts.source_reference is not None:
                self._source_reference = result.facts.source_reference
            yield result, borrowed
            self._runtime_current()

    def _transition(self, request):
        from .refresh_receipts import execute_transition

        return execute_transition(self, request)

    def _check_current(self):
        def inspect():
            self._owner.require_current()
            with self._closed_facts() as (result, borrowed):
                if (
                    result.operation.record != self._operation
                    or result.approval != self._approval
                    or result.current.pointer != self._before.pointer
                    or result.current.binding != self._before.binding
                ):
                    raise OAuthRefreshUnavailable
                inputs = result.facts.inputs
                self._environment.require_current_inputs(
                    source=inputs.source,
                    connection=inputs.connection,
                    connection_revision=inputs.connection_revision,
                    registration=inputs.registration,
                    selection=inputs.selection,
                    activations=result.facts.activations,
                )
                self._require_policy()
                return inputs

        return self._runtime_scope._run_while_active(inspect)

    def _reserve(self):
        return self._runtime_scope._run_while_active(self._reserve_current)

    def _reserve_current(self):
        with self._closed_facts() as (preview, borrowed):
            snapshot, facts = preview.current, preview.facts
            if (
                snapshot is None
                or snapshot.lifecycle.state != "ready"
                or snapshot.lease.operation_id is not None
                or snapshot.binding is None
                or snapshot.pointer is None
                or value_digest(POINTER_SCHEMA_ID, snapshot.pointer) != self._expected_pointer
            ):
                raise OAuthRefreshUnavailable
            now = time.time_ns() // 1_000_000
            if (
                type(self._dependent_deadline) is not int
                or not 0 < self._dependent_deadline - now <= 60000
            ):
                raise OAuthRefreshUnavailable
            validation = next(
                v
                for v in snapshot.validations
                if v.digest == snapshot.pointer["validation_fact_digest"]
            )
            self._metadata = OAuthCredentialBundleMetadata(validation.payload["candidate_metadata"])
            if self._metadata.payload["expires_at_epoch_ms"] > self._dependent_deadline + 60000:
                return snapshot
            if not self._metadata.payload["refresh_available"]:
                raise OAuthRefreshUnavailable
            self._owner = OAuthWriterOwner(
                home=self._home, authorization_id=snapshot.authorization_id
            )
            self._approval = next(
                a
                for a in snapshot.approvals
                if a.digest == snapshot.binding["ceremony_approval_digest"]
            )
            self._ceremony_operation = next(
                o
                for o in snapshot.operations
                if o.record.payload["operation_id"] == self._approval.payload["operation_id"]
            )
            self._ceremony_effect = next(
                e
                for e in snapshot.effects
                if e.record.payload["operation_id"] == self._approval.payload["operation_id"]
                and e.pending is not None
                and e.record.kind == "code_exchange"
            )
            package = OAUTH_TOKEN_REFRESH
            self._route = _seal_exact_provider_runtime_route(
                runtime_snapshot=self._runtime,
                provider_id=package.provider_id,
                provider_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
                capability_name=package.capability_name,
                risk_class=RiskClass(package.risk_class),
                contract_steward_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
                contract_id=package.contract_id,
                contract_digest=package.contract_digest,
                require_context=True,
            )
            if self._route._activation_snapshot[1:] != tuple(
                self._ceremony_effect.record.payload[k]
                for k in ("activated_manifest_digest", "runtime_artifact_revision")
            ):
                raise OAuthRefreshUnavailable
            source = self._source_reference
            inputs = inspect_oauth_discovery_source(
                storage_session=None,
                home=self._home,
                plugin_source_roots=self._roots,
                runtime=self._runtime,
                source_id=source["source_id"],
                revision=source["source_revision"],
                consumer_class=source["consumer_class"],
                connection_id=self._connection_id,
                callback_uri=self._approval.payload["parents"]["registration_record"][
                    "callback_uri"
                ],
                _source_inputs=borrowed.source_inputs,
                _current_inputs=facts.inputs,
                _activation_facts=facts.activations,
                _observed_history=facts.frontier.storage_observation.history,
            )
            self._environment = prepare_refresh_environment(
                inputs=inputs,
                approval=self._approval,
                activation_facts=facts.activations,
                runtime_cursor=borrowed.cursor,
                runtime_history=facts.frontier.storage_observation.history,
                publication_plugin_ids=borrowed.plugin_ids,
                refresh_provider=self._route._provider,
                refresh_caller=ActivePluginDescriptor(
                    OAUTH_STEWARD_PLUGIN_ID,
                    self._runtime.active_capabilities.required_by_plugin(OAUTH_STEWARD_PLUGIN_ID),
                ),
            )
            self._environment.require_parents(
                operation=self._ceremony_operation.record,
                approval=self._approval,
                pending=self._ceremony_effect.pending,
            )
        self._end = time.monotonic() + min(30000, self._dependent_deadline - now) / 1000
        result = self._transition(
            ReserveRefresh(
                self._planned_operation_id,
                self._planned_effect_id,
                secrets.token_hex(32),
                value_digest(
                    "connection.authorization.oauth.refresh_owner.v1", secrets.token_hex(32)
                ),
                now,
                self._dependent_deadline,
                self._expected_pointer,
            )
        )
        self._before = result.before
        if result.reservation is not None:
            reserved = result.reservation
            self._operation, self._invocation = reserved.operation, reserved.invocation
            self._metadata, self._approval = reserved.metadata, reserved.approval
            self._ceremony_operation, self._ceremony_effect = (
                reserved.ceremony_operation,
                reserved.ceremony_effect,
            )
            self._effect = next(e for e in result.value.effects if e.record == self._invocation)
        return result.value

    def _record_vault(self, item, successor, evidence):
        def record(store, effects, observed, scope, resolve):
            selected = item
            if selected is None:
                current, _, _ = self._current(store)
                entries = tuple(
                    entry
                    for entry in current.custody
                    if entry.record["operation_id"] == self.operation_id
                    and entry.record["bundle_kind"] == "credential"
                )
                if len(entries) != 1:
                    raise OAuthRefreshUnavailable
                selected = entries[0]

            def proved(actual, status, digest, scope):
                if (actual, status, digest) != (selected, successor, evidence):
                    raise OAuthRefreshUnavailable

            return store.observe_custody(
                scope=scope,
                expected=selected,
                successor=successor,
                operation_id=self.operation_id,
                evidence_digest=evidence,
                require_evidence=(
                    observed.custody_evidence(selected, successor, evidence)
                    if item is None
                    else proved
                ),
            )

        return self._writer(record, live=False)

    def _material(self, observation, issued, previous_refresh):
        observation = dict(observation)
        if observation["refresh_token"] is None:
            observation["refresh_token"] = previous_refresh.reveal()
        o, b = self._operation.payload, self._before.binding
        metadata = OAuthCredentialBundleMetadata(
            {
                "schema_id": BUNDLE_METADATA_SCHEMA_ID,
                "schema_version": 1,
                "authorization_id": o["authorization_id"],
                "operation_id": o["operation_id"],
                "generation": b["generation"],
                "bundle_revision": o["lease_generation"],
                "resource_indicator_digest": b["parent_bindings"]["resource_indicator_digest"],
                "granted_scopes": observation["scopes"],
                "refresh_available": True,
                "issued_at_epoch_ms": issued,
                "expires_at_epoch_ms": issued + observation["expires_in"] * 1000,
            }
        )
        return OAuthCredentialSecrets(metadata=metadata, observation=observation)

    def run(self):
        vault = OAuthCredentialVault() if self._vault is None else OAuthCredentialVault(self._vault)
        custody = material = private = refresh = prior = None
        started, phase = time.monotonic(), "reservation"
        try:
            reserved = self._reserve()
            if self._effect is None:
                return reserved
            request = self._invocation.request
            registration = self._approval.payload["parents"]["registration_record"]
            endpoint = self._approval.payload["parents"]["network_binding"]["endpoints"][
                "token_endpoint"
            ]["uri"]

            def parameters():
                nonlocal prior, refresh
                prior = vault.read_candidate(
                    connection_id=self._connection_id,
                    metadata=self._metadata,
                    require_current=self._check_current,
                )
                refresh = prior.take_refresh_token()
                return OAuthPrivateTokenParameters(
                    request,
                    parameters={
                        "token_endpoint": endpoint,
                        "client_id": registration["client_id"],
                        "client_auth_method": registration["token_endpoint_auth_method"],
                        "client_secret": read_refresh_client_secret(
                            registration=self._environment.registration,
                            require_current=self._check_current,
                        ),
                        "resource": registration["protected_resource"],
                        "scope": " ".join(self._before.binding["granted_scopes"]),
                        "grant_type": "refresh_token",
                        "refresh_token": refresh.reveal(),
                    },
                )

            def mark(commitment):
                if commitment != request.digest:
                    raise OAuthRefreshUnavailable
                self._effect = self._transition(
                    DispatchRefresh(self._operation, self._invocation, self._effect)
                ).value

            def dispatched(proposed, uri):
                if proposed != request or uri != endpoint or not self._effect.state.dispatched:
                    raise OAuthRefreshUnavailable
                self._check_current()

            transport = OAuthTokenHttpTransport(
                request=request,
                source_uri=endpoint,
                resolver=OAuthPublicDnsResolver(),
                require_authorized_dispatch=dispatched,
            )
            custody = OAuthTokenCustody(
                request=request,
                # Custody's protocol guards retain local lifetime checks.
                # parameters(), mark() and the sealed transport independently
                # own fresh database admission at their actual effect boundary.
                require_current=self._require_custody_active,
                mark_dispatch=mark,
                load_parameters=parameters,
                post_once=transport.post_once,
            )
            phase = "provider_call"
            response = self._route._handler_callable(request, custody.context)
            phase = "response_validation"
            commitment, private = custody.finish(
                OAuthTokenRefreshResponse(getattr(response, "payload", response))
            )
            self._validated_result = (self._invocation.digest, commitment)
            phase = "effect_trace"
            self._effect = self._transition(
                TraceRefresh(self._operation, self._invocation, self._effect, commitment)
            ).value
            observation = private.consume_for(request)
            if observation["response_kind"] == "error":
                return _settle_failure(
                    self,
                    material=None,
                    diagnostic_code="token_rejected",
                    protocol_error_code=observation["diagnostic_code"],
                )
            material = self._material(observation, custody.dispatched_at_epoch_ms, refresh)
            phase = "candidate_write"
            evidence = vault.write_candidate(
                connection_id=self._connection_id,
                material=material,
                require_current=self._check_current,
            )
            if tuple(material.metadata.payload["granted_scopes"]) != tuple(
                self._before.binding["granted_scopes"]
            ):
                # Scope-ineligible material cannot enter candidate validation.
                self._transition(RecordRefreshCustody(self._operation, self._invocation, evidence))
                return _settle_failure(self, material=material, diagnostic_code="scope_changed")

            phase = "candidate_validation"
            validation = self._transition(
                ValidateRefreshCandidate(
                    self._operation, self._invocation, material.metadata, evidence
                )
            ).value
            # Retain separately durable eligibility for local recovery; publish
            # and settle together without an intervening external effect.
            phase = "publication"
            result = self._transition(
                PublishRefreshCandidate(
                    self._operation, self._invocation, material.metadata, evidence, validation
                )
            ).value
            self._closed = True
            return result
        except Exception as error:
            report_token_failure(
                kind="refresh",
                operation=self._operation,
                phase=phase,
                started=started,
                deadline=self._end,
                error=error,
            )
            if getattr(self, "_committed_publication", None) is not None:
                raise OAuthRefreshUnavailable from None
            if self._uncertain:
                raise OAuthRefreshOutcomeUnknown from None
            if self._effect is not None:
                if self._effect.state.dispatched:
                    if material is None and custody is not None and refresh is not None:
                        captured = custody.quarantine_observation()
                        if captured is not None:
                            observed = captured.consume_for(self._invocation.request)
                            if observed["response_kind"] == "candidate":
                                material = self._material(
                                    observed, custody.dispatched_at_epoch_ms, refresh
                                )
                            captured.close()
                    entry = _candidate_entry(self, inspect=self._writer)
                    if material is not None and entry.state.status == "reserved":
                        try:

                            def held():
                                if _candidate_entry(self, inspect=self._writer) != entry:
                                    raise OAuthRefreshUnavailable

                            evidence = vault.write_candidate(
                                connection_id=self._connection_id,
                                material=material,
                                require_current=held,
                            )
                            self._record_vault(entry, "written", evidence)
                        except Exception:
                            pass  # Keep the reserved coordinate when the write cannot be proved.
                    return _settle_failure(
                        self, material=material, diagnostic_code="refresh_outcome_unknown"
                    )
                entry = _candidate_entry(self, inspect=self._writer)
                evidence = vault.prove_absence(
                    connection_id=self._connection_id,
                    record=entry.record,
                    require_current=lambda: self._writer(
                        lambda s, *args: self._current(s) and None, live=False
                    ),
                )
                self._record_vault(entry, "deletion_pending", evidence)
                self._record_vault(
                    _candidate_entry(self, inspect=self._writer), "proven_deleted", evidence
                )
                return self._writer(
                    lambda store, effects, admission, scope, resolve: store.cancel_refresh(
                        scope=scope, expected_operation=self._current(store)[1]
                    ),
                    live=False,
                )
            raise OAuthRefreshUnavailable from None
        finally:
            try:
                for capsule in (custody, material, private, prior):
                    if capsule is not None:
                        capsule.close()
                refresh = None
            finally:
                self.close()
