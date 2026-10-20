from __future__ import annotations

import re
import unittest
from collections.abc import Mapping

from tests.support.architecture.web_shell import (
    shell_web_required_source,
    shell_web_source_map,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_web_shell_permission_audit_contract_is_bounded(self) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/governance/permissions/permissionGrantAudit.ts",
        )
        response_interface_match = re.search(
            r"export interface PermissionGrantAuditResponse \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )
        entry_interface_match = re.search(
            r"export interface PermissionGrantAuditEntry \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )
        invalid_entry_interface_match = re.search(
            r"export interface InvalidPermissionGrantAuditEntry \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )

        self.assertIsNotNone(response_interface_match)
        self.assertIsNotNone(entry_interface_match)
        self.assertIsNotNone(invalid_entry_interface_match)
        assert response_interface_match is not None
        assert entry_interface_match is not None
        assert invalid_entry_interface_match is not None

        def fields(body: str) -> dict[str, str]:
            return {
                match.group("name"): match.group("type").strip()
                for match in re.finditer(
                    r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^;]+);",
                    body,
                    flags=re.MULTILINE,
                )
            }

        def function_source(function_name: str, next_function_name: str) -> str:
            export_marker = f"export function {function_name}("
            function_marker = f"function {function_name}("
            if export_marker in contract_source:
                start = contract_source.index(export_marker)
            else:
                start = contract_source.index(function_marker)
            end = contract_source.index(f"\n}}\n\nfunction {next_function_name}", start) + 3
            return contract_source[start:end]

        def assert_snippets(source: str, snippets: Mapping[str, str]) -> None:
            for field_name, snippet in snippets.items():
                with self.subTest(field_name=field_name):
                    self.assertIn(snippet, source)

        self.assertEqual(
            fields(response_interface_match.group("body")),
            {
                "appHome": "string",
                "databaseError": "string | null",
                "afterSequence": "number",
                "limit": "number",
                "callerPluginId": "string | null",
                "capabilityName": "string | null",
                "returnedCount": "number",
                "invalidEntryCount": "number",
                "entries": "PermissionGrantAuditEntry[]",
                "invalidEntries": "InvalidPermissionGrantAuditEntry[]",
            },
        )
        self.assertEqual(
            fields(entry_interface_match.group("body")),
            {
                "sequence": "number",
                "eventId": "string",
                "actorId": "string | null",
                "source": "string",
                "createdAt": "string",
                "action": "string",
                "callerPluginId": "string",
                "capabilityName": "string",
                "riskClass": "string",
            },
        )
        self.assertEqual(
            fields(invalid_entry_interface_match.group("body")),
            {
                "sequence": "number",
                "eventId": "string",
                "createdAt": "string",
                "eventType": "string",
                "error": "string",
            },
        )
        self.assertIn("export function parsePermissionGrantAuditResponse(", contract_source)
        response_parser_source = function_source(
            "parsePermissionGrantAuditResponse",
            "parsePermissionGrantAuditEntry",
        )
        entry_parser_source = function_source(
            "parsePermissionGrantAuditEntry",
            "parseInvalidPermissionGrantAuditEntry",
        )
        invalid_entry_parser_source = function_source(
            "parseInvalidPermissionGrantAuditEntry",
            "requireRecord",
        )
        assert_snippets(
            response_parser_source,
            {
                "appHome": "appHome: requireString(record.app_home,",
                "databaseError": "databaseError: requireNullableString(record.database_error,",
                "afterSequence": "afterSequence: requireNumber(record.after_sequence,",
                "limit": "limit: requireNumber(record.limit,",
                "callerPluginId": "callerPluginId: requireNullableString(\n      record.caller_plugin_id,",
                "capabilityName": "capabilityName: requireNullableString(\n      record.capability_name,",
                "returnedCount": "returnedCount: requireNumber(record.returned_count,",
                "invalidEntryCount": (
                    "invalidEntryCount: requireNumber(\n      record.invalid_entry_count,"
                ),
                "entries": "entries: requireArray(record.entries,",
                "invalidEntries": "invalidEntries: requireArray(record.invalid_entries,",
            },
        )
        assert_snippets(
            entry_parser_source,
            {
                "sequence": "sequence: requireNumber(record.sequence,",
                "eventId": "eventId: requireString(record.event_id,",
                "actorId": "actorId: requireNullableString(record.actor_id,",
                "source": "source: requireString(record.source,",
                "createdAt": "createdAt: requireString(record.created_at,",
                "action": "action: requireString(record.action,",
                "callerPluginId": "callerPluginId: requireString(\n      record.caller_plugin_id,",
                "capabilityName": "capabilityName: requireString(\n      record.capability_name,",
                "riskClass": "riskClass: requireString(record.risk_class,",
            },
        )
        assert_snippets(
            invalid_entry_parser_source,
            {
                "sequence": "sequence: requireNumber(record.sequence,",
                "eventId": "eventId: requireString(record.event_id,",
                "createdAt": "createdAt: requireString(record.created_at,",
                "eventType": "eventType: requireString(record.event_type,",
                "error": "error: requireString(record.error,",
            },
        )
        self.assertNotIn("value === null || value === undefined", contract_source)
        self.assertRegex(
            contract_source,
            r"if\s*\(\s*value\s*===\s*null\s*\)\s*\{\s*return null;\s*\}",
        )
        forbidden_symbols = (
            "raw_payload",
            "payload_json",
            "headers",
            "Authorization",
            "Idempotency-Key",
            "request_envelope",
            "response_envelope",
            "handler",
            "module",
            "source_root",
            "plugin_source_root",
            "Traceback",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in contract_source]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_recovery_contract_is_bounded(self) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/governance/permissions/permissionRecovery.ts",
        )
        response_interface_match = re.search(
            r"export interface PermissionRecoveryResponse \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(response_interface_match)
        assert response_interface_match is not None

        fields = {
            match.group("name"): match.group("type").strip()
            for match in re.finditer(
                r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^;]+);",
                response_interface_match.group("body"),
                flags=re.MULTILINE,
            )
        }
        self.assertEqual(
            fields,
            {
                "recoveryState": "string",
                "recoveryReason": "string",
                "callerPluginId": "string",
                "capabilityName": "string",
                "selectedProviderId": "string | null",
                "selectedRiskClass": "string | null",
                "promptability": "string",
                "promptabilityReason": "string",
                "effectiveGrantStateBefore": "string",
                "grantStatus": "string | null",
                "grantedBy": "string | null",
                "grantedAt": "string | null",
                "alreadyGranted": "boolean",
                "reactivated": "boolean",
            },
        )
        self.assertIn("export function parsePermissionRecoveryResponse(", contract_source)
        export_marker = "export function parsePermissionRecoveryResponse("
        function_marker = "function parsePermissionRecoveryResponse("
        if export_marker in contract_source:
            parser_start = contract_source.index(export_marker)
        else:
            parser_start = contract_source.index(function_marker)
        parser_end_match = re.search(
            r"\n\}\n\n(?:export\s+)?function ",
            contract_source[parser_start:],
        )
        self.assertIsNotNone(parser_end_match)
        assert parser_end_match is not None
        parser_source = contract_source[parser_start : parser_start + parser_end_match.start() + 3]
        parser_snippets = {
            "recoveryState": "recoveryState: requireString(record.recovery_state,",
            "recoveryReason": "recoveryReason: requireString(record.recovery_reason,",
            "callerPluginId": "callerPluginId: requireString(\n      record.caller_plugin_id,",
            "capabilityName": "capabilityName: requireString(\n      record.capability_name,",
            "selectedProviderId": (
                "selectedProviderId: requireNullableString(\n      record.selected_provider_id,"
            ),
            "selectedRiskClass": (
                "selectedRiskClass: requireNullableString(\n      record.selected_risk_class,"
            ),
            "promptability": "promptability: requireString(record.promptability,",
            "promptabilityReason": (
                "promptabilityReason: requireString(\n      record.promptability_reason,"
            ),
            "effectiveGrantStateBefore": (
                "effectiveGrantStateBefore: requireString(\n"
                "      record.effective_grant_state_before,"
            ),
            "grantStatus": "grantStatus: requireNullableString(record.grant_status,",
            "grantedBy": "grantedBy: requireNullableString(record.granted_by,",
            "grantedAt": "grantedAt: requireNullableString(record.granted_at,",
            "alreadyGranted": "alreadyGranted: requireBoolean(record.already_granted,",
            "reactivated": "reactivated: requireBoolean(record.reactivated,",
        }
        for field_name, snippet in parser_snippets.items():
            with self.subTest(field_name=field_name):
                self.assertIn(snippet, parser_source)
        forbidden_symbols = (
            "appHome",
            "app_home",
            "commandName",
            "command_name",
            "commandOrigin",
            "command_origin",
            "headers",
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "promptId",
            "prompt_id",
            "requestId",
            "request_id",
            "sourceRoot",
            "source_root",
            "pluginSourceRoot",
            "plugin_source_root",
            "raw",
            "Traceback",
            "traceback",
            "secret",
            "token",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in contract_source],
            [],
        )
        payload_guard_source = contract_source.replace(
            "parsePermissionRecoveryResponse(\n  payload: unknown,\n)",
            "parsePermissionRecoveryResponse(\n  __allowed_parser_parameter__: unknown,\n)",
            1,
        ).replace(
            "requireRecord(payload, ",
            "requireRecord(__allowed_parser_parameter__, ",
            1,
        )
        payload_symbols = re.findall(
            r"\b[A-Za-z0-9_]*[Pp]ayload[A-Za-z0-9_]*\b",
            payload_guard_source,
        )
        self.assertEqual(payload_symbols, [])

    def test_web_shell_permission_promptability_contract_is_bounded(self) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/governance/permissions/permissionPromptability.ts",
        )
        response_interface_match = re.search(
            r"export interface PermissionPromptabilityResponse \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )

        self.assertIsNotNone(response_interface_match)
        assert response_interface_match is not None

        def fields(body: str) -> dict[str, str]:
            return {
                match.group("name"): match.group("type").strip()
                for match in re.finditer(
                    r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^;]+);",
                    body,
                    flags=re.MULTILINE,
                )
            }

        def function_source(function_name: str, next_function_name: str) -> str:
            export_marker = f"export function {function_name}("
            function_marker = f"function {function_name}("
            if export_marker in contract_source:
                start = contract_source.index(export_marker)
            else:
                start = contract_source.index(function_marker)
            end = contract_source.index(f"\n}}\n\nfunction {next_function_name}", start) + 3
            return contract_source[start:end]

        def assert_snippets(source: str, snippets: Mapping[str, str]) -> None:
            for field_name, snippet in snippets.items():
                with self.subTest(field_name=field_name):
                    self.assertIn(snippet, source)

        self.assertEqual(
            fields(response_interface_match.group("body")),
            {
                "appHome": "string | null",
                "sourceSurface": "string",
                "diagnosticSource": "string",
                "callerPluginId": "string",
                "capabilityName": "string",
                "requestedProviderId": "string | null",
                "selectedProviderId": "string | null",
                "selectedProviderPluginId": "string | null",
                "selectedCapabilityName": "string | null",
                "selectedRiskClass": "string | null",
                "preflightState": "string",
                "preflightReason": "string",
                "admissionState": "string | null",
                "admissionReason": "string | null",
                "permissionAllowed": "boolean | null",
                "permissionReason": "string | null",
                "callerActive": "boolean",
                "callerDeclaresCapability": "boolean",
                "handlerReady": "boolean | null",
                "effectiveGrantState": "string",
                "promptability": "string",
                "promptabilityReason": "string",
                "missingSubjectFacts": "string[]",
                "databaseError": "string | null",
                "grantReadError": "string | null",
                "runtimeLifecycleError": "string | null",
                "runtimeActivationError": "string | null",
                "runtimeFailedImportCount": "number",
                "runtimeFailedEntrypointCount": "number",
                "runtimeFailedProviderValidationCount": "number",
                "sourceErrorCount": "number",
                "sourceConflictCount": "number",
            },
        )
        self.assertIn(
            "export function parsePermissionPromptabilityResponse(",
            contract_source,
        )
        response_parser_source = function_source(
            "parsePermissionPromptabilityResponse",
            "requireRecord",
        )
        assert_snippets(
            response_parser_source,
            {
                "appHome": "appHome: requireNullableString(record.app_home,",
                "sourceSurface": "sourceSurface: requireString(record.source_surface,",
                "diagnosticSource": ("diagnosticSource: requireString(record.diagnostic_source,"),
                "callerPluginId": "callerPluginId: requireString(\n      record.caller_plugin_id,",
                "capabilityName": "capabilityName: requireString(\n      record.capability_name,",
                "requestedProviderId": (
                    "requestedProviderId: requireNullableString(\n"
                    "      record.requested_provider_id,"
                ),
                "selectedProviderId": (
                    "selectedProviderId: requireNullableString(\n      record.selected_provider_id,"
                ),
                "selectedProviderPluginId": (
                    "selectedProviderPluginId: requireNullableString(\n"
                    "      record.selected_provider_plugin_id,"
                ),
                "selectedCapabilityName": (
                    "selectedCapabilityName: requireNullableString(\n"
                    "      record.selected_capability_name,"
                ),
                "selectedRiskClass": (
                    "selectedRiskClass: requireNullableString(\n      record.selected_risk_class,"
                ),
                "preflightState": "preflightState: requireString(record.preflight_state,",
                "preflightReason": "preflightReason: requireString(record.preflight_reason,",
                "admissionState": ("admissionState: requireNullableString(record.admission_state,"),
                "admissionReason": (
                    "admissionReason: requireNullableString(record.admission_reason,"
                ),
                "permissionAllowed": (
                    "permissionAllowed: requireNullableBoolean(\n      record.permission_allowed,"
                ),
                "permissionReason": (
                    "permissionReason: requireNullableString(record.permission_reason,"
                ),
                "callerActive": "callerActive: requireBoolean(record.caller_active,",
                "callerDeclaresCapability": (
                    "callerDeclaresCapability: requireBoolean(\n"
                    "      record.caller_declares_capability,"
                ),
                "handlerReady": "handlerReady: requireNullableBoolean(record.handler_ready,",
                "effectiveGrantState": (
                    "effectiveGrantState: requireString(\n      record.effective_grant_state,"
                ),
                "promptability": "promptability: requireString(record.promptability,",
                "promptabilityReason": (
                    "promptabilityReason: requireString(record.promptability_reason,"
                ),
                "missingSubjectFacts": (
                    "missingSubjectFacts: requireArray(\n      record.missing_subject_facts,"
                ),
                "databaseError": "databaseError: requireNullableString(record.database_error,",
                "grantReadError": (
                    "grantReadError: requireNullableString(record.grant_read_error,"
                ),
                "runtimeLifecycleError": (
                    "runtimeLifecycleError: requireNullableString(\n"
                    "      record.runtime_lifecycle_error,"
                ),
                "runtimeActivationError": (
                    "runtimeActivationError: requireNullableString(\n"
                    "      record.runtime_activation_error,"
                ),
                "runtimeFailedImportCount": (
                    "runtimeFailedImportCount: requireNumber(\n"
                    "      record.runtime_failed_import_count,"
                ),
                "runtimeFailedEntrypointCount": (
                    "runtimeFailedEntrypointCount: requireNumber(\n"
                    "      record.runtime_failed_entrypoint_count,"
                ),
                "runtimeFailedProviderValidationCount": (
                    "runtimeFailedProviderValidationCount: requireNumber(\n"
                    "      record.runtime_failed_provider_validation_count,"
                ),
                "sourceErrorCount": "sourceErrorCount: requireNumber(record.source_error_count,",
                "sourceConflictCount": (
                    "sourceConflictCount: requireNumber(record.source_conflict_count,"
                ),
            },
        )
        self.assertIn(
            ').map((fact) => requireString(fact, "missing_subject_facts"))',
            response_parser_source,
        )
        self.assertNotIn("value === null || value === undefined", contract_source)
        self.assertNotIn("value == null", contract_source)
        self.assertNotIn("value === undefined", contract_source)
        self.assertNotIn('typeof value === "undefined"', contract_source)
        self.assertNotIn("typeof value === 'undefined'", contract_source)
        self.assertRegex(
            contract_source,
            r"if\s*\(\s*value\s*===\s*null\s*\)\s*\{\s*return null;\s*\}",
        )
        forbidden_symbols = (
            "raw_payload",
            "payload_json",
            "headers",
            "Authorization",
            "Idempotency-Key",
            "request_envelope",
            "response_envelope",
            "handler_name",
            "module_name",
            "source_root",
            "plugin_source_root",
            "Traceback",
            "traceback",
            "secret",
            "token",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in contract_source]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_decision_contract_is_bounded(self) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/governance/permissions/permissionDecision.ts",
        )
        response_interface_match = re.search(
            r"export interface PermissionDecisionResponse \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )

        self.assertIsNotNone(response_interface_match)
        assert response_interface_match is not None

        def fields(body: str) -> dict[str, str]:
            return {
                match.group("name"): match.group("type").strip()
                for match in re.finditer(
                    r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^;]+);",
                    body,
                    flags=re.MULTILINE,
                )
            }

        def function_source(function_name: str, next_function_name: str) -> str:
            export_marker = f"export function {function_name}("
            function_marker = f"function {function_name}("
            if export_marker in contract_source:
                start = contract_source.index(export_marker)
            else:
                start = contract_source.index(function_marker)
            end = contract_source.index(f"\n}}\n\nfunction {next_function_name}", start) + 3
            return contract_source[start:end]

        def assert_snippets(source: str, snippets: Mapping[str, str]) -> None:
            for field_name, snippet in snippets.items():
                with self.subTest(field_name=field_name):
                    self.assertIn(snippet, source)

        self.assertEqual(
            fields(response_interface_match.group("body")),
            {
                "appHome": "string",
                "databaseError": "string | null",
                "runtimeLifecycleError": "string | null",
                "runtimeActivationError": "string | null",
                "runtimeFailedImportCount": "number",
                "runtimeFailedEntrypointCount": "number",
                "runtimeFailedProviderValidationCount": "number",
                "sourceErrorCount": "number",
                "sourceConflictCount": "number",
                "callerPluginId": "string",
                "capabilityName": "string",
                "decisionAvailable": "boolean",
                "allowed": "boolean | null",
                "reason": "string | null",
                "providerStatus": "string",
                "providerCount": "number",
                "providerId": "string | null",
                "providerPluginId": "string | null",
                "riskClass": "string | null",
                "callerActive": "boolean",
                "callerDeclaresCapability": "boolean",
            },
        )
        self.assertIn("export function parsePermissionDecisionResponse(", contract_source)
        response_parser_source = function_source(
            "parsePermissionDecisionResponse",
            "requireRecord",
        )
        assert_snippets(
            response_parser_source,
            {
                "appHome": "appHome: requireString(record.app_home,",
                "databaseError": "databaseError: requireNullableString(record.database_error,",
                "runtimeLifecycleError": (
                    "runtimeLifecycleError: requireNullableString(\n"
                    "      record.runtime_lifecycle_error,"
                ),
                "runtimeActivationError": (
                    "runtimeActivationError: requireNullableString(\n"
                    "      record.runtime_activation_error,"
                ),
                "runtimeFailedImportCount": (
                    "runtimeFailedImportCount: requireNumber(\n"
                    "      record.runtime_failed_import_count,"
                ),
                "runtimeFailedEntrypointCount": (
                    "runtimeFailedEntrypointCount: requireNumber(\n"
                    "      record.runtime_failed_entrypoint_count,"
                ),
                "runtimeFailedProviderValidationCount": (
                    "runtimeFailedProviderValidationCount: requireNumber(\n"
                    "      record.runtime_failed_provider_validation_count,"
                ),
                "sourceErrorCount": "sourceErrorCount: requireNumber(record.source_error_count,",
                "sourceConflictCount": (
                    "sourceConflictCount: requireNumber(record.source_conflict_count,"
                ),
                "callerPluginId": "callerPluginId: requireString(\n      record.caller_plugin_id,",
                "capabilityName": "capabilityName: requireString(\n      record.capability_name,",
                "decisionAvailable": (
                    "decisionAvailable: requireBoolean(record.decision_available,"
                ),
                "allowed": "allowed: requireNullableBoolean(record.allowed,",
                "reason": "reason: requireNullableString(record.reason,",
                "providerStatus": "providerStatus: requireString(record.provider_status,",
                "providerCount": "providerCount: requireNumber(record.provider_count,",
                "providerId": "providerId: requireNullableString(record.provider_id,",
                "providerPluginId": (
                    "providerPluginId: requireNullableString(record.provider_plugin_id,"
                ),
                "riskClass": "riskClass: requireNullableString(record.risk_class,",
                "callerActive": "callerActive: requireBoolean(record.caller_active,",
                "callerDeclaresCapability": (
                    "callerDeclaresCapability: requireBoolean(\n"
                    "      record.caller_declares_capability,"
                ),
            },
        )
        self.assertNotIn("value === null || value === undefined", contract_source)
        self.assertNotIn("value == null", contract_source)
        self.assertNotIn("value === undefined", contract_source)
        self.assertNotIn('typeof value === "undefined"', contract_source)
        self.assertNotIn("typeof value === 'undefined'", contract_source)
        self.assertRegex(
            contract_source,
            r"if\s*\(\s*value\s*===\s*null\s*\)\s*\{\s*return null;\s*\}",
        )
        forbidden_symbols = (
            "raw_payload",
            "payload_json",
            "headers",
            "Authorization",
            "Idempotency-Key",
            "request_envelope",
            "response_envelope",
            "handler",
            "module",
            "source_root",
            "plugin_source_root",
            "Traceback",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in contract_source]

        self.assertEqual(offenders, [])
