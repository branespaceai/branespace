"""One mounted catalog owner shared by setup and the function-tool Profile surface."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict

from branespace.app.services.connections.remote_catalog_authority import (
    RemoteCatalogAuthority,
    RemoteCatalogAuthorityConflict,
    RemoteCatalogAuthorityOutcomeUnknown,
    RemoteCatalogAuthorityUnavailable,
)
from branespace.app.services.connections.remote_catalog_discovery import RemoteCatalogDiscovery
from branespace.app.services.connections.remote_client_options import (
    RemoteToolClientOptionsConflict,
    RemoteToolClientOptionsUnavailable,
    RemoteToolClientSelectionOutcomeUnknown,
)
from branespace.surfaces.http.features.connections.remote_tool_contracts import (
    RemoteCatalogGrantMutationProjection,
    RemoteCatalogGrantProjection,
    RemoteClientChoiceMutationProjection,
    RemoteClientChoiceProjection,
    RemoteClientOptionProjection,
    RemoteClientOptionsProjection,
    RemoteToolEndpointConflict,
    RemoteToolEndpointOutcomeUnknown,
    RemoteToolEndpointUnavailable,
)


class AppRemoteToolEndpoint:
    def __init__(self, *, app_home, plugin_source_roots, mounted_runtime):
        self._authority = RemoteCatalogAuthority(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
        self.catalog = RemoteCatalogDiscovery(authority=self._authority)

    def client_options(self, *, source_id, connection_id):
        with _endpoint_errors():
            result = self._authority.client_options(
                source_id=source_id, connection_id=connection_id
            )
            choice = self._authority.read_client_selection(
                source_id=source_id, connection_id=connection_id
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
            values = asdict(result)
            values.update(values.pop("grant"))
            values["risk_class"] = result.grant.risk_class.value
            # Bearer sources are refused by the authority until recipient custody exists.
            return RemoteCatalogGrantProjection(**values, authentication_class="none")

    def authorize_catalog(self, **values):
        with _endpoint_errors():
            result = self._authority.authorize(**values, command_origin="local.http")
            return RemoteCatalogGrantMutationProjection(**asdict(result))

    def revoke_catalog(self, **values):
        with _endpoint_errors():
            result = self._authority.revoke(**values, command_origin="local.http")
            return RemoteCatalogGrantMutationProjection(**asdict(result))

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
    except RemoteToolClientSelectionOutcomeUnknown, RemoteCatalogAuthorityOutcomeUnknown:
        raise RemoteToolEndpointOutcomeUnknown("remote_client_selection_outcome_unknown") from None
    except RemoteToolClientOptionsConflict, RemoteCatalogAuthorityConflict:
        raise RemoteToolEndpointConflict("remote_client_selection_conflict") from None
    except RemoteToolClientOptionsUnavailable, RemoteCatalogAuthorityUnavailable:
        raise RemoteToolEndpointUnavailable("remote_client_selection_unavailable") from None
