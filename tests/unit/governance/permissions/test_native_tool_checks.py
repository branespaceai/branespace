from __future__ import annotations

import unittest
from dataclasses import replace
from types import SimpleNamespace

from branespace.kernel.domain.governance.commands import CommandRequest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from branespace.kernel.domain.tools.capabilities.web_search import WEB_SEARCH_CAPABILITY_NAME
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.permissions.native_tool_checks import (
    NATIVE_TOOL_CHECK_COMMAND,
    NativeToolCheckDenied,
    NativeToolCheckPolicy,
    NativeToolCheckReservation,
)

_OPERATION_ID = "32944613-c41b-42cd-8400-cac5855d8e3e"
_OTHER_OPERATION_ID = "32944613-c41b-42cd-8400-cac5855d8e3f"


class NativeToolCheckPolicyTests(unittest.TestCase):
    def parameters(self, capability=IMAGE_GENERATE_CAPABILITY_NAME, risk=RiskClass.HIGH):
        provider = ActiveCapabilityProviderDescriptor(
            "fixture.native", "fixture.provider", capability, risk
        )
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor("fixture.provider"),),
            providers=(provider,),
        )
        registry.seal()
        scope = {
            "provider_id": provider.provider_id,
            "provider_plugin_id": provider.provider_plugin_id,
            "capability_name": capability,
            "model_id": "new-account-model",
            "connection_fingerprint": "sha256:" + "c" * 64,
            "template_digest": "sha256:" + "d" * 64,
        }
        digest = scoped_authority_scope_digest(scope)
        return {
            "command": CommandRequest(
                NATIVE_TOOL_CHECK_COMMAND, "local.http", "local.node.operator"
            ),
            "active_capabilities": registry,
            "provider": provider,
            "operation_id": _OPERATION_ID,
            "scope": scope,
            "scope_digest": digest,
            "allow_billable_check": True,
            "reservation": NativeToolCheckReservation(_OPERATION_ID, digest, True),
        }

    def require_denied(self, **parameters):
        with self.assertRaisesRegex(NativeToolCheckDenied, "^native_tool_check_denied$"):
            NativeToolCheckPolicy.require_allowed(**parameters)

    def test_both_native_effects_allow_explicit_local_operator_check(self):
        for capability in (IMAGE_GENERATE_CAPABILITY_NAME, WEB_SEARCH_CAPABILITY_NAME):
            for origin in ("local.cli", "local.http"):
                with self.subTest(capability=capability, origin=origin):
                    parameters = self.parameters(capability)
                    parameters["command"] = replace(parameters["command"], origin=origin)
                    self.assertIsNone(NativeToolCheckPolicy.require_allowed(**parameters))

    def test_native_check_requires_a_local_operator_command_and_explicit_consent(self):
        base = self.parameters()
        for change in (
            {"command_name": "kernel.capability_invocations.invoke"},
            {"origin": "remote.channel"},
            {"origin": "runtime"},
            {"actor_id": None},
            {"actor_id": "fixture.provider"},
            {"caller_plugin_id": "fixture.provider"},
        ):
            with self.subTest(change=change):
                self.require_denied(**(base | {"command": replace(base["command"], **change)}))

        for value in (None, False, 1, "true"):
            with self.subTest(allow_billable_check=value):
                self.require_denied(**(base | {"allow_billable_check": value}))

    def test_unregistered_equal_descriptor_and_unsealed_registry_are_denied(self):
        parameters = self.parameters()
        self.require_denied(**(parameters | {"provider": replace(parameters["provider"])}))
        unsealed = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor("fixture.provider"),),
            providers=(parameters["provider"],),
        )
        self.require_denied(**(parameters | {"active_capabilities": unsealed}))

    def test_no_other_capability_or_lower_risk_is_admitted(self):
        for capability, risk in (
            ("model.infer", RiskClass.HIGH),
            ("computer.execute", RiskClass.HIGH),
            (IMAGE_GENERATE_CAPABILITY_NAME, RiskClass.LOW),
            (WEB_SEARCH_CAPABILITY_NAME, RiskClass.CRITICAL),
        ):
            with self.subTest(capability=capability, risk=risk):
                self.require_denied(**self.parameters(capability, risk))

    def test_reservation_cannot_move_between_operations_or_scopes(self):
        parameters = self.parameters()
        for replacement in (
            replace(parameters["reservation"], operation_id=_OTHER_OPERATION_ID),
            replace(parameters["reservation"], scope_digest="sha256:" + "f" * 64),
            replace(parameters["reservation"], consumed=False),
            SimpleNamespace(operation_id=_OPERATION_ID, consumed=True),
        ):
            with self.subTest(reservation=replacement):
                self.require_denied(**(parameters | {"reservation": replacement}))

    def test_changed_or_invalid_scope_is_denied_even_with_a_recomputed_digest(self):
        base = self.parameters()
        for field, value in (
            ("model_id", "different-model"),
            ("connection_fingerprint", "sha256:" + "e" * 64),
            ("template_digest", "sha256:" + "f" * 64),
        ):
            with self.subTest(field=field):
                scope = base["scope"] | {field: value}
                changed = base | {"scope": scope}
                self.require_denied(**changed)
                self.require_denied(
                    **(changed | {"scope_digest": scoped_authority_scope_digest(scope)})
                )

        for field, value in (
            ("provider_id", "different.provider"),
            ("provider_plugin_id", "different.plugin"),
            ("capability_name", WEB_SEARCH_CAPABILITY_NAME),
            ("model_id", " "),
            ("template_digest", "invalid"),
        ):
            with self.subTest(field=field, matching_reservation=True):
                scope = base["scope"] | {field: value}
                digest = scoped_authority_scope_digest(scope)
                reservation = NativeToolCheckReservation(_OPERATION_ID, digest, True)
                self.require_denied(
                    **(base | {"scope": scope, "scope_digest": digest, "reservation": reservation})
                )

    def test_invalid_ids_and_reservation_shapes_fail_with_fixed_diagnostic(self):
        parameters = self.parameters()
        for value in (None, "not-a-uuid", _OPERATION_ID.upper()):
            with self.subTest(value=value):
                self.require_denied(**(parameters | {"operation_id": value}))
        for field, value in (
            ("operation_id", "not-a-uuid"),
            ("scope_digest", "not-a-digest"),
            ("consumed", 1),
        ):
            with self.subTest(field=field), self.assertRaises(NativeToolCheckDenied):
                replace(parameters["reservation"], **{field: value})


if __name__ == "__main__":
    unittest.main()
