"""New remote-task catalog preflight; saved selections never grant authority."""

import time
from contextlib import closing
from dataclasses import dataclass

from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthorityUnavailable,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    _require_saved_binding_metadata,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryOutcomeUnknown,
    RemoteCatalogDiscoveryUnavailable,
    RemoteCatalogObservationChanged,
)
from branespace.app.services.governance.connections.catalog.saved_observations import (
    saved_binding_observation,
)
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    CatalogObservationChanged,
    SQLiteCatalogOperationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.remote_channels import text_commitment

from .dtos import _ChannelTurnAdmission
from .queries import _channel_authority

_GUARD = object()
_READINESS_MARGIN_NS = 60_000_000_000
_PREFLIGHT_NS = 300_000_000_000


class ChannelCatalogPreflightUnavailable(RemoteCatalogDiscoveryUnavailable):
    """Closed recovery reason; no endpoint, provider error or private text."""


@dataclass(frozen=True, slots=True, repr=False)
class _Target:
    source_id: str
    connection_id: str
    bindings: tuple


def _profile(admission):
    with closing(connect_readonly_database(database_path(admission.transport.calls.home))) as db:
        record = SQLiteSequentialAgentRunCompositionPresetStore(db).get(
            admission.binding.profile_id
        )
    if (
        record is None
        or record.revision != admission.binding.profile_revision
        or record.status.value != "active"
    ):
        raise ChannelCatalogPreflightUnavailable("profile_changed")
    return record


def _already_recorded(admission):
    with closing(connect_readonly_database(database_path(admission.transport.calls.home))) as db:
        authority = _channel_authority(db, SQLiteUnitOfWork(db))
        return (
            authority.admission(admission.binding.route_id, admission.message.external_id)
            is not None
        )


def _observations(catalog, bindings):
    """Join exact saved lineage even when its readiness has expired; never renew it."""
    observations = {}
    for binding in bindings:
        value = binding.payload
        key = (value["observed_catalog_revision"], value["remote_client_options_snapshot_id"])
        if key not in observations:
            with closing(connect_readonly_database(catalog._path)) as db:
                _, readiness_revision, _, _ = SQLiteCatalogOperationStore(
                    db, transactions=SQLiteUnitOfWork(db)
                ).saved_observation_with_readiness_and_authorization(key[0])
            observations[key] = saved_binding_observation(
                catalog,
                key[0],
                key[1],
                maintenance=True,
                readiness_revision=readiness_revision,
                require_readiness=False,
            )
        _require_saved_binding_metadata(binding, observations[key])
    return tuple(observations.values())


def _fresh(observations):
    return all(
        item.cutoff_ns - time.monotonic_ns() > _READINESS_MARGIN_NS
        and item.expires_at_epoch_ms - time.time_ns() // 1_000_000 > 60_000
        for item in observations
    )


class _ChannelCatalogRefresh:
    """Private one-target authority retained only during an admitted task preflight."""

    def __init__(self, catalog, admission, profile, target, require_active, cutoff, *, guard):
        if guard is not _GUARD or type(admission) is not _ChannelTurnAdmission:
            raise ChannelCatalogPreflightUnavailable("unavailable")
        self.catalog, self.admission, self.profile = catalog, admission, profile
        self.target, self._require_active, self._cutoff = target, require_active, cutoff
        self._open, self.review = True, None
        self._operation_id = None
        self._key = (
            "channel-catalog-"
            + text_commitment(
                canonical_json_bytes(
                    [admission.idempotency_key, target.source_id, target.connection_id]
                ).decode("utf-8")
            )[7:]
        )

    def bind_operation(self, operation_id):
        self.require_current()
        if self._operation_id is not None:
            raise ChannelCatalogPreflightUnavailable("outcome_unknown")
        self._operation_id = operation_id

    def require_current(self):
        if not self._open or time.monotonic_ns() >= self._cutoff:
            raise ChannelCatalogPreflightUnavailable("unavailable")
        self._require_active()
        self.admission.require_current()
        if (
            self.catalog._authority._home != self.admission.transport.calls.home
            or self.catalog._mounted is not self.admission.transport.calls.mounted
            or _profile(self.admission) != self.profile
        ):
            raise ChannelCatalogPreflightUnavailable("profile_changed")
        # Catalog discovery owns runtime, credentials and exact grants. Its
        # parent additionally retains this saved selection's canonical lineage.
        with closing(connect_readonly_database(self.catalog._path)) as db:
            store = SQLiteCatalogOperationStore(db, transactions=SQLiteUnitOfWork(db))
            latest = store.latest_for_source(
                source_id=self.target.source_id, connection_id=self.target.connection_id
            )
            if latest is None or (
                latest.state not in ("observed", "rejected")
                and latest.record.payload["operation_id"] != self._operation_id
            ):
                raise ChannelCatalogPreflightUnavailable("outcome_unknown")
            for revision in dict.fromkeys(
                binding.payload["observed_catalog_revision"] for binding in self.target.bindings
            ):
                original, _, _, _ = store.saved_observation_with_readiness_and_authorization(
                    revision
                )
                value = original.record.payload
                if (value["authority_scope"]["remote_source_id"], value["connection_id"]) != (
                    self.target.source_id,
                    self.target.connection_id,
                ):
                    raise ChannelCatalogPreflightUnavailable("tools_changed")

    def command_values(self):
        self.require_current()
        if self.review is None or self.review.grant_status != "active":
            raise ChannelCatalogPreflightUnavailable("authorization_required")
        return dict(
            authority_requirement_id=self.review.authority_requirement_id,
            source_id=self.target.source_id,
            connection_id=self.target.connection_id,
            expected_selection_revision=self.review.selection_revision,
            expected_grant_revision=self.review.grant_revision,
            idempotency_key=self._key,
        )

    def require_command(self, catalog, command):
        values = self.command_values()
        if (
            catalog is not self.catalog
            or command.authority_requirement_id != values["authority_requirement_id"]
            or command.source_id != values["source_id"]
            or command.connection_id != values["connection_id"]
            or command.selection_revision != values["expected_selection_revision"]
            or command.grant_revision != values["expected_grant_revision"]
            or command.key != self._key
            or command.scope.command_origin != "remote.channel"
            or command.scope.authority_scope != self.admission.authority_scope
        ):
            raise ChannelCatalogPreflightUnavailable("unavailable")

    def refresh(self):
        self.require_current()
        observed = _observations(self.catalog, self.target.bindings)
        latest = self.catalog.inspect_latest(
            source_id=self.target.source_id, connection_id=self.target.connection_id
        )
        if (
            latest is None
            or latest.status not in ("observed", "rejected")
            or latest.dispatch_status == "unknown"
        ):
            raise ChannelCatalogPreflightUnavailable("outcome_unknown")
        if latest.diagnostic_code == "credential_reflection_blocked":
            raise ChannelCatalogPreflightUnavailable("authorization_required")
        if _fresh(observed):
            return
        self.review = self.catalog._authority.inspect_saved(
            source_id=self.target.source_id, connection_id=self.target.connection_id
        )
        if self.review.grant_status != "active" or self.review.grant_revision is None:
            raise ChannelCatalogPreflightUnavailable("authorization_required")
        self.require_current()
        result = self.catalog._discover_for_channel(self)
        # A completed changed catalog is still recorded, but cannot replace the
        # Profile's saved selection or become an Agent's new tool definition.
        after = _observations(self.catalog, self.target.bindings)
        self.require_current()
        if result.status not in ("observed", "rejected") or result.dispatch_status == "unknown":
            raise ChannelCatalogPreflightUnavailable("outcome_unknown")
        if result.status != "observed" or not _fresh(after):
            raise ChannelCatalogPreflightUnavailable("refresh_failed")

    def close(self):
        self._open = False

    def __repr__(self):
        return "<private remote task catalog refresh>"

    def __reduce_ex__(self, protocol):
        raise TypeError("remote_catalog_refresh_not_serializable")


def refresh_channel_catalogs(catalog, admission, *, require_active):
    """Refresh only insufficient selected readiness, before one new turn is claimed."""
    if type(catalog) is not RemoteCatalogDiscovery or type(admission) is not _ChannelTurnAdmission:
        raise ChannelCatalogPreflightUnavailable("unavailable")
    try:
        require_active()
        admission.require_current()
        if _already_recorded(admission):
            return False
        profile = _profile(admission)
        cutoff = time.monotonic_ns() + _PREFLIGHT_NS
        groups = {}
        for binding in profile.document.function_tool_bindings.bindings:
            if binding.payload["source_class"] != "remote_mcp":
                continue
            (observation,) = _observations(catalog, (binding,))
            value = observation.journal.record.payload
            key = (value["authority_scope"]["remote_source_id"], value["connection_id"])
            groups.setdefault(key, []).append(binding)
        for (source, connection), bindings in groups.items():
            refresh = _ChannelCatalogRefresh(
                catalog,
                admission,
                profile,
                _Target(source, connection, tuple(bindings)),
                require_active,
                cutoff,
                guard=_GUARD,
            )
            try:
                refresh.refresh()
            finally:
                refresh.close()
        require_active()
        admission.require_current()
        if _profile(admission) != profile:
            raise ChannelCatalogPreflightUnavailable("profile_changed")
        return True
    except CatalogObservationChanged, RemoteCatalogObservationChanged:
        raise ChannelCatalogPreflightUnavailable("tools_changed") from None
    except RemoteCatalogDiscoveryOutcomeUnknown:
        raise ChannelCatalogPreflightUnavailable("outcome_unknown") from None
    except ChannelCatalogPreflightUnavailable:
        raise
    except RemoteCatalogAuthorityUnavailable, RemoteCatalogDiscoveryUnavailable:
        raise ChannelCatalogPreflightUnavailable("unavailable") from None


def preflight_failure_message(error):
    from branespace.app.services.agents.tools.preparation.profile import (
        FunctionToolProfileToolsChanged,
        FunctionToolProfileToolsExpired,
    )

    if isinstance(error, FunctionToolProfileToolsChanged):
        error = ChannelCatalogPreflightUnavailable("tools_changed")
    elif isinstance(error, FunctionToolProfileToolsExpired):
        error = ChannelCatalogPreflightUnavailable("refresh_failed")
    if isinstance(error, ChannelCatalogPreflightUnavailable):
        return {
            "cancelled": "The task was cancelled before it started.",
            "profile_changed": "The paired Profile changed. Review this connection on your Mac.",
            "tools_changed": (
                "A connection's tools changed. Review the paired Profile on your Mac "
                "before starting a new task."
            ),
            "authorization_required": (
                "A selected connection needs access or sign-in renewed. Review Connections on your Mac."
            ),
            "outcome_unknown": (
                "The connection refresh could not be confirmed. It will not be retried automatically. "
                "Check Connections on your Mac."
            ),
            "refresh_failed": (
                "A selected connection could not be refreshed. Check Connections on your Mac "
                "before sending a new request."
            ),
        }.get(str(error), "The selected connections are not ready. Check Connections on your Mac.")
    return "This task could not start. Review the paired Profile and permissions on your Mac."
