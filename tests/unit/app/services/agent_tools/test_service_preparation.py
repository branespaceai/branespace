"""Service authority cannot exceed the admitted tool policy or change silently."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.agents.tools.preparation import services

SERVICE_ID = "domain.records.service.v1"


def resolved_tool(*, effect="non_idempotent_write", risk="high", egress="none", with_service=True):
    return SimpleNamespace(
        family=SimpleNamespace(
            execution_context={
                "schema_id": "agent.tool.execution_context.v1",
                "schema_version": 1,
                "host_services": [{"service_id": SERVICE_ID, "scope": {}}] if with_service else [],
            }
        ),
        handler=SimpleNamespace(accepts_context=True),
        provider=SimpleNamespace(provider_plugin_id="fixture.tool.plugin"),
        effective_policy={
            "effect_floor": effect,
            "risk_floor": risk,
            "data_egress_floor": egress,
            "network_policy_class": "none",
        },
        require_saved_binding=Mock(),
    )


def prepared_service(**overrides):
    service = SimpleNamespace(
        **(
            {
                "effect_floor": "non_idempotent_write",
                "risk_floor": "high",
                "data_egress_class": "none",
                "fingerprint": "sha256:" + "1" * 64,
                "dependencies": (("plugin", "fixture.tool.plugin"),),
                "require_current": Mock(),
                "open": Mock(),
            }
            | overrides
        )
    )
    service.accepts_binding_fingerprint = lambda fingerprint: fingerprint == service.fingerprint
    return service


class ToolServicePreparationTests(unittest.TestCase):
    def prepare(self, resolved, *, binding=None):
        return services.prepare_tool_services(
            home=Path("/unused"),
            plugin_source_roots=(),
            mounted_runtime=None,
            resolved=resolved,
            binding=binding,
            storage_provider=object(),
        )

    def test_mutation_requires_effect_and_risk_floors_before_context_open(self):
        adapter = prepared_service()
        for effect, risk in (
            ("read_only", "critical"),
            ("idempotent_write", "high"),
            ("non_idempotent_write", "low"),
            ("non_idempotent_write", "medium"),
        ):
            with (
                self.subTest(effect=effect, risk=risk),
                patch.object(services, "prepare_domain_record_service", return_value=adapter),
                self.assertRaisesRegex(ValueError, "tool_host_service_policy_unavailable"),
            ):
                self.prepare(resolved_tool(effect=effect, risk=risk))
        adapter.open.assert_not_called()

    def test_admissible_preparation_is_metadata_only_and_currentness_remains_live(self):
        adapter = prepared_service()
        with patch.object(services, "prepare_domain_record_service", return_value=adapter):
            prepared = self.prepare(resolved_tool())
        self.assertEqual(
            prepared.bindings,
            ({"service_id": SERVICE_ID, "binding_fingerprint": adapter.fingerprint},),
        )
        adapter.open.assert_not_called()
        adapter.require_current.assert_not_called()
        adapter.require_current.side_effect = ValueError("source_revoked")
        with self.assertRaisesRegex(ValueError, "source_revoked"):
            prepared.require_current()

    def test_remote_source_cannot_use_local_egress_policy(self):
        adapter = prepared_service(data_egress_class="user_owned_remote")
        with patch.object(services, "prepare_domain_record_service", return_value=adapter):
            with self.assertRaisesRegex(ValueError, "tool_host_service_egress_unavailable"):
                self.prepare(resolved_tool())
            self.assertEqual(
                len(self.prepare(resolved_tool(egress="external_provider")).services), 1
            )
        adapter.open.assert_not_called()

    def test_unavailable_service_does_not_fall_back_to_context_only_execution(self):
        with (
            patch.object(
                services, "prepare_domain_record_service", side_effect=ValueError("unavailable")
            ) as prepare,
            self.assertRaisesRegex(ValueError, "tool_host_service_unavailable"),
        ):
            self.prepare(resolved_tool())
        prepare.assert_called_once()

    def test_changed_source_fingerprint_cannot_reuse_saved_binding(self):
        adapter = prepared_service()
        binding = SimpleNamespace(
            payload={
                "schema_version": 2,
                "host_service_bindings": [
                    {"service_id": SERVICE_ID, "binding_fingerprint": "sha256:" + "2" * 64}
                ],
            }
        )
        resolved = resolved_tool()
        with (
            patch.object(services, "prepare_domain_record_service", return_value=adapter),
            self.assertRaisesRegex(ValueError, "tool_host_service_binding_changed"),
        ):
            self.prepare(resolved, binding=binding)
        resolved.require_saved_binding.assert_called_once_with(binding)
        adapter.open.assert_not_called()

    def test_arbitrary_context_only_tool_needs_no_record_adapter(self):
        with patch.object(services, "prepare_domain_record_service") as prepare:
            resolved = resolved_tool(with_service=False, effect="idempotent_write", risk="low")
            prepared = self.prepare(resolved)
            self.assertEqual(prepared.bindings, ())
            self.assertEqual(prepared.dependencies, frozenset())
            prepared.require_current()
            prepare.assert_not_called()
            with self.assertRaisesRegex(ValueError, "tool_execution_context_unavailable"):
                self.prepare(resolved_tool(with_service=False, egress="external_provider"))
