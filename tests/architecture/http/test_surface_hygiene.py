from __future__ import annotations

import ast
import unittest

from tests.support.architecture.http_policy import (
    nonliteral_registered_route_method_lines,
    nonliteral_registered_route_path_lines,
)
from tests.support.architecture.http_routes import (
    MUTATING_HTTP_METHODS,
    lower_level_router_route_lines,
    nonstandard_route_receiver_lines,
    registered_http_route_path_methods,
    route_call_path,
    router_call_methods,
    source_http_router_names,
)
from tests.support.architecture.import_references import (
    imported_module_names,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import (
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    http_contract_source_paths,
    http_route_source_paths,
    python_source_files,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_http_contracts_are_framework_and_adapter_neutral(self) -> None:
        forbidden_prefixes = (
            "branespace.app",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.plugins",
            "fastapi",
            "starlette",
            "uvicorn",
            "pydantic",
            "plugins",
        )
        offenders = []
        for path in http_contract_source_paths():
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_http_surface_allows_only_explicit_mutating_routes(self) -> None:
        allowed_routes = {
            (
                "features/operational/routes.py",
                "/operational-status/reporting-gap/acknowledge",
                "post",
            ): 1,
            ("features/extensions/update_setup/routes.py", "/permissions/review", "post"): 1,
            ("features/extensions/update_setup/routes.py", "/permissions/authorize", "post"): 1,
            ("features/governance/computer_delegation_policy/routes.py", "", "put"): 1,
            ("features/agents/response_construction_selection/routes.py", "", "put"): 1,
            ("features/feedback/routes.py", "/inspect", "post"): 1,
            ("features/feedback/routes.py", "/assessments", "post"): 1,
            ("features/memory/routes.py", "/preview", "post"): 1,
            ("features/extensions/plugin_management/skills_routes.py", "", "post"): 1,
            (
                "features/operational/routes.py",
                "/operational-failures/{failure_id}/actions",
                "post",
            ): 1,
            (
                "features/artifacts/routes.py",
                "/artifact-imports",
                "post",
            ): 1,
            (
                "features/models/account_catalog_routes.py",
                "/{provider_id}/query",
                "post",
            ): 1,
            (
                "features/agents/agent_run_composition_presets/routes.py",
                "",
                "post",
            ): 1,
            (
                "features/agents/agent_run_composition_presets/routes.py",
                "/{preset_id}",
                "put",
            ): 1,
            (
                "features/agents/agent_run_composition_presets/routes.py",
                "/{preset_id}",
                "delete",
            ): 1,
            (
                "features/agents/agent_run_composition_presets/routes.py",
                "/{preset_id}/reasoning-effort/{family}",
                "put",
            ): 1,
            (
                "features/agents/agent_run_composition_presets/routes.py",
                "/default",
                "put",
            ): 1,
            (
                "features/agents/agent_run_composition_presets/routes.py",
                "/default",
                "delete",
            ): 1,
            (
                "features/agents/sequential_presets/routes.py",
                "",
                "post",
            ): 1,
            (
                "features/agents/sequential_presets/routes.py",
                "/{preset_id}",
                "put",
            ): 1,
            (
                "features/agents/sequential_presets/routes.py",
                "/{preset_id}",
                "delete",
            ): 1,
            (
                "features/agents/sequential_presets/routes.py",
                "/default",
                "put",
            ): 1,
            (
                "features/agents/sequential_presets/routes.py",
                "/default",
                "delete",
            ): 1,
            (
                "features/model_embedding_target_presets/routes.py",
                "",
                "post",
            ): 1,
            (
                "features/model_embedding_target_presets/routes.py",
                "/{preset_id}",
                "put",
            ): 1,
            (
                "features/model_embedding_target_presets/routes.py",
                "/{preset_id}",
                "delete",
            ): 1,
            (
                "features/model_embedding_target_presets/routes.py",
                "/default",
                "put",
            ): 1,
            (
                "features/model_embedding_target_presets/routes.py",
                "/default",
                "delete",
            ): 1,
            (
                "features/agents/agent_runs/model_profiles/model_only_routes.py",
                "/agent-runs",
                "post",
            ): 1,
            (
                "features/agents/agent_runs/model_profiles/memory_aware_routes.py",
                "/memory-aware",
                "post",
            ): 1,
            (
                "features/agents/agent_runs/sequential/routes.py",
                "/sequential/challenges",
                "post",
            ): 1,
            (
                "features/agents/agent_runs/sequential/routes.py",
                "/sequential/challenges/{challenge_id}/approval-decisions",
                "post",
            ): 1,
            (
                "features/agents/agent_runs/sequential/routes.py",
                "/sequential",
                "post",
            ): 1,
            (
                "features/agents/agent_runs/sequential/routes.py",
                "/sequential/challenges/{challenge_id}/computer-operation-approvals/"
                "{approval_id}/decisions",
                "post",
            ): 1,
            (
                "features/agents/agent_runs/sequential/routes.py",
                "/sequential/{job_id}/cancellations",
                "post",
            ): 1,
            ("features/governance/capabilities/routes.py", "/capability-invocations", "post"): 1,
            ("features/governance/connections/routes.py", "/connections", "post"): 1,
            (
                "features/governance/connections/routes.py",
                "/connections/{connection_id}",
                "delete",
            ): 1,
            (
                "features/governance/connections/routes.py",
                "/connections/{connection_id}",
                "put",
            ): 1,
            (
                "features/governance/connections/routes.py",
                "/connections/{connection_id}/disable",
                "post",
            ): 1,
            (
                "features/governance/connections/routes.py",
                "/connection-defaults/global",
                "put",
            ): 1,
            (
                "features/computer_executions/routes.py",
                "/api/v1/computer-execution-challenges",
                "post",
            ): 1,
            (
                "features/computer_executions/routes.py",
                "/api/v1/computer-executions",
                "post",
            ): 1,
            ("features/memory/routes.py", "", "post"): 1,
            (
                "features/memory/routes.py",
                "/{job_id}/cancel",
                "post",
            ): 1,
            (
                "features/memory/manager_routes.py",
                "/query",
                "post",
            ): 1,
            (
                "features/memory/manager_routes.py",
                "/forget",
                "post",
            ): 1,
            ("features/extensions/plugin_management/routes.py", "/{plugin_id}", "put"): 1,
            (
                "features/extensions/plugin_management/routes.py",
                "/plugins/record-preparation/status",
                "post",
            ): 1,
            (
                "features/extensions/plugin_management/routes.py",
                "/plugins/record-preparation/claim",
                "post",
            ): 1,
            (
                "features/extensions/plugin_management/routes.py",
                "/plugins/{plugin_id}/install",
                "post",
            ): 1,
            (
                "features/extensions/plugin_management/routes.py",
                "/plugins/{plugin_id}/enable",
                "post",
            ): 1,
            (
                "features/extensions/plugin_management/routes.py",
                "/plugins/{plugin_id}/disable",
                "post",
            ): 1,
            (
                "features/extensions/plugin_management/routes.py",
                "/plugins/{plugin_id}/uninstall",
                "post",
            ): 1,
            (
                "features/extensions/plugin_management/routes.py",
                "/plugins/{plugin_id}/activate",
                "post",
            ): 1,
            (
                "features/extensions/plugin_registry_sources/routes.py",
                "/probe",
                "post",
            ): 1,
            (
                "features/extensions/plugin_registry_sources/routes.py",
                "",
                "post",
            ): 1,
            (
                "features/extensions/plugin_registry_sources/routes.py",
                "/{source_id}",
                "put",
            ): 1,
            (
                "features/extensions/plugin_registry_sources/routes.py",
                "/{source_id}",
                "delete",
            ): 1,
            (
                "features/agents/agent_runs/model_profiles/model_only_routes.py",
                "/agent-runs/model-authority",
                "put",
            ): 1,
            (
                "features/agents/agent_runs/model_profiles/model_only_routes.py",
                "/agent-runs/model-authority",
                "delete",
            ): 1,
            ("features/agents/agent_sessions/routes.py", "", "post"): 1,
            (
                "features/agents/agent_sessions/routes.py",
                "/{session_id}",
                "patch",
            ): 1,
            (
                "features/agents/agent_sessions/routes.py",
                "/{session_id}",
                "delete",
            ): 1,
            (
                "features/agents/agent_sessions/routes.py",
                "/{session_id}/restore",
                "post",
            ): 1,
            (
                "features/agents/agent_sessions/routes.py",
                "/{session_id}/delete-permanently",
                "post",
            ): 1,
            (
                "features/agents/agent_sessions/routes.py",
                "/{session_id}/turns",
                "post",
            ): 1,
            (
                "features/agents/agent_sessions/routes.py",
                "/{session_id}/turns/{turn_id}/cancel",
                "post",
            ): 1,
            ("features/onboarding/routes.py", "/apply", "post"): 1,
            ("features/onboarding/routes.py", "/apply-chat-only", "post"): 1,
            ("features/onboarding/routes.py", "/prepare-provider", "post"): 1,
            ("features/onboarding/routes.py", "/windows-powershell", "post"): 1,
            ("features/onboarding/routes.py", "/windows-powershell/review-profile", "post"): 1,
            ("features/onboarding/runtime_setup_routes.py", "/review", "post"): 1,
            ("features/onboarding/runtime_setup_routes.py", "/approve", "post"): 1,
            ("features/onboarding/runtime_setup_routes.py", "/cancel", "post"): 1,
            ("features/governance/agent_run_policy/routes.py", "", "put"): 1,
            ("features/governance/secrets/routes.py", "/connections/default-credential", "put"): 1,
            ("features/governance/secrets/routes.py", "/connections/onboard", "post"): 1,
            ("features/governance/secrets/routes.py", "/secrets/delete", "post"): 1,
            ("features/governance/secrets/routes.py", "/secrets/store", "post"): 1,
            ("features/governance/secrets/routes.py", "/secrets/update", "post"): 1,
            (
                "features/governance/local_access/routes.py",
                "/shell/authority-handoff",
                "post",
            ): 1,
            (
                "features/governance/local_access/presenter_routes.py",
                "/api/v1/shell/presenter-sessions",
                "post",
            ): 1,
            (
                "features/governance/local_access/presenter_routes.py",
                "/api/v1/shell/session-reattachments",
                "post",
            ): 1,
            (
                "features/governance/local_access/presenter_routes.py",
                "/api/v1/shell/session-reattachments/proofs",
                "post",
            ): 1,
            (
                "features/relevance/spatial_semantic_neighborhoods/routes.py",
                "/query",
                "post",
            ): 1,
            (
                "features/relevance/spatial_semantic_neighborhoods/routes.py",
                "/paged-query",
                "post",
            ): 1,
            (
                "features/relevance/spatial_semantic_record_neighborhoods/routes.py",
                "/query",
                "post",
            ): 1,
            (
                "features/relevance/spatial_semantic_record_neighborhoods/routes.py",
                "/paged-query",
                "post",
            ): 1,
            (
                "features/relevance/relevance_federation/routes.py",
                "/query",
                "post",
            ): 1,
            (
                "features/relevance/relevance_federation/routes.py",
                "/authorizations/grant",
                "post",
            ): 1,
            (
                "features/relevance/relevance_federation/routes.py",
                "/authorizations/revoke",
                "post",
            ): 1,
            ("features/extensions/domain_records/routes.py", "/domain-records/query", "post"): 1,
            ("features/extensions/domain_records/routes.py", "/domain-records/read", "post"): 1,
            (
                "features/extensions/domain_records/routes.py",
                "/domain-records/inspect-action",
                "post",
            ): 1,
            ("features/extensions/domain_records/routes.py", "/domain-records/create", "post"): 1,
            ("features/extensions/domain_records/routes.py", "/domain-records/replace", "post"): 1,
            (
                "features/extensions/domain_records/routes.py",
                "/domain-records/tombstone",
                "post",
            ): 1,
            (
                "features/extensions/domain_record_authorities/routes.py",
                "/{plugin_id}/select-external",
                "post",
            ): 1,
            (
                "features/extensions/domain_record_authorities/routes.py",
                "/{plugin_id}/select-local",
                "post",
            ): 1,
            (
                "features/extensions/plugin_views/routes.py",
                "/plugin-view-assets/read",
                "post",
            ): 1,
            (
                "features/extensions/plugin_views/routes.py",
                "/plugin-view-operations/invoke",
                "post",
            ): 1,
        }
        optional_allowed_routes = {
            (
                "features/governance/permissions/routes.py",
                "/permission-recovery/system-gate",
                "post",
            ): 1,
        }
        # ADR-162's existing browser-binding routes and the existing maintenance
        # commands must remain explicitly inventoried alongside ADR-159's
        # additive profile commands. No generic invocation route is admitted.
        allowed_routes.update(
            {
                ("features/governance/local_access/browser_binding_routes.py", path, "post"): 1
                for path in (
                    "/api/v2/shell/browser-bindings/registration-challenges",
                    "/api/v2/shell/browser-bindings/registrations",
                    "/api/v2/shell/browser-bindings/{binding_id}/renewal-challenges",
                    "/api/v2/shell/browser-bindings/{binding_id}/renewals",
                    "/api/v2/shell/browser-bindings/{binding_id}/pairing-challenges",
                    "/api/v2/shell/browser-bindings/{binding_id}/pairings",
                    "/api/v2/shell/browser-bindings/{binding_id}/management-challenges",
                    "/api/v2/shell/browser-bindings/{binding_id}/inventory",
                    "/api/v2/shell/browser-bindings/{binding_id}/revocations",
                    "/api/v2/shell/browser-bindings/{unmatched_path:path}",
                )
            }
        )
        # These six registrations are closed method-rejection handlers.
        allowed_routes.update(
            {
                ("features/governance/local_access/browser_binding_routes.py", path, method): 1
                for path in (
                    "/api/v2/shell/browser-bindings",
                    "/api/v2/shell/browser-bindings/{unmatched_path:path}",
                )
                for method in ("delete", "patch", "put")
            }
        )
        allowed_routes.update(
            {
                (
                    "features/relevance/relevance_federation/routes.py",
                    "/embedding-authorizations/grant",
                    "post",
                ): 1,
                (
                    "features/relevance/relevance_federation/routes.py",
                    "/indexes/reindex",
                    "post",
                ): 1,
                (
                    "features/relevance/relevance_federation/routes.py",
                    "/maintenance-authorizations/grant",
                    "post",
                ): 1,
                (
                    "features/relevance/relevance_federation/routes.py",
                    "/maintenance-authorizations/revoke",
                    "post",
                ): 1,
                (
                    "features/agents/sequential_presets/function_tool_routes.py",
                    "/agent-run-sequential-function-tool-composition-presets",
                    "post",
                ): 1,
                (
                    "features/agents/sequential_presets/function_tool_routes.py",
                    "/agent-run-sequential-function-tool-composition-presets/{preset_id}",
                    "put",
                ): 1,
                (
                    "features/agents/sequential_presets/function_tool_routes.py",
                    "/agent-run-sequential-function-tool-composition-presets/{preset_id}",
                    "delete",
                ): 1,
            }
        )
        allowed_routes[
            (
                "features/agents/agent_sessions/construction_routes.py",
                "/{session_id}/turns/{turn_id}/response-construction/decisions",
                "post",
            )
        ] = 1
        allowed_routes.update(
            {
                ("features/agents/agent_sessions/function_tool_routes.py", path, method): 1
                for path, method in (
                    ("/api/v1/agent-tools/remembered-approvals/{consent_id}/revoke", "post"),
                    ("/api/v1/workspace-documents/conversation", "post"),
                    ("/api/v1/agent-sessions/{session_id}/workspace-document/{action}", "post"),
                    ("/api/v1/agent-sessions/{session_id}/function-tool-turns", "post"),
                    (
                        "/api/v1/agent-sessions/{session_id}/function-tool-turns/{turn_id}/initial-consent/{challenge_id}/{decision}",
                        "post",
                    ),
                    (
                        "/api/v1/agent-runs/{job_id}/function-tool-operation-approval/presenter-session",
                        "post",
                    ),
                    (
                        "/api/v1/agent-runs/{job_id}/function-tool-operation-approval/presenter-session/{tool_presenter_session_id}",
                        "delete",
                    ),
                    (
                        "/api/v1/agent-runs/{job_id}/function-tool-operation-approval/{approval_id}/{decision}",
                        "post",
                    ),
                    (
                        "/api/v1/agent-runs/{job_id}/computer-artifact-approvals/{approval_id}/decisions",
                        "post",
                    ),
                )
            }
        )
        allowed_routes.update(
            {
                ("features/governance/connections/remote_tool_routes.py", path, method): 1
                for path, method in (
                    ("", "post"),
                    ("/{source_id}", "put"),
                    ("/{source_id}/disable", "post"),
                    ("/{source_id}", "delete"),
                    ("/{source_id}/remote-client-binding", "put"),
                    ("/{source_id}/remote-client-binding", "delete"),
                    ("/{source_id}/catalog-authority", "put"),
                    ("/{source_id}/catalog-authority", "delete"),
                    ("/{source_id}/catalog-operations", "post"),
                )
            }
        )
        allowed_routes.update(
            {
                (
                    "features/agents/sequential_presets/function_tool_grant_routes.py",
                    path,
                    "post",
                ): 1
                for path in (
                    "/{preset_id}/grant-requirements/authorize-all",
                    "/{preset_id}/grant-requirements/{requirement_id}/revoke",
                )
            }
        )
        allowed_routes.update(
            {
                (
                    "features/governance/connections/oauth_routes.py",
                    "/connections/{connection_id}/oauth/" + path,
                    "post",
                ): 1
                for path in (
                    "prepare",
                    "select",
                    "inspect",
                    "decide",
                    "actions/disconnect",
                    "actions/cancel",
                    "actions/reconcile",
                )
            }
        )
        for path in ("/plugin-view-file-previews", "/plugin-view-file-previews/read"):
            allowed_routes[("features/extensions/plugin_views/routes.py", path, "post")] = 1
        # Dedicated local operator setup; the closed operation set is not a generic invoker.
        allowed_routes[("features/governance/channel_setup/routes.py", "/command", "post")] = 1
        allowed_routes.update(
            {
                ("features/agents/agent_debugger/routes.py", "/{preset_id}/capture", "put"): 1,
                ("features/agents/agent_debugger/routes.py", "/{preset_id}/clear", "post"): 1,
                (
                    "features/extensions/plugin_views/routes.py",
                    "/plugin-view-results/read",
                    "post",
                ): 1,
                (
                    "features/notifications/routes.py",
                    "/notifications/{notification_id}/attention",
                    "post",
                ): 1,
                ("features/notifications/routes.py", "/notifications/attention", "post"): 1,
                ("features/onboarding/routes.py", "/native-tool-options/query", "post"): 1,
                ("features/onboarding/routes.py", "/function-models/review", "post"): 1,
                ("features/onboarding/routes.py", "/function-models/check", "post"): 1,
                ("features/onboarding/routes.py", "/native-tool-options/check", "post"): 1,
            }
        )
        # ADR-171 keeps routing configuration, disclosure consent and submission
        # on their dedicated trusted conversation surfaces.
        allowed_routes.update(
            {
                ("features/agents/routing_profiles/routes.py", path, method): 1
                for path, method in (
                    ("", "post"),
                    ("/{profile_id}", "put"),
                    ("/{profile_id}", "delete"),
                    ("/{profile_id}/authorize", "post"),
                )
            }
        )
        allowed_routes.update(
            {
                ("features/agents/agent_sessions/routing_routes.py", path, "post"): 1
                for path in (
                    "/api/v1/agent-sessions/{session_id}/routing-turns",
                    "/api/v1/agent-sessions/{session_id}/routing-turns/{attempt_id}/cancel",
                )
            }
        )
        # ADR-173/174 admit these closed managed boundaries. POST queries still
        # require exact local bearer/Origin admission and are inventoried here.
        # Existing ADR-134 queue, ADR-172 scheduling and ADR-164 restart routes
        # also remain closed, literal registrations rather than generic effects.
        for source, paths in (
            (
                "features/agents/agent_sessions/input_routes.py",
                (
                    "/{session_id}/inputs",
                    "/{session_id}/inputs/control",
                    "/{session_id}/inputs/{input_id}",
                ),
            ),
            ("features/agents/scheduling/routes.py", ("", "/{schedule_id}/control")),
            (
                "features/governance/local_access/restart_routes.py",
                ("/api/v1/shell/runtime/restart",),
            ),
        ):
            allowed_routes.update({(source, path, "post"): 1 for path in paths})
        for owner, paths in (
            (
                "storage_setup/routes.py",
                (
                    "/authority-handoff",
                    "/inspect",
                    "/prepare",
                    "/create",
                    "/reconcile",
                    "/cleanup",
                    "/abandon",
                    "/maintain",
                    "/continue",
                ),
            ),
            (
                "managed_queue/routes.py",
                (
                    "/query",
                    "/enqueue",
                    "/control",
                    "/{input_id}/inspect",
                    "/{input_id}/edit",
                    "/{input_id}/reorder",
                    "/{input_id}/remove",
                ),
            ),
            (
                "managed_access/queue_routes.py",
                (
                    "/{conversation_id}/inputs",
                    "/{conversation_id}/inputs/control",
                    "/{conversation_id}/inputs/{input_id}/edit",
                    "/{conversation_id}/inputs/{input_id}/reorder",
                    "/{conversation_id}/inputs/{input_id}/remove",
                    "/{conversation_id}/inputs/{input_id}/hold",
                    "/{conversation_id}/inputs/{input_id}/promote",
                ),
            ),
            (
                "managed_contexts/routes.py",
                (
                    "/query",
                    "/review",
                    "/attempts",
                    "/attempts/{attempt_id}/inspect",
                    "/attempts/{attempt_id}/complete",
                    "/attempts/{attempt_id}/cancel",
                    "/{context_id}/leave",
                    "/{context_id}/session/start",
                    "/{context_id}/session/query",
                    "/{context_id}/session/end",
                    "/session/attempts/{attempt_id}/inspect",
                    "/session/attempts/{attempt_id}/complete",
                    "/session/attempts/{attempt_id}/cancel",
                ),
            ),
            (
                "managed_conversations/routes.py",
                (
                    "/query",
                    "/create",
                    "/presets/query",
                    "/operations/{operation_id}/inspect",
                    "/metadata-operations/{operation_id}/inspect",
                    "/{conversation_id}/history",
                    "/{conversation_id}/rename",
                    "/{conversation_id}/archive",
                    "/{conversation_id}/restore",
                    "/{conversation_id}/delete",
                    "/{conversation_id}/inspect",
                    "/{conversation_id}/turns",
                ),
            ),
            (
                "managed_access/routes.py",
                (
                    "/conversations",
                    "/conversations/metadata-operations/{operation_id}/inspect",
                    "/conversations/{conversation_id}/rename",
                    "/conversations/{conversation_id}/archive",
                    "/conversations/{conversation_id}/restore",
                    "/conversations/{conversation_id}/cleanup",
                ),
            ),
            (
                "managed_access/execution_routes.py",
                ("/node/proof", "/turns", "/model/start", "/model/evidence", "/complete"),
            ),
        ):
            allowed_routes.update(
                {(f"features/governance/{owner}", path, "post"): 1 for path in paths}
            )
        allowed_routes[
            (
                "features/governance/managed_access/routes.py",
                "/conversations/{conversation_id}",
                "delete",
            )
        ] = 1
        observed_allowed_routes = {}
        # Existing authenticated registry, managed-material and setup operations.
        for owner, paths in (
            (
                "extensions/plugin_registry_sources/routes.py",
                ("/{source_id}/acquisition/{operation}",),
            ),
            (
                "governance/managed_access/artifact_routes.py",
                ("/artifact-imports", "/artifact-imports/{operation_id}/inspect"),
            ),
            (
                "governance/managed_conversations/artifact_routes.py",
                (
                    "/imports/{operation_id}",
                    "/imports/{operation_id}/inspect",
                    "/{artifact_id}/versions/{version_id}/content",
                ),
            ),
            ("governance/managed_queue/routes.py", ("/recipient",)),
            ("governance/storage_setup/routes.py", ("/authority-renew", "/test-connection")),
        ):
            allowed_routes.update({(f"features/{owner}", path, "post"): 1 for path in paths})
        observed_optional_allowed_routes = {}
        offenders = []
        for path in http_route_source_paths():
            relative = str(path.relative_to(HTTP_SURFACE_ROOT))
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            router_names = source_http_router_names(tree)
            for lineno in nonliteral_registered_route_path_lines(source):
                offenders.append(f"{relative} registers non-literal route path on line {lineno}")
            for lineno in nonliteral_registered_route_method_lines(source):
                offenders.append(f"{relative} registers non-literal route methods on line {lineno}")
            for lineno in nonstandard_route_receiver_lines(source):
                offenders.append(
                    f"{relative} registers route on non-standard receiver on line {lineno}"
                )
            for lineno in lower_level_router_route_lines(source):
                offenders.append(f"{relative} registers lower-level router.route on line {lineno}")
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                route_path = route_call_path(node)
                methods = router_call_methods(node, router_names=router_names)
                if route_path is None or not methods:
                    continue
                for method in sorted(methods & frozenset(MUTATING_HTTP_METHODS)):
                    key = (relative, route_path, method)
                    if key in allowed_routes:
                        observed_allowed_routes[key] = observed_allowed_routes.get(key, 0) + 1
                    elif key in optional_allowed_routes:
                        observed_optional_allowed_routes[key] = (
                            observed_optional_allowed_routes.get(key, 0) + 1
                        )
                    else:
                        offenders.append(
                            f"{relative} registers {method.upper()} {route_path} "
                            f"on line {node.lineno}"
                        )

        self.assertEqual(offenders, [])
        self.assertEqual(observed_allowed_routes, allowed_routes)
        self.assertEqual(
            sum(
                len(registered_http_route_path_methods(path)) for path in http_route_source_paths()
            ),
            388,  # Includes Windows onboarding operations and About.
        )
        self.assertEqual(
            tuple(
                f"{relative} registers {method.upper()} {route_path} {count} time(s)"
                for (relative, route_path, method), count in sorted(
                    observed_optional_allowed_routes.items()
                )
                if optional_allowed_routes[(relative, route_path, method)] != count
            ),
            (),
        )

    def test_workspace_document_route_exposes_only_the_declared_actions(self) -> None:
        from branespace.surfaces.http.features.agents.agent_sessions.app_document_schemas import (
            ACTIONS,
        )

        self.assertEqual(set(ACTIONS), {"review", "accept", "poll", "reply", "close", "retire"})

    def test_http_routes_do_not_import_command_policy_internals(self) -> None:
        forbidden_prefixes = (
            "branespace.kernel.domain.governance.commands",
            "branespace.kernel.services.commands",
            "branespace.app.services.extensions.management.lifecycle.commands",
            "branespace.app.services.governance.permissions.commands",
        )
        offenders = []
        for path in http_route_source_paths():
            for imported_name in imported_module_names(path):
                if (
                    path.relative_to(HTTP_SURFACE_ROOT).as_posix()
                    == "features/governance/local_access/restart_routes.py"
                    and imported_name
                    in {
                        "branespace.kernel.domain.governance.commands",
                        "branespace.kernel.domain.governance.commands.LOCAL_HTTP_COMMAND_ORIGIN",
                    }
                ):
                    # A protocol-origin constant is not command-policy behavior.
                    continue
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_http_surface_root_contains_only_package_marker_files(self) -> None:
        http_surface_path = HTTP_SURFACE_ROOT
        root_files = sorted(
            path.name
            for path in http_surface_path.iterdir()
            if path.is_file() and "__pycache__" not in path.parts
        )

        self.assertEqual(root_files, ["__init__.py"])

    def test_uvicorn_imports_are_confined_to_app_server(self) -> None:
        offenders = []
        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:2] == ("app", "server"):
                continue
            for imported_name in imported_module_names(path):
                if imported_name == "uvicorn" or imported_name.startswith("uvicorn."):
                    offenders.append(f"{relative_path} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_http_framework_imports_are_confined_to_surfaces_or_app_server(self) -> None:
        offenders = []
        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:2] in {("app", "server"), ("surfaces", "http")}:
                continue
            for imported_name in imported_module_names(path):
                if imported_name in {"fastapi", "starlette", "uvicorn"} or imported_name.startswith(
                    ("fastapi.", "starlette.", "uvicorn.")
                ):
                    offenders.append(f"{relative_path} imports {imported_name}")

        self.assertEqual(offenders, [])
