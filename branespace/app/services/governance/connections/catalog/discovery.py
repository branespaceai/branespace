"""Explicit catalog discovery through an exact registered client and host journal.

This lane admits public and explicitly accepted static-Bearer sources. A grant,
a context, and a complete catalog observation have separate lifetimes. Only bounded catalog contents
remain in this mounted owner; durable facts never revive private custody.
"""

from __future__ import annotations

import time
import uuid
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass, replace
from threading import Event, RLock
from types import FunctionType as _FunctionType

from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.connections.catalog.authority import (
    CATALOG_CALLER,
    CATALOG_CAPABILITY,
    RemoteCatalogAuthority,
    RemoteCatalogAuthorityOutcomeUnknown,
    RemoteCatalogOAuthReauthorizationRequired,
)
from branespace.app.services.governance.connections.catalog.context import _CatalogContext
from branespace.app.services.governance.connections.catalog.credentials import (
    RemoteCatalogOAuthRecoveryRequired,
    prepare_catalog_credentials,
)
from branespace.app.services.governance.connections.catalog.runtime_observation import (
    _catalog_read_session,
    _catalog_writer,
    _CatalogRuntimeObservation,
    _DuplicateCommand,
    acknowledge_terminal,
    finish_reservation,
    report_catalog_review_failure,
    reserve_command,
)
from branespace.app.services.governance.connections.catalog.saved_observations import (
    _original_source_pipeline,
    saved_binding_observation,
)
from branespace.app.services.governance.connections.catalog.saved_observations import (
    _SavedBindingObservation as _SavedBindingObservation,
)
from branespace.app.services.governance.connections.network.policy import (
    CatalogNetworkPolicy,
    RemoteNetworkPolicyUnavailable,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
    command_idempotency_request_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.domain.tools.agent.values.json_values import bounded_text
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.catalog import (
    McpCatalogReadRequest,
    McpCatalogReadResponse,
)
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_OPERATION_SCHEMA_ID,
    CatalogOperation,
    CatalogOperationRecord,
)
from branespace.kernel.services.commands import CommandPolicy

from .outcomes import (
    CatalogDiscoveryResult as CatalogDiscoveryResult,
)
from .outcomes import (
    RemoteCatalogDiscoveryBusy as RemoteCatalogDiscoveryBusy,
)
from .outcomes import (
    RemoteCatalogDiscoveryConflict as RemoteCatalogDiscoveryConflict,
)
from .outcomes import (
    RemoteCatalogDiscoveryOutcomeUnknown as RemoteCatalogDiscoveryOutcomeUnknown,
)
from .outcomes import (
    RemoteCatalogDiscoveryUnavailable as RemoteCatalogDiscoveryUnavailable,
)
from .outcomes import (
    RemoteCatalogObservationChanged as RemoteCatalogObservationChanged,
)
from .outcomes import (
    RemoteCatalogReadinessExpired as RemoteCatalogReadinessExpired,
)
from .outcomes import (
    RemoteCatalogReviewExpiredAfterRefresh as RemoteCatalogReviewExpiredAfterRefresh,
)

_COMMAND = "kernel.agent_tools.catalog.discover"
_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)
_MAX_OBSERVATIONS = 16


@dataclass(frozen=True, slots=True, repr=False)
class _DiscoveryCommand:
    scope: CommandIdempotencyScope
    key: str
    digest: str
    authority_requirement_id: str
    source_id: str
    connection_id: str
    selection_revision: int
    grant_revision: int
    channel_refresh: object | None = None


@dataclass(frozen=True, slots=True, repr=False)
class _Observation:
    result: CatalogDiscoveryResult
    requirement: object
    route: object
    journal: object
    cutoff_ns: int


class RemoteCatalogDiscovery:
    """One active discovery and at most sixteen live observations per owner.

    The selected gateway runs in the existing cooperative plugin trust model.
    Deadlines reject late admission; they do not terminate arbitrary Python.
    Closing the owner revokes contexts immediately and clears catalog custody.
    """

    def __init__(self, *, authority: RemoteCatalogAuthority, vault=None):
        if type(authority) is not RemoteCatalogAuthority:
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_authority_unavailable")
        self._authority, self._mounted = authority, authority._mounted
        self._provider = authority._provider
        self._network = CatalogNetworkPolicy()
        self._closed, self._lock = Event(), RLock()
        self._busy, self._live = False, None
        self._observations: dict[str, _Observation] = {}
        self._vault = vault

    def discover_command(
        self,
        *,
        authority_requirement_id,
        source_id,
        connection_id,
        expected_selection_revision,
        expected_grant_revision,
        idempotency_key,
        command_origin,
    ):
        _admit(command_origin)
        return self._discover_command(
            authority_requirement_id=authority_requirement_id,
            source_id=source_id,
            connection_id=connection_id,
            expected_selection_revision=expected_selection_revision,
            expected_grant_revision=expected_grant_revision,
            idempotency_key=idempotency_key,
            command_origin=command_origin,
        )

    def _discover_for_channel(self, refresh):
        self._require_channel_refresh(refresh)
        return self._discover_command(
            **refresh.command_values(), command_origin="remote.channel", _channel_refresh=refresh
        )

    def _require_channel_refresh(self, refresh, command=None):
        from branespace.app.services.governance.remote_channels.readiness import (
            _ChannelCatalogRefresh,
        )

        if type(refresh) is not _ChannelCatalogRefresh or refresh.catalog is not self:
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_channel_authority_unavailable")
        if command is None:
            refresh.require_current()
        else:
            refresh.require_command(self, command)

    def _require_command_current(self, command):
        if command is not None and command.channel_refresh is not None:
            self._require_channel_refresh(command.channel_refresh, command)

    def _discover_command(
        self,
        *,
        authority_requirement_id,
        source_id,
        connection_id,
        expected_selection_revision,
        expected_grant_revision,
        idempotency_key,
        command_origin,
        _channel_refresh=None,
    ):
        if _channel_refresh is None:
            _admit(command_origin)
        elif command_origin != "remote.channel":
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_command_not_allowed")
        else:
            self._require_channel_refresh(_channel_refresh)
        try:
            validate_idempotency_key(idempotency_key)
            require_correlation_id(authority_requirement_id)
            bounded_text(source_id, 255, minimum=1)
            validate_connection_id(connection_id)
            for revision in (expected_selection_revision, expected_grant_revision):
                if type(revision) is not int or not 1 <= revision < 2**63:
                    raise ValueError
            scope = CommandIdempotencyScope(
                command_name=_COMMAND,
                command_origin=command_origin,
                authority_scope=(
                    "local_operator"
                    if _channel_refresh is None
                    else _channel_refresh.admission.authority_scope
                ),
                profile_namespace="agent_tools.catalog_discovery",
            )
            payload = dict(
                authority_requirement_id=authority_requirement_id,
                source_id=source_id,
                connection_id=connection_id,
                expected_selection_revision=expected_selection_revision,
                expected_grant_revision=expected_grant_revision,
            )
            command = _DiscoveryCommand(
                scope,
                idempotency_key,
                command_idempotency_request_digest(scope=scope, payload=payload),
                authority_requirement_id,
                source_id,
                connection_id,
                expected_selection_revision,
                expected_grant_revision,
                _channel_refresh,
            )
            self._require_command_current(command)
            return self.discover(
                authority_requirement_id=authority_requirement_id,
                command_origin=command_origin,
                _command=command,
            )
        except (
            RemoteCatalogDiscoveryUnavailable,
            RemoteCatalogOAuthReauthorizationRequired,
            RemoteCatalogOAuthRecoveryRequired,
        ):
            raise
        except Exception:
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_command_unavailable") from None

    def discover(self, *, authority_requirement_id: str, command_origin: str | None, _command=None):
        """One-off CLI execution, or the already validated idempotent HTTP command."""
        if (
            command_origin == "remote.channel"
            and type(_command) is _DiscoveryCommand
            and _command.channel_refresh is not None
        ):
            self._require_command_current(_command)
        else:
            _admit(command_origin)
        if (command_origin == LOCAL_HTTP_COMMAND_ORIGIN and _command is None) or (
            _command is not None
            and (
                type(_command) is not _DiscoveryCommand
                or _command.scope.command_origin != command_origin
                or _command.authority_requirement_id != authority_requirement_id
                or (command_origin != "remote.channel" and _command.channel_refresh is not None)
            )
        ):
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_command_key_required")
        with self._lock:
            refusal = None
            if self._closed.is_set():
                refusal = RemoteCatalogDiscoveryUnavailable("remote_catalog_discovery_closed")
            else:
                self._expire()
                if self._busy:
                    refusal = RemoteCatalogDiscoveryBusy(self._settled)
                elif len(self._observations) >= _MAX_OBSERVATIONS:
                    refusal = RemoteCatalogDiscoveryUnavailable("remote_catalog_discovery_capacity")
                else:
                    self._busy = True
                    settled = self._settled = Event()
        # A busy owner still permits metadata-only duplicate inspection. Never
        # acquire storage while holding the process lock or clear a peer's slot.
        try:
            shared_lookup = (
                refusal is None
                and _command is not None
                and _command.channel_refresh is None
                and _original_source_pipeline(self)
                and _seal_exact_provider_runtime_route is _SEAL_ROUTE
                and getattr(self._mounted.loading_result, "_publication_metadata", None) is not None
            )
            if _command is not None and not shared_lookup:
                duplicate = self._duplicate(_command)
                if duplicate is not None:
                    return duplicate
            if refusal is not None:
                raise refusal

            def read_duplicate(storage):
                nonlocal shared_lookup
                shared_lookup = False
                return self._duplicate_record(storage, _command)

            try:
                with self._mounted.open_operation_scope() as scope:
                    return scope._run_while_active(
                        lambda: self._discover(
                            authority_requirement_id,
                            command_origin,
                            scope,
                            _command,
                            **({"read_duplicate": read_duplicate} if shared_lookup else {}),
                        )
                    )
            except Exception:
                # A stopped mount can still report an earlier execution of this
                # key. Never attempt discovery again to recover that metadata.
                if shared_lookup:
                    duplicate = self._duplicate(_command)
                    if duplicate is not None:
                        return duplicate
                raise
        except RemoteCatalogOAuthRecoveryRequired:
            # A different owner may have reserved this key while credentials were prepared.
            duplicate = None if _command is None else self._duplicate(_command)
            if duplicate is not None:
                return duplicate
            raise
        except RemoteCatalogDiscoveryUnavailable, RemoteCatalogOAuthReauthorizationRequired:
            raise
        except Exception:
            raise RemoteCatalogDiscoveryUnavailable(
                "remote_catalog_discovery_unavailable"
            ) from None
        finally:
            if refusal is None:
                with self._lock:
                    if self._live is not None:
                        self._live._close()
                    self._live, self._busy = None, False
                    settled.set()

    def _discover(self, identity, origin, scope, command=None, *, read_duplicate=None):
        generation = self._mounted.loading_result_for_host(
            app_home=self._authority._home, source_roots=self._authority._roots
        )
        # Published releases already have exact mounted namespace/currentness
        # checks. A normal refresh must not reload every activated plugin.
        published = generation is not None and generation._publication_metadata is not None
        if read_duplicate is not None and (
            not published
            or not _original_source_pipeline(self)
            or _seal_exact_provider_runtime_route is not _SEAL_ROUTE
        ):
            with _catalog_read_session(self) as storage:
                prior = read_duplicate(storage)
            if prior is not None:
                return replace(self._inspect_current(prior), duplicate=True)
            read_duplicate = None
        if command is None or published:
            return self._discover_with_observation(
                identity,
                origin,
                scope,
                command,
                None,
                **({"read_duplicate": read_duplicate} if read_duplicate is not None else {}),
            )
        with closing(
            _CatalogRuntimeObservation(
                home=self._authority._home, roots=self._authority._roots, mounted=self._mounted
            )
        ) as observation:
            return self._discover_with_observation(identity, origin, scope, command, observation)

    def _discover_with_observation(
        self, identity, origin, scope, command, observation, *, read_duplicate=None
    ):
        # Selecting and admitting the exact canonical grant precedes all DNS.
        self._require_command_current(command)
        try:
            with self._authority._lock, ExitStack() as readers:
                storage = None
                if read_duplicate is not None or (
                    observation is None
                    and _original_source_pipeline(self)
                    and _seal_exact_provider_runtime_route is _SEAL_ROUTE
                ):
                    storage = readers.enter_context(_catalog_read_session(self))
                if read_duplicate is not None:
                    current = read_duplicate(storage)
                    if current is not None:
                        return replace(self._inspect_current(current), duplicate=True)
                requirement = self._authority._require(identity)
                # The local catalog command re-reads this authority inside its
                # reservation writer. A credential that needs no maintenance
                # already supplies the raw fence inputs for that proposal.
                carry_oauth = (
                    storage is not None
                    and type(command) is _DiscoveryCommand
                    and command.channel_refresh is None
                    and requirement.authority.payload["authorization_binding_digest"] is not None
                    and prepare_catalog_credentials is _PREPARE_CREDENTIALS
                    and self._authority._clock is time.monotonic
                )
                checked = self._authority._require_current(
                    requirement,
                    maintenance=True,
                    _runtime_observation=observation,
                    **({"_storage_session": storage} if storage is not None else {}),
                    **({"_with_authorization": True} if carry_oauth else {}),
                )
                current_requirement, initial_oauth = checked if carry_oauth else (checked, None)
                route = self._route(requirement)
                if storage is None:
                    storage = readers.enter_context(_catalog_read_session(self))
                grant, revision = storage.scoped_permissions.get_current_with_event_revision(
                    **asdict(requirement.grant)
                )
                self._authority._require_record(requirement, grant)
                if grant is None or grant.status != ScopedPermissionGrantStatus.ACTIVE:
                    raise RemoteCatalogDiscoveryConflict("remote_catalog_authorization_required")
                if command is not None and (
                    requirement.authority.payload["remote_source_id"],
                    requirement.selection.connection_id,
                    requirement.saved_selection.payload["revision"],
                    revision,
                ) != (
                    command.source_id,
                    command.connection_id,
                    command.selection_revision,
                    command.grant_revision,
                ):
                    raise RemoteCatalogDiscoveryConflict("remote_catalog_review_conflict")
                refresh_deadline = time.time_ns() // 1_000_000 + 60_000
        except (
            RemoteCatalogDiscoveryConflict,
            RemoteCatalogDiscoveryOutcomeUnknown,
            RemoteCatalogAuthorityOutcomeUnknown,
        ):
            raise
        except Exception as error:
            # This exact initial gate precedes credential refresh and reservation.
            # Later failures may follow an OAuth effect and retain uncertainty.
            report_catalog_review_failure(error, phase="before_credentials")
            raise RemoteCatalogDiscoveryConflict("remote_catalog_review_unavailable") from None
        self._require_command_current(command)
        refreshed = prepare_catalog_credentials(
            self, requirement, refresh_deadline, command, current_requirement
        )
        try:
            self._require_command_current(command)
            if refreshed and self._authority._clock() >= requirement.deadline:
                raise RemoteCatalogReviewExpiredAfterRefresh(
                    "remote_catalog_review_expired_after_refresh"
                )
            with self._authority._lock:
                checked_oauth = None
                if (
                    initial_oauth is not None
                    and not refreshed
                    and (
                        current_requirement.refresh_at_ms is None
                        or current_requirement.refresh_at_ms > refresh_deadline
                    )
                    and _original_source_pipeline(self)
                    and prepare_catalog_credentials is _PREPARE_CREDENTIALS
                ):
                    from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization import (
                        direct_environment,
                    )

                    previous = initial_oauth.snapshot
                    direct_environment.require_resource_state(
                        lifecycle=previous.lifecycle,
                        lease=previous.lease,
                        binding=previous.binding,
                        pointer=previous.pointer,
                        operations=previous.operations,
                    )
                    if self._authority._clock() >= min(
                        requirement.deadline, current_requirement.deadline
                    ):
                        raise RemoteCatalogDiscoveryConflict("remote_catalog_review_unavailable")
                    checked_oauth = initial_oauth
                elif (
                    observation is None
                    and requirement.authority.payload["authorization_binding_digest"] is not None
                    and _original_source_pipeline(self)
                ):
                    _, checked_oauth = self._authority._require_current(
                        requirement, _with_authorization=True
                    )
                else:
                    self._authority._require_current(requirement, _runtime_observation=observation)
                # Refresh is its own bounded credential mutation. Issue the catalog
                # operation only after it settles and its authority revalidates;
                # never spend or extend an already-issued catalog deadline on refresh.
                issued, cutoff = time.time_ns() // 1_000_000, time.monotonic_ns() + 60_000_000_000
                operation_fields = {
                    "schema_id": CATALOG_OPERATION_SCHEMA_ID,
                    "schema_version": 1,
                    "operation_id": str(uuid.uuid4()),
                    "authority_scope": requirement.authority.payload,
                    "risk_class": requirement.grant.risk_class.value,
                    "connection_id": requirement.selection.connection_id,
                    "connection_revision": requirement.selection.connection_revision,
                    "grant_event_revision": revision,
                    "request_commitment_digest": McpCatalogReadRequest(
                        {"schema_version": 1}
                    ).digest,
                    "issued_at_epoch_ms": issued,
                    "deadline_epoch_ms": issued + 60_000,
                    "nonce": str(uuid.uuid4()),
                }
                if requirement.authority.payload["authorization_binding_digest"] is None:
                    fences = dict.fromkeys(
                        (
                            "credential_revision",
                            "access_token_release_seal_digest",
                            "credential_use_fence_digest",
                        )
                    )
                else:
                    if checked_oauth is None:
                        checked_oauth = self._authority._oauth(requirement.selection)
                    else:
                        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization import (
                            direct_environment,
                        )

                        direct_environment.require_resource_credential(
                            metadata=checked_oauth.metadata,
                            now_epoch_ms=issued,
                            admission=True,
                        )
                    fences = checked_oauth.fences(operation_fields, "catalog")

                record = CatalogOperationRecord(operation_fields | {"credential_fences": fences})
        except (
            RemoteCatalogDiscoveryConflict,
            RemoteCatalogDiscoveryOutcomeUnknown,
            RemoteCatalogAuthorityOutcomeUnknown,
        ):
            raise
        except Exception as error:
            # Credential preparation is settled, and this command has not yet
            # entered catalog reservation. Do not relabel a stale review unknown.
            report_catalog_review_failure(error, phase="after_credentials")
            raise RemoteCatalogDiscoveryConflict("remote_catalog_review_unavailable") from None
        operation_id = record.payload["operation_id"]
        if command is not None and command.channel_refresh is not None:
            command.channel_refresh.bind_operation(operation_id)
        from .prompt_observation import catalog_observations

        context = reservation = None

        def require_operation():
            if context is not None:
                context._require_live()
            else:
                scope._run_while_active(lambda: None)
                self._require_command_current(command)
                if self._closed.is_set():
                    raise RemoteCatalogDiscoveryUnavailable("remote_catalog_discovery_closed")

        prompt = catalog_observations(
            self, generation=requirement.generation, require_local=require_operation
        )
        diagnostic = "provider_unavailable"
        try:
            self._require_command_current(command)
            if command is None:
                reserved = self._write("reserve", record=record, observations=prompt)
            else:
                with self._authority._lock:
                    reserved, reservation = self._write(
                        "reserve",
                        record=record,
                        command=command,
                        requirement=requirement,
                        runtime_observation=observation,
                        observations=prompt,
                    )
            if observation is not None:
                observation.close()
            self._require_command_current(command)
            pin = self._network.prepare(
                requirement.selection.endpoint_projection, deadline_ns=cutoff
            )
            # Only a channel command carries a parent authorization. A supplied
            # validator still owns its callbacks even for a local command.
            local_command = (
                command is None
                or type(command) is _DiscoveryCommand
                and command.channel_refresh is None
            )
            has_parent = (
                not local_command
                or getattr(self._require_command_current, "__func__", None)
                is not _REQUIRE_COMMAND_CURRENT
            )
            context = _CatalogContext(
                self,
                requirement,
                scope,
                route,
                record,
                pin,
                cutoff,
                prefix=reserved,
                observations=prompt,
                require_parent_current=(lambda: self._require_command_current(command))
                if has_parent
                else None,
            )
            with self._lock:
                if self._closed.is_set():
                    raise ValueError
                self._live = context
            self._require_current(context)
            request = self._envelope(record, route, origin)
            returned = route._handler_callable(request, context)
            diagnostic = "catalog_invalid"
            admission = context._admit_normalized(
                returned.data
                if type(returned) is CapabilityInvocationResponseEnvelope
                else returned.payload
                if type(returned) is McpCatalogReadResponse
                else returned
            )
            response = self._response(request, returned)
            if response.payload["status"] != "succeeded":
                diagnostic = response.payload["failure_code"]
                raise ValueError
            if not context._acknowledged:
                raise ValueError
            context._require_live()
            self._network.require_current(pin, deadline_ns=context._cutoff)
            # The observation writer checks these same parents in its own
            # transaction; no effect occurs between here and that fresh fence.
            observed = self._write(
                "observe",
                expected=context._prefix,
                reservation=reservation,
                response=response,
                observed_at_epoch_ms=time.time_ns() // 1_000_000,
                response_admission_digest=admission,
                context=context,
            )
            context._require_live()
            result = CatalogDiscoveryResult(
                operation_id,
                "observed",
                "started",
                None,
                response,
                observed.terminal_fact["expires_at_epoch_ms"],
                accepted_count=observed.terminal_fact["accepted_count"],
                rejected_count=observed.terminal_fact["rejected_count"],
            )
            observation = _Observation(
                result,
                requirement,
                route,
                observed,
                min(
                    time.monotonic_ns() + 300_000_000_000,
                    time.monotonic_ns()
                    + max(0, result.expires_at_epoch_ms - time.time_ns() // 1_000_000) * 1_000_000,
                ),
            )
            with self._lock:
                if self._closed.is_set():
                    raise ValueError
                self._observations[operation_id] = observation
            return result
        except _DuplicateCommand:
            duplicate = self._duplicate(command)
            if duplicate is None:
                raise RemoteCatalogDiscoveryOutcomeUnknown(
                    "remote_catalog_command_outcome_unknown"
                ) from None
            return duplicate
        except RemoteCatalogDiscoveryConflict, RemoteCatalogDiscoveryOutcomeUnknown:
            raise
        except Exception as exc:
            if isinstance(exc, RemoteNetworkPolicyUnavailable):
                diagnostic = "endpoint_rejected"
            if context is not None and context._reflection_blocked:
                diagnostic = "credential_reflection_blocked"
            report_catalog_review_failure(exc, phase="catalog_result", diagnostic_code=diagnostic)
            if (
                context is not None
                and context._reflection_blocked
                and context._reflection_fence_unconfirmed
            ):
                return CatalogDiscoveryResult(operation_id, "unavailable", "unknown", diagnostic)
            if context is not None:
                # A terminal ordinary rejection releases credential use. End
                # host custody first; a failed journal write retains the fence.
                context._close()
            return self._failed(operation_id, diagnostic, command, reservation)
        finally:
            if context is not None:
                context._close()
            elif prompt is not None:
                prompt.close()

    def _mark(self, context):
        context._require_live()
        self._network.require_current(context._pin, deadline_ns=context._cutoff)
        # Dispatch is authorized by the following writer's current parent
        # checks, before the durable marker can release network permission.
        context._prefix = self._write(
            "mark_dispatch_started",
            expected=context._prefix,
            dispatched_at_epoch_ms=time.time_ns() // 1_000_000,
            context=context,
        )
        context._require_live()
        # A lost commit acknowledgement does not reach this point. Neither
        # clock movement nor delivery delay can enlarge the prepared cutoff.
        now = time.monotonic_ns()
        remaining = context._record.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000
        cutoff = min(context._cutoff, now + remaining * 1_000_000, now + 60_000_000_000)
        if not now < cutoff < 2**63:
            raise ValueError
        return cutoff

    def _require_current(self, context, *, _storage_session=None, _transaction_scope=None):
        context._require_live()
        with self._authority._lock:
            self._authority._require_operation_current(
                context._requirement,
                _storage_session=_storage_session,
                _transaction_scope=_transaction_scope,
                _prompt_observations=context._observations,
            )
        _revalidate_exact_provider_runtime_route(
            runtime_snapshot=context._requirement.generation,
            seal=context._route,
        )
        context._require_live()

    def _write(
        self,
        method,
        *,
        context=None,
        command=None,
        requirement=None,
        runtime_observation=None,
        observations=None,
        reservation=None,
        **fields,
    ):
        # Grant/revoke and client-selection commands take authority before the
        # writer queue. Settlement must use that same order: owning the writer
        # while awaiting their authority lock deadlocks both operations.
        completed = None
        with self._authority._lock:
            observed = context._observations if context is not None else observations
            with _catalog_writer(self, observed, check_receipt_expiry=command is not None) as (
                storage,
                scope,
            ):
                store = storage.catalog_operations
                if command is not None:
                    if method != "reserve" or requirement is None:
                        raise ValueError
                    self._require_command_current(command)
                    self._authority._require_current(
                        requirement,
                        _runtime_observation=runtime_observation,
                        _storage_session=storage,
                        _transaction_scope=scope,
                    )
                    reservation = reserve_command(storage, command, fields["record"])
                if context is not None:
                    self._require_current(
                        context, _storage_session=storage, _transaction_scope=scope
                    )
                    if fields["expected"].record != context._record:
                        raise ValueError
                result = getattr(store, method)(scope=scope, **fields)
                if reservation is not None and method in ("observe", "reject"):
                    completed = finish_reservation(storage, reservation, result)
                if command is not None:
                    self._require_command_current(command)
                    self._authority._require_current(
                        requirement,
                        _runtime_observation=runtime_observation,
                        _storage_session=storage,
                        _transaction_scope=scope,
                    )
                if context is not None:
                    context._require_live()
            # Reserve and dispatch validated their canonical transition inside
            # the writer. Its acknowledged commit and confirmed lease cleanup
            # let the next writer use that exact expected prefix in its CAS.
            cleanup = getattr(storage, "_fact_cleanup_receipt", None)
            acknowledged = (
                method in ("reserve", "mark_dispatch_started")
                and type(result) is CatalogOperation
                and cleanup is not None
                and cleanup.confirmed is True
                and getattr(self._read, "__func__", None) is _READ_OPERATION
            )
            if completed is not None:
                acknowledge_terminal(self, result, completed)
            elif not acknowledged and self._read(result.record.payload["operation_id"]) != result:
                raise ValueError
            return (result, reservation) if command is not None else result

    def _duplicate(self, command):
        with _catalog_read_session(self) as storage:
            current = self._duplicate_record(storage, command)
        return None if current is None else replace(self._inspect_current(current), duplicate=True)

    @staticmethod
    def _duplicate_record(storage, command):
        entry = storage.idempotency.get(scope=command.scope, idempotency_key=command.key)
        if entry is None:
            return None
        if entry.request_digest != command.digest:
            raise RemoteCatalogDiscoveryConflict("remote_catalog_idempotency_conflict")
        # Registry state suppresses replay; canonical operation facts describe outcome.
        current = storage.catalog_operations.get(entry.invocation_id)
        if current is None or (
            current.record.payload["authority_scope"]["remote_source_id"],
            current.record.payload["connection_id"],
            current.record.payload["grant_event_revision"],
            current.record.payload["authority_scope"]["provider"]["provider_id"],
        ) != (
            command.source_id,
            command.connection_id,
            command.grant_revision,
            entry.selected_provider_id,
        ):
            raise RemoteCatalogDiscoveryOutcomeUnknown("remote_catalog_command_outcome_unknown")
        return current

    def _read(self, identity):
        with _catalog_read_session(self) as storage:
            return storage.catalog_operations.get(identity)

    def _failed(self, operation_id, diagnostic, command, reservation):
        # Never reconstruct dispatch state from a possibly stale local value.
        try:
            current = self._read(operation_id)
            if current is None:
                return CatalogDiscoveryResult(
                    operation_id, "unavailable", "not_started", diagnostic
                )
            if command is not None and reservation is None:
                # A reserve acknowledgement can be lost after commit. Recover
                # only this operation's original receipt, never a successor's.
                with _catalog_read_session(self) as storage:
                    reservation = storage.idempotency.get(
                        scope=command.scope, idempotency_key=command.key
                    )
                if (
                    reservation is None
                    or reservation.invocation_id != operation_id
                    or reservation.request_digest != command.digest
                ):
                    raise ValueError
            if current.state in ("reserved", "dispatch_started"):
                current = self._write(
                    "reject", expected=current, diagnostic_code=diagnostic, reservation=reservation
                )
            elif current.state == "rejected" and reservation is not None:
                # Credential reflection owns an earlier atomic rejection and
                # recipient invalidation. Complete its command without a new event.
                with _catalog_writer(self) as (storage, _):
                    if storage.catalog_operations.get(operation_id) != current:
                        raise ValueError
                    completed = finish_reservation(storage, reservation, current)
                acknowledge_terminal(self, current, completed)
            # A failed publication acknowledgement with an observed journal
            # still releases no contents. Explicit discovery is needed again.
            return CatalogDiscoveryResult(
                operation_id,
                "rejected" if current.state == "rejected" else "unavailable",
                "started" if current.dispatched else "not_started",
                diagnostic,
            )
        except RemoteCatalogDiscoveryOutcomeUnknown:
            raise
        except Exception:
            if command is not None and reservation is not None:
                raise RemoteCatalogDiscoveryOutcomeUnknown(
                    "remote_catalog_command_outcome_unknown"
                ) from None
            return CatalogDiscoveryResult(operation_id, "unavailable", "unknown", diagnostic)

    def observation(self, *, operation_id: str, maintenance=False):
        """Read admitted transient contents; perform no network work or new grants."""
        item, _ = self._binding_observation(operation_id, maintenance=maintenance)
        return item.result

    def _binding_observation(self, operation_id, *, maintenance=False, _storage_session=None):
        """Return contents and revision from the same completed observation."""
        try:
            require_correlation_id(operation_id)
            with self._lock:
                self._expire()
                item = self._observations[operation_id]
            with self._mounted.open_operation_scope() as scope:

                def read():
                    with ExitStack() as readers:
                        storage = _storage_session
                        with self._authority._lock:
                            if (
                                storage is None
                                and _revalidate_exact_provider_runtime_route is _REVALIDATE_ROUTE
                                and _original_source_pipeline(self)
                            ):
                                storage = readers.enter_context(_catalog_read_session(self))
                            self._authority._require_operation_current(
                                item.requirement,
                                maintenance=maintenance,
                                **({"_storage_session": storage} if storage is not None else {}),
                            )
                        _revalidate_exact_provider_runtime_route(
                            runtime_snapshot=item.requirement.generation,
                            seal=item.route,
                        )
                        if storage is None:
                            storage = readers.enter_context(_catalog_read_session(self))
                        revision = storage.catalog_operations.require_observation_current(
                            item.journal
                        )
                    with self._lock:
                        self._expire()
                        if self._observations.get(operation_id) is not item:
                            raise ValueError
                    return item, revision

                return scope._run_while_active(read)
        except Exception:
            with self._lock:
                if type(operation_id) is str:
                    self._observations.pop(operation_id, None)
            raise RemoteCatalogDiscoveryUnavailable(
                "remote_catalog_observation_unavailable"
            ) from None

    def _saved_binding_observation_at(
        self,
        revision,
        snapshot_id,
        *,
        maintenance=False,
        readiness_revision=None,
        _storage_session=None,
        _transaction_scope=None,
        _source_inputs=None,
        _source_id=None,
        _prompt_observations=None,
        _selected_definitions=None,
    ):
        """Require current readiness without recovering discovery contents."""
        return saved_binding_observation(
            self,
            revision,
            snapshot_id,
            maintenance=maintenance,
            readiness_revision=readiness_revision,
            require_readiness=True,
            storage_session=_storage_session,
            transaction_scope=_transaction_scope,
            source_inputs=_source_inputs,
            source_id=_source_id,
            prompt_observations=_prompt_observations,
            selected_definitions=_selected_definitions,
        )

    def _saved_run_source_observation_at(
        self,
        revision,
        snapshot_id,
        *,
        readiness_revision,
        maintenance=False,
        _storage_session=None,
        _transaction_scope=None,
        _source_inputs=None,
        _source_id=None,
        _prompt_observations=None,
        _selected_definitions=None,
        _with_authorization=False,
    ):
        """Read an admitted Run's exact lineage; never renew its original lease."""
        return saved_binding_observation(
            self,
            revision,
            snapshot_id,
            maintenance=maintenance,
            readiness_revision=readiness_revision,
            require_readiness=False,
            storage_session=_storage_session,
            transaction_scope=_transaction_scope,
            source_inputs=_source_inputs,
            source_id=_source_id,
            prompt_observations=_prompt_observations,
            selected_definitions=_selected_definitions,
            with_authorization=_with_authorization,
        )

    def _saved_result_source_observation_at(
        self,
        revision,
        snapshot_id,
        *,
        readiness_revision,
        _storage_session=None,
        _transaction_scope=None,
        _source_inputs=None,
        _source_id=None,
        _prompt_observations=None,
        _selected_definitions=None,
    ):
        """Revalidate a completed result's pinned lineage, never invocation readiness.

        The exact earlier readiness event is mandatory. This cannot select a new
        witness, restore catalog contents or renew any prepared tool deadline.
        """
        return self._saved_run_source_observation_at(
            revision,
            snapshot_id,
            readiness_revision=readiness_revision,
            maintenance=True,
            _storage_session=_storage_session,
            _transaction_scope=_transaction_scope,
            _source_inputs=_source_inputs,
            _source_id=_source_id,
            _prompt_observations=_prompt_observations,
            _selected_definitions=_selected_definitions,
        )

    def inspect_operation(self, *, operation_id: str, source_id=None, connection_id=None):
        """Durable metadata only, including prefixes interrupted by process loss."""
        try:
            current = self._read(operation_id)
            if current is None:
                raise ValueError
            if (source_id is not None or connection_id is not None) and (
                current.record.payload["authority_scope"]["remote_source_id"],
                current.record.payload["connection_id"],
            ) != (source_id, connection_id):
                raise ValueError
            return self._inspect_current(current)
        except Exception:
            raise RemoteCatalogDiscoveryUnavailable(
                "remote_catalog_operation_unavailable"
            ) from None

    @staticmethod
    def _inspect_current(current):
        return CatalogDiscoveryResult(
            current.record.payload["operation_id"],
            current.state,
            "started" if current.dispatched else "not_started",
            current.terminal_fact.get("diagnostic_code") if current.terminal_fact else None,
            operation_deadline_epoch_ms=current.record.payload["deadline_epoch_ms"],
            expires_at_epoch_ms=(
                current.terminal_fact.get("expires_at_epoch_ms") if current.terminal_fact else None
            ),
            accepted_count=(
                current.terminal_fact["accepted_count"] if current.state == "observed" else None
            ),
            rejected_count=(
                current.terminal_fact["rejected_count"] if current.state == "observed" else None
            ),
        )

    def inspect_catalog_view(self, *, source_id, connection_id, operation_id=None):
        """Read the operation and its live availability under a single mounted read."""
        from branespace.app.services.agents.tools.authority.binding_observation import (
            _original_dispatch,
        )

        if (
            not _original_dispatch(self, RemoteCatalogDiscovery, _VIEW_READERS)
            or _revalidate_exact_provider_runtime_route is not _REVALIDATE_ROUTE
            or not _original_source_pipeline(self)
        ):
            return NotImplemented
        entered = False

        def read():
            nonlocal entered
            with self._authority._lock, _catalog_read_session(self) as storage:
                entered = True
                if operation_id is None:
                    current = storage.catalog_operations.latest_for_source(
                        source_id=source_id,
                        connection_id=connection_id,
                    )
                    if current is None:
                        return None, False
                else:
                    current = storage.catalog_operations.get(operation_id)
                    if current is None or (
                        current.record.payload["authority_scope"]["remote_source_id"],
                        current.record.payload["connection_id"],
                    ) != (source_id, connection_id):
                        raise ValueError
                result = self._inspect_current(current)
                if result.status != "observed":
                    return result, False
                try:
                    self._binding_observation(result.operation_id, _storage_session=storage)
                except RemoteCatalogDiscoveryUnavailable:
                    return result, False
                return result, True

        try:
            with self._mounted.open_operation_scope() as scope:
                return scope._run_while_active(read)
        except Exception:
            if not entered:
                # Durable operation metadata can outlive its mounted owner.
                return NotImplemented
            raise RemoteCatalogDiscoveryUnavailable(
                "remote_catalog_operation_unavailable"
            ) from None

    def inspect_latest(self, *, source_id: str, connection_id: str):
        """Find durable state after response or page loss without live custody."""
        try:
            with _catalog_read_session(self) as storage:
                current = storage.catalog_operations.latest_for_source(
                    source_id=source_id, connection_id=connection_id
                )
            if current is None:
                return None
            return self._inspect_current(current)
        except Exception:
            raise RemoteCatalogDiscoveryUnavailable(
                "remote_catalog_operation_unavailable"
            ) from None

    def _expire(self):
        if self._closed.is_set():
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_discovery_closed")
        for identity, item in tuple(self._observations.items()):
            if (
                time.monotonic_ns() >= item.cutoff_ns
                or time.time_ns() // 1_000_000 >= item.result.expires_at_epoch_ms
            ):
                del self._observations[identity]

    def close(self):
        self._closed.set()
        with self._lock:
            self._observations.clear()

    @staticmethod
    def _route(requirement):
        provider = requirement.authority.payload["provider"]
        descriptor = next(
            item
            for item in requirement.generation.active_capabilities.descriptors_for(
                CATALOG_CAPABILITY
            )
            if item.provider_id == provider["provider_id"]
        )
        return _seal_exact_provider_runtime_route(
            runtime_snapshot=requirement.generation,
            provider_id=provider["provider_id"],
            provider_plugin_id=provider["provider_plugin_id"],
            capability_name=CATALOG_CAPABILITY,
            risk_class=descriptor.risk_class,
            contract_steward_plugin_id=provider["contract_steward_plugin_id"],
            contract_id=provider["contract_id"],
            contract_digest=provider["contract_digest"],
            require_context=True,
        )

    @staticmethod
    def _envelope(record, route, origin):
        provider = route._provider
        return CapabilityInvocationRequestEnvelope(
            invocation_id=record.payload["operation_id"],
            command_name=_COMMAND,
            command_origin=origin,
            caller_plugin_id=CATALOG_CALLER,
            capability_name=CATALOG_CAPABILITY,
            requested_provider_id=provider.provider_id,
            selected_provider_id=provider.provider_id,
            selected_provider_plugin_id=provider.provider_plugin_id,
            selected_capability_name=CATALOG_CAPABILITY,
            selected_risk_class=provider.risk_class.value,
            payload={"schema_version": 1},
        )

    @staticmethod
    def _response(request, returned):
        if type(returned) is CapabilityInvocationResponseEnvelope:
            if (
                returned.invocation_id,
                returned.provider_id,
                returned.provider_plugin_id,
                returned.capability_name,
            ) != (
                request.invocation_id,
                request.selected_provider_id,
                request.selected_provider_plugin_id,
                request.selected_capability_name,
            ):
                raise ValueError
            returned = returned.data
        elif type(returned) is McpCatalogReadResponse:
            returned = returned.payload
        return McpCatalogReadResponse(returned)


def _admit(origin):
    try:
        _POLICY.require_allowed(CommandRequest(command_name=_COMMAND, origin=origin, actor_id=None))
    except Exception:
        raise RemoteCatalogDiscoveryUnavailable("remote_catalog_command_not_allowed") from None


_SEAL_ROUTE = _seal_exact_provider_runtime_route
_PREPARE_CREDENTIALS = prepare_catalog_credentials
_REVALIDATE_ROUTE = _revalidate_exact_provider_runtime_route
_READ_OPERATION = RemoteCatalogDiscovery._read
_REQUIRE_COMMAND_CURRENT = RemoteCatalogDiscovery._require_command_current
_VIEW_READERS = tuple(
    (name, vars(RemoteCatalogDiscovery)[name])
    for name in (
        "inspect_latest",
        "inspect_operation",
        "_inspect_current",
        "_read",
        "observation",
        "_binding_observation",
    )
)


_TRANSFER_DISPATCH = tuple(
    (name, descriptor)
    for name, descriptor in RemoteCatalogDiscovery.__dict__.items()
    if isinstance(descriptor, (_FunctionType, staticmethod, classmethod, property))
)
