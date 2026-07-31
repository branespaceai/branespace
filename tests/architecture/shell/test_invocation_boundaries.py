from __future__ import annotations

import re
import unittest

from tests.support.architecture.boundary_references import (
    shell_authority_handoff_route_offenders,
    shell_authority_handoff_service_offenders,
)
from tests.support.architecture.paths import (
    HTTP_FEATURES_ROOT,
    PACKAGE_ROOT,
    PROJECT_ROOT,
)
from tests.support.architecture.web_shell import (
    shell_web_files_containing,
    shell_web_files_containing_case_insensitive,
    shell_web_files_containing_header_key,
    shell_web_function_option_names,
    shell_web_required_source,
    shell_web_source_map,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_shell_authority_handoff_http_route_remains_thin(self) -> None:
        route_path = HTTP_FEATURES_ROOT / "local_access/routes.py"
        offenders = shell_authority_handoff_route_offenders(route_path)

        self.assertEqual(offenders, [])

    def test_shell_authority_handoff_service_is_memory_only(self) -> None:
        handoff_paths = tuple(
            sorted(PACKAGE_ROOT.glob("app/services/local_access/shell_authority_handoff/**/*.py"))
        )

        self.assertTrue(handoff_paths)
        offenders = shell_authority_handoff_service_offenders(handoff_paths)
        self.assertEqual(offenders, [])

    def test_web_shell_authority_handoff_is_memory_only(self) -> None:
        shell_authority_path = PROJECT_ROOT / "shell" / "web" / "src" / "host" / "shellAuthority.ts"
        bridge_path = PROJECT_ROOT / "shell" / "web" / "src" / "bridge" / "shellAuthorityClient.ts"
        api_client_path = PROJECT_ROOT / "shell" / "web" / "src" / "bridge" / "apiClient.ts"
        shell_authority_source = shell_authority_path.read_text(encoding="utf-8")
        bridge_source = bridge_path.read_text(encoding="utf-8")
        source = (
            shell_authority_source + bridge_source + api_client_path.read_text(encoding="utf-8")
        )
        forbidden_symbols = (
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "Authorization",
        )

        offenders = [symbol for symbol in forbidden_symbols if symbol in source]

        self.assertEqual(offenders, [])
        self.assertIn('credentials: "omit"', source)
        self.assertIn('cache: "no-store"', source)
        self.assertIn("history.replaceState", source)
        self.assertIn("branespace_handoff", source)
        self.assertIn("/^[A-Za-z0-9_-]+$/", shell_authority_source)
        self.assertIn("/^[A-Za-z0-9_-]+$/.test(payload.authority_token)", bridge_source)
        valid_handoff_source = shell_authority_source.split(
            'return { state: "absent" };',
            maxsplit=1,
        )[1]
        self.assertLess(
            valid_handoff_source.index("clearHandoffFragment(window.location, window.history);"),
            valid_handoff_source.index("await redeemShellAuthorityHandoff(handoffCode)"),
        )

    def test_web_shell_capability_invocation_authorization_is_narrow(self) -> None:
        sources = shell_web_source_map()
        authorization_files = shell_web_files_containing_header_key(
            sources,
            "Authorization",
        )
        idempotency_files = shell_web_files_containing_header_key(
            sources,
            "Idempotency-Key",
        )
        invocation_route_files = shell_web_files_containing(
            sources,
            "/api/v1/capability-invocations",
        )

        self.assertEqual(invocation_route_files, ("bridge/capabilityInvocationClient.ts",))
        self.assertEqual(
            authorization_files,
            (
                "bridge/capabilityInvocationClient.ts",
                "bridge/permissionPromptabilityClient.ts",
                "bridge/permissionRecoveryClient.ts",
            ),
        )
        self.assertEqual(idempotency_files, ("bridge/capabilityInvocationClient.ts",))
        capability_client_source = shell_web_required_source(
            sources,
            "bridge/capabilityInvocationClient.ts",
        )
        capability_contract_source = shell_web_required_source(
            sources,
            "contracts/capabilityInvocation.ts",
        )
        response_interface_match = re.search(
            r"export interface CapabilityInvocationResponse \{(?P<body>.*?)\n\}",
            capability_contract_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(response_interface_match)
        assert response_interface_match is not None
        response_field_names = frozenset(
            re.findall(
                r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\??\s*:",
                response_interface_match.group("body"),
                flags=re.MULTILINE,
            )
        )

        self.assertIn('"/api/v1/capability-invocations"', capability_client_source)
        self.assertEqual(
            response_field_names,
            frozenset(
                {
                    "commandName",
                    "commandOrigin",
                    "callerPluginId",
                    "capabilityName",
                    "requestedProviderId",
                    "resultState",
                    "resultReason",
                    "selectedProviderId",
                    "selectedProviderPluginId",
                    "selectedCapabilityName",
                    "selectedRiskClass",
                    "responseProbe",
                    "traceState",
                    "traceReason",
                    "traceEventId",
                    "traceEventSequence",
                }
            ),
        )

    def test_web_shell_capability_invocation_dogfood_is_memory_only(self) -> None:
        sources = shell_web_source_map()
        dogfood_source = shell_web_required_source(
            sources,
            "host/CapabilityInvocationDogfood.tsx",
        )
        client_source = shell_web_required_source(
            sources,
            "bridge/capabilityInvocationClient.ts",
        )
        combined_source = dogfood_source + client_source

        forbidden_symbols = (
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in combined_source]

        self.assertEqual(offenders, [])
        self.assertIn("getCommandAuthorityToken", dogfood_source)
        self.assertIn("crypto.randomUUID", dogfood_source)
        self.assertIn("crypto.getRandomValues", dogfood_source)
        self.assertIn("invokeSystemProviderProbe", dogfood_source)

    def test_web_shell_capability_invocation_is_fixed_probe_only(self) -> None:
        sources = shell_web_source_map()
        client_source = shell_web_required_source(
            sources,
            "bridge/capabilityInvocationClient.ts",
        )
        dogfood_source = shell_web_required_source(
            sources,
            "host/CapabilityInvocationDogfood.tsx",
        )
        combined_source = client_source + dogfood_source
        allowed_dogfood_files = (
            "bridge/capabilityInvocationClient.ts",
            "host/CapabilityInvocationDogfood.tsx",
        )
        fixed_probe_symbols = (
            "ai.branespace.system.caller_probe",
            "system.provider_probe.observe",
            "ai.branespace.system.provider_probe.default",
        )
        for symbol in fixed_probe_symbols:
            symbol_files = shell_web_files_containing(sources, symbol)
            symbol_offenders = tuple(
                relative_path
                for relative_path in symbol_files
                if relative_path not in allowed_dogfood_files
            )
            self.assertEqual(symbol_offenders, ())
            self.assertIn("bridge/capabilityInvocationClient.ts", symbol_files)

        option_names = shell_web_function_option_names(
            client_source,
            "invokeSystemProviderProbe",
        )
        preflight_option_names = shell_web_function_option_names(
            client_source,
            "preflightSystemProviderProbe",
        )
        generic_command_option_names = frozenset(
            {
                "request",
                "body",
                "payload",
                "provider",
                "providerId",
                "provider_id",
                "capability",
                "capabilityName",
                "capability_name",
                "caller",
                "callerPluginId",
                "caller_plugin_id",
            }
        )

        self.assertEqual(
            option_names,
            frozenset({"authorityToken", "idempotencyKey", "apiBase"}),
        )
        self.assertEqual(
            preflight_option_names,
            frozenset({"authorityToken", "apiBase"}),
        )
        self.assertEqual(option_names & generic_command_option_names, frozenset())
        self.assertEqual(
            preflight_option_names & generic_command_option_names,
            frozenset(),
        )
        self.assertRegex(client_source, r"\bpayload\s*:\s*\{\s*\}")

        forbidden_ui_symbols = (
            "<form",
            "<input",
            "<textarea",
            "<select",
            "contenteditable",
            "contentEditable",
            "settings form",
            "payload editor",
            "command history",
            "install plugin",
            "plugin install",
            "enable plugin",
            "activate plugin",
            "deactivate plugin",
            "grant permission",
            "permission grant",
            "provider dropdown",
            "json.parse",
        )
        combined_source_lower = combined_source.lower()
        offenders = [
            symbol for symbol in forbidden_ui_symbols if symbol.lower() in combined_source_lower
        ]

        self.assertEqual(offenders, [])

    def test_web_shell_capability_preflight_diagnostics_display_is_read_only(
        self,
    ) -> None:
        sources = shell_web_source_map()
        dogfood_source = shell_web_required_source(
            sources,
            "host/CapabilityInvocationDogfood.tsx",
        )
        client_source = shell_web_required_source(
            sources,
            "bridge/capabilityInvocationClient.ts",
        )
        contract_source = shell_web_required_source(
            sources,
            "contracts/capabilityInvocation.ts",
        )

        preflight_route_files = shell_web_files_containing(
            sources,
            "/api/v1/capability-invocations/local-http-preflight",
        )

        self.assertEqual(
            preflight_route_files,
            ("bridge/capabilityInvocationClient.ts",),
        )
        self.assertEqual(
            shell_web_function_option_names(
                client_source,
                "preflightSystemProviderProbe",
            ),
            frozenset({"authorityToken", "apiBase"}),
        )
        self.assertIn("preflightSystemProviderProbe", dogfood_source)
        self.assertIn("CapabilityInvocationPreflightResponse", contract_source)
        self.assertIn("preflightState: string", contract_source)
        self.assertIn("preflightReason: string", contract_source)
        self.assertIn("commandOrigin: string", contract_source)
        self.assertIn("commandAllowed: boolean", contract_source)
        self.assertIn("commandReason: string", contract_source)
        self.assertIn("callerPluginId: string", contract_source)
        self.assertIn("capabilityName: string", contract_source)
        self.assertIn("requestedProviderId: string | null", contract_source)
        self.assertIn("selectedProviderId: string | null", contract_source)
        self.assertIn(
            "selectedProviderPluginId: string | null",
            contract_source,
        )
        self.assertIn("selectedCapabilityName: string | null", contract_source)
        self.assertIn("selectedRiskClass: string | null", contract_source)
        self.assertIn("handlerReady: boolean | null", contract_source)

        expected_display_snippets = (
            "Readiness",
            "Readiness reason",
            "Command origin",
            "Command allowed",
            "Command reason",
            "Caller",
            "Capability",
            "Requested provider",
            "Selected provider",
            "Selected provider plugin",
            "Selected capability",
            "Selected risk",
            "Handler ready",
            "snapshot().preflightState",
            "snapshot().preflightReason",
            "snapshot().commandOrigin",
            "formatBoolean(snapshot().commandAllowed)",
            "snapshot().commandReason",
            "snapshot().callerPluginId",
            "snapshot().capabilityName",
            "formatNullable(snapshot().requestedProviderId)",
            "formatNullable(snapshot().selectedProviderId)",
            "formatNullable(snapshot().selectedProviderPluginId)",
            "formatNullable(snapshot().selectedCapabilityName)",
            "formatNullable(snapshot().selectedRiskClass)",
            "formatNullableBoolean(snapshot().handlerReady)",
        )
        for snippet in expected_display_snippets:
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, dogfood_source)

        forbidden_display_symbols = (
            "<form",
            "<input",
            "<textarea",
            "<select",
            "contenteditable",
            "contentEditable",
            "Provider selector",
            "provider selector",
            "provider dropdown",
            "payload editor",
            "JSON editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve",
            "Prompt",
        )
        dogfood_source_lower = dogfood_source.lower()
        offenders = [
            symbol for symbol in forbidden_display_symbols if symbol.lower() in dogfood_source_lower
        ]

        self.assertEqual(offenders, [])

    def test_web_shell_does_not_expose_permission_gate_probe_controls(self) -> None:
        sources = shell_web_source_map()
        permission_audit_client_path = "bridge/permissionGrantAuditClient.ts"
        permission_audit_contract_path = "contracts/permissionGrantAudit.ts"
        permission_audit_panel_path = "host/PermissionGrantAuditPanel.tsx"
        permission_decision_client_path = "bridge/permissionDecisionClient.ts"
        permission_decision_contract_path = "contracts/permissionDecision.ts"
        permission_decision_panel_path = "host/PermissionDecisionPanel.tsx"
        shell_root_path = "host/ShellRoot.tsx"
        forbidden_exact_symbols = (
            "ai.branespace.system.permission_gate_probe",
            "ai.branespace.system.permission_gate_probe_caller",
            "system.permission_gate_probe.observe",
            "permission-grants",
            "grant_permission",
            "revoke_permission",
            "grantPermission",
            "revokePermission",
            "kernel.permission_grants.grant",
            "kernel.permission_grants.revoke",
            "kernel.permission.revoked",
            "permissionGrant",
            "permissionGrants",
            "PermissionGrant",
            "PermissionGrants",
        )
        forbidden_text_symbols = (
            "grant permission",
            "revoke permission",
            "permission grant",
            "permission grants",
        )
        allowed_permission_decision_probe_symbols = frozenset(
            {
                "ai.branespace.system.permission_gate_probe_caller",
                "system.permission_gate_probe.observe",
            }
        )

        def permission_decision_identifiers(source: str) -> frozenset[str]:
            source_without_strings = re.sub(
                r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`',
                '""',
                source,
                flags=re.DOTALL,
            )
            return frozenset(
                identifier
                for identifier in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", source_without_strings)
                if "PermissionDecision" in identifier or "permissionDecision" in identifier
            )

        offenders = []
        allowed_permission_grant_audit_identifiers = frozenset(
            {
                "InvalidPermissionGrantAuditEntry",
                "PermissionGrantAuditEntry",
                "PermissionGrantAuditResponse",
                "parseInvalidPermissionGrantAuditEntry",
                "parsePermissionGrantAuditEntry",
                "parsePermissionGrantAuditResponse",
            }
        )
        allowed_permission_grant_audit_client_identifiers = frozenset(
            {
                "PermissionGrantAuditResponse",
                "fetchPermissionGrantAudit",
                "parsePermissionGrantAuditResponse",
            }
        )
        allowed_permission_grant_audit_diagnostics = frozenset(
            {
                "invalid permission grant audit entry",
                "permission grant audit entry",
                "permission grant audit response",
            }
        )
        allowed_permission_decision_identifiers_by_path = {
            permission_decision_contract_path: frozenset(
                {
                    "PermissionDecisionResponse",
                    "parsePermissionDecisionResponse",
                }
            ),
            permission_decision_client_path: frozenset(
                {
                    "PermissionDecisionResponse",
                    "fetchPermissionDecision",
                    "parsePermissionDecisionResponse",
                }
            ),
            permission_decision_panel_path: frozenset(
                {
                    "PermissionDecisionPanel",
                    "PermissionDecisionResponse",
                    "fetchPermissionDecision",
                }
            ),
            shell_root_path: frozenset({"PermissionDecisionPanel"}),
        }
        for symbol in forbidden_exact_symbols:
            for relative_path in shell_web_files_containing(sources, symbol):
                if (
                    relative_path == permission_decision_client_path
                    and symbol == "ai.branespace.system.permission_gate_probe"
                ):
                    source_without_allowed_caller = sources[relative_path].replace(
                        "ai.branespace.system.permission_gate_probe_caller",
                        "",
                    )
                    if symbol not in source_without_allowed_caller and shell_web_files_containing(
                        sources, symbol
                    ) == (permission_decision_client_path,):
                        continue
                if (
                    relative_path == permission_decision_client_path
                    and symbol in allowed_permission_decision_probe_symbols
                    and shell_web_files_containing(sources, symbol)
                    == (permission_decision_client_path,)
                ):
                    continue
                if (
                    relative_path == permission_audit_client_path
                    and symbol == "permission-grants"
                    and shell_web_files_containing(
                        sources,
                        "/api/v1/permission-grants/audit",
                    )
                    == (permission_audit_client_path,)
                ):
                    continue
                if relative_path == permission_audit_client_path and symbol in {
                    "permissionGrant",
                    "PermissionGrant",
                }:
                    permission_grant_identifiers = frozenset(
                        identifier
                        for identifier in re.findall(
                            r"\b[A-Za-z_][A-Za-z0-9_]*\b", sources[relative_path]
                        )
                        if "PermissionGrant" in identifier
                    )
                    if (
                        permission_grant_identifiers
                        == allowed_permission_grant_audit_client_identifiers
                    ):
                        continue
                    offenders.append(
                        f"{relative_path} references unexpected PermissionGrant identifiers "
                        f"{sorted(permission_grant_identifiers)}"
                    )
                    continue
                if relative_path == permission_audit_contract_path and symbol == "PermissionGrant":
                    permission_grant_identifiers = frozenset(
                        identifier
                        for identifier in re.findall(
                            r"\b[A-Za-z_][A-Za-z0-9_]*\b", sources[relative_path]
                        )
                        if "PermissionGrant" in identifier
                    )
                    if permission_grant_identifiers == allowed_permission_grant_audit_identifiers:
                        continue
                    offenders.append(
                        f"{relative_path} references unexpected PermissionGrant identifiers "
                        f"{sorted(permission_grant_identifiers)}"
                    )
                    continue
                if relative_path == permission_audit_panel_path and symbol in {
                    "permissionGrant",
                    "PermissionGrant",
                }:
                    permission_grant_identifiers = frozenset(
                        identifier
                        for identifier in re.findall(
                            r"\b[A-Za-z_][A-Za-z0-9_]*\b", sources[relative_path]
                        )
                        if "PermissionGrant" in identifier
                    )
                    if permission_grant_identifiers == frozenset(
                        {
                            "InvalidPermissionGrantAuditEntry",
                            "PermissionGrantAuditEntry",
                            "PermissionGrantAuditPanel",
                            "PermissionGrantAuditResponse",
                            "fetchPermissionGrantAudit",
                        }
                    ):
                        continue
                    offenders.append(
                        f"{relative_path} references unexpected PermissionGrant identifiers "
                        f"{sorted(permission_grant_identifiers)}"
                    )
                    continue
                if relative_path == shell_root_path and symbol == "PermissionGrant":
                    permission_grant_identifiers = frozenset(
                        identifier
                        for identifier in re.findall(
                            r"\b[A-Za-z_][A-Za-z0-9_]*\b", sources[relative_path]
                        )
                        if "PermissionGrant" in identifier
                    )
                    if permission_grant_identifiers == frozenset({"PermissionGrantAuditPanel"}):
                        continue
                    offenders.append(
                        f"{relative_path} references unexpected PermissionGrant identifiers "
                        f"{sorted(permission_grant_identifiers)}"
                    )
                    continue
                offenders.append(f"{relative_path} references {symbol}")
        for relative_path, source in sorted(sources.items()):
            identifiers = permission_decision_identifiers(source)
            if not identifiers:
                continue
            if identifiers == allowed_permission_decision_identifiers_by_path.get(relative_path):
                continue
            offenders.append(
                f"{relative_path} references unexpected PermissionDecision identifiers "
                f"{sorted(identifiers)}"
            )
        for symbol in forbidden_text_symbols:
            for relative_path in shell_web_files_containing_case_insensitive(sources, symbol):
                if relative_path == permission_audit_contract_path and symbol == "permission grant":
                    permission_grant_diagnostics = frozenset(
                        match.casefold()
                        for groups in re.findall(
                            r'"([^"]*permission grant[^"]*)"'
                            r"|'([^']*permission grant[^']*)'"
                            r"|`([^`]*permission grant[^`]*)`",
                            sources[relative_path],
                            flags=re.IGNORECASE,
                        )
                        for match in groups
                        if match
                    )
                    if permission_grant_diagnostics == allowed_permission_grant_audit_diagnostics:
                        continue
                    offenders.append(
                        f"{relative_path} references unexpected permission grant diagnostics "
                        f"{sorted(permission_grant_diagnostics)}"
                    )
                    continue
                offenders.append(f"{relative_path} references {symbol}")

        self.assertEqual(offenders, [])
