"""Join the fixed metadata runtime route to dedicated direct-operator policy."""

from __future__ import annotations

import secrets
import time
from uuid import uuid4

from branespace.app.runtime.oauth.metadata_http import (
    PUBLIC_METADATA_POLICY_DIGEST,
    PUBLIC_METADATA_POLICY_ID,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.kernel.domain.external_authorizations.approvals import ExternalApprovalState
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.services.commands.policy import CommandPolicy
from branespace.kernel.services.permissions.one_shot import OneShotEffectPolicy, OneShotEffectRule
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.issuer_candidates import (
    OAuthAuthorizationServerCandidates,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata_effects import (
    INVOCATION_SCHEMA_ID,
    METADATA_SCOPE_SCHEMA_ID,
    METADATA_SEAL_SCHEMA_ID,
    OAuthMetadataEffect,
    metadata_operation_seal,
    metadata_source_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.effects import (
    OAUTH_METADATA_READ,
    OAUTH_STEWARD_PLUGIN_ID,
)

_COMMAND = "connection.authorization.oauth.connect"
_COMMANDS = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, ("local.cli", "local.http")),))
_RULE = OneShotEffectRule(
    _COMMAND,
    OAUTH_METADATA_READ.provider_id,
    OAUTH_STEWARD_PLUGIN_ID,
    OAUTH_METADATA_READ.capability_name,
    RiskClass.HIGH,
    METADATA_SCOPE_SCHEMA_ID,
)


class OAuthMetadataEffectAdmissionUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_metadata_effect_admission_unavailable")


class OAuthMetadataEffectAdmission:
    """Canonical parents and mounted-generation fencing remain mandatory participants.

    ``require_parents_current`` runs in the caller's coherent observation. It must join
    source, registration selection, profile, adapter, policy and candidate
    evidence, and hold/revalidate the mounted runtime operation fence. Snapshot
    route identity alone is deliberately insufficient to establish currentness.
    Dispatch and journal transitions additionally require a writer scope; a
    readonly pre-effect check cannot authorize a journal mutation.
    """

    def __init__(self, runtime, *, require_parents_current):
        if not callable(require_parents_current):
            raise OAuthMetadataEffectAdmissionUnavailable
        self._runtime, self._parents = runtime, require_parents_current
        self._route = _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime,
            provider_id=OAUTH_METADATA_READ.provider_id,
            provider_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            capability_name=OAUTH_METADATA_READ.capability_name,
            risk_class=RiskClass.HIGH,
            contract_steward_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            contract_id=OAUTH_METADATA_READ.contract_id,
            contract_digest=OAUTH_METADATA_READ.contract_digest,
            require_context=True,
        )
        self._policy = OneShotEffectPolicy(
            command_policy=_COMMANDS, active_capabilities=runtime.active_capabilities, rule=_RULE
        )

    def prepare(
        self,
        *,
        operation,
        approval,
        metadata_role,
        source_uri,
        earlier_deadline_epoch_ms=None,
        candidates=None,
    ):
        """Fresh immutable proposal, never effect admission or a reusable grant."""
        self._route_current()
        o, a, p = operation.record.payload, approval.payload, approval.payload["parents"]
        self._require_network_policy(p)
        deadline = min(
            o["deadline_epoch_ms"], a["deadline_epoch_ms"], time.time_ns() // 1_000_000 + 60000
        )
        if earlier_deadline_epoch_ms is not None:
            if (
                type(earlier_deadline_epoch_ms) is not int
                or not 0 < earlier_deadline_epoch_ms <= deadline
            ):
                raise OAuthMetadataEffectAdmissionUnavailable
            deadline = earlier_deadline_epoch_ms
        scope = {
            **{f: o[f] for f in ("operation_id", "authorization_id", "lease_generation")},
            "approval_id": a["approval_id"],
            "approval_record_digest": approval.digest,
            "metadata_role": metadata_role,
            "read_number": 1 if metadata_role == "protected_resource" else 2,
            "source_uri_digest": metadata_source_digest(metadata_role, source_uri),
            **{
                f: p[f]
                for f in (
                    "network_policy_id",
                    "network_policy_digest",
                    "discovery_rules_id",
                    "maximum_reads",
                )
            },
        }
        if metadata_role == "authorization_server":
            if type(candidates) is not OAuthAuthorizationServerCandidates:
                raise OAuthMetadataEffectAdmissionUnavailable
            scope |= {
                "authorization_server_candidates_digest": candidates.digest,
                **{
                    k: candidates.payload[k]
                    for k in ("protected_resource_metadata_digest", "registration_issuer_digest")
                },
            }
        elif candidates is not None:
            raise OAuthMetadataEffectAdmissionUnavailable
        value = {
            "schema_id": INVOCATION_SCHEMA_ID,
            "schema_version": 1,
            "effect_id": str(uuid4()),
            **{f: o[f] for f in ("operation_id", "authorization_id", "lease_generation")},
            "operation_revision": operation.state.revision,
            "initiator": {
                "schema_id": "connection.authorization.oauth.initiator.v1",
                "actor_id": "local.node.operator",
                "origin": a["presenter_origin"],
            },
            "capability_name": OAUTH_METADATA_READ.capability_name,
            "provider_id": OAUTH_METADATA_READ.provider_id,
            "provider_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
            "activated_manifest_digest": self._route._activation_snapshot[1],
            "runtime_artifact_revision": self._route._activation_snapshot[2],
            "contract_steward_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
            "contract_id": OAUTH_METADATA_READ.contract_id,
            "contract_digest": OAUTH_METADATA_READ.contract_digest,
            "risk_class": OAUTH_METADATA_READ.risk_class,
            "authority_scope_schema_id": METADATA_SCOPE_SCHEMA_ID,
            "authority_scope": scope,
            "authority_scope_digest": scoped_authority_scope_digest(scope),
            "operation_seal_schema_id": METADATA_SEAL_SCHEMA_ID,
            "deadline_epoch_ms": deadline,
            "nonce": secrets.token_hex(32),
        }
        value["operation_seal_digest"] = metadata_operation_seal(value)
        result = OAuthMetadataEffect(value)
        result.require_parents(operation, approval)
        if candidates is not None:
            candidates.require_invocation(result)
        return result

    def require_current(self, invocation, operation, approval, lease, transaction_scope):
        self._check(invocation, operation, approval, lease)
        if self._parents(invocation, operation, approval, lease, transaction_scope) is not None:
            raise OAuthMetadataEffectAdmissionUnavailable
        self._check(invocation, operation, approval, lease)

    def _check(self, invocation, operation, approval, lease):
        self._route_current()
        if type(invocation) is not OAuthMetadataEffect:
            raise OAuthMetadataEffectAdmissionUnavailable
        invocation.require_parents(operation, approval)
        v = invocation.payload
        self._require_network_policy(v["authority_scope"])
        if (
            v["activated_manifest_digest"],
            v["runtime_artifact_revision"],
        ) != self._route._activation_snapshot[1:] or not 0 < v[
            "deadline_epoch_ms"
        ] - time.time_ns() // 1_000_000 <= 60000:
            raise OAuthMetadataEffectAdmissionUnavailable
        self._policy.require_allowed(
            command=CommandRequest(_COMMAND, v["initiator"]["origin"], "local.node.operator"),
            provider=self._route._provider,
            approval_state=ExternalApprovalState(
                approval.payload["state"], approval.payload["revision"]
            ),
            lease=lease,
            operation_id=v["operation_id"],
            lease_generation=v["lease_generation"],
            authority_scope_schema_id=v["authority_scope_schema_id"],
            authority_scope=v["authority_scope"],
            authority_scope_digest=v["authority_scope_digest"],
        )

    def _route_current(self):
        _revalidate_exact_provider_runtime_route(runtime_snapshot=self._runtime, seal=self._route)

    @staticmethod
    def _require_network_policy(value):
        if (value["network_policy_id"], value["network_policy_digest"]) != (
            PUBLIC_METADATA_POLICY_ID,
            PUBLIC_METADATA_POLICY_DIGEST,
        ):
            raise OAuthMetadataEffectAdmissionUnavailable
