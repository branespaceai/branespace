"""Contract-owned receive availability, independent of any channel provider.

An enabled route or a running thread is not successful reception. Only the
original owner's durable, validated message admission can resolve an earlier
known failure for this exact configuration, release and permission scope.
"""

from contextlib import suppress
from datetime import UTC, datetime

from branespace.app.services.operational_failures.commands import (
    mark_reporting_unavailable,
    operational_connection,
    read_active_failure,
    record_observation,
)
from branespace.data_layer.sqlite.governance.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.provider_failures import (
    CAPABILITY_PROVIDER_FAILURE_CODES,
)
from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_RECEIVE_CAPABILITY,
    require_channel_message,
)
from branespace.kernel.domain.governance.permissions import PermissionGrantStatus, RiskClass
from branespace.kernel.domain.governance.remote_channels import (
    RemoteChannelUnavailable,
    text_commitment,
)
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
    OperationalFailureConflict,
)
from branespace.kernel.services.status.operational import OperationalFailureService


def _scope_key(transport, connection):
    config = transport.route.configuration
    provider = transport.calls.require_current(
        CHANNEL_RECEIVE_CAPABILITY, runtime_revision=config.runtime_revision
    )
    grant = SQLitePermissionGrantStore(connection).get(
        caller_plugin_id=config.plugin_id,
        capability_name=CHANNEL_RECEIVE_CAPABILITY,
        risk_class=RiskClass.HIGH,
    )
    if grant is None or grant.status is not PermissionGrantStatus.ACTIVE:
        raise RemoteChannelUnavailable("channel_permission_unavailable")
    releases = [
        [item.plugin_id, item.manifest_digest, item.runtime_artifact_revision]
        for item in transport.calls.runtime.activated_manifest_digests
        if item.plugin_id == config.plugin_id
    ]
    if len(releases) != 1:
        raise RemoteChannelUnavailable("channel_runtime_unavailable")
    value = {
        # The configuration includes conversation/Profile and all route authority.
        # Pause/re-enable revisions and process generations are execution fences,
        # not a new continuing availability scope.
        "configuration": config.payload(),
        "release": releases,
        "contract": [provider.steward_plugin_id, provider.contract_id, provider.contract_digest],
        "grant": [
            grant.caller_plugin_id,
            grant.capability_name,
            grant.risk_class.value,
            grant.granted_at,
        ],
    }
    return "channel-receive:" + text_commitment(canonical_json_bytes(value).decode())[7:]


class ChannelReceiveObservation:
    def __init__(self, transport):
        self.transport = transport
        self.home = transport.calls.home
        with operational_connection(self.home, readonly=True) as connection:
            self.key = _scope_key(transport, connection)
            self.prior = read_active_failure(self.home, self.key, connection)

    def reporter(self, invocation_id):
        """Bind one actual receive invocation; success comes from admission instead."""
        evidence = (
            FailureEvidence("object", "capability-invocation:" + invocation_id),
            FailureEvidence("event", self.transport.route.source_event_id),
        )

        def report(state, code=None):
            # The receive contract returns only when listening stops. A stop
            # while the route still has live custody is an availability failure;
            # an intentional pause/close supplies neither failure nor recovery.
            if state == "succeeded":
                if not self.transport.receiver.active:
                    return
                state, code = "provider_failed", "provider_unavailable"
            if state not in {
                "provider_failed",
                "response_invalid",
                "handler_missing",
                "outcome_unknown",
                "provider_outcome_unknown",
            }:
                return
            try:
                unknown = state in {"outcome_unknown", "provider_outcome_unknown"}
                if code not in CAPABILITY_PROVIDER_FAILURE_CODES:
                    code = {
                        "response_invalid": "response_invalid",
                        "handler_missing": "plugin_unavailable",
                    }.get(state, "operation_failed")
                record_observation(
                    self.home,
                    FailureObservation(
                        problem_key=("channel-receive-unknown:" + invocation_id)
                        if unknown
                        else self.key,
                        plugin_id=self.transport.route.configuration.plugin_id,
                        operation=CHANNEL_RECEIVE_CAPABILITY,
                        scope_id=self.key,
                        diagnostic_code=code,
                        evidence=evidence,
                        outcome="outcome_unknown" if unknown else "failed",
                    ),
                )
            except Exception:
                mark_reporting_unavailable(self.home)

        return report

    def admitted(self, connection, authority, message, scope):
        """Publish with the original receipt; rollback rolls back resolution too."""
        prior = self.prior
        if (
            prior is None
            or prior.outcome != "failed"
            or prior.plugin_id != self.transport.route.configuration.plugin_id
            or prior.operation != CHANNEL_RECEIVE_CAPABILITY
            or prior.scope_id != self.key
        ):
            return
        try:
            transport, binding = self.transport, self.transport.binding
            authority.transactions.require_active_for_connection(scope, connection=connection)
            transport.require_current(CHANNEL_RECEIVE_CAPABILITY)
            if authority.require_active(binding.route_id, binding.revision) != transport.route:
                return
            if _scope_key(transport, connection) != self.key:
                return
            require_channel_message(
                message,
                binding,
                direction=transport.route.configuration.direction,
                not_before=transport.receiver._enabled_at,
                now=datetime.now(UTC),
            )
            receipt = authority.admission(binding.route_id, message.external_id)
            if receipt is None or any(
                (
                    receipt["route_revision"] != binding.revision,
                    receipt["host_generation"] != binding.host_generation,
                    receipt["message_created_at"] != message.created_at,
                    receipt["message_commitment"] != text_commitment(message.text),
                )
            ):
                return
            service = OperationalFailureService(
                store=SQLiteOperationalFailureStore(connection),
                events=authority.events,
                branes=authority.branes,
                relations=authority.relations,
                transactions=authority.transactions,
            )
            with suppress(OperationalFailureConflict):
                service.resolve_failure(
                    failure_id=prior.failure_id,
                    expected_revision=prior.revision,
                    evidence=(FailureEvidence("event", receipt["result_event_id"]),),
                    scope=scope,
                )
        except RemoteChannelUnavailable:
            # Changed authority supplies no recovery proof.
            return
        except Exception:
            # No task/decision is admitted until this transaction commits. A
            # partial resolution must roll back with its source receipt rather
            # than commit contradictory canonical history and projection.
            mark_reporting_unavailable(self.home)
            raise


def capture_receive_observation(transport):
    try:
        return ChannelReceiveObservation(transport)
    except RemoteChannelUnavailable:
        # Ordinary authority drift is not evidence of missing reporting.
        return None
    except Exception:
        mark_reporting_unavailable(transport.calls.home)
        return None
