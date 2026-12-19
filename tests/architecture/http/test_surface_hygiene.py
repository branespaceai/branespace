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
    cached_python_ast_and_walk,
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
        # Count each literal registration once, including queries and rejection handlers.
        required = {
            "features/agents/agent_debugger/routes.py": (
                ("put", "/{preset_id}/capture"),
                ("post", "/{preset_id}/clear"),
            ),
            "features/agents/agent_run_composition_presets/routes.py": (
                ("post", ""),
                ("put", "/{preset_id}"),
                ("delete", "/{preset_id}"),
                ("put", "/{preset_id}/reasoning-effort/{family}"),
                ("put", "/default"),
                ("delete", "/default"),
            ),
            "features/agents/agent_runs/model_profiles/memory_aware_routes.py": (
                ("post", "/memory-aware"),
            ),
            "features/agents/agent_runs/model_profiles/model_only_routes.py": (
                ("post", "/agent-runs"),
                ("put", "/agent-runs/model-authority"),
                ("delete", "/agent-runs/model-authority"),
            ),
            "features/agents/agent_runs/sequential/routes.py": (
                ("post", "/sequential/challenges"),
                ("post", "/sequential/challenges/{challenge_id}/approval-decisions"),
                ("post", "/sequential"),
                (
                    "post",
                    "/sequential/challenges/{challenge_id}/computer-operation-approvals/{approval_id}/decisions",
                ),
                ("post", "/sequential/{job_id}/cancellations"),
            ),
            "features/agents/agent_sessions/construction_routes.py": (
                ("post", "/{session_id}/turns/{turn_id}/response-construction/decisions"),
            ),
            "features/agents/agent_sessions/function_tool_routes.py": (
                ("post", "/api/v1/agent-tools/remembered-approvals/{consent_id}/revoke"),
                ("post", "/api/v1/workspace-documents/conversation"),
                ("post", "/api/v1/agent-sessions/{session_id}/workspace-document/{action}"),
                ("post", "/api/v1/agent-sessions/{session_id}/function-tool-turns"),
                (
                    "post",
                    "/api/v1/agent-sessions/{session_id}/function-tool-turns/{turn_id}/initial-consent/{challenge_id}/{decision}",
                ),
                (
                    "post",
                    "/api/v1/agent-runs/{job_id}/function-tool-operation-approval/presenter-session",
                ),
                (
                    "delete",
                    "/api/v1/agent-runs/{job_id}/function-tool-operation-approval/presenter-session/{tool_presenter_session_id}",
                ),
                (
                    "post",
                    "/api/v1/agent-runs/{job_id}/function-tool-operation-approval/{approval_id}/{decision}",
                ),
                (
                    "post",
                    "/api/v1/agent-runs/{job_id}/computer-artifact-approvals/{approval_id}/decisions",
                ),
            ),
            "features/agents/agent_sessions/input_routes.py": (
                ("post", "/{session_id}/inputs"),
                ("post", "/{session_id}/inputs/control"),
                ("post", "/{session_id}/inputs/{input_id}"),
            ),
            "features/agents/agent_sessions/routes.py": (
                ("post", ""),
                ("patch", "/{session_id}"),
                ("delete", "/{session_id}"),
                ("post", "/{session_id}/restore"),
                ("post", "/{session_id}/delete-permanently"),
                ("post", "/{session_id}/turns"),
                ("post", "/{session_id}/turns/{turn_id}/cancel"),
            ),
            "features/agents/agent_sessions/routing_routes.py": (
                ("post", "/api/v1/agent-sessions/{session_id}/routing-turns"),
                ("post", "/api/v1/agent-sessions/{session_id}/routing-turns/{attempt_id}/cancel"),
            ),
            "features/agents/response_construction_selection/routes.py": (("put", ""),),
            "features/agents/routing_profiles/routes.py": (
                ("post", ""),
                ("put", "/{profile_id}"),
                ("delete", "/{profile_id}"),
                ("post", "/{profile_id}/authorize"),
            ),
            "features/agents/scheduling/routes.py": (
                ("post", ""),
                ("post", "/{schedule_id}/control"),
            ),
            "features/agents/sequential_presets/function_tool_grant_routes.py": (
                ("post", "/{preset_id}/grant-requirements/authorize-all"),
                ("post", "/{preset_id}/grant-requirements/{requirement_id}/revoke"),
            ),
            "features/agents/sequential_presets/function_tool_routes.py": (
                ("post", "/agent-run-sequential-function-tool-composition-presets"),
                ("put", "/agent-run-sequential-function-tool-composition-presets/{preset_id}"),
                ("delete", "/agent-run-sequential-function-tool-composition-presets/{preset_id}"),
            ),
            "features/agents/sequential_presets/routes.py": (
                ("post", ""),
                ("put", "/{preset_id}"),
                ("delete", "/{preset_id}"),
                ("put", "/default"),
                ("delete", "/default"),
            ),
            "features/artifacts/routes.py": (("post", "/artifact-imports"),),
            "features/computer_executions/routes.py": (
                ("post", "/api/v1/computer-execution-challenges"),
                ("post", "/api/v1/computer-executions"),
            ),
            "features/extensions/domain_record_authorities/routes.py": (
                ("post", "/{plugin_id}/select-external"),
                ("post", "/{plugin_id}/select-local"),
            ),
            "features/extensions/domain_records/routes.py": (
                ("post", "/domain-records/query"),
                ("post", "/domain-records/read"),
                ("post", "/domain-records/inspect-action"),
                ("post", "/domain-records/create"),
                ("post", "/domain-records/replace"),
                ("post", "/domain-records/tombstone"),
            ),
            "features/extensions/plugin_management/routes.py": (
                ("put", "/{plugin_id}"),
                ("post", "/plugins/record-preparation/status"),
                ("post", "/plugins/record-preparation/claim"),
                ("post", "/plugins/{plugin_id}/install"),
                ("post", "/plugins/{plugin_id}/enable"),
                ("post", "/plugins/{plugin_id}/disable"),
                ("post", "/plugins/{plugin_id}/uninstall"),
                ("post", "/plugins/{plugin_id}/activate"),
            ),
            "features/extensions/plugin_management/skills_routes.py": (("post", ""),),
            "features/extensions/plugin_registry_sources/routes.py": (
                ("post", "/probe"),
                ("post", ""),
                ("put", "/{source_id}"),
                ("delete", "/{source_id}"),
                ("post", "/{source_id}/acquisition/{operation}"),
            ),
            "features/extensions/plugin_views/routes.py": (
                ("post", "/plugin-view-assets/read"),
                ("post", "/plugin-view-operations/invoke"),
                ("post", "/plugin-view-file-previews"),
                ("post", "/plugin-view-file-previews/read"),
                ("post", "/plugin-view-results/read"),
            ),
            "features/extensions/update_setup/routes.py": (
                ("post", "/permissions/review"),
                ("post", "/permissions/authorize"),
            ),
            "features/feedback/routes.py": (
                ("post", "/inspect"),
                ("post", "/assessments"),
            ),
            "features/governance/agent_run_policy/routes.py": (("put", ""),),
            "features/governance/capabilities/routes.py": (("post", "/capability-invocations"),),
            "features/governance/channel_setup/routes.py": (("post", "/command"),),
            "features/governance/computer_delegation_policy/routes.py": (("put", ""),),
            "features/governance/connections/oauth_routes.py": (
                ("post", "/connections/{connection_id}/oauth/prepare"),
                ("post", "/connections/{connection_id}/oauth/select"),
                ("post", "/connections/{connection_id}/oauth/inspect"),
                ("post", "/connections/{connection_id}/oauth/decide"),
                ("post", "/connections/{connection_id}/oauth/actions/disconnect"),
                ("post", "/connections/{connection_id}/oauth/actions/cancel"),
                ("post", "/connections/{connection_id}/oauth/actions/reconcile"),
            ),
            "features/governance/connections/remote_tool_routes.py": (
                ("post", ""),
                ("put", "/{source_id}"),
                ("post", "/{source_id}/disable"),
                ("delete", "/{source_id}"),
                ("put", "/{source_id}/remote-client-binding"),
                ("delete", "/{source_id}/remote-client-binding"),
                ("put", "/{source_id}/catalog-authority"),
                ("delete", "/{source_id}/catalog-authority"),
                ("post", "/{source_id}/catalog-operations"),
            ),
            "features/governance/connections/routes.py": (
                ("post", "/connections"),
                ("delete", "/connections/{connection_id}"),
                ("put", "/connections/{connection_id}"),
                ("post", "/connections/{connection_id}/disable"),
                ("put", "/connection-defaults/global"),
            ),
            "features/governance/local_access/browser_binding_routes.py": (
                ("post", "/api/v2/shell/browser-bindings/registration-challenges"),
                ("post", "/api/v2/shell/browser-bindings/registrations"),
                ("post", "/api/v2/shell/browser-bindings/{binding_id}/renewal-challenges"),
                ("post", "/api/v2/shell/browser-bindings/{binding_id}/renewals"),
                ("post", "/api/v2/shell/browser-bindings/{binding_id}/pairing-challenges"),
                ("post", "/api/v2/shell/browser-bindings/{binding_id}/pairings"),
                ("post", "/api/v2/shell/browser-bindings/{binding_id}/management-challenges"),
                ("post", "/api/v2/shell/browser-bindings/{binding_id}/inventory"),
                ("post", "/api/v2/shell/browser-bindings/{binding_id}/revocations"),
                ("post", "/api/v2/shell/browser-bindings/{unmatched_path:path}"),
                # These six registrations explicitly reject the method.
                ("delete", "/api/v2/shell/browser-bindings"),
                ("patch", "/api/v2/shell/browser-bindings"),
                ("put", "/api/v2/shell/browser-bindings"),
                ("delete", "/api/v2/shell/browser-bindings/{unmatched_path:path}"),
                ("patch", "/api/v2/shell/browser-bindings/{unmatched_path:path}"),
                ("put", "/api/v2/shell/browser-bindings/{unmatched_path:path}"),
            ),
            "features/governance/local_access/presenter_routes.py": (
                ("post", "/api/v1/shell/presenter-sessions"),
                ("post", "/api/v1/shell/session-reattachments"),
                ("post", "/api/v1/shell/session-reattachments/proofs"),
            ),
            "features/governance/local_access/restart_routes.py": (
                ("post", "/api/v1/shell/runtime/restart"),
            ),
            "features/governance/local_access/routes.py": (("post", "/shell/authority-handoff"),),
            "features/governance/managed_access/artifact_routes.py": (
                ("post", "/artifact-imports"),
                ("post", "/artifact-imports/{operation_id}/inspect"),
            ),
            "features/governance/managed_access/execution_routes.py": (
                ("post", "/node/proof"),
                ("post", "/turns"),
                ("post", "/model/start"),
                ("post", "/model/evidence"),
                ("post", "/complete"),
            ),
            "features/governance/managed_access/queue_routes.py": (
                ("post", "/{conversation_id}/inputs"),
                ("post", "/{conversation_id}/inputs/control"),
                ("post", "/{conversation_id}/inputs/{input_id}/edit"),
                ("post", "/{conversation_id}/inputs/{input_id}/reorder"),
                ("post", "/{conversation_id}/inputs/{input_id}/remove"),
                ("post", "/{conversation_id}/inputs/{input_id}/hold"),
                ("post", "/{conversation_id}/inputs/{input_id}/promote"),
            ),
            "features/governance/managed_access/routes.py": (
                ("post", "/conversations"),
                ("post", "/conversations/metadata-operations/{operation_id}/inspect"),
                ("post", "/conversations/{conversation_id}/rename"),
                ("post", "/conversations/{conversation_id}/archive"),
                ("post", "/conversations/{conversation_id}/restore"),
                ("post", "/conversations/{conversation_id}/cleanup"),
                ("delete", "/conversations/{conversation_id}"),
            ),
            "features/governance/managed_contexts/routes.py": (
                ("post", "/query"),
                ("post", "/review"),
                ("post", "/attempts"),
                ("post", "/attempts/{attempt_id}/inspect"),
                ("post", "/attempts/{attempt_id}/complete"),
                ("post", "/attempts/{attempt_id}/cancel"),
                ("post", "/{context_id}/leave"),
                ("post", "/{context_id}/session/start"),
                ("post", "/{context_id}/session/query"),
                ("post", "/{context_id}/session/end"),
                ("post", "/session/attempts/{attempt_id}/inspect"),
                ("post", "/session/attempts/{attempt_id}/complete"),
                ("post", "/session/attempts/{attempt_id}/cancel"),
            ),
            "features/governance/managed_conversations/artifact_routes.py": (
                ("post", "/imports/{operation_id}"),
                ("post", "/imports/{operation_id}/inspect"),
                ("post", "/{artifact_id}/versions/{version_id}/content"),
            ),
            "features/governance/managed_conversations/routes.py": (
                ("post", "/query"),
                ("post", "/create"),
                ("post", "/presets/query"),
                ("post", "/operations/{operation_id}/inspect"),
                ("post", "/metadata-operations/{operation_id}/inspect"),
                ("post", "/{conversation_id}/history"),
                ("post", "/{conversation_id}/rename"),
                ("post", "/{conversation_id}/archive"),
                ("post", "/{conversation_id}/restore"),
                ("post", "/{conversation_id}/delete"),
                ("post", "/{conversation_id}/inspect"),
                ("post", "/{conversation_id}/turns"),
            ),
            "features/governance/managed_queue/routes.py": (
                ("post", "/query"),
                ("post", "/enqueue"),
                ("post", "/control"),
                ("post", "/{input_id}/inspect"),
                ("post", "/{input_id}/edit"),
                ("post", "/{input_id}/reorder"),
                ("post", "/{input_id}/remove"),
                ("post", "/recipient"),
            ),
            "features/governance/secrets/routes.py": (
                ("put", "/connections/default-credential"),
                ("post", "/connections/onboard"),
                ("post", "/secrets/delete"),
                ("post", "/secrets/store"),
                ("post", "/secrets/update"),
            ),
            "features/governance/storage_setup/routes.py": (
                ("post", "/authority-handoff"),
                ("post", "/inspect"),
                ("post", "/prepare"),
                ("post", "/create"),
                ("post", "/reconcile"),
                ("post", "/cleanup"),
                ("post", "/abandon"),
                ("post", "/maintain"),
                ("post", "/continue"),
                ("post", "/authority-renew"),
                ("post", "/test-connection"),
            ),
            "features/memory/manager_routes.py": (
                ("post", "/query"),
                ("post", "/forget"),
            ),
            "features/memory/routes.py": (
                ("post", "/preview"),
                ("post", ""),
                ("post", "/{job_id}/cancel"),
            ),
            "features/model_embedding_target_presets/routes.py": (
                ("post", ""),
                ("put", "/{preset_id}"),
                ("delete", "/{preset_id}"),
                ("put", "/default"),
                ("delete", "/default"),
            ),
            "features/models/account_catalog_routes.py": (("post", "/{provider_id}/query"),),
            "features/notifications/routes.py": (
                ("post", "/notifications/{notification_id}/attention"),
                ("post", "/notifications/attention"),
            ),
            "features/onboarding/routes.py": (
                ("post", "/apply"),
                ("post", "/apply-chat-only"),
                ("post", "/prepare-provider"),
                ("post", "/windows-powershell"),
                ("post", "/windows-powershell/review-profile"),
                ("post", "/native-tool-options/query"),
                ("post", "/function-models/review"),
                ("post", "/function-models/check"),
                ("post", "/native-tool-options/check"),
            ),
            "features/onboarding/runtime_setup_routes.py": (
                ("post", "/review"),
                ("post", "/approve"),
                ("post", "/cancel"),
            ),
            "features/operational/routes.py": (
                ("post", "/operational-status/reporting-gap/acknowledge"),
                ("post", "/operational-failures/{failure_id}/actions"),
            ),
            "features/relevance/relevance_federation/routes.py": (
                ("post", "/query"),
                ("post", "/authorizations/grant"),
                ("post", "/authorizations/revoke"),
                ("post", "/embedding-authorizations/grant"),
                ("post", "/indexes/reindex"),
                ("post", "/maintenance-authorizations/grant"),
                ("post", "/maintenance-authorizations/revoke"),
            ),
            "features/relevance/spatial_semantic_neighborhoods/routes.py": (
                ("post", "/query"),
                ("post", "/paged-query"),
            ),
            "features/relevance/spatial_semantic_record_neighborhoods/routes.py": (
                ("post", "/query"),
                ("post", "/paged-query"),
            ),
        }
        allowed_routes = {
            (owner, path, method): 1
            for owner, routes in required.items()
            for method, path in routes
        }
        optional_allowed_routes = {
            (
                "features/governance/permissions/routes.py",
                "/permission-recovery/system-gate",
                "post",
            ): 1,
        }
        observed_allowed_routes = {}
        observed_optional_allowed_routes = {}
        offenders = []
        for path in http_route_source_paths():
            relative = path.relative_to(HTTP_SURFACE_ROOT).as_posix()
            source = path.read_text(encoding="utf-8")
            tree, nodes = cached_python_ast_and_walk(source)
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
            for node in nodes:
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
