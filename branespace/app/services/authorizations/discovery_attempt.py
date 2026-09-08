"""Finite host-owned metadata discovery prefix. No browser, callback or credentials.

The internal context keeps its exclusive attempt across both reads. Until the
credential ceremony is connected, leaving it explicitly cleans up this prefix;
there is deliberately no public Connect command advertising OAuth readiness.
"""

from __future__ import annotations

import time
from contextlib import closing, contextmanager
from pathlib import Path

from branespace.app.runtime.oauth_metadata_http import (
    OAuthMetadataHttpTransport,
    OAuthPublicDnsResolver,
)
from branespace.app.runtime.oauth_registration_terminal import (
    review_oauth_metadata_discovery,
    select_oauth_metadata_adapter,
)
from branespace.app.services.authorizations.client_registrations import oauth_callback_uri
from branespace.app.services.authorizations.discovery_review import OAuthDiscoveryOptions
from branespace.app.services.authorizations.discovery_sources import resolve_oauth_discovery_source
from branespace.app.services.authorizations.metadata_effect_admission import (
    OAuthMetadataEffectAdmission,
)
from branespace.app.services.authorizations.oauth_metadata_custody import OAuthMetadataCustody
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.app.services.plugin_runtime.authorization_metadata import (
    normalize_authorization_metadata,
)
from branespace.app.services.plugin_runtime.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.authorizations.ceremonies import SQLiteAuthorizationCeremonyStore
from branespace.data_layer.sqlite.authorizations.metadata_effects import (
    SQLiteAuthorizationMetadataEffectStore,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_METADATA_READ,
    OAUTH_STEWARD_PLUGIN_ID,
    OAuthMetadataReadResponse,
    OAuthPublicMetadataRequest,
    canonical_oauth_issuer,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._effect_events import (
    trace_record,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._issuer_candidates import (
    OAuthAuthorizationServerCandidates,
    OAuthIssuerSelectionProof,
    require_resource_header_method,
)

_COMMAND = "connection.authorization.oauth.connect"
_POLICY = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, ("local.cli",)),))


class OAuthDiscoveryUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_discovery_unavailable")


class OAuthDiscoveryDeclined(RuntimeError):
    def __init__(self):
        super().__init__("oauth_discovery_declined")


class OAuthDiscoveryOutcomeUnknown(RuntimeError):
    def __init__(self, operation_id):
        super().__init__("oauth_discovery_outcome_unknown")
        self.operation_id = operation_id


@contextmanager
def open_oauth_metadata_discovery(
    *, home, plugin_source_roots, mounted_runtime, core_port, source_id, expected_source_revision
):
    """Trusted controlling-terminal entry to the internal, initial-authorization prefix."""
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise OAuthDiscoveryUnavailable
    attempt = _DiscoveryAttempt(
        home, plugin_source_roots, mounted_runtime, core_port, source_id, expected_source_revision
    )
    with mounted_runtime.open_operation_scope() as runtime_scope:
        attempt._runtime_scope = runtime_scope
        try:
            attempt.start()
            yield attempt
        except OAuthDiscoveryDeclined, OAuthDiscoveryOutcomeUnknown:
            raise
        except Exception:
            if attempt._uncertain:
                raise OAuthDiscoveryOutcomeUnknown(attempt.operation_id) from None
            raise OAuthDiscoveryUnavailable from None
        finally:
            attempt.close()


class _DiscoveryAttempt:
    def __init__(self, home, roots, mounted, port, source_id, revision):
        self._home = resolve_home(home)
        self._roots = tuple(Path(root).resolve() for root in roots)
        self._mounted, self._callback = mounted, oauth_callback_uri(port)
        self._source_id, self._revision = source_id, revision
        self._runtime_scope = self._runtime = self._route = self._review = None
        self._decision = self._consume_expected = self._invocation = self._effect = None
        self._validated_result = self._resource_document = None
        self._candidates = None
        self._issuer_proof = self._issuer_proof_monotonic_end = None
        self._discovery_deadline_ms = self._discovery_monotonic_end = None
        self._entered = self._reserved = self._uncertain = self._closed = False
        self._reason = "interrupted_before_exchange"

    @property
    def operation_id(self):
        return None if self._review is None else self._review.operation.payload["operation_id"]

    def start(self):
        if self._entered:
            raise OAuthDiscoveryUnavailable
        self._entered = True
        _POLICY.require_allowed(CommandRequest(_COMMAND, "local.cli", "local.node.operator"))
        self._runtime = self._mounted.loading_result_for_host(
            app_home=self._home, source_roots=self._roots
        )
        self._route = _seal_exact_provider_runtime_route(
            runtime_snapshot=self._runtime,
            provider_id=OAUTH_METADATA_READ.provider_id,
            provider_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            capability_name=OAUTH_METADATA_READ.capability_name,
            risk_class=RiskClass.HIGH,
            contract_steward_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            contract_id=OAUTH_METADATA_READ.contract_id,
            contract_digest=OAUTH_METADATA_READ.contract_digest,
            require_context=True,
        )

        def prepare_options(store, effects, admission, scope, resolve):
            inputs = resolve()
            current = store.get_for_connection(
                inputs.origin.connection_id, inputs.registration.payload["authorization_profile_id"]
            )
            return OAuthDiscoveryOptions.prepare(inputs, current)

        options = self._writer(prepare_options)
        selected = select_oauth_metadata_adapter(snapshot=options.snapshot)
        if selected is None:
            raise OAuthDiscoveryDeclined
        self._review = options.choose(selected)
        self._writer(
            lambda store, effects, admission, scope, resolve: store.prepare(
                scope=scope,
                operation=self._review.operation,
                approval=self._review.approval,
            )
        )
        self._reserved = True
        accepted = review_oauth_metadata_discovery(
            display=self._review.display, approval=self._review.approval
        )
        if type(accepted) is not bool:
            raise OAuthDiscoveryUnavailable
        successor = "approved" if accepted else "denied"
        self._decision = (
            self._review.approval,
            self._review.approval.transition(expected=self._review.approval, successor=successor),
        )
        decided = self._writer(
            lambda store, effects, admission, scope, resolve: store.decide(
                scope=scope,
                expected=self._review.approval,
                successor=successor,
            )
        )
        self._decision = None
        if not accepted:
            self._reason = "denied"
            raise OAuthDiscoveryDeclined
        self._consume_expected = next(
            a for a in decided.approvals if a.payload["operation_id"] == self.operation_id
        )
        self._discovery_deadline_ms = min(
            self._review.approval.payload["deadline_epoch_ms"], time.time_ns() // 1_000_000 + 60000
        )
        self._discovery_monotonic_end = min(options.monotonic_end, time.monotonic() + 60)
        self._writer(
            lambda store, effects, admission, scope, resolve: store.consume(
                scope=scope, expected=self._consume_expected
            )
        )
        self._consume_expected = None

    def _writer(self, work, *, live=True):
        def execute():
            if live:
                if self._closed or self._uncertain:
                    raise OAuthDiscoveryUnavailable
                _revalidate_exact_provider_runtime_route(
                    runtime_snapshot=self._runtime, seal=self._route
                )
            with closing(connect_existing_database(database_path(self._home))) as db:
                transactions = SQLiteUnitOfWork(db)

                def resolve():
                    return resolve_oauth_discovery_source(
                        database=db,
                        transactions=transactions,
                        scope=scope,
                        home=self._home,
                        plugin_source_roots=self._roots,
                        runtime=self._mounted.loading_result_for_host(
                            app_home=self._home, source_roots=self._roots
                        ),
                        source_id=self._source_id,
                        revision=self._revision,
                        callback_uri=self._callback,
                    )

                def parents(operation, approval, participant_scope):
                    transactions.require_active_for_connection(participant_scope, connection=db)
                    if participant_scope is not scope or self._review is None:
                        raise OAuthDiscoveryUnavailable
                    self._review.require_records(operation, approval)
                    if resolve() != self._review.options.inputs:
                        raise OAuthDiscoveryUnavailable
                    self._review.options.require_live()

                def decision(before, after, participant_scope):
                    transactions.require_active_for_connection(participant_scope, connection=db)
                    if self._decision != (before, after):
                        raise OAuthDiscoveryUnavailable

                def start(operation, approval, participant_scope):
                    transactions.require_active_for_connection(participant_scope, connection=db)
                    if self._consume_expected != approval or operation != self._review.operation:
                        raise OAuthDiscoveryUnavailable

                def effect_current(invocation, operation, approval, lease, participant_scope):
                    parents(operation.record, approval, participant_scope)
                    self._require_discovery_budget()
                    if invocation != self._invocation or lease.operation_id != self.operation_id:
                        raise OAuthDiscoveryUnavailable
                    if (
                        invocation.payload["authority_scope"]["metadata_role"]
                        == "authorization_server"
                    ):
                        self._require_resource_document()
                        if self._candidates is None:
                            raise OAuthDiscoveryUnavailable
                        self._candidates.require_invocation(invocation)

                def result(invocation, trace, participant_scope):
                    transactions.require_active_for_connection(participant_scope, connection=db)
                    if self._validated_result != (
                        invocation.digest,
                        trace["private_result_commitment_digest"],
                    ):
                        raise OAuthDiscoveryUnavailable

                store = SQLiteAuthorizationCeremonyStore(
                    db,
                    transactions=transactions,
                    require_parents_current=parents,
                    require_presenter_decision=decision,
                    require_coordinator_start=start,
                )
                admission = (
                    OAuthMetadataEffectAdmission(
                        self._runtime, require_parents_current=effect_current
                    )
                    if live
                    else None
                )
                effects = SQLiteAuthorizationMetadataEffectStore(
                    store,
                    require_effect_current=admission.require_current if live else effect_current,
                    require_result=result,
                )
                with transactions.transaction() as scope:
                    return work(store, effects, admission, scope, resolve)

        try:
            return self._runtime_scope._run_while_active(execute) if live else execute()
        except TransactionOutcomeUnknownError:
            self._uncertain = True
            raise OAuthDiscoveryOutcomeUnknown(self.operation_id) from None

    def _current(self, store):
        current = store.get_authorization(self._review.operation.payload["authorization_id"])
        operation = next(
            o for o in current.operations if o.record.payload["operation_id"] == self.operation_id
        )
        approval = next(
            a for a in current.approvals if a.payload["operation_id"] == self.operation_id
        )
        if (
            current.lease.operation_id != self.operation_id
            or current.lease.unresolved
            or operation.record != self._review.operation
        ):
            raise OAuthDiscoveryUnavailable
        return current, operation, approval

    def _check_current(self, *, dispatched=False):
        def check(store, effects, admission, scope, resolve):
            current, operation, approval = self._current(store)
            admission.require_current(self._invocation, operation, approval, current.lease, scope)
            actual = effects.get(
                authorization_id=current.authorization_id,
                effect_id=self._invocation.payload["effect_id"],
            )
            if actual != self._effect or (dispatched and actual.state.stage != "dispatched"):
                raise OAuthDiscoveryUnavailable

        self._writer(check)

    def read(self, metadata_role):
        if (
            metadata_role not in ("protected_resource", "authorization_server")
            or self._closed
            or self._uncertain
        ):
            raise OAuthDiscoveryUnavailable
        self._require_discovery_budget()
        if metadata_role == "authorization_server":
            self._require_resource_document()
        source_uri = self._review.source_uris[metadata_role]
        self._validated_result = None

        def reserve(store, effects, admission, scope, resolve):
            current, operation, approval = self._current(store)
            self._candidates = None
            if metadata_role == "authorization_server":
                first = tuple(
                    e
                    for e in current.effects
                    if e.record.payload["operation_id"] == self.operation_id
                    and e.record.payload["authority_scope"]["metadata_role"] == "protected_resource"
                )
                if len(first) != 1 or first[0].state.stage != "traced":
                    raise OAuthDiscoveryUnavailable
                self._candidates = OAuthAuthorizationServerCandidates.from_parents(
                    operation=operation,
                    approval=approval,
                    first_effect=first[0].record,
                    trace=first[0].trace,
                    document=self._resource_document,
                    registered_issuer=self._review.options.inputs.registration.payload["issuer"],
                )
            self._invocation = admission.prepare(
                operation=operation,
                approval=approval,
                metadata_role=metadata_role,
                source_uri=source_uri,
                earlier_deadline_epoch_ms=self._discovery_deadline_ms,
                candidates=self._candidates,
            )
            return effects.reserve(
                scope=scope, invocation=self._invocation, candidates=self._candidates
            )

        self._effect = self._writer(reserve)
        request = self._invocation.request

        def mark(commitment):
            if commitment != request.digest:
                raise OAuthDiscoveryUnavailable
            self._effect = self._writer(
                lambda store, effects, admission, scope, resolve: effects.dispatch(
                    scope=scope, expected=self._effect
                )
            )

        def dispatched(proposed, uri):
            if proposed != request or uri != source_uri:
                raise OAuthDiscoveryUnavailable
            self._check_current(dispatched=True)

        transport = OAuthMetadataHttpTransport(
            request=request,
            source_uri=source_uri,
            resolver=OAuthPublicDnsResolver(),
            require_authorized_dispatch=dispatched,
        )
        custody = OAuthMetadataCustody(
            request=request,
            metadata_role=metadata_role,
            source_uri=source_uri,
            require_current=self._check_current,
            mark_dispatch=mark,
            read_metadata=transport.get_once,
        )
        try:
            response = self._route._handler_callable(request, custody.context)
            response = OAuthMetadataReadResponse(getattr(response, "payload", response))
            document = custody.finish(response)
            self._validated_result = (
                self._invocation.digest,
                response.payload["private_result_commitment_digest"],
            )
            traced = self._writer(
                lambda store, effects, admission, scope, resolve: effects.trace(
                    scope=scope,
                    expected=self._effect,
                    trace=trace_record(
                        self._effect, result_commitment_digest=self._validated_result[1]
                    ),
                )
            )
            self._effect = traced
            if document is None:
                raise OAuthDiscoveryUnavailable
            document = self._normalize(document)
            if metadata_role == "protected_resource":
                self._resource_document = document
                self._require_resource_document()
            else:
                self._prepare_issuer_proof(document)
            return document
        except Exception:
            self._reason = "discovery_failed"
            if self._uncertain:
                raise OAuthDiscoveryOutcomeUnknown(self.operation_id) from None
            raise OAuthDiscoveryUnavailable from None
        finally:
            custody.close()
            self._validated_result = None

    def _prepare_issuer_proof(self, document):
        started = time.monotonic()

        def prepare(store, effects, admission, scope, resolve):
            current, operation, approval = self._current(store)
            admission.require_current(self._invocation, operation, approval, current.lease, scope)
            if self._effect not in current.effects or self._effect.state.stage != "traced":
                raise OAuthDiscoveryUnavailable
            proof = OAuthIssuerSelectionProof.from_parents(
                operation=operation,
                approval=approval,
                registration=self._review.options.inputs.registration,
                candidates=self._effect.candidates,
                server_effect=self._effect.record,
                trace=self._effect.trace,
                document=document,
                issued_at_epoch_ms=time.time_ns() // 1_000_000,
            )
            admission.require_current(self._invocation, operation, approval, current.lease, scope)
            return proof

        proof = self._writer(prepare)
        self._issuer_proof_monotonic_end = (
            started
            + (proof.payload["expires_at_epoch_ms"] - proof.payload["issued_at_epoch_ms"]) / 1000
        )
        self._issuer_proof = proof

    @property
    def issuer_selection_proof(self):
        """Bounded output for the next review; this accessor grants no effect authority."""
        if (
            self._issuer_proof is None
            or self._closed
            or self._uncertain
            or time.monotonic() >= self._issuer_proof_monotonic_end
        ):
            raise OAuthDiscoveryUnavailable
        try:
            self._issuer_proof.require_admission_window(epoch_ms=time.time_ns() // 1_000_000)
        except ValueError:
            raise OAuthDiscoveryUnavailable from None
        return self._issuer_proof

    def _normalize(self, document):
        choice = self._review.approval.payload["parents"]["adapter_choice"]
        facet = next(
            f
            for f in self._review.options.inputs.adapter_options
            if f.descriptor.digest == choice["descriptor_digest"]
        )

        def current():
            self._check_current()
            return facet

        request = OAuthPublicMetadataRequest(
            {
                "schema_id": OAuthPublicMetadataRequest.SCHEMA_ID,
                "schema_version": 1,
                **{
                    k: facet.descriptor.payload[k]
                    for k in (
                        "authorization_profile_id",
                        "authorization_profile_digest",
                        "connection_type_id",
                        "connection_type_declaration_digest",
                    )
                },
                "document": document.payload,
            }
        )
        return normalize_authorization_metadata(facet, request, require_current=current)

    def _require_resource_document(self):
        if self._resource_document is None:
            raise OAuthDiscoveryUnavailable
        require_resource_header_method(self._resource_document)
        public, r = (
            self._resource_document.payload["public_document"],
            self._review.options.inputs.registration.payload,
        )
        candidates = tuple(
            sorted(canonical_oauth_issuer(item) for item in public["authorization_servers"])
        )
        if (
            public["resource"] != r["protected_resource"]
            or len(set(candidates)) != len(candidates)
            or candidates.count(r["issuer"]) != 1
        ):
            raise OAuthDiscoveryUnavailable

    def _require_discovery_budget(self):
        if (
            self._discovery_deadline_ms is None
            or self._discovery_monotonic_end is None
            or time.monotonic() >= self._discovery_monotonic_end
            or not 0 < self._discovery_deadline_ms - time.time_ns() // 1_000_000 <= 60000
        ):
            raise OAuthDiscoveryUnavailable

    def close(self):
        if self._closed:
            return
        self._closed = True
        if not self._reserved or self._uncertain:
            return

        def cancel(store, effects, admission, scope, resolve):
            _, operation, _ = self._current(store)
            return store.cancel_before_exchange(
                scope=scope, expected_operation=operation, diagnostic_code=self._reason
            )

        self._writer(cancel, live=False)
