"""One proactive same-generation refresh, with private custody and no reactive replay."""

import secrets
import time
from contextlib import closing, nullcontext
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
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.authorizations.ceremony.callback import saved_source
from branespace.app.services.governance.authorizations.ceremony.exchange import (
    _candidate_entry,
    _client_secret,
    _settle_failure,
)
from branespace.app.services.governance.authorizations.ceremony.review import (
    require_saved_ceremony_inputs,
)
from branespace.app.services.governance.authorizations.ceremony.sources import (
    resolve_oauth_discovery_source,
)
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialSecrets,
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.custody.token import OAuthTokenCustody
from branespace.app.services.governance.authorizations.lifecycle.refresh_diagnostics import (
    report_refresh_failure,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.governance.authorizations.ceremony_records import (
    operation_authority,
)
from branespace.data_layer.sqlite.governance.authorizations.custody import observe_custody
from branespace.data_layer.sqlite.governance.authorizations.metadata_effects import (
    SQLiteAuthorizationMetadataEffectStore,
)
from branespace.data_layer.sqlite.governance.authorizations.refresh import (
    cancel_refresh,
    require_refresh_grant,
    reserve_refresh,
)
from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
    require_recipient_current,
)
from branespace.data_layer.sqlite.governance.authorizations.writer import SQLiteAuthorizationWriter
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.permissions import (
    PermissionGrant,
    PermissionRequest,
    RiskClass,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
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
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    MAINTENANCE_SCOPE_SCHEMA_ID,
    REFRESH_SEAL_SCHEMA_ID,
    OAuthRefreshEffect,
    maintenance_scope,
    refresh_grant_key,
    refresh_intent,
    refresh_operation_seal,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata_effects import (
    INVOCATION_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    trace_record,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
    OAuthAuthorizationOperation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import OAuthPrivateTokenParameters


class OAuthRefreshUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_refresh_unavailable")


def refresh_oauth_authorization(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    connection_id,
    expected_pointer_digest,
    operation_deadline_epoch_ms,
    vault=None,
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
    *, home, plugin_source_roots, mounted_runtime, runtime_scope, snapshot, validation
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
        self, home, roots, mounted, connection_id, pointer_digest, dependent_deadline, *, vault=None
    ):
        self._home, self._roots, self._mounted = resolve_home(home), roots, mounted
        self._connection_id, self._expected_pointer = connection_id, pointer_digest
        self._dependent_deadline = dependent_deadline
        self._vault = vault
        self._operation = self._invocation = self._effect = self._before = self._route = None
        self._runtime = self._runtime_scope = self._validated_result = None
        self._closed = self._uncertain = False
        self._end = None
        self._owner = None
        self._database = self._journal_writer = None

    @property
    def operation_id(self):
        return self._operation.payload["operation_id"]

    def close(self):
        self._closed = True
        self._close_database()
        if self._owner is not None:
            self._owner.close()
            self._owner = None

    def _close_database(self):
        if self._database is not None:
            self._database.close()
            self._database = self._journal_writer = None

    def inspect_finished(self):
        def denied(*args):
            raise OAuthRefreshUnavailable

        with closing(connect_readonly_database(database_path(self._home))) as db:
            store = SQLiteAuthorizationCeremonyStore(
                db,
                transactions=SQLiteUnitOfWork(db),
                require_parents_current=denied,
                require_presenter_decision=denied,
                require_coordinator_start=denied,
            )
            current = store.get_for_connection(self._connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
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

    def _writer(self, work, *, live=True):
        def execute():
            if self._operation is not None:
                if self._owner is None:
                    raise OAuthRefreshUnavailable
                self._owner.require_current()
            if live:
                self._runtime_current()
            if self._database is None:
                self._database = connect_existing_database(database_path(self._home))
                self._journal_writer = SQLiteAuthorizationWriter(self._database)
            db = self._database
            transactions = SQLiteUnitOfWork(db)

            def resolve():
                approval = self._approval
                source = saved_source(db, transactions, approval)
                return resolve_oauth_discovery_source(
                    database=db,
                    transactions=transactions,
                    scope=scope,
                    home=self._home,
                    plugin_source_roots=self._roots,
                    runtime=self._mounted.loading_result_for_host(
                        app_home=self._home, source_roots=self._roots
                    ),
                    source_id=source["source_id"],
                    revision=source["source_revision"],
                    consumer_class=source["consumer_class"],
                    connection_id=approval.payload["parents"]["connection_id"],
                    callback_uri=approval.payload["parents"]["registration_record"]["callback_uri"],
                    _source_inputs=source_inputs,
                )

            def parents(operation, approval, participant_scope):
                transactions.require_active_for_connection(participant_scope, connection=db)
                if operation != self._operation or approval != self._approval:
                    raise OAuthRefreshUnavailable
                self._runtime_current()
                inputs = resolve()
                require_saved_ceremony_inputs(
                    inputs=inputs,
                    operation=self._ceremony_operation.record,
                    approval=approval,
                    pending=self._ceremony_effect.pending,
                )
                require_recipient_current(db, transactions, self._before.pointer["binding_digest"])
                if self._invocation is not None:
                    require_refresh_grant(
                        db,
                        authority=self._invocation.payload["authority_scope"],
                        revision=self._invocation.payload["grant_event_revision"],
                    )

            def prohibited(*args):
                raise OAuthRefreshUnavailable

            store = SQLiteAuthorizationCeremonyStore(
                db,
                transactions=transactions,
                require_parents_current=parents,
                require_presenter_decision=prohibited,
                require_coordinator_start=prohibited,
            )

            def current(invocation, operation, approval, lease, participant_scope):
                # The effect store checks these parents before and after this
                # callback; this participant owns only effect identity and policy.
                if invocation != self._invocation or lease.operation_id != self.operation_id:
                    raise OAuthRefreshUnavailable
                self._require_policy()

            def result(invocation, trace, participant_scope):
                transactions.require_active_for_connection(participant_scope, connection=db)
                if self._validated_result != (
                    invocation.digest,
                    trace["private_result_commitment_digest"],
                ):
                    raise OAuthRefreshUnavailable

            effects = SQLiteAuthorizationMetadataEffectStore(
                store, require_effect_current=current, require_result=result
            )
            # Borrow inert release declarations only. Current source, connection,
            # registration, grant and recipient checks still run in this writer.
            # Both publication checks complete before this transaction commits;
            # rejection must roll back its dispatch/publication mutation too.
            source_fence = (
                _borrow_published_runtime_sources(
                    home=self._home,
                    plugin_source_roots=self._roots,
                    mounted_runtime=self._mounted,
                    runtime=self._mounted.loading_result_for_host(
                        app_home=self._home, source_roots=self._roots
                    ),
                )
                if live
                else nullcontext(None)
            )
            with self._journal_writer.transaction(store) as scope, source_fence as source_inputs:
                return work(store, effects, None, scope, resolve)

        try:
            return self._runtime_scope._run_while_active(execute) if live else execute()
        except TransactionOutcomeUnknownError:
            self._uncertain = True
            raise OAuthRefreshUnavailable from None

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

    def _current(self, store):
        snapshot = store.get_authorization(self._before.authorization_id)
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

    def _check_current(self):
        def check(store, effects, admission, scope, resolve):
            snapshot, operation, approval = self._current(store)
            if snapshot.pointer != self._before.pointer or snapshot.binding != self._before.binding:
                raise OAuthRefreshUnavailable
            effects._admit(scope, snapshot, operation, approval, self._invocation)

        self._writer(check)

    def _reserve(self):
        def reserve(store, effects, admission, scope, resolve):
            snapshot = store.get_for_connection(self._connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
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
            self._before = snapshot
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
            authority = maintenance_scope(binding=snapshot.binding, approval=self._approval)
            revision = require_refresh_grant(store._db, authority=authority)
            package = OAUTH_TOKEN_REFRESH
            self._runtime = self._mounted.loading_result_for_host(
                app_home=self._home, source_roots=self._roots
            )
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
            self._end = time.monotonic() + min(30000, self._dependent_deadline - now) / 1000
            original = self._ceremony_operation.record.payload
            self._operation = OAuthAuthorizationOperation(
                {
                    **original,
                    "operation_id": str(uuid4()),
                    "operation_kind": "refresh",
                    "predecessor_state": "ready",
                    "expected_authorization_revision": snapshot.lifecycle.revision,
                    "lease_generation": snapshot.lease.generation + 1,
                    "owner_digest": value_digest(
                        "connection.authorization.oauth.refresh_owner.v1", secrets.token_hex(32)
                    ),
                    "request_commitment_digest": refresh_intent(
                        scope=authority, pointer=snapshot.pointer, grant_event_revision=revision
                    ),
                    "deadline_epoch_ms": min(now + 30000, self._dependent_deadline),
                }
            )
            self._invocation = self._prepare_effect(authority, revision)
            self._require_policy()
            result = reserve_refresh(
                store,
                scope=scope,
                expected=snapshot,
                operation=self._operation,
                invocation=self._invocation,
                require_current=lambda *args: self._require_policy(),
            )
            self._effect = result.effects[-1]
            return result

        return self._writer(reserve)

    def _prepare_effect(self, authority, revision):
        p, o = OAUTH_TOKEN_REFRESH, self._operation.payload
        v = {
            "schema_id": INVOCATION_SCHEMA_ID,
            "schema_version": 1,
            "effect_id": str(uuid4()),
            **{
                k: o[k]
                for k in (
                    "operation_id",
                    "authorization_id",
                    "lease_generation",
                    "deadline_epoch_ms",
                )
            },
            "operation_revision": 2,
            "caller_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
            "capability_name": p.capability_name,
            "provider_id": p.provider_id,
            "provider_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
            "contract_steward_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
            "contract_id": p.contract_id,
            "contract_digest": p.contract_digest,
            "risk_class": p.risk_class,
            "activated_manifest_digest": self._route._activation_snapshot[1],
            "runtime_artifact_revision": self._route._activation_snapshot[2],
            "authority_scope_schema_id": MAINTENANCE_SCOPE_SCHEMA_ID,
            "authority_scope": authority,
            "authority_scope_digest": refresh_grant_key(authority)["authority_scope_digest"],
            "operation_seal_schema_id": REFRESH_SEAL_SCHEMA_ID,
            "nonce": secrets.token_hex(32),
            "credential_revision": self._before.pointer["bundle_revision"],
            "credential_pointer_digest": self._expected_pointer,
            "grant_event_revision": revision,
        }
        v["operation_seal_digest"] = refresh_operation_seal(v)
        return OAuthRefreshEffect(v)

    def _record_vault(self, item, successor, evidence):
        def proved(actual, status, digest, scope):
            if (actual, status, digest) != (item, successor, evidence):
                raise OAuthRefreshUnavailable

        return self._writer(
            lambda store, effects, admission, scope, resolve: observe_custody(
                store,
                scope=scope,
                expected=item,
                successor=successor,
                operation_id=self.operation_id,
                evidence_digest=evidence,
                require_evidence=proved,
            ),
            live=False,
        )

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
                        "client_secret": _client_secret(self, self._approval),
                        "resource": registration["protected_resource"],
                        "scope": " ".join(self._before.binding["granted_scopes"]),
                        "grant_type": "refresh_token",
                        "refresh_token": refresh.reveal(),
                    },
                )

            def mark(commitment):
                if commitment != request.digest:
                    raise OAuthRefreshUnavailable
                self._effect = self._writer(
                    lambda store, effects, admission, scope, resolve: effects.dispatch(
                        scope=scope, expected=self._effect
                    )
                )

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
                require_current=self._check_current,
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
            self._effect = self._writer(
                lambda store, effects, admission, scope, resolve: effects.trace(
                    scope=scope,
                    expected=self._effect,
                    trace=trace_record(self._effect, result_commitment_digest=commitment),
                )
            )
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
            self._record_vault(_candidate_entry(self), "written", evidence)
            if tuple(material.metadata.payload["granted_scopes"]) != tuple(
                self._before.binding["granted_scopes"]
            ):
                return _settle_failure(self, material=material, diagnostic_code="scope_changed")

            def proof(validation, scope):
                if (
                    validation.payload["candidate_metadata"] != material.metadata.payload
                    or evidence is None
                ):
                    raise OAuthRefreshUnavailable

            def validate(store, effects, admission, scope, resolve):
                _, operation, _ = self._current(store)
                return store.validate_candidate(
                    scope=scope,
                    expected_operation=operation,
                    candidate=material.metadata,
                    require_evidence=proof,
                )

            phase = "candidate_validation"
            validation = self._writer(validate)
            phase = "publication"
            self._writer(
                lambda store, effects, admission, scope, resolve: store.publish_candidate(
                    scope=scope, validation=validation, require_evidence=proof
                )
            )
            phase = "settlement"
            result = self._writer(
                lambda store, effects, admission, scope, resolve: store.settle_published(
                    scope=scope, expected_operation=self._current(store)[1]
                ),
                live=False,
            )
            self._closed = True
            return result
        except Exception as error:
            report_refresh_failure(
                operation=self._operation,
                phase=phase,
                started=started,
                deadline=self._end,
                error=error,
            )
            if self._uncertain:
                raise OAuthRefreshUnavailable from None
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
                    entry = _candidate_entry(self)
                    if material is not None and entry.state.status == "reserved":
                        try:

                            def held():
                                if _candidate_entry(self) != entry:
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
                entry = _candidate_entry(self)
                evidence = vault.prove_absence(
                    connection_id=self._connection_id,
                    record=entry.record,
                    require_current=lambda: self._writer(
                        lambda s, *args: self._current(s) and None, live=False
                    ),
                )
                self._record_vault(entry, "deletion_pending", evidence)
                self._record_vault(_candidate_entry(self), "proven_deleted", evidence)
                return self._writer(
                    lambda store, effects, admission, scope, resolve: cancel_refresh(
                        store, scope=scope, expected_operation=self._current(store)[1]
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
