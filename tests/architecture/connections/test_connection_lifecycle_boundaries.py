from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support.architecture.boundary_references import (
    ADR_074_PROVIDER_SDK_FORBIDDEN_PREFIXES,
    ADR_075_CONCRETE_VAULT_FORBIDDEN_PREFIXES,
    ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES,
    ADR_075_TOP_LEVEL_PLUGIN_FORBIDDEN_PREFIXES,
    runtime_loading_symbol_references,
)
from tests.support.architecture.http_policy import (
    ADR_074_CONNECTION_MUTATION_ROUTE_METHODS,
    ADR_074_LOCAL_HTTP_MUTATION_ROUTE_METHODS,
    ADR_074_SECRET_ONBOARDING_MUTATION_ROUTE_METHODS,
    connection_route_mutation_offenders,
    mutating_route_path_offenders,
)
from tests.support.architecture.http_routes import (
    registered_http_mutating_route_path_methods,
    registered_http_route_path_methods,
)
from tests.support.architecture.import_references import (
    ImportReference,
    import_references_with_package_context,
    imported_module_names,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import (
    ADMIN_CLI_PATHS,
    HTTP_FEATURES_ROOT,
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    PROJECT_ROOT,
    display_path,
    http_contract_source_paths,
    http_route_source_paths,
    http_schema_source_paths,
    http_transport_source_paths,
    python_source_files,
    write_temporary_source,
)
from tests.support.architecture.python_ast import (
    response_class_blocks,
)
from tests.support.architecture.source_references import (
    text_symbol_references,
)
from tests.support.architecture.web_shell import (
    SHELL_WEB_SRC_ROOT,
)
from tests.support.plugins.catalog import conformance_plugin_directory

# ADR-160's exact OAuth surface is separate from connection CRUD.
OAUTH_ROUTE_METHODS = frozenset(
    (f"/connections/{{connection_id}}/oauth/{action}", "post")
    for action in (
        "prepare",
        "select",
        "inspect",
        "decide",
        "actions/disconnect",
        "actions/cancel",
        "actions/reconcile",
    )
)

# ADR-159/160 compose registered runtime and credential custody here. These
# are effect owners, not the inert connection lifecycle service.
REMOTE_EFFECT_COMPOSITION = {
    "catalog/authority.py",
    "catalog/bindings.py",
    "catalog/client_options.py",
    "catalog/credentials.py",
    "catalog/discovery.py",
    "catalog/saved_observations.py",
    "catalog/sources.py",
    "execution/credentials.py",
}


class ConnectionLifecycleArchitectureTests(unittest.TestCase):
    def test_connection_services_require_explicit_storage_dependencies(self):
        import ast
        import importlib
        import inspect

        base = "branespace.app.services.governance.connections.lifecycle"
        modules = {
            name: importlib.import_module(f"{base}.{name}")
            for name in (
                "commands",
                "queries",
                "contract_resolution",
                "storage",
            )
        }
        provider_functions = (
            *(
                getattr(modules["commands"], name)
                for name in (
                    "create_connection",
                    "update_connection",
                    "disable_connection",
                    "delete_connection",
                    "set_global_default_connection",
                )
            ),
            *(
                getattr(modules["queries"], name)
                for name in (
                    "list_connections",
                    "get_connection",
                    "resolve_global_default_connection",
                )
            ),
            modules["contract_resolution"].resolve_activated_connection_type,
            modules["storage"].connection_storage,
        )
        for function in provider_functions:
            with self.subTest(function=function.__name__):
                self.assertIs(
                    inspect.signature(function).parameters["storage_provider"].default,
                    inspect.Parameter.empty,
                )
        for module_name, function_name in (
            ("queries", "resolve_global_default_connection_in_session"),
            ("contract_resolution", "resolve_activated_connection_type_in_session"),
        ):
            function = getattr(modules[module_name], function_name)
            self.assertIs(
                inspect.signature(function).parameters["storage_session"].default,
                inspect.Parameter.empty,
            )
        self.assertEqual(
            tuple(inspect.signature(modules["storage"].connection_storage).parameters),
            ("storage_provider",),
        )
        for module in modules.values():
            for node in ast.walk(ast.parse(inspect.getsource(module))):
                imports = (
                    (node.module,)
                    if isinstance(node, ast.ImportFrom)
                    else tuple(item.name for item in node.names)
                    if isinstance(node, ast.Import)
                    else ()
                )
                self.assertFalse(
                    any(
                        name
                        and name.startswith(
                            (
                                "branespace.data_layer",
                                "branespace.app.runtime.storage",
                            )
                        )
                        for name in imports
                    ),
                    (module.__name__, getattr(node, "lineno", 0)),
                )

    def test_connection_route_mutation_guard_allows_read_only_connection_routes(
        self,
    ) -> None:
        source = "\n".join(
            (
                "router = APIRouter()",
                '@router.get("/connections")',
                "def list_connections() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            connection_route_mutation_offenders(
                write_temporary_source(source),
                source,
            ),
            [],
        )

    def test_connection_route_mutation_guard_flags_mutating_connection_routes(
        self,
    ) -> None:
        source = "\n".join(
            (
                "router = APIRouter()",
                '@router.post("/connections")',
                "def create_connection() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            connection_route_mutation_offenders(
                write_temporary_source(source),
                source,
            ),
            [
                (
                    "architecture_helper_fixture.py registers mutating connection route "
                    "/connections with post"
                ),
            ],
        )

    def test_connection_route_mutation_guard_allows_adr_074_connection_routes(
        self,
    ) -> None:
        source = "\n".join(
            (
                "router = APIRouter()",
                '@router.post("/connections")',
                "def create_connection() -> None:",
                "    pass",
                '@router.put("/connections/{connection_id}")',
                "def update_connection() -> None:",
                "    pass",
                '@router.post("/connections/{connection_id}/disable")',
                "def disable_connection() -> None:",
                "    pass",
                '@router.delete("/connections/{connection_id}")',
                "def delete_connection() -> None:",
                "    pass",
                '@router.put("/connection-defaults/global")',
                "def set_global_default() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            connection_route_mutation_offenders(
                write_temporary_source(source),
                source,
                allowed_routes=ADR_074_CONNECTION_MUTATION_ROUTE_METHODS,
            ),
            [],
        )

    def test_connection_lifecycle_guard_includes_sqlite_connection_store(self) -> None:
        self.assertIn(
            PACKAGE_ROOT / "data_layer/sqlite/governance/connections/store.py",
            self._connection_lifecycle_and_cli_paths(),
        )

    def test_kernel_connection_lifecycle_remains_provider_runtime_and_concrete_layer_inert(
        self,
    ) -> None:
        kernel_connection_paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "substrate" / "connections.py",
            PACKAGE_ROOT / "kernel" / "ports" / "substrate" / "connections.py",
            PACKAGE_ROOT / "kernel" / "services" / "connections" / "service.py",
        )
        forbidden_prefixes = ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES + (
            "branespace.app.runtime",
            "branespace.app.server",
            "branespace.surfaces",
            "branespace.data_layer",
        )
        offenders = []

        for path in kernel_connection_paths:
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_connection_lifecycle_paths_remain_provider_runtime_loader_and_sdk_inert(
        self,
    ) -> None:
        offenders = []
        catalog = PACKAGE_ROOT / "app/services/governance/connections/catalog"

        for path in self._connection_lifecycle_and_cli_paths():
            forbidden_prefixes = ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES
            allowed_from_imports = ()
            if path == catalog / "runtime_observation.py":
                forbidden_prefixes = tuple(
                    prefix
                    for prefix in forbidden_prefixes
                    if prefix != "branespace.app.services.extensions.runtime"
                )
            elif path == catalog / "participants.py":
                # Extracted from catalog authority: compare the registered caller and
                # check the mounted client before reading credentials (ADR-159/160).
                runtime = "branespace.app.services.extensions.runtime"
                allowed_from_imports = (
                    f"{runtime}.load_plugin_runtime_providers",
                    f"{runtime}.mounted.mounted_currentness._require_mounted_runtime_current",
                )
            for reference in import_references_with_package_context(
                path, PACKAGE_ROOT, allowed_from_imports=allowed_from_imports
            ):
                if imports_forbidden_prefix(
                    reference.module_name,
                    forbidden_prefixes,
                ):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_catalog_observation_runtime_allowance_still_rejects_sdk_and_loaders(self) -> None:
        path = PACKAGE_ROOT / "app/services/governance/connections/catalog/runtime_observation.py"
        for module in ("openai", "subprocess", "importlib", "runpy"):
            with (
                self.subTest(module=module),
                patch.object(self, "_connection_lifecycle_and_cli_paths", return_value=(path,)),
                patch(
                    __name__ + ".import_references_with_package_context",
                    return_value=(ImportReference(module, 1),),
                ),
                self.assertRaises(AssertionError),
            ):
                self.test_connection_lifecycle_paths_remain_provider_runtime_loader_and_sdk_inert()

    def test_catalog_participant_runtime_imports_are_scoped_to_exact_members_and_owner(self):
        runtime = "branespace.app.services.extensions.runtime"
        caller = f"from {runtime} import load_plugin_runtime_providers"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "branespace"
            catalog = root / "app/services/governance/connections/catalog"
            catalog.mkdir(parents=True)
            for filename, source in (
                ("participants.py", f"import {runtime}"),
                ("participants.py", f"from {runtime} import *"),
                ("participants.py", f"{caller}, mount_plugin_runtime"),
                ("participants.py", "import openai"),
                ("participants.py", "__import__('provider_runtime')"),
                ("other.py", caller),
            ):
                path = catalog / filename
                path.write_text(source, encoding="utf-8")
                with (
                    self.subTest(filename=filename, source=source),
                    patch(__name__ + ".PACKAGE_ROOT", root),
                    patch.object(self, "_connection_lifecycle_and_cli_paths", return_value=(path,)),
                    self.assertRaisesRegex(AssertionError, re.escape(filename)),
                ):
                    self.test_connection_lifecycle_paths_remain_provider_runtime_loader_and_sdk_inert()

    def test_connection_lifecycle_does_not_add_mutating_http_connection_routes(
        self,
    ) -> None:
        http_route_paths = http_route_source_paths()
        server_paths = tuple(sorted((PACKAGE_ROOT / "app" / "server").rglob("*.py")))
        offenders = []

        for path in (*http_route_paths, *server_paths):
            source = path.read_text(encoding="utf-8")
            offenders.extend(
                connection_route_mutation_offenders(
                    path,
                    source,
                    allowed_routes=(
                        ADR_074_CONNECTION_MUTATION_ROUTE_METHODS
                        | ADR_074_SECRET_ONBOARDING_MUTATION_ROUTE_METHODS
                        | OAUTH_ROUTE_METHODS
                    ),
                )
            )

        self.assertEqual(offenders, [])

    def test_connection_lifecycle_paths_do_not_import_concrete_vault_backends(
        self,
    ) -> None:
        offenders = []

        for path in self._connection_lifecycle_and_cli_paths():
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(
                    reference.module_name,
                    ADR_075_CONCRETE_VAULT_FORBIDDEN_PREFIXES,
                ):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )

        self.assertEqual(offenders, [])

    def test_oauth_route_inventory_remains_exact(self):
        path = HTTP_FEATURES_ROOT / "governance/connections/oauth_routes.py"
        self.assertEqual(
            registered_http_mutating_route_path_methods(path),
            frozenset(("/api/v1" + route, method) for route, method in OAUTH_ROUTE_METHODS),
        )

    def test_connection_lifecycle_paths_do_not_import_top_level_plugins_package(
        self,
    ) -> None:
        offenders = []

        for path in self._connection_lifecycle_and_cli_paths():
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(
                    reference.module_name,
                    ADR_075_TOP_LEVEL_PLUGIN_FORBIDDEN_PREFIXES,
                ):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )

        self.assertEqual(offenders, [])

    @staticmethod
    def _connection_lifecycle_and_cli_paths() -> tuple[Path, ...]:
        kernel_paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "substrate" / "connections.py",
            PACKAGE_ROOT / "kernel" / "ports" / "substrate" / "connections.py",
            PACKAGE_ROOT / "kernel" / "services" / "connections" / "service.py",
        )
        connection_root = PACKAGE_ROOT / "app/services/governance/connections"
        app_service_paths = tuple(
            path
            for path in sorted(connection_root.rglob("*.py"))
            if path.relative_to(connection_root).as_posix()
            not in {
                "lifecycle/default_credentials.py",
                "lifecycle/onboarding.py",
                "lifecycle/secret_cleanup.py",
            }
            and path.relative_to(connection_root).as_posix() not in REMOTE_EFFECT_COMPOSITION
        )
        data_layer_paths = tuple(
            sorted((PACKAGE_ROOT / "data_layer/sqlite/governance/connections").glob("*.py"))
        )
        return (*kernel_paths, *app_service_paths, *data_layer_paths, *ADMIN_CLI_PATHS)


class SecretLifecycleArchitectureTests(unittest.TestCase):
    def test_secret_lifecycle_paths_do_not_import_provider_runtime_or_plugins(
        self,
    ) -> None:
        forbidden_prefixes = (
            *ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES,
            *ADR_075_TOP_LEVEL_PLUGIN_FORBIDDEN_PREFIXES,
        )
        offenders = []

        for path in self._secret_lifecycle_paths():
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_secret_lifecycle_does_not_add_http_or_web_shell_mutation(
        self,
    ) -> None:
        http_secret_route_paths = (
            "/secrets",
            "/connections/default-credential",
            "/connections/onboard",
        )
        shell_web_forbidden_symbols = (
            "/api/v1/secrets",
            "/secrets",
            "/api/v1/connections/default-credential",
            "/connections/default-credential",
            "/api/v1/connections/onboard",
            "/connections/onboard",
            "context.get_secret",
        )
        http_paths = tuple(sorted(HTTP_SURFACE_ROOT.rglob("*.py")))
        server_paths = tuple(sorted((PACKAGE_ROOT / "app" / "server").rglob("*.py")))
        shell_web_paths = tuple(
            sorted(
                path
                for path in SHELL_WEB_SRC_ROOT.rglob("*")
                if path.suffix in {".ts", ".tsx", ".js", ".jsx"}
            )
        )
        offenders = []

        # ADR-128 admits one host-owned onboarding bridge for the already
        # governed ADR-074 combined connection/secret ceremony. Keep the
        # carve-out literal and path exact so no generic secret surface is
        # admitted elsewhere in the Shell.
        onboarding_route_literal = "/api/v1/connections/onboard"
        onboarding_bridge_paths = {
            SHELL_WEB_SRC_ROOT / "bridge" / "onboarding" / "onboardingClient.ts",
            SHELL_WEB_SRC_ROOT / "bridge" / "onboarding" / "onboardingClient.test.ts",
            SHELL_WEB_SRC_ROOT / "bridge" / "connections" / "connectionClient.ts",
            SHELL_WEB_SRC_ROOT / "bridge" / "connections" / "connectionClient.test.ts",
        }
        default_credential_route_literals = (
            "/api/v1/connections/default-credential-status",
            "/api/v1/connections/default-credential",
        )
        default_credential_bridge_paths = {
            SHELL_WEB_SRC_ROOT / "bridge" / "connections" / "defaultConnectionCredentialClient.ts",
            SHELL_WEB_SRC_ROOT
            / "bridge"
            / "connections"
            / "defaultConnectionCredentialClient.test.ts",
        }

        for path in (*http_paths, *server_paths):
            offenders.extend(
                mutating_route_path_offenders(
                    path,
                    path.read_text(encoding="utf-8"),
                    route_prefixes=http_secret_route_paths,
                    label="secret lifecycle",
                    allowed_routes=ADR_074_SECRET_ONBOARDING_MUTATION_ROUTE_METHODS,
                )
            )

        for path in shell_web_paths:
            source = path.read_text(encoding="utf-8")
            if path in onboarding_bridge_paths:
                source = source.replace(onboarding_route_literal, "")
            if path in default_credential_bridge_paths:
                for route_literal in default_credential_route_literals:
                    source = source.replace(route_literal, "")
            offenders.extend(
                text_symbol_references(
                    path,
                    shell_web_forbidden_symbols,
                    source=source,
                )
            )

        for path in python_source_files():
            offenders.extend(text_symbol_references(path, ("context.get_secret",)))

        self.assertEqual(offenders, [])

    def test_sqlite_migrations_do_not_store_secret_values(self) -> None:
        forbidden_symbols = (
            "secret_value",
            "secret_values",
            "decrypted",
            "credential_value",
        )
        migration_paths = tuple(
            sorted((PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").rglob("*.sql"))
        )
        offenders = []

        for path in migration_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    @staticmethod
    def _secret_lifecycle_paths() -> tuple[Path, ...]:
        kernel_secret_paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "substrate" / "secrets.py",
            PACKAGE_ROOT / "kernel" / "ports" / "substrate" / "secrets.py",
            PACKAGE_ROOT / "kernel" / "services" / "secrets" / "service.py",
        )
        connection_secret_paths = (
            PACKAGE_ROOT / "app/services/governance/connections/lifecycle/onboarding.py",
            PACKAGE_ROOT / "app/services/governance/connections/lifecycle/secret_cleanup.py",
        )
        app_secret_paths = tuple(
            sorted((PACKAGE_ROOT / "app/services/governance/secrets").glob("*.py"))
        )
        bootstrap_secret_paths = tuple(
            sorted((PACKAGE_ROOT / "bootstrap" / "adapters" / "secrets").glob("*.py"))
        )
        return (
            *kernel_secret_paths,
            *connection_secret_paths,
            *app_secret_paths,
            *bootstrap_secret_paths,
            *ADMIN_CLI_PATHS,
        )


class LocalHttpConnectionOnboardingArchitectureTests(unittest.TestCase):
    def test_adr_074_governs_local_http_connection_onboarding(self) -> None:
        adr_path = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "decisions/governance/ADR-074-connection-settings-and-secret-vault-boundary.md"
        )
        source = adr_path.read_text(encoding="utf-8")
        normalized_source = re.sub(r"\s+", " ", source)

        self.assertIn("## Status\n\nAccepted", source)
        self.assertIn("combined onboarding operation", normalized_source)
        self.assertIn("Local HTTP setup mutation", normalized_source)
        self.assertIn("Secret values must not be stored in SQLite", normalized_source)
        self.assertIn("no HTTP secret-read operation", normalized_source)

    def test_no_provider_sdks_or_generic_secret_read_api_were_added(self) -> None:
        offenders = []

        for path in python_source_files():
            offenders.extend(text_symbol_references(path, ("context.get_secret",)))
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(
                    reference.module_name,
                    ADR_074_PROVIDER_SDK_FORBIDDEN_PREFIXES,
                ):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )

        for path in self._local_http_onboarding_boundary_paths():
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_connection_and_secret_routes_do_not_import_forbidden_concrete_layers(
        self,
    ) -> None:
        forbidden_prefixes = (
            "branespace.data_layer",
            "branespace.bootstrap",
            "branespace.app",
            "plugins",
            "branespace.plugins",
            *ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES,
        )
        offenders = []

        for path in self._connection_and_secret_route_paths():
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_adr_074_mutating_route_inventory_is_exact(self) -> None:
        actual_route_methods = frozenset(
            route_method
            for path in self._connection_and_secret_route_paths()
            for route_method in registered_http_mutating_route_path_methods(path)
        )

        self.assertEqual(
            actual_route_methods,
            ADR_074_LOCAL_HTTP_MUTATION_ROUTE_METHODS,
        )

    def test_http_routes_do_not_expose_generic_command_provider_or_secret_read_routes(
        self,
    ) -> None:
        forbidden_route_paths = (
            "/api/v1/commands",
            "/api/v1/provider-calls",
            "/api/v1/connection-secret-read",
        )
        all_route_paths = frozenset(
            route_path
            for path in http_route_source_paths()
            for route_path, _method in registered_http_route_path_methods(path)
        )
        offenders = sorted(
            route_path
            for route_path in all_route_paths
            for forbidden_route_path in forbidden_route_paths
            if route_path == forbidden_route_path
            or route_path.startswith(f"{forbidden_route_path}/")
        )

        self.assertEqual(offenders, [])

    def test_secret_value_fields_are_request_only_in_http_response_schemas(self) -> None:
        response_schema_paths = (
            HTTP_FEATURES_ROOT / "governance/connections/schemas.py",
            HTTP_FEATURES_ROOT / "governance/secrets/schemas.py",
        )
        forbidden_fields = ("secret_value", "secret_values")
        offenders = []

        for path in response_schema_paths:
            source = path.read_text(encoding="utf-8")
            for class_name, class_block in response_class_blocks(source):
                for forbidden_field in forbidden_fields:
                    if forbidden_field in class_block:
                        offenders.append(
                            f"{display_path(path)} {class_name} exposes {forbidden_field}"
                        )

        self.assertEqual(offenders, [])

    @staticmethod
    def _connection_and_secret_route_paths() -> tuple[Path, ...]:
        return (
            HTTP_FEATURES_ROOT / "governance/connections/routes.py",
            HTTP_FEATURES_ROOT / "governance/secrets/routes.py",
        )

    @staticmethod
    def _local_http_onboarding_boundary_paths() -> tuple[Path, ...]:
        boundary_roots = (
            PACKAGE_ROOT / "app/services/governance/local_access/http_connections",
            PACKAGE_ROOT / "app/services/governance/local_access/http_secrets",
            PACKAGE_ROOT / "app/services/governance/local_access/http_setup",
        )
        return (
            *tuple(sorted(path for root in boundary_roots for path in root.rglob("*.py"))),
            PACKAGE_ROOT / "app/server/features/governance/connections/composition.py",
            PACKAGE_ROOT / "app/server/features/governance/secrets/composition.py",
            *http_contract_source_paths(),
            *http_route_source_paths(),
            *http_schema_source_paths(),
            *http_transport_source_paths(),
        )


class RuntimeConnectionSecretResolutionArchitectureTests(unittest.TestCase):
    def test_adr_074_governs_operation_scoped_runtime_secret_resolution(self) -> None:
        adr_path = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "decisions/governance/ADR-074-connection-settings-and-secret-vault-boundary.md"
        )
        source = adr_path.read_text(encoding="utf-8")
        normalized_source = re.sub(r"\s+", " ", source)

        self.assertIn("## Status\n\nAccepted", source)
        self.assertIn("approved capability invocation", normalized_source)
        self.assertIn("operation-scoped", normalized_source)
        self.assertIn("ephemerally", normalized_source)
        self.assertIn("does not receive a generic vault", normalized_source)
        self.assertIn('require_secret("api_key")', normalized_source)
        self.assertIn("invalidates the shared scope", normalized_source)

    def test_http_routes_do_not_expose_secret_read_routes(self) -> None:
        forbidden_route_paths = (
            "/api/v1/secrets/read",
            "/api/v1/connection-secret-read",
        )
        secret_ref_read_route_pattern = re.compile(r"^/api/v1/secrets/\{[^}/]+\}$")
        offenders = []

        for path in http_route_source_paths():
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                if (
                    any(
                        route_path == forbidden_route_path
                        or route_path.startswith(f"{forbidden_route_path}/")
                        for forbidden_route_path in forbidden_route_paths
                    )
                    or (
                        route_path.startswith("/api/v1/connections/")
                        and "secrets/read" in route_path
                    )
                    or (method == "get" and secret_ref_read_route_pattern.fullmatch(route_path))
                ):
                    offenders.append(
                        f"{display_path(path)} registers {method} secret read route {route_path}"
                    )

        self.assertEqual(offenders, [])

    def test_runtime_connection_context_stays_out_of_kernel_and_http_surfaces(
        self,
    ) -> None:
        forbidden_prefixes = (
            "branespace.surfaces",
            "branespace.app.server",
            "plugins",
            "branespace.plugins",
            "branespace.data_layer",
        )
        offenders = []

        for path in sorted(
            (PACKAGE_ROOT / "app/services/governance/connection_context").glob("*.py")
        ):
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )

        self.assertEqual(offenders, [])


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_first_party_connection_type_manifests_remain_source_only(self) -> None:
        expected = {
            "provider.anthropic": {
                "id": "ai.branespace.provider.anthropic",
                "connection_type_id": "ai.branespace.provider.anthropic.connection.account",
            },
            "provider.gemini": {
                "id": "ai.branespace.provider.gemini",
                "connection_type_id": "ai.branespace.provider.gemini.connection.account",
            },
            "search.brave": {
                "id": "ai.branespace.search.brave",
                "connection_type_id": "ai.branespace.search.brave.connection.account",
            },
            "channel.slack": {
                "id": "ai.branespace.channel.slack",
                "connection_type_id": "ai.branespace.channel.slack.connection.workspace",
            },
        }

        for plugin_dir, expectation in expected.items():
            with self.subTest(plugin_dir=plugin_dir):
                manifest_path = conformance_plugin_directory(plugin_dir) / "plugin.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                plugin_files = sorted(
                    str(path.relative_to(manifest_path.parent))
                    for path in manifest_path.parent.rglob("*")
                    if path.is_file() and "__pycache__" not in path.parts
                )

                self.assertEqual(plugin_files, ["plugin.json"])
                self.assertEqual(manifest["id"], expectation["id"])
                self.assertEqual(manifest["entrypoints"], {})
                self.assertEqual(manifest["capabilities"], {"provides": [], "requires": []})
                self.assertEqual(manifest["brane_types"], [])
                self.assertEqual(manifest["relation_types"], [])
                self.assertEqual(manifest["event_types"], [])
                self.assertEqual(manifest["projections"], [])
                self.assertEqual(manifest["streams"], [])
                self.assertEqual(manifest["migrations"], [])
                self.assertEqual(manifest["settings_schema"], {})
                self.assertEqual(len(manifest["connection_types"]), 1)
                self.assertEqual(
                    manifest["connection_types"][0]["id"],
                    expectation["connection_type_id"],
                )

    def test_connection_type_catalog_remains_runtime_settings_and_vault_inert(
        self,
    ) -> None:
        catalog_paths = (
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "connection_type_catalog.py",
            PACKAGE_ROOT / "app/services/extensions/management/activated_contracts/queries.py",
        )
        forbidden_imports = (
            "branespace.data_layer",
            "branespace.kernel.services.substrate.settings",
            "branespace.kernel.services.secrets",
            "branespace.kernel.services.capabilities.registry",
            "branespace.app.runtime.plugin_loader",
            "importlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_symbols = (
            "SecretVault",
            "SecretService",
            "SettingService",
            "SQLiteSettingStore",
            "ActiveCapabilityRegistry",
            "register_provider",
            "__import__",
            "compile",
            "eval",
            "exec",
        )

        offenders = []
        for path in catalog_paths:
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_imports):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])
