"""Inert OAuth source expectations shared by refresh and direct commands.

The host captures activated declarations and exact canonical parent coordinates.
Every writer compares them with fresh records; these values grant no authority.
"""

from dataclasses import dataclass

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
)
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
    ConnectionStatus,
    connection_binding_digest,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.domain.tools.remote.sources import CustomRemoteSource
from branespace.kernel.ports.extensions.plugins import PluginActivationCurrentFacts
from branespace.kernel.services.extensions.plugins.activation import activation_statuses_from_events

from .._discovery.adapters import OAuthPublicMetadataAdapter
from .._operation_records.operations import OAuthAuthorizationOperation
from .._protocol.effects import OAUTH_STEWARD_PLUGIN_ID
from .._protocol.registration import OAuthClientRegistration
from .._protocol.resource_bindings import (
    OAuthEndpointProjection,
    OAuthResourceEndpointBinding,
    OAuthResourceIndicator,
)
from .._protocol.selections import OAuthClientRegistrationSelection
from .._protocol.values import OAuthContractValidationError, digest, identity, text
from .ceremony_approvals import OAuthCeremonyApproval
from .ceremony_effects import OAuthPendingAttempt


def _invalid():
    raise OAuthContractValidationError("oauth_refresh_environment_invalid")


def refresh_source_coordinates(source):
    """Capture the exact canonical custom source, or the absence of one."""
    if source is None:
        return None
    if (
        type(source) is not CustomRemoteSource
        or type(source.state) is not str
        or source.state != "active"
        or any(
            type(value) is not str
            for value in (
                source.source_brane_id,
                source.connection_id,
                source.connection_created_event_id,
            )
        )
    ):
        _invalid()
    return (
        source.source_brane_id,
        source.revision,
        source.state,
        source.content.digest,
        source.relation_digest,
        source.connection_id,
        source.connection_created_event_id,
    )


def refresh_activation_coordinates(facts, plugin_ids):
    """Selected canonical activation identities, without runtime objects or code."""
    if (
        type(facts) is not tuple
        or type(plugin_ids) is not tuple
        or not 1 <= len(plugin_ids) <= 512
        or any(type(key) is not str or not key for key in plugin_ids)
        or len(set(plugin_ids)) != len(plugin_ids)
        or any(type(fact) is not PluginActivationCurrentFacts for fact in facts)
    ):
        _invalid()
    selected = {}
    for fact in facts:
        if type(fact.lifecycle) is not PluginLifecycleRecord:
            _invalid()
        if any(
            type(value) is not str
            for value in (
                fact.lifecycle.plugin_id,
                fact.lifecycle.version,
                fact.lifecycle.manifest_path,
            )
        ):
            _invalid()
        key = fact.lifecycle.plugin_id
        if key not in plugin_ids:
            continue
        event = fact.activation_event
        if key in selected or type(event) is not Event:
            _invalid()
        statuses = activation_statuses_from_events((event,))
        status = statuses.get(key)
        lifecycle = fact.lifecycle
        if (
            lifecycle.state is not PluginLifecycleState.ENABLED
            or status is None
            or not status.activated
            or status.version != lifecycle.version
            or status.manifest_path != lifecycle.manifest_path
        ):
            _invalid()
        selected[key] = (
            key,
            lifecycle.version,
            lifecycle.manifest_path,
            event.id,
            event.sequence,
            status.manifest_digest,
            status.runtime_artifact_revision,
        )
    if set(selected) != set(plugin_ids):
        _invalid()
    return tuple(selected[key] for key in sorted(selected))


@dataclass(frozen=True, slots=True, repr=False)
class OAuthSourceEnvironment:
    registration: OAuthClientRegistration
    selection: OAuthClientRegistrationSelection
    endpoint_projection: OAuthEndpointProjection
    metadata_adapter: OAuthPublicMetadataAdapter
    adapter_activated_manifest_digest: str
    adapter_runtime_artifact_revision: str
    source_coordinates: tuple | None
    activation_coordinates: tuple
    publication_plugin_ids: tuple
    runtime_cursor: ProfilePreparationChangeCursor
    runtime_history: CoreHistoryAdmission
    network_policy_digest: str
    token_policy_digest: str
    bearer_response_guard_digest: str

    def __post_init__(self):
        if (
            type(self.registration) is not OAuthClientRegistration
            or type(self.selection) is not OAuthClientRegistrationSelection
            or type(self.endpoint_projection) is not OAuthEndpointProjection
            or type(self.metadata_adapter) is not OAuthPublicMetadataAdapter
            or type(self.runtime_cursor) is not ProfilePreparationChangeCursor
            or type(self.runtime_history) is not CoreHistoryAdmission
        ):
            _invalid()
        for value in (
            self.adapter_activated_manifest_digest,
            self.adapter_runtime_artifact_revision,
            self.network_policy_digest,
            self.token_policy_digest,
            self.bearer_response_guard_digest,
        ):
            digest(value)
        cursor = self.runtime_cursor
        if (
            type(cursor.store_id) is not str
            or type(cursor.history_id) is not str
            or type(cursor.sequence) is not int
            or cursor.sequence < 0
            or (cursor.store_id, cursor.history_id)
            != (self.runtime_history.identity.store_id, self.runtime_history.history_id)
            or any(
                value is not None and type(value) is not str
                for value in (
                    cursor.event_id,
                    cursor.event_type,
                    cursor.event_source,
                )
            )
        ):
            _invalid()
        self._require_source_shape()
        self._require_activation_shape()
        if (
            type(self.publication_plugin_ids) is not tuple
            or not 1 <= len(self.publication_plugin_ids) <= 512
            or any(type(key) is not str or not key for key in self.publication_plugin_ids)
            or len(set(self.publication_plugin_ids)) != len(self.publication_plugin_ids)
            or not set(row[0] for row in self.activation_coordinates).issubset(
                self.publication_plugin_ids
            )
        ):
            _invalid()
        r, s, a, endpoint = (
            self.registration.payload,
            self.selection.payload,
            self.metadata_adapter.payload,
            self.endpoint_projection.payload,
        )
        if (
            s["registration_record_digest"] != self.registration.digest
            or any(
                s[key] != r[key]
                for key in (
                    "registration_id",
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                )
            )
            or any(
                a[key] != r[key]
                for key in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                )
            )
            or any(
                endpoint[key] != r[key]
                for key in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                )
            )
        ):
            _invalid()
        if self.source_coordinates is not None:
            if s["consumer_class"] != "remote_mcp":
                _invalid()
            origin = r["origin"]
            if origin["origin_class"] != "local_operator" or (
                origin["remote_source_brane_id"],
                origin["source_revision"],
                origin["source_content_digest"],
                origin["source_relation_digest"],
            ) != (
                self.source_coordinates[0],
                self.source_coordinates[1],
                self.source_coordinates[3],
                self.source_coordinates[4],
            ):
                _invalid()
            source = s["consumer_binding"]["remote_source_binding"]
            if source["origin_class"] != "custom_brane" or (
                source["source_brane_id"],
                source["source_revision"],
                source["source_content_digest"],
                source["source_relation_digest"],
                s["connection_id"],
            ) != (
                self.source_coordinates[0],
                self.source_coordinates[1],
                self.source_coordinates[3],
                self.source_coordinates[4],
                self.source_coordinates[5],
            ):
                _invalid()
        elif (
            s["consumer_class"] == "remote_mcp"
            and (s["consumer_binding"]["remote_source_binding"]["origin_class"] == "custom_brane")
            or r["origin"]["origin_class"] != "plugin_declaration"
        ):
            _invalid()

    def _require_source_shape(self):
        source = self.source_coordinates
        if source is None:
            return
        if (
            type(source) is not tuple
            or len(source) != 7
            or type(source[1]) is not int
            or not 1 <= source[1] < 2**63
            or type(source[2]) is not str
            or source[2] != "active"
        ):
            _invalid()
        identity(source[0])
        digest(source[3])
        digest(source[4])
        text(source[5], 255)
        identity(source[6])

    def _require_activation_shape(self):
        values = self.activation_coordinates
        if type(values) is not tuple or not 1 <= len(values) <= 512:
            _invalid()
        for row in values:
            if type(row) is not tuple or len(row) != 7:
                _invalid()
            text(row[0], 255)
            text(row[1], 255)
            text(row[2], 4096)
            identity(row[3])
            if type(row[4]) is not int or not 1 <= row[4] < 2**63:
                _invalid()
            digest(row[5])
            if row[6] is not None:
                digest(row[6])
        keys = tuple(row[0] for row in values)
        if keys != tuple(sorted(set(keys))):
            _invalid()
        required = {
            OAUTH_STEWARD_PLUGIN_ID,
            self.metadata_adapter.payload["adapter_plugin_id"],
            self.metadata_adapter.payload["connection_type_owner_plugin_id"],
        }
        origin = self.registration.payload["origin"]
        if origin["origin_class"] == "plugin_declaration":
            required.add(origin["declaring_plugin_id"])
        if self.selection.payload["consumer_class"] == "typed_capability":
            consumer = self.selection.payload["consumer_binding"]
            required.update(
                (consumer["provider_plugin_id"], consumer["contract_steward_plugin_id"])
            )
        if not required.issubset(keys):
            _invalid()
        by_plugin = {row[0]: row for row in values}
        if origin["origin_class"] == "plugin_declaration" and (
            by_plugin[origin["declaring_plugin_id"]][5] != origin["activated_manifest_digest"]
        ):
            _invalid()
        if self.selection.payload["consumer_class"] == "typed_capability" and (
            by_plugin[consumer["provider_plugin_id"]][5:]
            != (consumer["activated_manifest_digest"], consumer["runtime_artifact_revision"])
        ):
            _invalid()
        adapter = next(
            row for row in values if row[0] == self.metadata_adapter.payload["adapter_plugin_id"]
        )
        if adapter[5:] != (
            self.adapter_activated_manifest_digest,
            self.adapter_runtime_artifact_revision,
        ):
            _invalid()

    @property
    def connection_id(self):
        return self.selection.payload["connection_id"]

    @property
    def profile_id(self):
        return self.registration.payload["authorization_profile_id"]

    @property
    def plugin_ids(self):
        return self.publication_plugin_ids

    @property
    def activated_manifest_digest(self):
        return next(
            row[5] for row in self.activation_coordinates if row[0] == OAUTH_STEWARD_PLUGIN_ID
        )

    @property
    def runtime_artifact_revision(self):
        return next(
            row[6] for row in self.activation_coordinates if row[0] == OAUTH_STEWARD_PLUGIN_ID
        )

    def require_current_inputs(
        self, *, source, connection, connection_revision, registration, selection, activations
    ):
        if (
            type(connection) is not ConnectionRecord
            or type(connection_revision) is not int
            or type(registration) is not OAuthClientRegistration
            or type(selection) is not OAuthClientRegistrationSelection
            or connection.status is not ConnectionStatus.ACTIVE
            or (
                connection.connection_id,
                connection_revision,
                connection_binding_digest(connection),
            )
            != (
                self.connection_id,
                self.selection.payload["connection_revision"],
                self.selection.payload["connection_binding_digest"],
            )
            or connection.declaring_plugin_id
            != self.metadata_adapter.payload["connection_type_owner_plugin_id"]
            or registration != self.registration
            or selection != self.selection
            or refresh_source_coordinates(source) != self.source_coordinates
            or refresh_activation_coordinates(
                activations, tuple(row[0] for row in self.activation_coordinates)
            )
            != self.activation_coordinates
        ):
            _invalid()

    def require_parents(self, *, operation, approval, pending):
        require_saved_parent_values(
            registration=self.registration,
            selection=self.selection,
            endpoint_projection=self.endpoint_projection,
            metadata_adapter=self.metadata_adapter,
            adapter_activated_manifest_digest=self.adapter_activated_manifest_digest,
            adapter_runtime_artifact_revision=self.adapter_runtime_artifact_revision,
            connection_id=self.connection_id,
            connection_revision=self.selection.payload["connection_revision"],
            connection_digest=self.selection.payload["connection_binding_digest"],
            network_policy_digest=self.network_policy_digest,
            token_policy_digest=self.token_policy_digest,
            bearer_response_guard_digest=self.bearer_response_guard_digest,
            operation=operation,
            approval=approval,
            pending=pending,
        )


def require_saved_parent_values(
    *,
    registration,
    selection,
    endpoint_projection,
    metadata_adapter,
    adapter_activated_manifest_digest,
    adapter_runtime_artifact_revision,
    connection_id,
    connection_revision,
    connection_digest,
    network_policy_digest,
    token_policy_digest,
    bearer_response_guard_digest,
    operation,
    approval,
    pending,
):
    if (
        type(registration) is not OAuthClientRegistration
        or type(selection) is not OAuthClientRegistrationSelection
        or type(endpoint_projection) is not OAuthEndpointProjection
        or type(metadata_adapter) is not OAuthPublicMetadataAdapter
        or type(connection_id) is not str
        or type(connection_revision) is not int
        or type(operation) is not OAuthAuthorizationOperation
        or type(approval) is not OAuthCeremonyApproval
        or type(pending) is not OAuthPendingAttempt
        or approval.payload["state"] != "consumed"
    ):
        _invalid()
    if not 1 <= connection_revision < 2**63:
        _invalid()
    for value in (
        connection_digest,
        adapter_activated_manifest_digest,
        adapter_runtime_artifact_revision,
        network_policy_digest,
        token_policy_digest,
        bearer_response_guard_digest,
    ):
        digest(value)
    p, r, s = approval.payload["parents"], registration.payload, selection.payload
    expected = {
        "connection_id": connection_id,
        "connection_revision": connection_revision,
        "connection_binding_digest": connection_digest,
        "registration_selection_id": s["selection_id"],
        "registration_selection_digest": selection.digest,
        "registration_record": r,
        "registration_record_digest": registration.digest,
        **{
            key: r[key]
            for key in (
                "registration_id",
                "authorization_profile_id",
                "authorization_profile_digest",
                "connection_type_id",
                "connection_type_declaration_digest",
            )
        },
    }
    if any(p[key] != value for key, value in expected.items()):
        _invalid()
    choice = p["adapter_choice"]
    if any(
        choice[key] != value
        for key, value in {
            "descriptor_digest": metadata_adapter.digest,
            "descriptor_record": metadata_adapter.payload,
            "activated_manifest_digest": adapter_activated_manifest_digest,
            "runtime_artifact_revision": adapter_runtime_artifact_revision,
        }.items()
    ):
        _invalid()
    indicator = OAuthResourceIndicator.from_registration(registration, selection)
    binding = OAuthResourceEndpointBinding.from_parents(
        authorization_id=operation.payload["authorization_id"],
        generation=pending.payload["generation"],
        connection_binding_digest=connection_digest,
        indicator=indicator,
        endpoint_projection=endpoint_projection,
    )
    if (
        p["resource_indicator_digest"] != indicator.digest
        or p["resource_endpoint_binding_digest"] != binding.digest
        or p["network_policy_digest"] != network_policy_digest
        or p["network_binding"]["token_policy_digest"] != token_policy_digest
        or p["bearer_response_guard_digest"] != bearer_response_guard_digest
    ):
        _invalid()
