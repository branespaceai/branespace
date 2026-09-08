from __future__ import annotations

import re
import unittest

from tests.support.architecture.web_shell import (
    ADR_010_PROMPTABILITY_WEB_SHELL_FILES,
    ADR_040_INTERACTION_TEST,
    ADR_040_WEB_SHELL_RECOVERY_FILES,
    SHELL_WEB_ROOT,
    SHELL_WEB_SRC_ROOT,
    WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
    shell_web_files_containing,
    shell_web_files_containing_case_insensitive,
    shell_web_is_test_source,
    shell_web_package_json,
    shell_web_required_source,
    shell_web_source_map,
)

ADR_149_MEMORY_MANAGER_VIEW = "modules/memory/view.tsx"
ADR_149_LOGICAL_FORGET_PRESENTATION = (
    "Retry / reconcile",
    "Retry or reconcile uncertain forget",
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_local_production_shell_serves_module_workers_under_its_csp(self) -> None:
        server_source = (SHELL_WEB_ROOT / "server.mjs").read_text(encoding="utf-8")

        self.assertIn('".mjs": "text/javascript; charset=utf-8"', server_source)
        self.assertIn("worker-src 'self'", server_source)

    def test_node_shell_server_keeps_parent_script_authority_closed(self) -> None:
        server_source = (SHELL_WEB_ROOT / "server.mjs").read_text(encoding="utf-8")

        self.assertIn(
            'const PLUGIN_VIEW_HOST = join(DIST_DIRECTORY, "plugin-view-host.html")',
            server_source,
        )
        self.assertIn("candidate === PLUGIN_VIEW_HOST_REAL", server_source)
        self.assertIn("PLUGIN_VIEW_CHILD_CSP", server_source)
        self.assertIn("script-src 'self'", server_source)
        self.assertIn("frame-src 'self'", server_source)
        parent_policy = server_source.split(
            "\"default-src 'none'; script-src 'self'",
            1,
        )[1].split('"', 1)[0]
        parent_script_policy = parent_policy.split(";", 1)[0]
        for forbidden in ("nonce-", "sha256-", "unsafe-eval", "blob:", "data:"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, parent_script_policy)

        child_policy_match = re.search(
            r'const PLUGIN_VIEW_CHILD_CSP = "([^"]+)"',
            server_source,
        )
        self.assertIsNotNone(child_policy_match)
        child_policy = child_policy_match.group(1) if child_policy_match else ""
        self.assertIn("unsafe-inline", child_policy)
        self.assertIn("unsafe-eval", child_policy)

    def test_spatial_module_is_lazy_presentation_only_and_authority_free(self) -> None:
        sources = shell_web_source_map()
        workspace_source = shell_web_required_source(
            sources,
            "host/ShellCompositionWorkspace.tsx",
        )
        spatial_source = shell_web_required_source(
            sources,
            "modules/spatial/module.ts",
        )
        spatial_contract_source = shell_web_required_source(
            sources,
            "contracts/spatial.ts",
        )
        descriptor_source = shell_web_required_source(
            sources,
            "modules/spatial/descriptor.ts",
        )
        target_files = shell_web_files_containing(
            sources,
            "ai.branespace.agentic.spatial-surface.v3",
        )

        self.assertEqual(
            target_files,
            ("contracts/spatial.ts",),
        )
        self.assertIn(
            'await import("../modules/spatial/module")',
            workspace_source,
        )
        self.assertNotIn(
            'from "../modules/spatial/module"',
            workspace_source,
        )
        self.assertIn("views: []", descriptor_source)
        self.assertIn("AGENTIC_SPATIAL_EXTENSION_TARGET", spatial_source)
        self.assertIn("presentation-only seam", spatial_contract_source)
        guarded_source = spatial_source + spatial_contract_source
        forbidden_symbols = (
            "/api/",
            "fetch(",
            "Authorization",
            "Idempotency-Key",
            "AgenticHostOperations",
            "TrustedRouteClient",
            "innerHTML",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "branespace_handoff",
            "WebShellPresenter",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in guarded_source],
            [],
        )

    def test_web_shell_does_not_expose_permission_prompt_or_recovery_controls(
        self,
    ) -> None:
        sources = shell_web_source_map()
        forbidden_exact_symbols = (
            "PermissionPrompt",
            "PermissionPrompts",
            "PermissionRecovery",
            "permissionPrompt",
            "permissionPrompts",
            "permissionRecovery",
            "promptPermission",
            "recoverPermission",
            "approvePermission",
            "/api/v1/permission-prompt",
            "/api/v1/permission-prompts",
            "/api/v1/permission-recovery",
            "/api/v1/permission-recovery/system-gate",
        )
        forbidden_text_symbols = (
            "prompt permission",
            "recover permission",
            "permission recovery",
            "recovery prompt",
            "approve permission",
            "approval prompt",
        )
        allowed_permission_grant_audit_diagnostics = (
            "permission grant audit response",
            "permission grant audit entry",
            "invalid permission grant audit entry",
        )
        allowed_promptability_diagnostics = (
            "effective grant",
            "grant diagnostic",
            "grant diagnostics",
        )

        def exact_prompt_symbol_is_present(source: str, symbol: str) -> bool:
            if symbol.startswith("/"):
                return (
                    re.search(
                        rf"{re.escape(symbol)}(?![A-Za-z0-9_-])",
                        source,
                    )
                    is not None
                )
            return (
                re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(symbol)}(?![A-Za-z0-9_])",
                    source,
                )
                is not None
            )

        def control_scan_source(source: str, relative_path: str) -> str:
            if relative_path == "host/FunctionToolGrantPanel.tsx":
                # ADR-159 admits revocation of a captured, exact Profile grant.
                # Only this selector-bound control is exempt from the legacy
                # generic permission-prompt/recovery presentation ban.
                for exact_control in (
                    "Revoke shared permission",
                    "Revoke ${roleLabel(requirement)} for all exact grant dependents",
                    "controller.revoke(requirement)",
                ):
                    source = source.replace(exact_control, "")
            if relative_path == "contracts/permissionGrantAudit.ts":
                for diagnostic in allowed_permission_grant_audit_diagnostics:
                    source = re.sub(
                        re.escape(diagnostic),
                        "",
                        source,
                        flags=re.IGNORECASE,
                    )
            if relative_path in ADR_010_PROMPTABILITY_WEB_SHELL_FILES:
                for diagnostic in allowed_promptability_diagnostics:
                    source = re.sub(
                        re.escape(diagnostic),
                        "",
                        source,
                        flags=re.IGNORECASE,
                    )
            if relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES:
                for identifier in ("PermissionRecovery", "permissionRecovery"):
                    source = re.sub(
                        rf"(?<![A-Za-z0-9_]){re.escape(identifier)}(?![A-Za-z0-9_])",
                        "",
                        source,
                    )
            if relative_path == ADR_149_MEMORY_MANAGER_VIEW:
                # ADR-149 deliberately presents a user-initiated retry of one
                # outcome-unknown logical forget. This is not permission-prompt
                # recovery; the separate invariant below fences its authority.
                for label in ADR_149_LOGICAL_FORGET_PRESENTATION:
                    source = re.sub(
                        re.escape(label),
                        "",
                        source,
                        flags=re.IGNORECASE,
                    )
            return source

        forbidden_control_patterns = (
            re.compile(
                r"(?<![A-Za-z0-9_.$])(?:window\s*\.\s*)?prompt\s*\([^)]*"
                r"\b(?:permission|grant|revoke|approval|approve|recover|recovery)\b",
                flags=re.IGNORECASE | re.DOTALL,
            ),
            re.compile(
                r"\b(?:grant|revoke|approve|recover|retry|replay)Permission\b",
                flags=re.IGNORECASE,
            ),
            re.compile(
                r"\bpermission"
                r"(?:Grant|Grants|Recovery|Recoveries|Approval|Approvals|Retry|Replay)\b",
                flags=re.IGNORECASE,
            ),
            re.compile(
                r"\bpermission-(?:grants?|recovery|approvals?)\s+"
                r"(?:grant|revoke|approve|recover|retry|replay)\b",
                flags=re.IGNORECASE,
            ),
            re.compile(
                r"<(?:button|input|select|textarea)\b[^>]*"
                r"\b(?:grant|revoke|approval|approve|recovery|recover|retry|replay)\b",
                flags=re.IGNORECASE | re.DOTALL,
            ),
            re.compile(
                r"<button\b[^>]*>[^<]*"
                r"\b(?:grant|revoke|approval|approve|recovery|recover|retry|replay)\b",
                flags=re.IGNORECASE | re.DOTALL,
            ),
            re.compile(
                r"<button\b[^>]*>(?:(?!</button>).)*?"
                r"\b(?:grant|revoke|approval|approve|recovery|recover|retry|replay)\b"
                r"(?:(?!</button>).)*?</button>",
                flags=re.IGNORECASE | re.DOTALL,
            ),
            re.compile(
                r"\b(?:aria-label|title)\s*=\s*(?:\{\s*)?[\"'][^\"']*"
                r"\b(?:grant|revoke|approval|approve|recovery|recover|retry|replay)\b",
                flags=re.IGNORECASE,
            ),
            re.compile(
                r"\bonClick\s*=\s*\{[^}]*"
                r"\b(?:grant|revoke|approval|approve|recovery|recover|retry|replay)\b",
                flags=re.IGNORECASE | re.DOTALL,
            ),
        )

        exact_offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in forbidden_exact_symbols
            if exact_prompt_symbol_is_present(source, symbol)
            if not (
                relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES
                and symbol in {"PermissionRecovery", "permissionRecovery"}
            )
            if not (
                relative_path == "bridge/permissionRecoveryClient.ts"
                and symbol
                in {
                    "/api/v1/permission-recovery",
                    "/api/v1/permission-recovery/system-gate",
                }
            )
        )
        control_offenders = tuple(
            f"{relative_path} references forbidden prompt/recovery control pattern"
            for relative_path, source in sorted(sources.items())
            if any(
                pattern.search(control_scan_source(source, relative_path))
                for pattern in forbidden_control_patterns
            )
        )
        diagnostic_promptability_offenders = tuple(
            f"{relative_path} references diagnostic {symbol}"
            for symbol in ("promptable", "promptability")
            for relative_path in shell_web_files_containing_case_insensitive(
                sources,
                symbol,
            )
            if relative_path not in ADR_010_PROMPTABILITY_WEB_SHELL_FILES
            if relative_path not in ADR_040_WEB_SHELL_RECOVERY_FILES
        )
        text_offenders = tuple(
            f"{relative_path} references {symbol}"
            for symbol in forbidden_text_symbols
            for relative_path in shell_web_files_containing_case_insensitive(
                sources,
                symbol,
            )
            if not (
                relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES
                and symbol == "permission recovery"
            )
        )
        recovery_surface_offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in (
                "/api/v1/permission-recovery",
                "/api/v1/permission-recovery/system-gate",
                "/api/v1/permission-prompts",
                "recover-system-gate",
                "recover_system_permission_gate_prompt",
                "PermissionRecovery",
            )
            if symbol in source
            if not (
                relative_path == "bridge/permissionRecoveryClient.ts"
                and symbol
                in {
                    "/api/v1/permission-recovery",
                    "/api/v1/permission-recovery/system-gate",
                }
            )
            if not (
                relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES and symbol == "PermissionRecovery"
            )
        )

        self.assertEqual(
            exact_offenders
            + control_offenders
            + diagnostic_promptability_offenders
            + text_offenders
            + recovery_surface_offenders,
            (),
        )

    def test_adr149_memory_module_has_only_host_mediated_forget_authority(
        self,
    ) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/memoryManager.ts",
        )
        module_source = shell_web_required_source(
            sources,
            "modules/memory/module.tsx",
        )
        view_source = shell_web_required_source(
            sources,
            ADR_149_MEMORY_MANAGER_VIEW,
        )
        bootstrap_source = shell_web_required_source(
            sources,
            "bootstrap/bundledSystemModules.ts",
        )

        facade_match = re.search(
            r"export interface MemoryManagerViewOperations\s*\{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(facade_match)
        facade_body = facade_match.group("body") if facade_match else ""
        facade_methods = tuple(
            re.findall(
                r"^\s{2}([A-Za-z][A-Za-z0-9]*)\(",
                facade_body,
                flags=re.MULTILINE,
            )
        )
        expected_facade_methods = frozenset(
            {
                "queryMemoryItems",
                "listUnresolvedForgetRequests",
                "requestForgetMemoryItem",
            }
        )
        self.assertEqual(len(facade_methods), 3)
        self.assertEqual(
            frozenset(facade_methods),
            expected_facade_methods,
        )
        self.assertEqual(
            frozenset(
                re.findall(
                    r"props\.operations\.([A-Za-z][A-Za-z0-9]*)\s*\(",
                    view_source,
                )
            ),
            expected_facade_methods,
        )

        presentation_source = module_source + view_source
        forbidden_module_authority = (
            "MemoryManagerOperations",
            "BundledSystemModuleHostActions",
            "HostDestructiveConfirmationRequest",
            "requestDestructiveConfirmation",
            "actionId",
            "crypto.randomUUID",
            "TrustedRouteClient",
            "fetch(",
            "postJson",
            "Authorization",
            "Idempotency-Key",
            "/api/",
            "PermissionPrompt",
            "PermissionRecovery",
            "recoverPermissionGate",
            "permissionPromptability",
            "WEB_SHELL_PERMISSION_RECOVERY_ROUTE",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_module_authority if symbol in presentation_source],
            [],
        )
        self.assertIsNone(
            re.search(
                r"(?<![A-Za-z0-9_])forgetMemoryItem\s*\(",
                presentation_source,
            )
        )
        self.assertIn("Reflect.ownKeys(operations)", module_source)
        self.assertIn("keys.length !== 3", module_source)
        for method_name in (
            "listUnresolvedForgetRequests",
            "queryMemoryItems",
            "requestForgetMemoryItem",
        ):
            self.assertIn(f'"{method_name}"', module_source)
        self.assertIn(
            "hostActions.requestDestructiveConfirmation",
            bootstrap_source,
        )
        self.assertIn("authority.forgetMemoryItem", bootstrap_source)

        for label in ADR_149_LOGICAL_FORGET_PRESENTATION:
            self.assertEqual(
                tuple(
                    relative_path
                    for relative_path, source in sorted(sources.items())
                    if label.casefold() in source.casefold()
                ),
                (ADR_149_MEMORY_MANAGER_VIEW,),
            )

    def test_bundled_brave_search_module_has_only_exact_credential_facade(
        self,
    ) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/braveSearchManager.ts",
        )
        descriptor_source = shell_web_required_source(
            sources,
            "modules/brave-search/descriptor.ts",
        )
        module_source = shell_web_required_source(
            sources,
            "modules/brave-search/module.tsx",
        )
        view_source = shell_web_required_source(
            sources,
            "modules/brave-search/view.tsx",
        )
        bootstrap_source = shell_web_required_source(
            sources,
            "bootstrap/bundledSystemModules.ts",
        )

        facade_match = re.search(
            r"export interface BraveSearchManagerViewOperations\s*\{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(facade_match)
        facade_body = facade_match.group("body") if facade_match else ""
        self.assertEqual(
            frozenset(
                re.findall(
                    r"^\s{2}([A-Za-z][A-Za-z0-9]*)\(",
                    facade_body,
                    flags=re.MULTILINE,
                )
            ),
            frozenset({"inspectConfiguration", "configureApiKey"}),
        )
        self.assertIn('trust: "bundled-trusted"', descriptor_source)
        self.assertIn('placement: "system.module"', descriptor_source)
        self.assertIn(
            'BRAVE_SEARCH_BACKEND_PLUGIN_ID = "ai.branespace.search.brave"',
            descriptor_source,
        )

        presentation_source = module_source + view_source
        forbidden_presentation_authority = (
            "DefaultConnectionCredentialOperations",
            "TrustedCommandOperations",
            "TrustedRouteClient",
            "fetch(",
            "Authorization",
            "Idempotency-Key",
            "/api/",
            "connectionTypeId",
            "requirementName",
            "secret_ref",
            "secretValue",
        )
        self.assertEqual(
            [
                symbol
                for symbol in forbidden_presentation_authority
                if symbol in presentation_source
            ],
            [],
        )
        self.assertIn("Reflect.ownKeys(operations)", module_source)
        self.assertIn("keys.length !== 2", module_source)
        self.assertIn(
            '"ai.branespace.search.brave.connection.account"',
            bootstrap_source,
        )
        self.assertIn('BRAVE_SEARCH_API_KEY_REQUIREMENT = "api_key"', bootstrap_source)
        self.assertIn("inspectDefaultConnectionCredential", bootstrap_source)
        self.assertIn("configureDefaultConnectionCredential", bootstrap_source)

    def test_web_shell_permission_promptability_display_allows_only_read_surface(
        self,
    ) -> None:
        sources = shell_web_source_map()
        promptability_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-promptability/system-gate",
        )
        promptability_reference_offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in ("promptability", "promptable")
            if symbol.casefold() in source.casefold()
            if relative_path not in ADR_010_PROMPTABILITY_WEB_SHELL_FILES
            if relative_path not in ADR_040_WEB_SHELL_RECOVERY_FILES
        )

        self.assertEqual(
            promptability_route_files,
            ("bridge/permissionPromptabilityClient.ts",),
        )
        self.assertEqual(promptability_reference_offenders, ())

        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        product_shell_source, developer_console_source = shell_root_source.split(
            "function DeveloperConsole", maxsplit=1
        )
        developer_console_source = developer_console_source.split(
            "export function shellApplicationForPath", maxsplit=1
        )[0]
        self.assertIn(
            'import { PermissionPromptabilityPanel } from "./PermissionPromptabilityPanel";',
            shell_root_source,
        )
        self.assertIn(
            "<PermissionPromptabilityPanel commands={props.commands} />",
            developer_console_source,
        )
        self.assertNotIn(
            "<PermissionPromptabilityPanel",
            product_shell_source,
        )
        shell_root_forbidden_exact_symbols = (
            "PermissionPrompt",
            "PermissionPrompts",
            "PermissionRecovery",
            "permissionPrompt",
            "permissionPrompts",
            "permissionRecovery",
            "promptPermission",
            "recoverPermission",
            "approvePermission",
        )
        shell_root_forbidden_substrings = (
            "/api/v1/permission-promptability/system-gate",
            "fetchPermissionPromptability",
            "fetchJson",
            "fetch(",
            "Authorization",
            "Idempotency-Key",
            "postJson",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Recover permission",
            "Recovery prompt",
            "Retry",
            "Replay",
            "retry",
            "replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "sourceRoot",
            "sourceRoots",
            "source-root",
            "source-roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        shell_root_forbidden_plain_words = (
            "grant",
            "revoke",
            "recovery",
            "retry",
            "replay",
        )
        self.assertEqual(
            [
                symbol
                for symbol in shell_root_forbidden_exact_symbols
                if re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(symbol)}(?![A-Za-z0-9_])",
                    shell_root_source,
                )
            ],
            [],
        )
        self.assertEqual(
            [symbol for symbol in shell_root_forbidden_substrings if symbol in shell_root_source],
            [],
        )
        self.assertEqual(
            [
                word
                for word in shell_root_forbidden_plain_words
                if re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])",
                    shell_root_source,
                    flags=re.IGNORECASE,
                )
            ],
            [],
        )

    def test_web_shell_permission_recovery_control_allows_only_fixed_surface(self) -> None:
        sources = shell_web_source_map()
        route_files = shell_web_files_containing(
            sources,
            WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
        )
        self.assertEqual(route_files, ("bridge/permissionRecoveryClient.ts",))

        allowed_files = ADR_040_WEB_SHELL_RECOVERY_FILES
        recovery_symbols = (
            "PermissionRecoveryResponse",
            "parsePermissionRecoveryResponse",
            "recoverPermissionGate",
        )
        offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in recovery_symbols
            if symbol in source
            if relative_path not in allowed_files
        )
        self.assertEqual(offenders, ())

        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        shell_root_forbidden_symbols = (
            WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
            "permissionRecovery",
            "PermissionRecovery",
            "recoverPermissionGate",
            "Authorization",
            "Idempotency-Key",
            "Content-Type",
            "body:",
            "prompt_id",
            "request_id",
            "retry",
            "replay",
        )
        self.assertEqual(
            [symbol for symbol in shell_root_forbidden_symbols if symbol in shell_root_source],
            [],
        )

    def test_web_shell_runtime_and_interaction_dependencies_are_bounded(self) -> None:
        package_config = shell_web_package_json()
        scripts = package_config.get("scripts")
        dependencies = package_config.get("dependencies")
        dev_dependencies = package_config.get("devDependencies")
        self.assertIsInstance(scripts, dict)
        self.assertIsInstance(dependencies, dict)
        self.assertIsInstance(dev_dependencies, dict)
        assert isinstance(scripts, dict)
        assert isinstance(dependencies, dict)
        assert isinstance(dev_dependencies, dict)

        self.assertEqual(
            scripts.get("test:interaction"),
            "vitest run --environment jsdom",
        )
        self.assertEqual(
            dependencies,
            {
                "dompurify": "3.4.14",
                "highlight.js": "11.12.0",
                "katex": "0.18.4",
                "marked": "18.0.10",
                "mermaid": "11.17.0",
                "pdfjs-dist": "6.2.108",
                "solid-js": "1.9.13",
                "three": "0.185.1",
            },
        )
        self.assertEqual(dev_dependencies.get("@types/three"), "0.185.3")
        self.assertIn("vitest", dev_dependencies)
        self.assertIn("jsdom", dev_dependencies)

        forbidden_runtime_dependencies = {
            "vitest",
            "jsdom",
            "happy-dom",
            "playwright",
            "@playwright/test",
            "cypress",
            "puppeteer",
            "selenium-webdriver",
            "@testing-library/dom",
            "@testing-library/jest-dom",
            "@testing-library/solid",
            "@testing-library/user-event",
            "react",
            "react-dom",
        }
        self.assertEqual(sorted(forbidden_runtime_dependencies & set(dependencies)), [])

        forbidden_dev_dependencies = {
            "happy-dom",
            "playwright",
            "@playwright/test",
            "cypress",
            "puppeteer",
            "selenium-webdriver",
            "@testing-library/dom",
            "@testing-library/jest-dom",
            "@testing-library/solid",
            "@testing-library/user-event",
            "react",
            "react-dom",
        }
        self.assertEqual(sorted(forbidden_dev_dependencies & set(dev_dependencies)), [])

    def test_web_shell_permission_promptability_interaction_test_is_fixed_scope(
        self,
    ) -> None:
        sources = shell_web_source_map(include_tests=True)
        test_source_paths = {
            relative_path
            for relative_path in sources
            if shell_web_is_test_source(SHELL_WEB_SRC_ROOT / relative_path)
        }
        self.assertIn(ADR_040_INTERACTION_TEST, test_source_paths)
        test_source = shell_web_required_source(sources, ADR_040_INTERACTION_TEST)

        required_snippets = (
            'import { render } from "solid-js/web";',
            'from "vitest"',
            'import type { TrustedCommandOperations } from "../bridge/trustedShellSession";',
            "<PermissionPromptabilityPanel",
            "commands={commands}",
            "commands={undefined}",
            '"not_promptable"',
            '"promptable"',
            "queryRecoveryAction",
            "recoverGate",
            "fetchPromptability",
            "toHaveBeenCalledTimes(1)",
            "toHaveBeenCalledWith()",
            "expect(fetchPromptability).toHaveBeenCalledTimes(2)",
        )
        self.assertEqual(
            [snippet for snippet in required_snippets if snippet not in test_source],
            [],
        )

        forbidden_symbols = (
            "/api/v1/",
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "body:",
            "query:",
            "URLSearchParams",
            "prompt_id",
            "promptId",
            "request_id",
            "requestId",
            "provider_id",
            "providerId",
            "payload",
            "risk_class",
            "riskClass",
            "actor_id",
            "actorId",
            "source_root",
            "sourceRoot",
            "plugin_source_root",
            "pluginSourceRoot",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
            "/api/v1/capability-invocations",
            "Retry",
            "Replay",
            "grantPermission",
            "revokePermission",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in test_source],
            [],
        )

    def test_web_shell_permission_promptability_panel_has_only_fixed_recovery_control(
        self,
    ) -> None:
        sources = shell_web_source_map()
        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        panel_source = shell_web_required_source(
            sources,
            "host/PermissionPromptabilityPanel.tsx",
        )
        style_source = shell_web_required_source(sources, "styles/diagnostics.css")
        product_shell_source, developer_console_source = shell_root_source.split(
            "function DeveloperConsole", maxsplit=1
        )
        developer_console_source = developer_console_source.split(
            "export function shellApplicationForPath", maxsplit=1
        )[0]

        self.assertIn(
            'import { PermissionPromptabilityPanel } from "./PermissionPromptabilityPanel";',
            shell_root_source,
        )
        self.assertIn(
            "<PermissionPromptabilityPanel commands={props.commands} />",
            developer_console_source,
        )
        self.assertNotIn(
            "<PermissionPromptabilityPanel",
            product_shell_source,
        )
        self.assertIn("fetchPermissionPromptability", panel_source)
        self.assertIn("props.commands", panel_source)
        self.assertIn("Permission promptability", panel_source)
        self.assertIn("Refresh", panel_source)
        self.assertIn(
            'import type { TrustedCommandOperations } from "../bridge/trustedShellSession";',
            panel_source,
        )
        self.assertIn(
            'import type { PermissionRecoveryResponse } from "../contracts/permissionRecovery";',
            panel_source,
        )
        recovery_available_match = re.search(
            r"const recoveryAvailable = createMemo\(\s*\(\) =>(?P<body>.*?)\n\s*\);",
            panel_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(recovery_available_match)
        assert recovery_available_match is not None
        recovery_available_source = recovery_available_match.group("body")
        recovery_available_snippets = (
            "authorityAvailable()",
            "error() === undefined",
            'snapshot()?.promptability === "promptable"',
            "!loading()",
            "!recoveryLoading()",
        )
        self.assertEqual(
            [
                snippet
                for snippet in recovery_available_snippets
                if snippet not in recovery_available_source
            ],
            [],
        )
        self.assertIn("<Show when={recoveryAvailable()}>", panel_source)
        self.assertIn("disabled={!recoveryAvailable()}", panel_source)
        self.assertIn("void recoverPromptableGate();", panel_source)
        recover_gate_match = re.search(
            r"async function recoverPromptableGate\(\) \{(?P<body>.*?)\n\}",
            panel_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(recover_gate_match)
        assert recover_gate_match is not None
        recover_gate_source = recover_gate_match.group("body")
        recover_gate_snippets = (
            "const commands = props.commands",
            "commands.recoverPermissionGate()",
            "await refreshPromptability();",
        )
        self.assertEqual(
            [snippet for snippet in recover_gate_snippets if snippet not in recover_gate_source],
            [],
        )
        self.assertIn("Enable system gate", panel_source)
        if "permission-promptability-panel" in panel_source:
            self.assertIn("permission-promptability-panel", style_source)

        combined_promptability_sources = "\n".join(
            (
                shell_root_source,
                panel_source,
                style_source,
            )
        )
        forbidden_symbols = (
            "<form",
            "<input",
            "<textarea",
            "<select",
            "contenteditable",
            "postJson",
            "Idempotency-Key",
            "Content-Type",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Approve",
            "Retry",
            "Replay",
            "/api/v1/permission-recovery/system-gate",
            "/api/v1/capability-invocations",
            "Provider selector",
            "payload editor",
            "Command history",
            "plugin_source_root",
            "source_root",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in combined_promptability_sources],
            [],
        )

        self.assertNotIn("Authorization", panel_source)
        self.assertNotIn("Authorization", shell_root_source)
        self.assertNotIn("recoverPermissionGate", shell_root_source)
        self.assertNotIn("PermissionRecoveryResponse", shell_root_source)
