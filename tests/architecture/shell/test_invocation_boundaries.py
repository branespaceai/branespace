from __future__ import annotations

import re
import unittest
from unittest.mock import patch

from tests.support.architecture.boundary_references import (
    shell_authority_handoff_route_offenders,
    shell_authority_handoff_service_offenders,
)
from tests.support.architecture.paths import (
    HTTP_FEATURES_ROOT,
    PACKAGE_ROOT,
)
from tests.support.architecture.web_shell import (
    shell_web_files_containing,
    shell_web_files_containing_case_insensitive,
    shell_web_files_containing_header_key,
    shell_web_required_source,
    shell_web_source_map,
)

# Exact explanations deny authority; altered copy and executable controls still reject.
PERMISSION_EXPLANATIONS = {
    "host/permissions/RelevancePermissionDetails.tsx": "Saving settings does not grant permission to index your data.",
    "modules/agentic/profiles/preference.ts": (
        "A browser-local picker preference, never a saved Profile or permission grant."
    ),
}


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_header_scan_distinguishes_status_values_from_header_access(self) -> None:
        choice = 'const status = changed ? "authorization" : "index";'
        headers = (
            'fetch(url, {headers: {"Authorization": token}})',
            'const selected = changed ? {"Authorization": token} : {}',
            'request.headers.get("Authorization")',
            'const selected = headers["authorization"]',
            'const headerKey = "Authorization"',
        )
        self.assertEqual(
            shell_web_files_containing_header_key({"sample": choice}, "Authorization"), ()
        )
        for header in headers:
            with self.subTest(header=header):
                self.assertEqual(
                    shell_web_files_containing_header_key(
                        {"sample": choice + "\n" + header}, "Authorization"
                    ),
                    ("sample",),
                )

    def test_shell_authority_handoff_http_route_remains_thin(self) -> None:
        route_path = HTTP_FEATURES_ROOT / "governance/local_access/routes.py"
        offenders = shell_authority_handoff_route_offenders(route_path)

        self.assertEqual(offenders, [])

    def test_shell_authority_handoff_service_is_memory_only(self) -> None:
        handoff_paths = tuple(
            sorted(
                PACKAGE_ROOT.glob(
                    "app/services/governance/local_access/shell_authority_handoff/**/*.py"
                )
            )
        )

        self.assertTrue(handoff_paths)
        offenders = shell_authority_handoff_service_offenders(handoff_paths)
        self.assertEqual(offenders, [])

    def test_web_shell_authority_handoff_is_memory_only(self) -> None:
        sources = shell_web_source_map()
        launch_source = shell_web_required_source(
            sources,
            "bootstrap/launchFragment.ts",
        )
        bootstrap_source = shell_web_required_source(
            sources,
            "bootstrap/trustedShellBootstrap.ts",
        )
        main_source = shell_web_required_source(sources, "bootstrap/main.tsx")
        bridge_source = shell_web_required_source(
            sources,
            "bridge/governance/authority/shellAuthorityClient.ts",
        )
        session_source = shell_web_required_source(
            sources,
            "bridge/governance/authority/trustedShellSession.ts",
        )
        reattachment_source = shell_web_required_source(
            sources,
            "bootstrap/trustedShellReattachment.ts",
        )
        source = launch_source + bootstrap_source + bridge_source + session_source
        source += "".join(
            shell_web_required_source(sources, name)
            for name in (
                "bridge/functionTools/execution/functionToolRunClient.ts",
                "bridge/functionTools/execution/functionToolRunProjections.ts",
                "presenter/functionToolProof.ts",
            )
        )
        forbidden_symbols = (
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "getCommandAuthorityToken",
            "getPresenterSigningKey",
            "signPresenterBytes",
        )

        offenders = [symbol for symbol in forbidden_symbols if symbol in source]

        self.assertEqual(offenders, [])
        self.assertIn("history.replaceState", launch_source)
        self.assertIn("branespace_handoff", launch_source)
        self.assertIn("branespace_presenter_handoff", launch_source)
        self.assertIn("CANONICAL_BASE64URL_32", launch_source)
        self.assertIn("commandHandoff === presenterHandoff", launch_source)
        self.assertLess(
            main_source.index("captureAndScrubLaunchFragment("),
            main_source.index('import("./startShell")'),
        )
        self.assertLess(
            bootstrap_source.index("await redeemShellAuthorityHandoff("),
            bootstrap_source.index("await redeemWebShellPresenterHandoff("),
        )
        self.assertIn("expectedStatus: 200 | 201", bridge_source)
        self.assertLess(
            bridge_source.index("requireNoStore(response);"),
            bridge_source.index("payload = await response.json();"),
        )
        self.assertIn("assertNonExtractablePresenterKey", bootstrap_source)
        self.assertIn("key.extractable", bootstrap_source)
        self.assertIn("indexedDB", reattachment_source)
        self.assertIn("requireNonExtractableHmacKey", reattachment_source)
        self.assertIn("key.extractable", reattachment_source)
        self.assertNotIn("localStorage", reattachment_source)
        self.assertNotIn("sessionStorage", reattachment_source)
        self.assertNotIn("document.cookie", reattachment_source)
        self.assertNotIn("authorityToken", reattachment_source)
        self.assertNotIn("presenterSessionKey", reattachment_source)
        self.assertNotIn("export function authorized", session_source)
        # ADR-159: a conversation can choose a retained review and decision,
        # but cannot obtain custody, construct proofs, or call a generic route.
        tool_views = "".join(
            shell_web_required_source(sources, name)
            for name in (
                "contracts/functionTools/functionToolRuns.ts",
                "modules/agentic/functionTools/functionToolControls.ts",
                "modules/agentic/functionTools/functionToolProfiles.ts",
                "contracts/functionTools/functionToolReceipts.ts",
                "modules/agentic/functionTools/functionToolReceipts.ts",
            )
        )
        for forbidden in (
            "CryptoKey",
            "crypto.subtle",
            "presenter_session_key",
            "challenge_packet",
            "signToolOperationProof",
            "deriveToolPresenterKey",
            "fetch(",
            "/api/v1/",
            "authorizeFunctionToolGrants",
            "revokeFunctionToolGrant",
        ):
            self.assertNotIn(forbidden, tool_views)
        for route in ("/function-tool-turns", "/function-tool-operation-approval"):
            self.assertEqual(
                shell_web_files_containing(sources, route),
                ("bridge/functionTools/execution/functionToolRunClient.ts",),
            )
        receipt_client = shell_web_required_source(
            sources, "bridge/functionTools/execution/functionToolReceiptClient.ts"
        )
        self.assertIn("/tool-receipts?after_sequence=", receipt_client)
        for forbidden in ("client.post(", "client.delete(", "client.put(", "client.patch("):
            self.assertNotIn(forbidden, receipt_client)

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
        agent_run_route_files = shell_web_files_containing(
            sources,
            '"/api/v1/agent-runs"',
        )
        artifact_import_route_files = shell_web_files_containing(
            sources,
            '"/api/v1/artifact-imports"',
        )
        agent_session_route_files = shell_web_files_containing(
            sources,
            '"/api/v1/agent-sessions"',
        )

        self.assertEqual(
            invocation_route_files, ("bridge/capabilities/capabilityInvocationClient.ts",)
        )
        self.assertEqual(agent_run_route_files, ("bridge/agents/agenticClient.ts",))
        self.assertEqual(
            artifact_import_route_files,
            ("bridge/agents/artifactImportClient.ts",),
        )
        self.assertEqual(
            agent_session_route_files,
            ("bridge/agents/agentSessionClient.ts",),
        )
        self.assertEqual(
            authorization_files,
            (
                # ADR-162 registration/management bearer custody and the
                # authenticated development-generation read in bootstrap.
                "bootstrap/trustedShellBootstrap.ts",
                "bridge/governance/authority/browserBindingClient.ts",
                "bridge/governance/authority/shellAuthorityClient.ts",
                "bridge/governance/authority/trustedShellSession.ts",
                # ADR-175/164: one native update's recovery claim and monitor.
                "bridge/governance/preparation/recordPreparationMonitor.ts",
                # ADR-175: distinct, temporary pre-Core setup authority.
                "bridge/onboarding/storageSetupAuthority.ts",
            ),
        )
        self.assertEqual(
            idempotency_files,
            (
                "bridge/agents/agentSessionClient.ts",
                "bridge/agents/agenticClient.ts",
                "bridge/agents/artifactImportClient.ts",
                "bridge/capabilities/capabilityInvocationClient.ts",
                # Fixed typed mutations retain their ADR-040 idempotency keys.
                "bridge/connections/connectionClient.ts",
                "bridge/connections/defaultConnectionCredentialClient.ts",
                # ADR-159 exact computer-artifact approval and Run submission.
                "bridge/functionTools/execution/computerArtifactApprovalClient.ts",
                "bridge/functionTools/execution/functionToolRunClient.ts",
                # Stop and resume are fenced to the displayed preparation attempt.
                "bridge/governance/preparation/recordPreparationMonitor.ts",
                "bridge/memory/memoryRebuildClient.ts",
                "bridge/onboarding/onboardingClient.ts",
                "bridge/records/domainRecordClient.ts",
                # ADR-171 durable router submission retains its original key.
                "bridge/routing/routingRunClient.ts",
            ),
        )
        capability_client_source = shell_web_required_source(
            sources,
            "bridge/capabilities/capabilityInvocationClient.ts",
        )
        capability_contract_source = shell_web_required_source(
            sources,
            "contracts/capabilities/capabilityInvocation.ts",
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
            "host/system/status/CapabilityInvocationDogfood.tsx",
        )
        client_source = shell_web_required_source(
            sources,
            "bridge/capabilities/capabilityInvocationClient.ts",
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
        self.assertNotIn("getCommandAuthorityToken", dogfood_source)
        self.assertIn("props.commands", dogfood_source)
        self.assertIn("crypto.randomUUID", dogfood_source)
        self.assertIn("crypto.getRandomValues", dogfood_source)
        self.assertIn("invokeSystemProviderProbe", dogfood_source)

    def test_web_shell_capability_invocation_is_fixed_probe_only(self) -> None:
        sources = shell_web_source_map()
        client_source = shell_web_required_source(
            sources,
            "bridge/capabilities/capabilityInvocationClient.ts",
        )
        dogfood_source = shell_web_required_source(
            sources,
            "host/system/status/CapabilityInvocationDogfood.tsx",
        )
        combined_source = client_source + dogfood_source
        allowed_dogfood_files = (
            "bridge/capabilities/capabilityInvocationClient.ts",
            "host/system/status/CapabilityInvocationDogfood.tsx",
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
            self.assertIn("bridge/capabilities/capabilityInvocationClient.ts", symbol_files)

        self.assertIn("export interface CapabilityInvocationOperations", client_source)
        self.assertIn("idempotencyKey: string", client_source)
        self.assertIn("signal?: AbortSignal", client_source)
        self.assertNotIn("authorityToken", client_source)
        self.assertNotIn("apiBase", client_source)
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
            "host/system/status/CapabilityInvocationDogfood.tsx",
        )
        client_source = shell_web_required_source(
            sources,
            "bridge/capabilities/capabilityInvocationClient.ts",
        )
        contract_source = shell_web_required_source(
            sources,
            "contracts/capabilities/capabilityInvocation.ts",
        )

        preflight_route_files = shell_web_files_containing(
            sources,
            "/api/v1/capability-invocations/local-http-preflight",
        )

        self.assertEqual(
            preflight_route_files,
            ("bridge/capabilities/capabilityInvocationClient.ts",),
        )
        self.assertIn("async preflightSystemProviderProbe(", client_source)
        self.assertNotIn("authorityToken", client_source)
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
        permission_audit_client_path = "bridge/governance/permissions/permissionGrantAuditClient.ts"
        permission_audit_contract_path = "contracts/governance/permissions/permissionGrantAudit.ts"
        permission_audit_panel_path = "host/permissions/PermissionGrantAuditPanel.tsx"
        permission_decision_client_path = (
            "bridge/governance/permissions/permissionDecisionClient.ts"
        )
        permission_decision_contract_path = "contracts/governance/permissions/permissionDecision.ts"
        permission_decision_panel_path = "host/permissions/PermissionDecisionPanel.tsx"
        shell_root_path = "host/app/ShellRoot.tsx"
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
                if explanation := PERMISSION_EXPLANATIONS.get(relative_path):
                    remainder = sources[relative_path].replace(explanation, "")
                    if symbol.casefold() not in remainder.casefold():
                        continue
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

    def test_permission_probe_guard_allows_only_the_declared_explanations(self) -> None:
        sources = shell_web_source_map()
        for path, notice in PERMISSION_EXPLANATIONS.items():
            original = sources[path]
            self.assertIn(notice, original)
            for changed in (
                original.replace(notice, "Grant permission without review."),
                original + "\ngrantPermission(request);",
                original + '\nconst route = "/api/v1/permission-grants";',
            ):
                with (
                    self.subTest(path=path, change=changed[-80:]),
                    patch(
                        __name__ + ".shell_web_source_map", return_value={**sources, path: changed}
                    ),
                    self.assertRaises(AssertionError),
                ):
                    self.test_web_shell_does_not_expose_permission_gate_probe_controls()
