"""One mounted catalog owner shared by setup and the function-tool Profile surface."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from time import monotonic

from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthority,
    RemoteCatalogAuthorityConflict,
    RemoteCatalogAuthorityOutcomeUnknown,
    RemoteCatalogAuthorityUnavailable,
    RemoteCatalogCallerUnavailable,
    RemoteCatalogClientSelectionRequired,
    RemoteCatalogOAuthReauthorizationRequired,
)
from branespace.app.services.governance.connections.catalog.client_options import (
    RemoteToolClientOptionsConflict,
    RemoteToolClientOptionsUnavailable,
    RemoteToolClientSelectionOutcomeUnknown,
    RemoteToolClientSelectionRequired,
)
from branespace.app.services.governance.connections.catalog.credentials import (
    RemoteCatalogOAuthRecoveryRequired,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryBusy,
    RemoteCatalogDiscoveryConflict,
    RemoteCatalogDiscoveryOutcomeUnknown,
    RemoteCatalogDiscoveryUnavailable,
    RemoteCatalogReviewExpiredAfterRefresh,
)
from branespace.app.services.governance.connections.catalog.participants import (
    preview_gateway_renewal,
)
from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceCommandError,
    CustomRemoteSourceCommands,
    CustomRemoteSourceConflict,
    CustomRemoteSourceOAuthUnavailable,
    CustomRemoteSourceOutcomeUnknown,
    RemoteSourceInventory,
    custom_remote_source_metadata,
)
from branespace.surfaces.http.features.governance.connections.remote_tool_contracts import (
    RemoteCatalogGrantMutationProjection,
    RemoteCatalogGrantProjection,
    RemoteCatalogLatestProjection,
    RemoteCatalogOperationProjection,
    RemoteClientChoiceMutationProjection,
    RemoteClientChoiceProjection,
    RemoteClientOptionProjection,
    RemoteClientOptionsProjection,
    RemoteSourceListProjection,
    RemoteSourceMutationProjection,
    RemoteSourceOAuthUnavailable,
    RemoteSourceProjection,
    RemoteToolEndpointCatalogCallerUnavailable,
    RemoteToolEndpointClientSelectionRequired,
    RemoteToolEndpointConflict,
    RemoteToolEndpointOAuthReauthorizationRequired,
    RemoteToolEndpointOAuthRecoveryRequired,
    RemoteToolEndpointOutcomeUnknown,
    RemoteToolEndpointReviewExpiredAfterRefresh,
    RemoteToolEndpointUnavailable,
)


def _grant_projection(result):
    values = asdict(result)
    values.update(values.pop("grant"))
    values["risk_class"] = result.grant.risk_class.value
    return RemoteCatalogGrantProjection(**values)


class AppRemoteToolEndpoint:
    def __init__(
        self,
        *,
        app_home,
        plugin_source_roots,
        mounted_runtime,
        presenter_registry=None,
        storage_provider=None,
    ):
        self._authority = RemoteCatalogAuthority(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            presenter_registry=presenter_registry,
            storage_provider=storage_provider,
        )
        self.catalog = RemoteCatalogDiscovery(authority=self._authority)
        self._sources = RemoteSourceInventory(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            storage_provider=storage_provider,
        )
        self._source_commands = CustomRemoteSourceCommands(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            storage_provider=storage_provider,
        )

    def list_sources(self, **query):
        with _endpoint_errors():
            result = self._sources.list(**query)
            return RemoteSourceListProjection(
                sources=tuple(
                    RemoteSourceProjection(**asdict(source)) for source in result.sources
                ),
                limit=result.limit,
                returned_count=result.returned_count,
                next_after_source_id=result.next_after_source_id,
            )

    def get_source(self, *, source_id):
        with _endpoint_errors():
            result = self._sources.get(source_id=source_id)
            return None if result is None else RemoteSourceProjection(**asdict(result))

    def create_source(self, **values):
        with _endpoint_errors():
            return _source_mutation(
                self._source_commands.create(**values, command_origin="local.http")
            )

    def update_source(self, *, source_id, **values):
        with _endpoint_errors():
            return _source_mutation(
                self._source_commands.update(
                    source_brane_id=source_id, **values, command_origin="local.http"
                )
            )

    def disable_source(self, *, source_id, **values):
        with _endpoint_errors():
            return _source_mutation(
                self._source_commands.disable(
                    source_brane_id=source_id, **values, command_origin="local.http"
                )
            )

    def delete_source(self, *, source_id, **values):
        with _endpoint_errors():
            return _source_mutation(
                self._source_commands.delete(
                    source_brane_id=source_id, **values, command_origin="local.http"
                )
            )

    def client_options(self, *, source_id, connection_id, include_gateway_renewal=False):
        with _endpoint_errors():
            result = self._authority.client_options(
                source_id=source_id, connection_id=connection_id
            )
            choice = self._authority.read_client_selection(
                source_id=source_id, connection_id=connection_id
            )
            preview = (
                preview_gateway_renewal(self._authority, result, choice)
                if include_gateway_renewal
                else None
            )
            return RemoteClientOptionsProjection(
                schema_id=result.schema_id,
                remote_client_options_snapshot_id=result.remote_client_options_snapshot_id,
                source_id=result.source_id,
                connection_id=result.connection_id,
                source_public_name=result.source_public_name,
                authentication_class=result.authentication_class,
                options=tuple(
                    RemoteClientOptionProjection(**asdict(item)) for item in result.options
                ),
                selection_revision=0 if choice is None else choice.payload["revision"],
                expires_in_seconds=result.expires_in_seconds,
                renewal=_grant_projection(preview) if preview is not None else None,
            )

    def read_client_selection(self, *, source_id, connection_id):
        with _endpoint_errors():
            record = self._authority.read_client_selection(
                source_id=source_id, connection_id=connection_id
            )
            return _choice(record, source_id=source_id, connection_id=connection_id)

    def save_client_selection(self, **values):
        with _endpoint_errors():
            result = self._authority.save_client_selection(**values, command_origin="local.http")
            return _mutation(result)

    def clear_client_selection(self, **values):
        with _endpoint_errors():
            result = self._authority.clear_client_selection(**values, command_origin="local.http")
            return _mutation(result)

    def catalog_grant_requirement(self, *, source_id, connection_id, authority_requirement_id=None):
        with _endpoint_errors():
            if authority_requirement_id is None:
                result = self._authority.inspect_saved(
                    source_id=source_id, connection_id=connection_id
                )
            else:
                result = self._authority.inspect_requirement(
                    authority_requirement_id=authority_requirement_id
                )
                if (result.source_id, result.connection_id) != (source_id, connection_id):
                    raise RemoteCatalogAuthorityConflict("remote_catalog_selection_conflict")
            return _grant_projection(result)

    def authorize_catalog(self, **values):
        with _endpoint_errors():
            result = self._authority.authorize(**values, command_origin="local.http")
            return RemoteCatalogGrantMutationProjection(**asdict(result))

    def revoke_catalog(self, **values):
        with _endpoint_errors():
            result = self._authority.revoke(**values, command_origin="local.http")
            return RemoteCatalogGrantMutationProjection(**asdict(result))

    def discover_catalog(self, **values):
        with _endpoint_errors():
            deadline = monotonic() + 10
            while True:
                try:
                    result = self.catalog.discover_command(**values, command_origin="local.http")
                    break
                except RemoteCatalogDiscoveryBusy as busy:
                    # This command has not been admitted and owns no effect.
                    # Keep its exact reviewed inputs and idempotency key while
                    # waiting for the other command's bounded preparation.
                    remaining = deadline - monotonic()
                    if remaining <= 0 or not busy.wait_for_owner(remaining):
                        raise RemoteCatalogDiscoveryUnavailable(
                            "remote_catalog_discovery_busy"
                        ) from None
            return self._catalog_operation(
                result, source_id=values["source_id"], connection_id=values["connection_id"]
            )

    def inspect_catalog(self, *, source_id, connection_id, operation_id):
        with _endpoint_errors():
            if type(self.catalog) is RemoteCatalogDiscovery:
                view = (
                    self.catalog.inspect_catalog_view(
                        operation_id=operation_id,
                        source_id=source_id,
                        connection_id=connection_id,
                    )
                    if operation_id is not None
                    else NotImplemented
                )
                if view is not NotImplemented:
                    return self._catalog_operation(
                        view[0], source_id=source_id, connection_id=connection_id, available=view[1]
                    )
            result = self.catalog.inspect_operation(
                operation_id=operation_id, source_id=source_id, connection_id=connection_id
            )
            return self._catalog_operation(result, source_id=source_id, connection_id=connection_id)

    def latest_catalog(self, *, source_id, connection_id):
        with _endpoint_errors():
            view = (
                self.catalog.inspect_catalog_view(source_id=source_id, connection_id=connection_id)
                if type(self.catalog) is RemoteCatalogDiscovery
                else NotImplemented
            )
            if view is NotImplemented:
                result = self.catalog.inspect_latest(
                    source_id=source_id, connection_id=connection_id
                )
                available = None
            else:
                result, available = view
            return RemoteCatalogLatestProjection(
                source_id,
                connection_id,
                None
                if result is None
                else self._catalog_operation(
                    result,
                    source_id=source_id,
                    connection_id=connection_id,
                    available=available,
                ),
            )

    def _catalog_operation(self, result, *, source_id, connection_id, available=None):
        if available is None and result.status == "observed":
            try:
                self.catalog.observation(operation_id=result.operation_id)
                available = True
            except RemoteCatalogDiscoveryUnavailable:
                pass
        return RemoteCatalogOperationProjection(
            operation_id=result.operation_id,
            source_id=source_id,
            connection_id=connection_id,
            status=result.status,
            dispatch_status=result.dispatch_status,
            diagnostic_code=result.diagnostic_code,
            expires_at_epoch_ms=result.expires_at_epoch_ms,
            duplicate=result.duplicate,
            catalog_available=bool(available),
            accepted_count=result.accepted_count,
            rejected_count=result.rejected_count,
        )

    def close(self):
        try:
            self.catalog.close()
        finally:
            self._authority.close()


def _choice(record, *, source_id, connection_id):
    value = None if record is None else record.payload
    client = None if value is None else value["client_binding"]
    return RemoteClientChoiceProjection(
        source_id=source_id,
        connection_id=connection_id,
        selection_id=None if value is None else value["selection_id"],
        revision=0 if value is None else value["revision"],
        state="unselected" if value is None else value["state"],
        client_id=None if client is None else client["client_id"],
        provider_plugin_id=None if client is None else client["provider_plugin_id"],
    )


def _source_mutation(result):
    return RemoteSourceMutationProjection(
        source=RemoteSourceProjection(**asdict(custom_remote_source_metadata(result.source))),
        duplicate=result.duplicate,
    )


def _mutation(result):
    value = result.selection.payload
    return RemoteClientChoiceMutationProjection(
        selection=_choice(
            result.selection,
            source_id=value["source_binding"]["source_id"],
            connection_id=value["connection_id"],
        ),
        duplicate=result.duplicate,
    )


@contextmanager
def _endpoint_errors():
    try:
        yield
    except CustomRemoteSourceOAuthUnavailable:
        raise RemoteSourceOAuthUnavailable from None
    except (
        RemoteToolClientSelectionOutcomeUnknown,
        RemoteCatalogAuthorityOutcomeUnknown,
        RemoteCatalogDiscoveryOutcomeUnknown,
        CustomRemoteSourceOutcomeUnknown,
    ):
        raise RemoteToolEndpointOutcomeUnknown("remote_tool_command_outcome_unknown") from None
    except RemoteToolClientSelectionRequired, RemoteCatalogClientSelectionRequired:
        raise RemoteToolEndpointClientSelectionRequired(
            "remote_client_selection_required"
        ) from None
    except RemoteCatalogOAuthReauthorizationRequired:
        raise RemoteToolEndpointOAuthReauthorizationRequired(
            "remote_oauth_reauthorization_required"
        ) from None
    except RemoteCatalogOAuthRecoveryRequired:
        raise RemoteToolEndpointOAuthRecoveryRequired from None
    except RemoteCatalogCallerUnavailable:
        raise RemoteToolEndpointCatalogCallerUnavailable(
            "remote_catalog_caller_unavailable"
        ) from None
    except RemoteCatalogReviewExpiredAfterRefresh:
        raise RemoteToolEndpointReviewExpiredAfterRefresh from None
    except (
        RemoteToolClientOptionsConflict,
        RemoteCatalogAuthorityConflict,
        RemoteCatalogDiscoveryConflict,
        CustomRemoteSourceConflict,
    ):
        raise RemoteToolEndpointConflict("remote_tool_command_conflict") from None
    except (
        RemoteToolClientOptionsUnavailable,
        RemoteCatalogAuthorityUnavailable,
        RemoteCatalogDiscoveryUnavailable,
        CustomRemoteSourceCommandError,
    ):
        raise RemoteToolEndpointUnavailable("remote_tool_setup_unavailable") from None
