"""Trusted source-specific catalog grants. Selection and granting perform no network work."""

from __future__ import annotations

import math
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import FunctionType as _FunctionType

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
)
from branespace.app.services.extensions.runtime.loading.health import (
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.governance.connections.catalog.client_options import (
    MAX_SNAPSHOTS,
    SNAPSHOT_LIFETIME_SECONDS,
    RemoteToolClientOptionsCatalog,
    RemoteToolClientSelection,
    RemoteToolClientSelectionRequired,
)
from branespace.app.services.governance.connections.catalog.recipient_review import (
    StaticRecipientCandidate,
    prepare_static_recipient,
    recipient_review,
)
from branespace.app.services.governance.connections.catalog.runtime_observation import (
    _catalog_read_session,
)
from branespace.app.services.governance.connections.lifecycle.storage import (
    connection_storage,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
)
from branespace.app.services.governance.local_access.web_shell_presenter.recipient_proof import (
    StaticMcpRecipientProof,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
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
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.domain.tools.agent.authority.scopes import McpAuthorityScope
from branespace.kernel.domain.tools.agent.declarations.bindings import CONNECTION_COMMITMENT_FIELDS
from branespace.kernel.domain.tools.agent.declarations.facets import REMOTE_PACKAGE_COORDINATES
from branespace.kernel.domain.tools.agent.values.json_values import bounded_text
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.client_selections import SavedRemoteClientSelection
from branespace.kernel.domain.tools.remote.operations import CATALOG_CALLER_PLUGIN_ID
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService

CATALOG_CALLER = CATALOG_CALLER_PLUGIN_ID
CATALOG_CAPABILITY = "mcp.catalog.read"
CATALOG_SCOPE_ID = "mcp.catalog.read.authority_scope.v1"
_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(
            name="kernel.agent_tools.catalog." + action,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        )
        for action in ("authorize", "revoke")
    )
)


class RemoteCatalogAuthorityUnavailable(RuntimeError):
    """Fixed diagnostic; provider errors and connection material are never echoed."""


class RemoteCatalogCallerUnavailable(RemoteCatalogAuthorityUnavailable):
    """A healthy runtime has no admitted activation of the required catalog caller."""


class RemoteCatalogAuthorityConflict(RemoteCatalogAuthorityUnavailable):
    """An exact selector, reviewed revision or command key changed."""


class RemoteCatalogClientSelectionRequired(RemoteCatalogAuthorityConflict):
    """Review the current source/client/connection choice before catalog authority."""


class RemoteCatalogOAuthReauthorizationRequired(RemoteCatalogAuthorityConflict):
    """A consumed OAuth ceremony no longer covers the current connection or source."""


class RemoteCatalogAuthorityOutcomeUnknown(RemoteCatalogAuthorityUnavailable):
    """An unconfirmed grant command must be inspected without replay."""


@dataclass(frozen=True, slots=True)
class RemoteCatalogGrantInspection:
    authority_requirement_id: str
    source_id: str
    client_id: str
    endpoint: str = field(repr=False)
    grant: ScopedPermissionGrant
    grant_status: str
    connection_id: str
    selection_revision: int
    grant_revision: int | None
    provider_id: str
    provider_plugin_id: str
    network_policy_class: str
    data_egress_class: str
    authentication_class: str
    recipient_review: dict | None
    expires_in_seconds: int = SNAPSHOT_LIFETIME_SECONDS


@dataclass(frozen=True, slots=True)
class RemoteCatalogGrantMutation:
    authority_requirement_id: str
    source_id: str
    connection_id: str
    action: str
    duplicate: bool


@dataclass(frozen=True, slots=True, repr=False)
class _Requirement:
    identity: str
    selection: RemoteToolClientSelection
    authority: McpAuthorityScope
    grant: ScopedPermissionGrant
    generation: PluginRuntimeLoadingResult = field(compare=False)
    deadline: float
    saved_selection: SavedRemoteClientSelection
    recipient: StaticRecipientCandidate | None
    issued_at: str
    expires_at: str
    refresh_at_ms: int | None = field(default=None, compare=False)


_CLI_CATALOG_GUARD = object()


class RemoteCatalogAuthority:
    """Own explicit options and finite opaque grant requirements for one mounted host.

    An inspection token is only a selector. Authorize re-derives its complete
    current scope in the grant transaction. Revoke may withdraw its exact old
    grant after source changes; withdrawing authority needs no live provider.
    This service creates neither a dispatch context nor invocation authority.
    """

    def __init__(
        self,
        *,
        home: Path | None,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        presenter_registry=None,
        monotonic=time.monotonic,
        _cli_guard=None,
        storage_provider=None,
    ):
        if _cli_guard is not None and (
            _cli_guard is not _CLI_CATALOG_GUARD or presenter_registry is not None
        ):
            raise RemoteCatalogAuthorityUnavailable("remote_catalog_presenter_invalid")
        self._cli = _cli_guard is _CLI_CATALOG_GUARD
        self._home = resolve_home(home)
        self._provider = connection_storage(storage_provider)
        self._roots = tuple(Path(root).resolve() for root in plugin_source_roots)
        self._mounted = mounted_runtime
        self._clock = monotonic
        self._presenters = presenter_registry
        self._options = RemoteToolClientOptionsCatalog(
            home=self._home,
            plugin_source_roots=self._roots,
            mounted_runtime=mounted_runtime,
            monotonic=monotonic,
            storage_provider=self._provider,
        )
        self._lock = threading.RLock()
        self._requirements: dict[str, _Requirement] = {}
        self._closed = False

    @classmethod
    def for_controlling_terminal(
        cls, *, home, plugin_source_roots, mounted_runtime, storage_provider=None
    ):
        return cls(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            _cli_guard=_CLI_CATALOG_GUARD,
            storage_provider=storage_provider,
        )

    def client_options(self, *, source_id: str, connection_id: str):
        with self._lock, _boundary():
            self._expire()
            return self._options.issue(source_id=source_id, connection_id=connection_id)

    def read_client_selection(self, *, source_id: str, connection_id: str):
        return self._options.read_selection(source_id=source_id, connection_id=connection_id)

    def save_client_selection(self, **values):
        with self._lock:
            return self._options.save_selection(**values)

    def clear_client_selection(self, **values):
        with self._lock:
            return self._options.clear_selection(**values)

    def inspect(
        self,
        *,
        source_id: str,
        connection_id: str,
        remote_client_options_snapshot_id: str,
        option_id: str,
    ) -> RemoteCatalogGrantInspection:
        with self._lock, _boundary():
            self._expire()
            if len(self._requirements) >= MAX_SNAPSHOTS:
                raise RemoteCatalogAuthorityUnavailable("remote_catalog_requirement_capacity")
            with self._mounted.open_operation_scope() as operation:
                requirement = operation._run_while_active(
                    lambda: self._derive(
                        # A local catalog review may precede an approved proactive refresh.
                        # Discovery still requires a fresh credential before dispatch.
                        maintenance=True,
                        source_id=source_id,
                        connection_id=connection_id,
                        remote_client_options_snapshot_id=remote_client_options_snapshot_id,
                        option_id=option_id,
                    )
                )
            with _catalog_read_session(self) as storage:
                record, revision = storage.scoped_permissions.get_current_with_event_revision(
                    **asdict(requirement.grant)
                )
                self._require_record(requirement, record)
            self._requirements[requirement.identity] = requirement
            return _view(requirement, record, revision, self._clock())

    def inspect_saved(self, *, source_id: str, connection_id: str):
        """Prepare a fresh grant review for the operator's existing saved choice."""
        with self._lock, _boundary():
            if self._uses_saved_snapshot():
                return self._inspect_saved_in_snapshot(source_id, connection_id)
            saved = self._options.read_selection(source_id=source_id, connection_id=connection_id)
            if saved is None or saved.payload["state"] != "selected":
                raise RemoteCatalogClientSelectionRequired("remote_client_selection_required")
            options = self.client_options(source_id=source_id, connection_id=connection_id)
            matches = tuple(
                item
                for item in options.options
                if item.client_id == saved.payload["client_binding"]["client_id"]
            )
            if len(matches) != 1:
                raise RemoteCatalogClientSelectionRequired("remote_client_selection_required")
            return self.inspect(
                source_id=source_id,
                connection_id=connection_id,
                remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
                option_id=matches[0].option_id,
            )

    def _uses_saved_snapshot(self):
        from branespace.app.services.agents.tools.authority.binding_observation import (
            _original_dispatch,
        )

        from .client_options import _TRANSFER_DISPATCH as options_methods
        from .saved_observations import public_materializers_original

        return (
            _original_dispatch(self, RemoteCatalogAuthority, _TRANSFER_DISPATCH)
            and _original_dispatch(self._options, RemoteToolClientOptionsCatalog, options_methods)
            and self._provider is self._options._provider
            and self._mounted is self._options._mounted
            and self._clock is time.monotonic
            and self._options._clock is time.monotonic
            and public_materializers_original()
        )

    def _read_saved_review(self, storage, source_id, connection_id):
        query = dict(source_id=source_id, connection_id=connection_id, _storage_session=storage)
        saved = self._options.read_selection(**query)
        if saved is None or saved.payload["state"] != "selected":
            raise RemoteCatalogClientSelectionRequired("remote_client_selection_required")
        self._expire()
        options = self._options.issue(**query)
        matches = [
            item
            for item in options.options
            if item.client_id == saved.payload["client_binding"]["client_id"]
        ]
        if len(matches) != 1:
            raise RemoteCatalogClientSelectionRequired("remote_client_selection_required")
        self._expire()
        if len(self._requirements) >= MAX_SNAPSHOTS:
            raise RemoteCatalogAuthorityUnavailable("remote_catalog_requirement_capacity")
        requirement = self._derive(
            maintenance=True,
            **query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=matches[0].option_id,
        )
        record, revision = storage.scoped_permissions.get_current_with_event_revision(
            **asdict(requirement.grant)
        )
        self._require_record(requirement, record)
        return requirement, record, revision

    def _publish_saved_review(self, inputs):
        requirement, record, revision = inputs
        self._requirements[requirement.identity] = requirement
        return _view(requirement, record, revision, self._clock())

    def _inspect_saved_in_snapshot(self, source_id, connection_id):
        with self._mounted.open_operation_scope() as operation:

            def read():
                with _catalog_read_session(self) as storage:
                    return self._read_saved_review(storage, source_id, connection_id)

            inputs = operation._run_while_active(read)
        return self._publish_saved_review(inputs)

    @contextmanager
    def _routed_saved_review(self, storage, provider, source_id, connection_id):
        """Prepare a grant selector during the host's coherent routing read."""
        publication = self._mounted.loading_result._publication_metadata
        if (
            provider is not self._provider
            or publication is None
            or storage.admitted_history != publication.history
            or not self._uses_saved_snapshot()
            or not self._lock.acquire(blocking=False)
        ):
            yield None
            return
        try:
            # Routing already owns storage. Never wait on an authority owner
            # here. On contention the caller closes storage and uses inspect_saved.
            with _boundary(), self._mounted.open_operation_scope() as operation:
                inputs = operation._run_while_active(
                    lambda: self._read_saved_review(storage, source_id, connection_id)
                )
            # Publication is requested only after the routing read closes cleanly.
            yield lambda: self._publish_saved_review(inputs)
        finally:
            self._lock.release()

    def inspect_requirement(self, *, authority_requirement_id: str):
        """Read exact grant metadata without requiring a still-current provider."""
        with self._lock, _boundary():
            requirement = self._require(authority_requirement_id)
            with _catalog_read_session(self) as storage:
                record, revision = storage.scoped_permissions.get_current_with_event_revision(
                    **asdict(requirement.grant)
                )
                self._require_record(requirement, record)
            return _view(requirement, record, revision, self._clock())

    def authorize(
        self,
        *,
        authority_requirement_id,
        command_origin,
        source_id=None,
        connection_id=None,
        expected_selection_revision=None,
        expected_grant_revision=None,
        idempotency_key=None,
        presenter_proof=None,
    ):
        return self._grant_command(
            "authorize",
            command_origin,
            idempotency_key,
            {
                "authority_requirement_id": authority_requirement_id,
                "source_id": source_id,
                "connection_id": connection_id,
                "expected_selection_revision": expected_selection_revision,
                "expected_grant_revision": expected_grant_revision,
            },
            presenter_proof=presenter_proof,
        )

    def revoke(
        self,
        *,
        authority_requirement_id,
        command_origin,
        source_id=None,
        connection_id=None,
        expected_selection_revision=None,
        expected_grant_revision=None,
        idempotency_key=None,
    ):
        return self._grant_command(
            "revoke",
            command_origin,
            idempotency_key,
            {
                "authority_requirement_id": authority_requirement_id,
                "source_id": source_id,
                "connection_id": connection_id,
                "expected_selection_revision": expected_selection_revision,
                "expected_grant_revision": expected_grant_revision,
            },
        )

    def _grant_command(self, action, origin, key, payload, *, presenter_proof=None):
        _admit(action, origin)
        with self._lock, _boundary():
            proof = None if presenter_proof is None else StaticMcpRecipientProof(presenter_proof)
            if proof is not None:
                payload = {**payload, "presenter_decision_proof_digest": proof.digest}
            command_scope, digest = self._command(action, origin, key, payload)
            if self._completed(command_scope, digest, key):
                return self._result(action, payload, duplicate=True)
            requirement = self._require(payload["authority_requirement_id"])
            if (
                requirement.authority.payload["remote_source_id"],
                requirement.selection.connection_id,
                requirement.saved_selection.payload["revision"],
            ) != (
                payload["source_id"],
                payload["connection_id"],
                payload["expected_selection_revision"],
            ):
                raise RemoteCatalogAuthorityConflict("remote_catalog_selection_conflict")

            def operation():
                def mutate(proof_digest=None, presenter_origin="web_shell"):
                    return self._mutate_grant(
                        action,
                        key,
                        payload,
                        command_scope,
                        digest,
                        requirement,
                        proof_digest,
                        presenter_origin=presenter_origin,
                    )

                if action == "authorize" and requirement.recipient is not None:
                    if origin == LOCAL_CLI_COMMAND_ORIGIN and self._cli and proof is None:
                        from branespace.app.services.governance.connections.catalog.recipient_review import (
                            confirm_static_recipient_on_controlling_terminal,
                        )

                        return mutate(
                            confirm_static_recipient_on_controlling_terminal(
                                recipient_review(requirement, payload["expected_grant_revision"])
                            ),
                            "cli_tty",
                        )
                    if (
                        origin != LOCAL_HTTP_COMMAND_ORIGIN
                        or type(self._presenters) is not InMemoryWebShellPresenterRegistry
                    ):
                        raise RemoteCatalogAuthorityUnavailable(
                            "remote_catalog_recipient_proof_required"
                        )
                    return self._presenters.apply_verified_static_mcp_recipient_proof(
                        proof=proof,
                        review=recipient_review(requirement, payload["expected_grant_revision"]),
                        acceptance_cas=mutate,
                    )
                if proof is not None:
                    raise RemoteCatalogAuthorityUnavailable(
                        "remote_catalog_recipient_proof_unexpected"
                    )
                return mutate()

            if action == "authorize":
                with self._mounted.open_operation_scope() as scope:
                    return scope._run_while_active(operation)
            return operation()

    @staticmethod
    def _command(action, origin, key, payload):
        validate_idempotency_key(key)
        require_correlation_id(payload["authority_requirement_id"])
        bounded_text(payload["source_id"], 255, minimum=1)
        validate_connection_id(payload["connection_id"])
        for name in ("expected_selection_revision", "expected_grant_revision"):
            value = payload[name]
            if name == "expected_grant_revision" and value is None:
                continue
            if type(value) is not int or not 1 <= value < 2**63:
                raise RemoteCatalogAuthorityConflict("remote_catalog_revision_conflict")
        scope = CommandIdempotencyScope(
            command_name="kernel.agent_tools.catalog." + action,
            command_origin=origin,
            authority_scope="local_operator",
            profile_namespace="agent_tools.catalog_grants",
        )
        return scope, command_idempotency_request_digest(scope=scope, payload=payload)

    def _completed(self, scope, digest, key):
        with _catalog_read_session(self) as storage:
            record = storage.idempotency.get(scope=scope, idempotency_key=key)
        if record is None:
            return False
        if record.request_digest != digest:
            raise RemoteCatalogAuthorityConflict("remote_catalog_idempotency_conflict")
        if record.state is not CommandIdempotencyRecordState.COMPLETED:
            raise RemoteCatalogAuthorityOutcomeUnknown("remote_catalog_grant_outcome_unknown")
        return True

    def _mutate_grant(
        self,
        action,
        key,
        payload,
        command_scope,
        digest,
        requirement,
        proof_digest,
        *,
        presenter_origin="web_shell",
    ):
        now = datetime.now(UTC)
        timestamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        duplicate = False
        with _grant_writer(self._provider) as (storage, scope):
            grants, commands = storage.scoped_permissions, storage.idempotency
            service = ScopedPermissionGrantService(
                grants=grants, events=storage.events, transactions=storage
            )
            reservation = commands.reserve(
                scope=command_scope,
                idempotency_key=key,
                request_digest=digest,
                selected_provider_id=None,
                invocation_id=None,
                now=timestamp,
                expires_at=(now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
            if reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
                duplicate = True
            elif reservation.state is not CommandIdempotencyReservationState.RESERVED:
                raise RemoteCatalogAuthorityConflict("remote_catalog_idempotency_conflict")
            else:
                record, revision = grants.get_current_with_event_revision(
                    **asdict(requirement.grant)
                )
                self._require_record(requirement, record)
                if revision != payload["expected_grant_revision"]:
                    raise RemoteCatalogAuthorityConflict("remote_catalog_grant_revision_conflict")
                if action == "authorize":
                    self._require_current(
                        requirement,
                        maintenance=True,
                        _storage_session=storage,
                        _transaction_scope=scope,
                    )
                    result = service.grant_in_current_transaction(
                        scope=scope,
                        **asdict(requirement.grant),
                        authority_scope=requirement.authority.payload,
                        actor_id="local.node.operator",
                    )
                    if requirement.recipient is not None:
                        requirement.recipient.persist(
                            storage=storage,
                            scope=scope,
                            grant=requirement.grant,
                            proof_digest=proof_digest,
                            presenter_origin=presenter_origin,
                        )
                    self._require_current(
                        requirement,
                        maintenance=True,
                        _storage_session=storage,
                        _transaction_scope=scope,
                    )
                else:
                    result = service.revoke_in_current_transaction(
                        scope=scope,
                        **asdict(requirement.grant),
                        actor_id="local.node.operator",
                    ).record
                self._require_record(requirement, result)
                after, _ = grants.get_current_with_event_revision(**asdict(requirement.grant))
                if (
                    after != result
                    or (
                        action == "authorize"
                        and (result is None or result.status.value != "active")
                    )
                    or (
                        action == "revoke"
                        and result is not None
                        and result.status.value != "revoked"
                    )
                ):
                    raise ValueError
                if self._clock() >= requirement.deadline:
                    raise RemoteCatalogAuthorityUnavailable("remote_catalog_requirement_expired")
                commands.complete(
                    expected_reservation=reservation.record,
                    scope=command_scope,
                    idempotency_key=key,
                    selected_provider_id=None,
                    invocation_id=None,
                    trace_event_id=None,
                    trace_event_sequence=None,
                    now=timestamp,
                )
        try:
            if not self._completed(command_scope, digest, key):
                raise ValueError
        except Exception:
            raise RemoteCatalogAuthorityOutcomeUnknown(
                "remote_catalog_grant_outcome_unknown"
            ) from None
        return self._result(action, payload, duplicate=duplicate)

    @staticmethod
    def _result(action, payload, *, duplicate):
        return RemoteCatalogGrantMutation(
            payload["authority_requirement_id"],
            payload["source_id"],
            payload["connection_id"],
            action,
            duplicate,
        )

    def _derive(
        self,
        *,
        maintenance=False,
        _runtime_observation=None,
        _storage_session=None,
        _transaction_scope=None,
        _with_authorization=False,
        **query,
    ):
        if _storage_session is None and _runtime_observation is None:
            with _catalog_read_session(self) as storage:
                return self._derive(
                    maintenance=maintenance,
                    _storage_session=storage,
                    **({"_with_authorization": True} if _with_authorization else {}),
                    **query,
                )
        generation = self._mounted.loading_result_for_host(
            app_home=self._home, source_roots=self._roots
        )
        from branespace.app.services.agents.tools.authority.binding_observation import (
            _original_dispatch,
        )

        from .client_options import _TRANSFER_DISPATCH

        with_saved = _storage_session is not None and _original_dispatch(
            self._options,
            RemoteToolClientOptionsCatalog,
            _TRANSFER_DISPATCH,
        )
        selection = self._options.resolve(
            **query,
            _runtime_observation=_runtime_observation,
            _storage_session=_storage_session,
            _transaction_scope=_transaction_scope,
            **({"_include_saved": True} if with_saved else {}),
        )
        saved_selection = self._options._require_saved_selection(
            selection, _storage_session=_storage_session
        )
        derived = self._derive_authority(
            selection,
            generation,
            maintenance=maintenance,
            _runtime_observation=_runtime_observation,
            _storage_session=_storage_session,
            _transaction_scope=_transaction_scope,
            **({"_with_authorization": True} if _with_authorization else {}),
        )
        if _with_authorization:
            derived, authorization = derived
        authority, grant, recipient, refresh_at_ms = derived
        deadline = min(
            self._clock() + SNAPSHOT_LIFETIME_SECONDS,
            self._options._deadline_for_selection(selection),
        )
        now = datetime.now(UTC).replace(microsecond=0)
        requirement = _Requirement(
            str(uuid.uuid4()),
            selection,
            authority,
            grant,
            generation,
            deadline,
            saved_selection,
            recipient,
            now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            (now + timedelta(seconds=max(0, int(deadline - self._clock())))).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            refresh_at_ms,
        )

        return (requirement, authorization) if _with_authorization else requirement

    def _derive_authority(
        self,
        selection,
        generation,
        *,
        admission=True,
        maintenance=False,
        _runtime_observation=None,
        _storage_session=None,
        _source_inputs=None,
        _namespace_observation=None,
        _transaction_scope=None,
        _prompt_observations=None,
        _with_authorization=False,
    ):
        authentication = selection.endpoint_projection.payload["authentication_class"]
        if (
            authentication == "static_bearer"
            and admission
            and not self._cli
            and type(self._presenters) is not InMemoryWebShellPresenterRegistry
        ):
            raise RemoteCatalogAuthorityUnavailable("remote_catalog_recipient_acceptance_required")
        oauth = (
            self._oauth(
                selection,
                admission=admission,
                maintenance=maintenance,
                storage_session=_storage_session,
                transaction_scope=_transaction_scope,
            )
            if authentication == "oauth_bearer"
            else None
        )
        from .prompt_observation import catalog_participants

        participants = catalog_participants(
            self,
            selection,
            generation,
            storage=_storage_session,
            scope=_transaction_scope,
            observations=_prompt_observations,
        )
        if participants is None:
            participants = self._prepare_catalog_participants(
                selection,
                generation,
                _runtime_observation=_runtime_observation,
                _source_inputs=_source_inputs,
                **(
                    {}
                    if _namespace_observation is None
                    else {"_namespace_observation": _namespace_observation}
                ),
                **(
                    {}
                    if _storage_session is None or _runtime_observation is not None
                    else {
                        "_storage_session": _storage_session,
                        "_transaction_scope": _transaction_scope,
                    }
                ),
            )
        recipient = (
            None
            if authentication != "static_bearer"
            else prepare_static_recipient(
                home=self._home,
                selection=selection,
                effective=participants[3],
                **(
                    {"storage_provider": self._provider}
                    if _storage_session is None
                    else {"storage_session": _storage_session}
                ),
            )
        )
        scope, grant, recipient = self._catalog_scope_from_participants(
            selection, generation, participants, oauth=oauth, recipient=recipient
        )
        refresh_at_ms = None
        if oauth is not None:
            if oauth.snapshot.lifecycle.state == "refreshing":
                refresh_at_ms = 0
            elif oauth.metadata.payload["refresh_available"]:
                refresh_at_ms = oauth.metadata.payload["expires_at_epoch_ms"] - 60_000
        result = scope, grant, recipient, refresh_at_ms
        return (result, oauth) if _with_authorization else result

    def _prepare_catalog_participants(
        self,
        selection,
        generation,
        *,
        _runtime_observation=None,
        _source_inputs=None,
        _namespace_observation=None,
        _storage_session=None,
        _transaction_scope=None,
    ):
        """Materialize current caller and client facts before a credential read."""
        from .participants import prepare_catalog_participants

        return prepare_catalog_participants(
            self,
            selection,
            generation,
            runtime_observation=_runtime_observation,
            source_inputs=_source_inputs,
            namespace_observation=_namespace_observation,
            **(
                {}
                if _storage_session is None
                else {
                    "storage_session": _storage_session,
                    "transaction_scope": _transaction_scope,
                }
            ),
        )

    def _catalog_scope_from_participants(
        self, selection, generation, participants, *, oauth, recipient
    ):
        client, provider, policy, effective = participants
        value = client.binding.payload
        authority = McpAuthorityScope(
            CATALOG_SCOPE_ID,
            {
                "schema_version": 1,
                "provider": {
                    "provider_id": provider.provider_id,
                    "provider_plugin_id": provider.provider_plugin_id,
                    "activated_manifest_digest": client.owner.activated_manifest_digest,
                    "runtime_artifact_revision": client.owner.runtime_artifact_revision,
                    "contract_steward_plugin_id": "ai.branespace.core.tools",
                    "contract_id": value["catalog_contract_id"],
                    "contract_digest": value["catalog_contract_digest"],
                },
                **dict.fromkeys(
                    CONNECTION_COMMITMENT_FIELDS
                    - {
                        "oauth_protected_resource_compatibility_digest",
                        "oauth_protected_resource_network_policy_digest",
                    }
                ),
                "connection_binding_digest": selection.connection_binding_digest,
                "bearer_response_guard_digest": None
                if recipient is None
                else recipient.record.payload["bearer_response_guard_digest"],
                "recipient_confidentiality_acceptance_digest": None
                if recipient is None
                else recipient.record.digest,
                **({} if oauth is None else oauth.commitments),
                "remote_source_id": selection.source_binding.payload["source_id"],
                "remote_source_binding_digest": selection.source_binding.digest,
                "remote_client_binding_digest": client.binding.digest,
                "endpoint_digest": selection.endpoint_projection.endpoint_digest,
                "agent_tool_policy_digest": policy.digest,
                "network_policy_class": effective["network_policy_class"],
                "data_egress_class": effective["data_egress_floor"],
            },
        )
        grant = ScopedPermissionGrant(
            CATALOG_CALLER,
            CATALOG_CAPABILITY,
            RiskClass(effective["risk_floor"]),
            authority.schema_id,
            authority.digest,
        )
        if (
            self._mounted.loading_result_for_host(app_home=self._home, source_roots=self._roots)
            is not generation
        ):
            raise ValueError
        return authority, grant, recipient

    def _oauth(
        self,
        selection,
        *,
        admission=True,
        maintenance=False,
        storage_session=None,
        transaction_scope=None,
    ):
        from branespace.app.services.governance.authorizations.lifecycle.readiness import (
            OAuthResourceReauthorizationRequired,
            resolve_oauth_mcp_authorization,
        )

        try:
            return resolve_oauth_mcp_authorization(
                home=self._home,
                plugin_source_roots=self._roots,
                mounted_runtime=self._mounted,
                selection=selection,
                admission=admission,
                maintenance=maintenance,
                storage_provider=self._provider,
                storage_session=storage_session,
                transaction_scope=transaction_scope,
            )
        except OAuthResourceReauthorizationRequired:
            raise RemoteCatalogOAuthReauthorizationRequired(
                "remote_oauth_reauthorization_required"
            ) from None

    def _require_current(
        self,
        requirement,
        *,
        maintenance=False,
        _runtime_observation=None,
        _storage_session=None,
        _transaction_scope=None,
        _with_authorization=False,
    ):
        selected = requirement.selection
        current = self._derive(
            source_id=requirement.authority.payload["remote_source_id"],
            connection_id=selected.connection_id,
            remote_client_options_snapshot_id=selected.remote_client_options_snapshot_id,
            option_id=selected.option_id,
            maintenance=maintenance,
            _runtime_observation=_runtime_observation,
            _storage_session=_storage_session,
            _transaction_scope=_transaction_scope,
            **({"_with_authorization": True} if _with_authorization else {}),
        )
        if _with_authorization:
            current, authorization = current
        if _runtime_observation is not None:
            _runtime_observation.require_current()
        if (
            current.selection != selected
            or current.saved_selection != requirement.saved_selection
            or current.authority != requirement.authority
            or current.grant != requirement.grant
            or current.generation is not requirement.generation
            or self._clock() >= requirement.deadline
        ):
            raise RemoteCatalogAuthorityUnavailable("remote_catalog_requirement_stale")
        return (current, authorization) if _with_authorization else current

    def _require_operation_current(
        self,
        requirement,
        *,
        maintenance=False,
        _storage_session=None,
        _transaction_scope=None,
        _prompt_observations=None,
    ):
        """Read-only currentness for a separately sealed live discovery operation."""
        from branespace.app.services.agents.tools.authority.binding_observation import (
            _original_dispatch,
        )

        from .client_options import _TRANSFER_DISPATCH as option_dispatch

        if _storage_session is None and _original_dispatch(
            self._options, RemoteToolClientOptionsCatalog, option_dispatch
        ):
            with (
                nullcontext()
                if _prompt_observations is None
                else _prompt_observations.decode_events(),
                _catalog_read_session(self) as storage,
            ):
                return self._require_operation_current(
                    requirement,
                    maintenance=maintenance,
                    _storage_session=storage,
                    _prompt_observations=_prompt_observations,
                )
        if self._closed:
            raise RemoteCatalogAuthorityUnavailable("remote_catalog_authority_closed")
        # The whole callback shares this operation's proven canonical facts.
        # OAuth readers still acquire their direct consent/binding guard fresh.
        with (
            nullcontext()
            if _prompt_observations is None or _storage_session is None
            else _prompt_observations.bind_session(_storage_session)
        ):
            self._options._revalidate_selection(
                requirement.selection,
                requirement.generation,
                _storage_session=_storage_session,
                _transaction_scope=_transaction_scope,
                _prompt_observations=_prompt_observations,
            )
            if (
                self._options._require_saved_selection(
                    requirement.selection, _storage_session=_storage_session
                )
                != requirement.saved_selection
            ):
                raise RemoteCatalogAuthorityUnavailable("remote_catalog_requirement_stale")
            authority, grant, _, _ = self._derive_authority(
                requirement.selection,
                requirement.generation,
                admission=False,
                maintenance=maintenance,
                _storage_session=_storage_session,
                _transaction_scope=_transaction_scope,
                **(
                    {}
                    if _prompt_observations is None
                    else {"_prompt_observations": _prompt_observations}
                ),
            )
            if authority != requirement.authority or grant != requirement.grant:
                raise RemoteCatalogAuthorityUnavailable("remote_catalog_requirement_stale")

    def _require(self, identity):
        self._expire()
        require_correlation_id(identity)
        if identity not in self._requirements:
            raise RemoteCatalogAuthorityUnavailable("remote_catalog_requirement_unavailable")
        return self._requirements[identity]

    @staticmethod
    def _require_record(requirement, record):
        if record is not None and (
            record.authority_scope != requirement.authority.payload
            or any(
                getattr(record, key) != value for key, value in asdict(requirement.grant).items()
            )
        ):
            raise ValueError

    def _expire(self):
        if self._closed:
            raise RemoteCatalogAuthorityUnavailable("remote_catalog_authority_closed")
        for identity in tuple(self._requirements):
            if self._clock() >= self._requirements[identity].deadline:
                del self._requirements[identity]

    def close(self):
        with self._lock:
            self._closed = True
            self._requirements.clear()
            self._options.close()


def _require_catalog_caller(runtime, manifest):
    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or not runtime.active_capabilities.sealed
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=CATALOG_CALLER)
        is not None
        or manifest.entrypoints
        or manifest.runtime_artifacts
        or manifest.provider_runtime_artifacts
        or manifest.capabilities.provides
        or manifest.capabilities.contracts
        or tuple(manifest.capabilities.requires) != (CATALOG_CAPABILITY,)
    ):
        raise ValueError
    requirements = manifest.capabilities.contract_requirements
    if len(requirements) != 1 or requirements[0].name != CATALOG_CAPABILITY:
        raise ValueError
    coordinates = tuple(
        (item.steward_plugin_id, item.contract_id, item.contract_digest)
        for item in requirements[0].accepts
    )
    if coordinates != (
        (
            "ai.branespace.core.tools",
            REMOTE_PACKAGE_COORDINATES["catalog_contract_id"],
            REMOTE_PACKAGE_COORDINATES["catalog_contract_digest"],
        ),
    ):
        raise ValueError
    activations = [
        item for item in runtime.activated_manifest_digests if item.plugin_id == CATALOG_CALLER
    ]
    requirements = runtime.active_capabilities.required_by_plugin(CATALOG_CALLER)
    providers = runtime.active_capabilities.provided_by_plugin(CATALOG_CALLER)
    if not activations and not requirements and not providers:
        # Only a consistent, healthy published absence is actionable. Corrupt
        # or changed runtime facts keep the existing unavailable classification.
        raise RemoteCatalogCallerUnavailable("remote_catalog_caller_unavailable")
    if (
        len(activations) != 1
        or requirements != (CATALOG_CAPABILITY,)
        or providers
        or activations[0].manifest_digest != manifest_contract_digest(manifest)
        or activations[0].runtime_artifact_revision is not None
    ):
        raise ValueError


def _view(requirement, record, revision, now):
    return RemoteCatalogGrantInspection(
        requirement.identity,
        requirement.authority.payload["remote_source_id"],
        requirement.selection.client_binding.payload["client_id"],
        requirement.selection.endpoint_projection.payload["endpoint"],
        requirement.grant,
        "missing" if record is None else record.status.value,
        requirement.selection.connection_id,
        requirement.saved_selection.payload["revision"],
        revision,
        requirement.authority.payload["provider"]["provider_id"],
        requirement.authority.payload["provider"]["provider_plugin_id"],
        requirement.authority.payload["network_policy_class"],
        requirement.authority.payload["data_egress_class"],
        requirement.selection.endpoint_projection.payload["authentication_class"],
        recipient_review(requirement, revision),
        expires_in_seconds=max(0, math.ceil(requirement.deadline - now)),
    )


def _admit(action, origin):
    try:
        _POLICY.require_allowed(
            CommandRequest(
                command_name="kernel.agent_tools.catalog." + action, origin=origin, actor_id=None
            )
        )
    except CommandPolicyDenied, ValueError:
        raise RemoteCatalogAuthorityUnavailable("remote_catalog_command_not_allowed") from None


@contextmanager
def _boundary():
    try:
        yield
    except TransactionOutcomeUnknownError:
        raise RemoteCatalogAuthorityOutcomeUnknown("remote_catalog_grant_outcome_unknown") from None
    except RemoteToolClientSelectionRequired:
        raise RemoteCatalogClientSelectionRequired("remote_client_selection_required") from None
    except RemoteCatalogAuthorityUnavailable:
        raise
    except Exception:
        raise RemoteCatalogAuthorityUnavailable("remote_catalog_authority_unavailable") from None


@contextmanager
def _grant_writer(provider):
    committed = False
    try:
        with provider.session() as storage:
            scope = None
            try:
                with storage.transaction() as scope:
                    yield storage, scope
            except Exception:
                if scope is not None:
                    try:
                        storage.require_rolled_back(scope)
                    except Exception:
                        raise RemoteCatalogAuthorityOutcomeUnknown(
                            "remote_catalog_grant_outcome_unknown"
                        ) from None
                raise
            committed = True
    except Exception:
        if committed:
            raise RemoteCatalogAuthorityOutcomeUnknown(
                "remote_catalog_grant_outcome_unknown"
            ) from None
        raise


_TRANSFER_DISPATCH = tuple(
    (name, descriptor)
    for name, descriptor in RemoteCatalogAuthority.__dict__.items()
    if isinstance(descriptor, (_FunctionType, staticmethod, classmethod, property))
)
