"""Exact fixed browser/exchange providers under the second operator approval."""

from __future__ import annotations

import secrets
import time
from uuid import uuid4

from branespace.app.runtime.oauth.metadata_http import PUBLIC_TOKEN_POLICY_DIGEST
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.services.commands import CommandPolicy
from branespace.kernel.services.permissions.one_shot import OneShotEffectPolicy, OneShotEffectRule
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_effects import (
    OAuthCeremonyEffect,
    ceremony_operation_seal,
    ceremony_scope,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata_effects import (
    INVOCATION_SCHEMA_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.effects import (
    OAUTH_BROWSER_LAUNCH,
    OAUTH_CODE_EXCHANGE,
    OAUTH_STEWARD_PLUGIN_ID,
)

_COMMAND = "connection.authorization.oauth.connect"
_COMMANDS = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, ("local.cli", "local.http")),))


class OAuthCeremonyEffectUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_ceremony_effect_unavailable")


class OAuthCeremonyEffectAdmission:
    def __init__(self, runtime, *, kind, pending, require_parents_current):
        if kind not in ("browser_launch", "code_exchange") or not callable(require_parents_current):
            raise OAuthCeremonyEffectUnavailable
        self._package = OAUTH_BROWSER_LAUNCH if kind == "browser_launch" else OAUTH_CODE_EXCHANGE
        p = self._package
        self._kind, self._runtime, self._parents = kind, runtime, require_parents_current
        self._pending = pending
        self.route = _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime,
            provider_id=p.provider_id,
            provider_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            capability_name=p.capability_name,
            risk_class=RiskClass(p.risk_class),
            contract_steward_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
            contract_id=p.contract_id,
            contract_digest=p.contract_digest,
            require_context=True,
        )
        self._policy = OneShotEffectPolicy(
            command_policy=_COMMANDS,
            active_capabilities=runtime.active_capabilities,
            rule=OneShotEffectRule(
                _COMMAND,
                p.provider_id,
                OAUTH_STEWARD_PLUGIN_ID,
                p.capability_name,
                RiskClass(p.risk_class),
                "connection.authorization.oauth." + kind + ".scope.v1",
            ),
        )

    def prepare(self, *, operation, approval):
        pending = self._pending
        p, o = self._package, operation.record.payload
        scope = ceremony_scope(
            kind=self._kind, operation=operation, approval=approval, pending=pending
        )
        prefix = "connection.authorization.oauth." + self._kind
        value = {
            "schema_id": INVOCATION_SCHEMA_ID,
            "schema_version": 1,
            "effect_id": str(uuid4()),
            **{k: o[k] for k in ("operation_id", "authorization_id", "lease_generation")},
            "operation_revision": operation.state.revision,
            "initiator": {
                "schema_id": "connection.authorization.oauth.initiator.v1",
                "actor_id": "local.node.operator",
                "origin": approval.payload["presenter_origin"],
            },
            "capability_name": p.capability_name,
            "provider_id": p.provider_id,
            "provider_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
            "contract_steward_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
            "contract_id": p.contract_id,
            "contract_digest": p.contract_digest,
            "risk_class": p.risk_class,
            "activated_manifest_digest": self.route._activation_snapshot[1],
            "runtime_artifact_revision": self.route._activation_snapshot[2],
            "authority_scope_schema_id": prefix + ".scope.v1",
            "authority_scope": scope,
            "authority_scope_digest": scoped_authority_scope_digest(scope),
            "operation_seal_schema_id": prefix + ".operation_seal.v1",
            "deadline_epoch_ms": min(
                time.time_ns() // 1_000_000 + 30000, pending.payload["deadline_epoch_ms"]
            ),
            "nonce": secrets.token_hex(32),
        }
        value["operation_seal_digest"] = ceremony_operation_seal(value)
        invocation = OAuthCeremonyEffect(value)
        invocation.require_parents(operation, approval, pending)
        return invocation

    def require_current(self, invocation, operation, approval, lease, scope):
        pending = self._pending
        self._check(invocation, operation, approval, pending, lease)
        if self._parents(invocation, operation, approval, pending, lease, scope) is not None:
            raise OAuthCeremonyEffectUnavailable
        self._check(invocation, operation, approval, pending, lease)

    def _check(self, invocation, operation, approval, pending, lease):
        _revalidate_exact_provider_runtime_route(runtime_snapshot=self._runtime, seal=self.route)
        if type(invocation) is not OAuthCeremonyEffect or invocation.kind != self._kind:
            raise OAuthCeremonyEffectUnavailable
        invocation.require_parents(operation, approval, pending)
        v = invocation.payload
        if (
            (v["activated_manifest_digest"], v["runtime_artifact_revision"])
            != self.route._activation_snapshot[1:]
            or not 0 < v["deadline_epoch_ms"] - time.time_ns() // 1_000_000 <= 30000
            or approval.payload["parents"]["network_binding"]["token_policy_digest"]
            != PUBLIC_TOKEN_POLICY_DIGEST
        ):
            raise OAuthCeremonyEffectUnavailable
        self._policy.require_allowed(
            command=CommandRequest(_COMMAND, v["initiator"]["origin"], "local.node.operator"),
            provider=self.route._provider,
            approval_state=approval.state,
            lease=lease,
            operation_id=v["operation_id"],
            lease_generation=v["lease_generation"],
            authority_scope_schema_id=v["authority_scope_schema_id"],
            authority_scope=v["authority_scope"],
            authority_scope_digest=v["authority_scope_digest"],
        )
