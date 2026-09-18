"""Host-owned, consented OAuth discovery and browser ceremony.

The context holds one exclusive attempt through both metadata reads and the
second consent. A launched ceremony survives context exit for the fixed Core
callback; earlier exits clean up the undispatched attempt.
"""

from __future__ import annotations

import time
import webbrowser
from contextlib import closing, contextmanager
from pathlib import Path

from branespace.app.runtime.oauth.discovery_http import OAuthMetadataDiscoveryTransport
from branespace.app.runtime.oauth.metadata_http import OAuthPublicDnsResolver
from branespace.app.runtime.oauth.registration_terminal import (
    review_oauth_ceremony,
    review_oauth_metadata_discovery,
    select_oauth_metadata_adapter,
)
from branespace.app.runtime.oauth.writer_owner import OAuthWriterOwner
from branespace.app.services.authorizations.browser_custody import OAuthBrowserCustody
from branespace.app.services.authorizations.ceremony_effect_admission import (
    OAuthCeremonyEffectAdmission,
)
from branespace.app.services.authorizations.client_registrations import oauth_callback_uri
from branespace.app.services.authorizations.discovery_review import (
    OAuthCeremonyReview,
    OAuthDiscoveryOptions,
    require_saved_ceremony_inputs,
)
from branespace.app.services.authorizations.discovery_sources import resolve_oauth_discovery_source
from branespace.app.services.authorizations.metadata_effect_admission import (
    OAuthMetadataEffectAdmission,
)
from branespace.app.services.authorizations.oauth_metadata_custody import OAuthMetadataCustody
from branespace.app.services.authorizations.private_custody import (
    OAuthPendingSecrets,
    OAuthPrivateVault,
)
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
from branespace.data_layer.sqlite.authorizations.custody import (
    custody_intent_digest,
    observe_custody,
)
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
    OAuthBrowserLaunchResponse,
    OAuthMetadataReadResponse,
    OAuthPublicMetadataRequest,
    canonical_oauth_issuer,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.issuer_candidates import (
    OAuthAuthorizationServerCandidates,
    OAuthIssuerSelectionProof,
    require_resource_header_method,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    trace_record,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OAuthOperationSnapshot,
)

_COMMAND = "connection.authorization.oauth.connect"
_POLICY = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, ("local.cli", "local.http")),))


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
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    core_port,
    source_id,
    expected_source_revision,
    replace_existing=False,
    connection_id=None,
    consumer_class="remote_mcp",
):
    """Trusted controlling-terminal entry to an initial authorization ceremony."""
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise OAuthDiscoveryUnavailable
    attempt = _DiscoveryAttempt(
        home, plugin_source_roots, mounted_runtime, core_port, source_id, expected_source_revision
    )
    attempt._replace_existing = replace_existing
    attempt._connection_id = connection_id
    attempt._consumer_class = consumer_class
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
        self._connection_id = None
        self._consumer_class = "remote_mcp"
        self._runtime_scope = self._runtime = self._route = self._review = None
        self._decision = self._consume_expected = self._invocation = self._effect = None
        self._validated_result = self._resource_document = None
        self._candidates = None
        self._issuer_proof = self._issuer_proof_monotonic_end = None
        self._ceremony_review = None
        self._operation = self._saved_approval = None
        self._pending = self._vault = self._vault_observation = None
        self._effect_monotonic_end = None
        self._effect_kind = "browser_launch"
        self._owner = None
        self._pending_monotonic_end = None
        self._keep_pending = False
        self._discovery_deadline_ms = self._discovery_monotonic_end = None
        self._entered = self._reserved = self._uncertain = self._closed = False
        self._reason = "interrupted_before_exchange"
        self._replace_existing = False
        self._options = None
        self._require_presenter_current = lambda: None

    @property
    def operation_id(self):
        return None if self._operation is None else self._operation.payload["operation_id"]

    def start(self):
        options = self.prepare_options()
        selected = select_oauth_metadata_adapter(snapshot=options.snapshot)
        if selected is None:
            raise OAuthDiscoveryDeclined
        review = self.prepare_discovery(options, selected)
        approved = self.decide_review(
            review,
            review_oauth_metadata_discovery(display=review.display, approval=review.approval),
        )
        self.consume_discovery(approved)

    def prepare_options(self, *, presenter_session_id=None):
        if self._entered:
            raise OAuthDiscoveryUnavailable
        self._entered = True
        origin = "local.cli" if presenter_session_id is None else "local.http"
        _POLICY.require_allowed(CommandRequest(_COMMAND, origin, "local.node.operator"))
        self._load_runtime()

        def prepare_options(store, effects, admission, scope, resolve):
            inputs = resolve()
            current = store.get_for_connection(
                inputs.origin.connection_id, inputs.registration.payload["authorization_profile_id"]
            )
            return OAuthDiscoveryOptions.prepare(
                inputs,
                current,
                replace_existing=self._replace_existing,
                presenter_session_id=presenter_session_id,
            )

        self._options = self._writer(prepare_options)
        return self._options

    def _load_runtime(self):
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

    def prepare_discovery(self, options, selected):
        if options is not self._options or self._operation is not None:
            raise OAuthDiscoveryUnavailable
        self._review = options.choose(selected)
        self._operation = self._review.operation
        self._owner = OAuthWriterOwner(
            home=self._home, authorization_id=self._operation.payload["authorization_id"]
        )
        self._writer(
            lambda store, effects, admission, scope, resolve: store.prepare(
                scope=scope,
                operation=self._operation,
                approval=self._review.approval,
            )
        )
        self._reserved = True
        return self._review

    def decide_review(self, review, accepted, *, presenter_proof_digest=None):
        if type(accepted) is not bool or (
            review is not self._review and review is not self._ceremony_review
        ):
            raise OAuthDiscoveryUnavailable
        successor = "approved" if accepted else "denied"
        self._decision = (
            review.approval,
            review.approval.transition(
                expected=review.approval,
                successor=successor,
                presenter_proof_digest=presenter_proof_digest,
            ),
        )
        try:
            decided = self._writer(
                lambda store, effects, admission, scope, resolve: store.decide(
                    scope=scope,
                    expected=review.approval,
                    successor=successor,
                    presenter_proof_digest=presenter_proof_digest,
                )
            )
        finally:
            self._decision = None
        if not accepted:
            self._reason = "denied"
            raise OAuthDiscoveryDeclined
        return decided.approvals[-1]

    def consume_discovery(self, approved):
        options = self._options
        self._consume_expected = approved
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
        if live and self._decision is None:
            # Resolve the presenter before the runtime/SQLite gates. The proof
            # verifier holds its own lock only during the exact decision CAS.
            self._require_presenter_current()

        def execute():
            if self._operation is not None:
                if self._owner is None:
                    raise OAuthDiscoveryUnavailable
                self._owner.require_current()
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
                        connection_id=self._connection_id,
                        consumer_class=self._consumer_class,
                    )

                def parents(operation, approval, participant_scope):
                    transactions.require_active_for_connection(participant_scope, connection=db)
                    if participant_scope is not scope:
                        raise OAuthDiscoveryUnavailable
                    if self._saved_approval is not None:
                        if operation != self._operation or approval != self._saved_approval:
                            raise OAuthDiscoveryUnavailable
                        require_saved_ceremony_inputs(
                            inputs=resolve(),
                            operation=operation,
                            approval=approval,
                            pending=self._pending,
                        )
                        return
                    if self._review is None:
                        raise OAuthDiscoveryUnavailable
                    review = (
                        self._review
                        if approval.payload["phase"] == "metadata_discovery"
                        else self._ceremony_review
                    )
                    if review is None:
                        raise OAuthDiscoveryUnavailable
                    review.require_records(operation, approval)
                    if resolve() != self._review.options.inputs:
                        raise OAuthDiscoveryUnavailable

                def decision(before, after, participant_scope):
                    transactions.require_active_for_connection(participant_scope, connection=db)
                    if self._decision != (before, after):
                        raise OAuthDiscoveryUnavailable

                def start(operation, approval, participant_scope):
                    transactions.require_active_for_connection(participant_scope, connection=db)
                    if self._consume_expected != approval or operation != self._operation:
                        raise OAuthDiscoveryUnavailable
                    if approval.payload["phase"] == "browser_ceremony":
                        current, active, _ = self._current(store)
                        next_operation = OAuthOperationSnapshot(
                            active.record,
                            active.state.advance(
                                expected=active.state, successor="pending_callback"
                            ),
                        )
                        admission.require_current(
                            self._invocation,
                            next_operation,
                            approval.transition(expected=approval, successor="consumed"),
                            current.lease,
                            participant_scope,
                        )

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

                def ceremony_current(
                    invocation, operation, approval, pending, lease, participant_scope
                ):
                    parents(operation.record, approval, participant_scope)
                    if (
                        pending != self._pending
                        or invocation != self._invocation
                        or lease.operation_id != self.operation_id
                        or self._effect_monotonic_end is None
                        or time.monotonic() >= self._effect_monotonic_end
                    ):
                        raise OAuthDiscoveryUnavailable

                store = SQLiteAuthorizationCeremonyStore(
                    db,
                    transactions=transactions,
                    require_parents_current=parents,
                    require_presenter_decision=decision,
                    require_coordinator_start=start,
                )
                admission = None
                if live:
                    admission = (
                        OAuthMetadataEffectAdmission(
                            self._runtime, require_parents_current=effect_current
                        )
                        if self._pending is None
                        else OAuthCeremonyEffectAdmission(
                            self._runtime,
                            kind=self._effect_kind,
                            pending=self._pending,
                            require_parents_current=ceremony_current,
                        )
                    )
                effects = SQLiteAuthorizationMetadataEffectStore(
                    store,
                    require_effect_current=admission.require_current if live else effect_current,
                    require_result=result,
                )
                with transactions.transaction() as scope, store.coherent_reads(scope):
                    return work(store, effects, admission, scope, resolve)

        try:
            return self._runtime_scope._run_while_active(execute) if live else execute()
        except TransactionOutcomeUnknownError:
            self._uncertain = True
            raise OAuthDiscoveryOutcomeUnknown(self.operation_id) from None

    def _current(self, store):
        current = store.get_authorization(self._operation.payload["authorization_id"])
        operation = next(
            o for o in current.operations if o.record.payload["operation_id"] == self.operation_id
        )
        approval = next(
            a for a in reversed(current.approvals) if a.payload["operation_id"] == self.operation_id
        )
        if (
            current.lease.operation_id != self.operation_id
            or current.lease.unresolved
            or operation.record != self._operation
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
            if proposed != request:
                raise OAuthDiscoveryUnavailable
            self._check_current(dispatched=True)

        registration = self._review.options.inputs.registration.payload
        transport = OAuthMetadataDiscoveryTransport(
            request=request,
            metadata_role=metadata_role,
            identifier=registration[
                "protected_resource" if metadata_role == "protected_resource" else "issuer"
            ],
            endpoint=self._review.options.inputs.origin.endpoint,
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

    def approve_ceremony(self, *, allow_refresh):
        review = self.prepare_ceremony(allow_refresh=allow_refresh)
        return self.decide_review(
            review, review_oauth_ceremony(display=review.display, approval=review.approval)
        )

    def prepare_ceremony(self, *, allow_refresh):
        proof = self.issuer_selection_proof
        if self._ceremony_review is not None:
            raise OAuthDiscoveryUnavailable

        def prepare(store, effects, admission, scope, resolve):
            current, operation, first = self._current(store)
            previous_scopes = ()
            if current.pointer is not None and current.binding is not None:
                validation = next(
                    v
                    for v in current.validations
                    if v.digest == current.pointer["validation_fact_digest"]
                )
                metadata = validation.payload["candidate_metadata"]
                if all(
                    current.binding[key] == proof.payload[key]
                    for key in ("issuer", "protected_resource")
                ):
                    previous_scopes = metadata["granted_scopes"]
            self._ceremony_review = OAuthCeremonyReview.prepare(
                discovery=self._review,
                first_approval=first,
                proof=proof,
                candidates=self._candidates,
                allow_refresh=allow_refresh,
                monotonic_end=self._issuer_proof_monotonic_end,
                previous_scopes=previous_scopes,
            )
            return store.prepare_ceremony(
                scope=scope,
                expected_operation=operation,
                approval=self._ceremony_review.approval,
            )

        self._writer(prepare)
        return self._ceremony_review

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

    def start_browser(self):
        if self._pending is not None or self._ceremony_review is None:
            raise OAuthDiscoveryUnavailable

        def prepare(store, effects, admission, scope, resolve):
            _, operation, approval = self._current(store)
            self._ceremony_review.require_records(operation.record, approval)
            return OAuthPendingSecrets.prepare(
                operation=operation,
                approval=approval,
                generation=self._review.options.snapshot["authorization_generation"],
            ), approval

        (material, self._pending), approved = self._writer(prepare)
        self._pending_monotonic_end = (
            time.monotonic()
            + max(0, self._pending.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000)
            / 1000
        )
        self._vault = OAuthPrivateVault()
        self._consume_expected = approved
        try:

            def reserve(store, effects, admission, scope, resolve):
                current, operation, approval = self._current(store)
                consumed = approval.transition(expected=approval, successor="consumed")
                next_operation = OAuthOperationSnapshot(
                    operation.record,
                    operation.state.advance(expected=operation.state, successor="pending_callback"),
                )
                self._invocation = admission.prepare(operation=next_operation, approval=consumed)
                self._effect_monotonic_end = (
                    time.monotonic()
                    + max(
                        0,
                        self._invocation.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000,
                    )
                    / 1000
                )
                updated = store.consume(
                    scope=scope,
                    expected=approval,
                    browser_reservation=(self._pending, self._invocation),
                )
                return updated, admission.route

            snapshot, route = self._writer(reserve)
            self._consume_expected = None
            self._effect = snapshot.effects[-1]
            consumed = snapshot.approvals[-1]
            item = snapshot.custody[-1]
            evidence = self._vault.write_pending(
                connection_id=self._operation.payload["connection_id"],
                pending=self._pending,
                material=material,
                require_current=self._check_current,
            )
            self._record_vault(item, "written", evidence)
        finally:
            material.close()

        request = self._invocation.request

        def mark(commitment):
            if commitment != request.digest:
                raise OAuthDiscoveryUnavailable
            self._effect = self._writer(
                lambda store, effects, admission, scope, resolve: effects.dispatch(
                    scope=scope, expected=self._effect
                )
            )

        def parameters():
            value = self._vault.read_pending(
                connection_id=self._operation.payload["connection_id"],
                pending=self._pending,
                require_current=lambda: self._check_current(dispatched=True),
            )
            try:
                return value.browser_parameters(
                    request=request, pending=self._pending, approval=consumed
                )
            finally:
                value.close()

        custody = OAuthBrowserCustody(
            request=request,
            require_current=self._check_current,
            mark_dispatch=mark,
            load_parameters=parameters,
            open_url=lambda url: webbrowser.open(url, new=2, autoraise=True),
        )
        try:
            response = route._handler_callable(request, custody.context)
            response = OAuthBrowserLaunchResponse(getattr(response, "payload", response))
            commitment = custody.finish(response)
            self._validated_result = (self._invocation.digest, commitment)
            self._effect = self._writer(
                lambda store, effects, admission, scope, resolve: effects.trace(
                    scope=scope,
                    expected=self._effect,
                    trace=trace_record(self._effect, result_commitment_digest=commitment),
                )
            )
            self._keep_pending = True
            return self.operation_id
        finally:
            custody.close()
            self._validated_result = None

    def _record_vault(self, item, successor, evidence):
        self._vault_observation = (item, successor, evidence)

        def require_evidence(expected, status, digest, scope):
            if self._vault_observation != (expected, status, digest):
                raise OAuthDiscoveryUnavailable

        try:
            return self._writer(
                lambda store, effects, admission, scope, resolve: observe_custody(
                    store,
                    scope=scope,
                    expected=item,
                    successor=successor,
                    operation_id=self.operation_id,
                    evidence_digest=evidence,
                    require_evidence=require_evidence,
                ),
                live=False,
            )
        finally:
            self._vault_observation = None

    def accept_callback(self, *, query, callback_uri):
        """Internal host receipt: invalid requests preserve the pending attempt."""
        expected = None

        def current(store, effects, admission, scope, resolve):
            snapshot, operation, approval = self._current(store)
            if (
                self._pending is None
                or operation.state.stage != "pending_callback"
                or time.monotonic() >= self._pending_monotonic_end
                or (expected is not None and (operation, approval) != expected)
                or not self._pending.payload["issued_at_epoch_ms"]
                <= time.time_ns() // 1_000_000
                < self._pending.payload["deadline_epoch_ms"]
                or not any(
                    item.record["operation_id"] == self.operation_id
                    and item.record["bundle_kind"] == "pending"
                    and item.state.status == "written"
                    for item in snapshot.custody
                )
            ):
                raise OAuthDiscoveryUnavailable
            store._require_live(scope, operation.record, approval)
            return operation, approval

        expected = self._writer(current)

        def still_current():
            self._writer(current)

        material = self._vault.read_pending(
            connection_id=expected[0].record.payload["connection_id"],
            pending=self._pending,
            require_current=still_current,
        )
        validated = None
        try:
            validated = material.validate_callback(
                query=query,
                callback_uri=callback_uri,
                pending=self._pending,
                operation=expected[0],
                approval=expected[1],
            )

            def received(operation, pending, callback, scope):
                if (
                    operation != expected[0]
                    or pending != self._pending
                    or callback != validated.admission
                ):
                    raise OAuthDiscoveryUnavailable

            self._writer(
                lambda store, effects, admission, scope, resolve: store.admit_callback(
                    scope=scope,
                    expected_operation=expected[0],
                    pending=self._pending,
                    callback=validated.admission,
                    require_received=received,
                )
            )
            return validated
        except Exception:
            if validated is not None:
                validated.close()
            raise OAuthDiscoveryUnavailable from None
        finally:
            material.close()

    def _cleanup_pending(self):
        if self._pending is None or self._vault is None:
            return

        def held(store, effects, admission, scope, resolve):
            current, _, _ = self._current(store)
            return next(
                (
                    item
                    for item in current.custody
                    if item.record["operation_id"] == self.operation_id
                ),
                None,
            )

        item = self._writer(held, live=False)
        if item is None or item.state.status == "proven_deleted":
            return
        if item.state.status != "deletion_pending":
            item = self._record_vault(
                item, "deletion_pending", custody_intent_digest(item.record, "deletion_pending")
            )

        def current():
            if self._writer(held, live=False) != item:
                raise OAuthDiscoveryUnavailable

        proof = self._vault.delete_pending(
            connection_id=self._operation.payload["connection_id"],
            pending=self._pending,
            require_current=current,
        )
        self._record_vault(item, "proven_deleted", proof)

    def cancel_pending(self):
        self._keep_pending = False
        self._reason = "cancelled"
        self.close()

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
        try:
            self._finish_context()
        finally:
            if self._owner is not None:
                self._owner.close()
                self._owner = None

    def _finish_context(self):
        if self._closed:
            return
        self._closed = True
        if not self._reserved or self._uncertain or self._keep_pending:
            return
        self._cleanup_pending()

        def cancel(store, effects, admission, scope, resolve):
            _, operation, _ = self._current(store)
            return store.cancel_before_exchange(
                scope=scope, expected_operation=operation, diagnostic_code=self._reason
            )

        self._writer(cancel, live=False)
