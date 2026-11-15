from __future__ import annotations

import ast
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support.architecture.import_references import (
    import_references,
    import_references_with_package_context,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import (
    PACKAGE_ROOT,
    python_source_files,
)
from tests.support.architecture.source_references import (
    text_symbol_references,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_mounted_runtime_host_identity_is_confined_to_explicit_host_custody(self) -> None:
        allowed_paths = {
            Path("app/services/extensions/runtime/mounted/mount.py"),
            # The Memory-aware evidence leaf binds agent/model roles to one exact host.
            Path("app/services/agents/runs/memory_aware/outer_evidence.py"),
            # The composite owner revalidates that exact host before each effect.
            Path("app/services/agents/runs/memory_aware/execution.py"),
            # Final profile preparation revalidates every lane against that host.
            Path("app/services/agents/runs/memory_aware/profile_preparation.py"),
            # The private coordinator cross-checks the selected child against that host.
            Path("app/services/agents/runs/memory_aware/coordinator.py"),
            # ADR-123 confines all sequential raw host access to one private custody seam.
            Path("app/services/agents/runs/sequential/execution/host/custody.py"),
            # ADR-124 seals construction operators to one exact mounted host generation.
            Path("app/services/construction_flows/runtime_fence.py"),
            Path("app/services/memory/provider_databases/queries.py"),
            Path("app/services/memory/operation_databases/database_facets.py"),
            # Finalized profile coordination is sealed to one mounted host.
            Path("app/services/memory/operation_coordination/profiles/coordination.py"),
            # The nominal Recall/Observe pair seal owns one exact mounted host.
            Path("app/services/memory/operation_coordination/profiles/pair_currentness.py"),
            # Transient options are inspected from one exact mounted generation.
            Path("app") / "services" / "models" / "provider_options" / "queries.py",
            # ADR-131 binds one secret-capable account catalog read to that host.
            Path("app/services/models/provider_account_catalog/queries.py"),
            # ADR-133 compares and publishes one closed onboarding generation.
            Path("app/services/extensions/runtime/mounted/onboarding_expansion.py"),
            # ADR-121 binds cutover checks to the exact reacquired mounted host.
            Path("app/services/memory/revectorizations/provider/checkpoints.py"),
            # ADR-121 validates the exact mounted host before reacquiring a context.
            Path("app/services/memory/revectorizations/execution/reacquisition.py"),
            # ADR-121 validates one operation-specific recovery driver's host once.
            Path("app/services/memory/revectorizations/execution/driver.py"),
            # ADR-121 validates the host before one synchronous Job attempt.
            Path("app/services/memory/revectorizations/execution/runner.py"),
        }
        # These owners inspect the exact mounted result; they do not obtain raw
        # host identities or identity-matcher access.
        loading_result_paths = {
            # ADR-156: authority-affine query preparation, routing and currentness.
            Path("app/services/relevance/query/invocations.py"),
            Path("app/services/relevance/runtime/authority_local_readiness.py"),
            Path("app/services/relevance/query/preparation.py"),
            # ADR-161: host maintenance generation, planner and provider currentness.
            Path("app/services/relevance/maintenance/service.py"),
            Path("app/services/relevance/maintenance/planning.py"),
            Path("app/services/relevance/runtime/production.py"),
            # ADR-154: exact external-record provider route sealing and revalidation.
            Path("app/services/extensions/domain_records/external_authority_admission.py"),
            # ADR-159: saved finite Profile configuration, with live mounted custody.
            Path("app/services/agents/sequential_presets/function_tools.py"),
            Path("app/services/agents/sequential_presets/function_tool_choices.py"),
            Path("app/services/agents/tools/preparation/model.py"),
            Path("app/services/agents/tools/preparation/profile.py"),
            Path("app/services/agents/tools/preparation/options.py"),
            Path("app/services/agents/tools/preparation/agent.py"),
            # ADR-175's preparation observations compare the exact published host.
            Path("app/services/agents/tools/preparation/observations.py"),
            Path("app/services/extensions/domain_records/authority_ceremony.py"),
            Path("app/services/relevance/runtime/query_recovery.py"),
            Path("app/services/relevance/sources/catalog.py"),
            # ADR-148/159: exact native tool binding, options and invocation authority.
            Path("app/services/agents/tools/native/bound_invocations.py"),
            Path("app/services/agents/tools/native/provider_options.py"),
            # ADR-160: current OAuth provider/package/authorization joins before effects.
            Path("app/services/governance/authorizations/lifecycle/readiness.py"),
            Path("app/services/governance/authorizations/registration/setup.py"),
            Path("app/services/governance/authorizations/lifecycle/refresh.py"),
            Path("app/services/governance/authorizations/registration/selections.py"),
            Path("app/services/governance/authorizations/ceremony/discovery.py"),
            Path("app/services/governance/authorizations/registration/clients.py"),
            # ADR-159/160: command-local MCP catalog and authorization observations.
            Path("app/services/governance/connections/catalog/authority.py"),
            Path("app/services/governance/connections/catalog/client_options.py"),
            # Catalog refresh selects the current published comparison path.
            Path("app/services/governance/connections/catalog/discovery.py"),
            Path("app/services/governance/connections/catalog/runtime_observation.py"),
            Path("app/services/governance/connections/catalog/sources.py"),
            # ADR-016/118, amended by ADR-159: exact mounted generation invalidation.
            Path("app/services/extensions/runtime/mounted/mounted_currentness.py"),
        }
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path in allowed_paths:
                continue
            offenders.extend(
                text_symbol_references(
                    path,
                    (
                        "_MountedPluginRuntimeHostIdentity",
                        "_matches_host_identity",
                    )
                    + (
                        ()
                        if relative_path in loading_result_paths
                        else ("loading_result_for_host",)
                    ),
                )
            )

        self.assertEqual(offenders, [])

    def test_runtime_observation_catalog_does_not_admit_raw_identity_access(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            for relative_path, source, admitted in (
                ("app/services/relevance/query/invocations.py", "loading_result_for_host", True),
                (
                    "app/services/relevance/query/invocations.py",
                    "_MountedPluginRuntimeHostIdentity",
                    False,
                ),
                ("app/services/relevance/query/invocations.py", "_matches_host_identity", False),
                (
                    "app/services/governance/connections/catalog/discovery.py",
                    "loading_result_for_host",
                    True,
                ),
                (
                    "app/services/governance/connections/catalog/discovery.py",
                    "_MountedPluginRuntimeHostIdentity",
                    False,
                ),
                (
                    "app/services/governance/connections/catalog/discovery.py",
                    "_matches_host_identity",
                    False,
                ),
                ("app/services/unadmitted.py", "loading_result_for_host", False),
            ):
                path = root / relative_path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source, encoding="utf-8")
                with (
                    self.subTest(path=relative_path, source=source),
                    patch(f"{__name__}.PACKAGE_ROOT", root),
                    patch(f"{__name__}.python_source_files", return_value=(path,)),
                ):
                    if admitted:
                        self.test_mounted_runtime_host_identity_is_confined_to_explicit_host_custody()
                    else:
                        with self.assertRaises(AssertionError):
                            self.test_mounted_runtime_host_identity_is_confined_to_explicit_host_custody()


class MountedComputerResourcesArchitectureTests(unittest.TestCase):
    def test_verified_snapshot_importer_is_runtime_owned_and_feature_neutral(self) -> None:
        importer_path = PACKAGE_ROOT / "app" / "runtime" / "plugins/snapshot_imports.py"
        cache_path = importer_path.with_name("code_cache.py")
        branespace_imports = {
            reference.module_name
            for reference in import_references_with_package_context(importer_path, PACKAGE_ROOT)
            if reference.module_name.startswith("branespace.")
        }

        # ADR-118's verified snapshot compiler may reuse immutable compiled code;
        # the cache has no Branespace dependency, live module or provider owner.
        allowed_modules = (
            "branespace.app.runtime.plugins.artifacts",
            "branespace.app.runtime.plugins.code_cache",
        )
        self.assertTrue(branespace_imports)
        self.assertTrue(
            all(
                imports_forbidden_prefix(imported, allowed_modules)
                for imported in branespace_imports
            )
        )
        self.assertFalse(
            any(
                reference.module_name.startswith("branespace.")
                for reference in import_references_with_package_context(cache_path, PACKAGE_ROOT)
            )
        )
        source = importer_path.read_text(encoding="utf-8") + cache_path.read_text(encoding="utf-8")
        for forbidden in (
            "computer.execute",
            "ComputerSupervisor",
            "RuntimeRegistrationContext",
            "subprocess",
            "multiprocessing",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_computer_supervisor_recipe_is_primitive_and_service_neutral(self) -> None:
        recipe_path = PACKAGE_ROOT / "app" / "runtime" / "computer/recipe.py"
        branespace_imports = {
            reference.module_name
            for reference in import_references_with_package_context(recipe_path, PACKAGE_ROOT)
            if reference.module_name.startswith("branespace.")
        }

        self.assertTrue(branespace_imports)
        self.assertTrue(
            all(imported.startswith("branespace.kernel.domain.") for imported in branespace_imports)
        )
        source = recipe_path.read_text(encoding="utf-8")
        for forbidden in (
            "ProviderContractSidecarResult",
            "ProviderHandlerReference",
            "RuntimeRegistrationContext",
            "subprocess",
            "multiprocessing",
            "socket",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_trusted_computer_host_adapter_is_plugin_and_persistence_neutral(self) -> None:
        directory = PACKAGE_ROOT / "app" / "runtime" / "computer"
        allowed_roots = (
            "branespace.kernel.domain.computer.resources.resource_primitives",
            "branespace.app.runtime.computer.host",
            "branespace.app.runtime.computer.linux_host",
            "branespace.app.runtime.computer.windows_host",
        )
        paths = tuple(directory / name for name in ("host.py", "linux_host.py", "windows_host.py"))
        for path in paths:
            with self.subTest(path=path.name):
                references = import_references_with_package_context(path, PACKAGE_ROOT)
                self.assertFalse(
                    any(
                        reference.module_name.split(".")[0] == "subprocess"
                        for reference in references
                    )
                )
                branespace_imports = {
                    reference.module_name
                    for reference in references
                    if reference.module_name.startswith("branespace.")
                }
                self.assertEqual(
                    {
                        imported
                        for imported in branespace_imports
                        if not any(
                            imported == root or imported.startswith(f"{root}.")
                            for root in allowed_roots
                        )
                    },
                    set(),
                )
        source = "\n".join(path.read_text(encoding="utf-8") for path in paths)
        for forbidden in (
            "plugin_runtime",
            "branespace.data_layer",
            "branespace.surfaces",
            "branespace.app.server",
            "os.environ",
            "getenv",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_computer_mount_uses_only_the_exact_facet_and_host_scope(self) -> None:
        mount_path = PACKAGE_ROOT / "app/services/extensions/runtime/computer/computer_mounts.py"
        mount_paths = (
            mount_path,
            mount_path.with_name("computer_mount_state.py"),
            mount_path.with_name("computer_preparation_values.py"),
            mount_path.with_name("computer_resource_identity.py"),
            mount_path.with_name("computer_stop_evidence.py"),
        )
        self.assertEqual(len(mount_paths), 5)
        allowed_prefixes = (
            "branespace.app.runtime.computer.host",
            "branespace.app.runtime.computer.supervisor",
            "branespace.app.runtime.computer.close_evidence",
            "branespace.app.services.extensions.runtime.computer.computer_challenge_preparation_handoff",
            "branespace.app.services.extensions.runtime.facets.computer_facets",
            "branespace.app.services.extensions.runtime.computer.computer_mount_state",
            "branespace.app.services.extensions.runtime.computer.computer_preparation_values",
            "branespace.app.services.extensions.runtime.computer.computer_resource_identity",
            "branespace.app.services.extensions.runtime.computer.computer_stop_evidence",
            "branespace.app.services.extensions.runtime.mounted.scopes",
            "branespace.kernel.domain.computer.resources.computer_resources",
            "branespace.kernel.domain.computer.resources.execution_bindings",
            "branespace.kernel.domain.computer.resources.execution_limits_policies",
            "branespace.kernel.domain.computer.resources.resource_declarations",
            "branespace.kernel.domain.computer.resources.resource_descriptors",
            "branespace.kernel.domain.computer.resources.resource_primitives",
            "branespace.kernel.domain.computer.resources.resource_sealing",
            # ADR-163: stable logical selection identity, without invocation authority.
            "branespace.kernel.domain.computer.resources.resource_selections",
        )
        branespace_imports = {
            reference.module_name
            for mount_path in mount_paths
            for reference in import_references_with_package_context(mount_path, PACKAGE_ROOT)
            if reference.module_name.startswith("branespace.")
        }

        for imported in branespace_imports:
            self.assertTrue(
                any(
                    imported == prefix or imported.startswith(f"{prefix}.")
                    for prefix in allowed_prefixes
                )
            )
        source = "".join(path.read_text(encoding="utf-8") for path in mount_paths)
        for forbidden in (
            "load_plugin_runtime_providers",
            "PluginRuntimeLoadingResult",
            "provider_handlers",
            "ProviderHandlerReference",
            "supervisor_readiness_resolver",
            "ComputerSupervisorReadinessEvidence",
            "mark_supervisor",
            "dispatch",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

        supervisor_imports = {
            alias.name
            for mount_path in mount_paths
            for node in ast.walk(ast.parse(mount_path.read_text(encoding="utf-8")))
            if isinstance(node, ast.ImportFrom)
            and node.module == "branespace.app.runtime.computer.supervisor"
            for alias in node.names
        }
        self.assertEqual(
            supervisor_imports,
            {
                "ComputerProviderSupervisorLease",
                "ComputerProviderSupervisorManager",
                "ComputerProviderSupervisorProxy",
                "ComputerProviderSupervisorUnavailableError",
            },
        )

    def test_raw_host_principal_revision_stays_in_immediate_binding_composition(
        self,
    ) -> None:
        allowed_paths = {
            Path("app/runtime/computer/host.py"),
            Path("app/runtime/computer/linux_host.py"),
            Path("app/runtime/computer/windows_host.py"),
            Path("app/services/extensions/runtime/computer/computer_mount_state.py"),
        }
        offenders = []
        for path in (PACKAGE_ROOT / "app").rglob("*.py"):
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path in allowed_paths:
                continue
            if "host_principal_revision" in path.read_text(encoding="utf-8"):
                offenders.append(str(relative_path))

        self.assertEqual(offenders, [])

    def test_computer_facet_and_mount_capsule_are_not_package_root_exports(self) -> None:
        package_source = (PACKAGE_ROOT / "app/services/extensions/runtime/__init__.py").read_text(
            encoding="utf-8"
        )
        runtime_package_source = (PACKAGE_ROOT / "app" / "runtime" / "__init__.py").read_text(
            encoding="utf-8"
        )

        for forbidden in (
            "ComputerResourceOperationHandoff",
            "ComputerResourceOperationOutcomeUnknown",
            "ComputerResourcePreparationIdentity",
            "ComputerProviderRuntimeFacet",
            "ComputerResourceResolverReference",
            "ComputerSupervisorLaunchRecipe",
            "MountedComputerResourceCatalog",
            "MountedComputerResourceIdentityDrift",
            "MountedComputerResourceIdentityDriftCode",
            "PreparedComputerResource",
            "mount_computer_resources",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, package_source)
                self.assertNotIn(forbidden, runtime_package_source)


class DirectSupervisedComputerExecutionPacketArchitectureTests(unittest.TestCase):
    def test_shared_packet_verifier_has_only_pure_domain_dependencies(self) -> None:
        path = PACKAGE_ROOT / "app" / "services" / "computer_executions" / "approvals/packets.py"
        branespace_imports = {
            reference.module_name
            for reference in import_references(path)
            if reference.module_name.startswith("branespace.")
        }

        allowed_roots = (
            "branespace.kernel.domain.computer.executions.supervised_challenges",
            "branespace.kernel.domain.computer.executions.supervision_plans",
            "branespace.kernel.domain.computer.executions.supervision_primitives",
            "branespace.kernel.domain.computer.resources.computer_resources",
        )
        self.assertTrue(set(allowed_roots) <= branespace_imports)
        self.assertEqual(
            {
                imported
                for imported in branespace_imports
                if not any(
                    imported == root or imported.startswith(f"{root}.") for root in allowed_roots
                )
            },
            set(),
        )
        source = path.read_text(encoding="utf-8")
        for forbidden in (
            "branespace.data_layer",
            "plugin_runtime",
            "MountedComputerResource",
            "PreparedComputerResource",
            "ProviderContext",
            "local.cli",
            "local.http",
            "ExecuteSupervisedComputerCommand",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_direct_service_delegates_packet_proof_to_shared_verifier(self) -> None:
        path = PACKAGE_ROOT / "app" / "services" / "computer_executions" / "direct/lifecycle.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        execute_method = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "_execute_supervised"
        )
        execute_source = ast.get_source_segment(source, execute_method)
        self.assertIsNotNone(execute_source)
        assert execute_source is not None

        self.assertIn(
            "parse_unique_computer_execution_challenge_packet",
            execute_source,
        )
        self.assertIn(
            "verify_computer_execution_challenge_packet",
            execute_source,
        )
        for forbidden in (
            "parse_computer_execution_challenge_packet",
            "computer_execution_plan_commitment_matches",
            "ComputerExecutionPlan(",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, execute_source)


class DirectSupervisedComputerExecutionPresenterArchitectureTests(unittest.TestCase):
    def test_presenter_uses_only_terminal_packet_persistence_and_pure_domain_boundaries(
        self,
    ) -> None:
        path = PACKAGE_ROOT / "app" / "services" / "computer_executions" / "approvals/presenter.py"
        branespace_imports = {
            reference.module_name
            for reference in import_references(path)
            if reference.module_name.startswith("branespace.")
        }

        allowed_roots = (
            "branespace.app.runtime.computer.execution_terminal",
            "branespace.kernel.ports.agents.conversation_storage",
            "branespace.kernel.domain.capabilities.contract_encoding",
            "branespace.kernel.domain.computer.executions.supervised_challenges",
            "branespace.kernel.domain.computer.executions.supervision_primitives",
            "branespace.kernel.domain.substrate.json_values",
        )
        self.assertTrue(set(allowed_roots) <= branespace_imports)
        self.assertEqual(
            {
                imported
                for imported in branespace_imports
                if not any(
                    imported == root or imported.startswith(f"{root}.") for root in allowed_roots
                )
            },
            set(),
        )
        source = path.read_text(encoding="utf-8")
        for forbidden in (
            "branespace.data_layer",
            "branespace.surfaces",
            "computer_supervisor",
            "MountedComputerResource",
            "ComputerProvider",
            "process_gates",
            "plugin_runtime",
            "provider_context",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_controlling_terminal_runtime_has_only_private_console_dependencies(
        self,
    ) -> None:
        path = PACKAGE_ROOT / "app" / "runtime" / "computer/execution_terminal.py"
        branespace_imports = {
            reference.module_name
            for reference in import_references(path)
            if reference.module_name.startswith("branespace.")
        }

        self.assertEqual(
            branespace_imports,
            {
                "branespace.app.runtime.computer_windows.console",
                "branespace.app.runtime.computer_windows.console.open_windows_controlling_console",
            },
        )
        for filename, expected in (
            (
                "console.py",
                {
                    "branespace.app.runtime.computer",
                    "branespace.app.runtime.computer.execution_terminal",
                    "branespace.app.runtime.computer_windows.console_api",
                    "branespace.app.runtime.computer_windows.console_api.WindowsConsoleApi",
                },
            ),
            ("console_api.py", set()),
        ):
            native = PACKAGE_ROOT / "app/runtime/computer_windows" / filename
            self.assertEqual(
                {
                    reference.module_name
                    for reference in import_references_with_package_context(native, PACKAGE_ROOT)
                    if reference.module_name.startswith("branespace.")
                },
                expected,
            )
        source = path.read_text(encoding="utf-8")
        for forbidden in (
            "subprocess",
            "os.environ",
            "os.getenv",
            "plugin_runtime",
            "provider",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)


class DirectSupervisedComputerExecutionPersistenceArchitectureTests(unittest.TestCase):
    def test_persistence_port_accepts_only_closed_durable_record_types(self) -> None:
        port_path = PACKAGE_ROOT / "kernel" / "ports" / "computer" / "computer_executions.py"
        tree = ast.parse(port_path.read_text(encoding="utf-8"))
        imported_names = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.module
            in {
                "branespace.kernel.domain.computer.executions.execution_operations",
                "branespace.kernel.domain.computer.executions.execution_results",
                "branespace.kernel.domain.computer.executions.supervised_challenges",
            }
            for alias in node.names
        }

        self.assertEqual(
            imported_names,
            {
                "ComputerExecutionOperationInspection",
                "ComputerExecutionOperationRecord",
                "ComputerSupervisedAuthority",
                "ComputerSupervisedChallenge",
            },
        )
        allowed_roots = (
            "branespace.kernel.domain.computer.executions.execution_operations",
            "branespace.kernel.domain.computer.executions.execution_results",
            "branespace.kernel.domain.computer.executions.supervised_challenges",
            "branespace.kernel.ports.substrate.transactions",
        )
        branespace_imports = {
            reference.module_name
            for reference in import_references(port_path)
            if reference.module_name.startswith("branespace.")
        }
        self.assertTrue(set(allowed_roots) <= branespace_imports)
        self.assertEqual(
            {
                imported
                for imported in branespace_imports
                if not any(
                    imported == root or imported.startswith(f"{root}.") for root in allowed_roots
                )
            },
            set(),
        )

    def test_sqlite_adapter_has_no_content_runtime_or_binding_import(self) -> None:
        adapter_root = PACKAGE_ROOT / "data_layer" / "sqlite" / "computer_executions"
        adapter_names = (
            "store.py",
            "records.py",
            "evidence.py",
            "evidence_rows.py",
            "shared_quarantine_evidence.py",
            "challenge_coordination.py",
        )
        adapter_paths = tuple(adapter_root / name for name in adapter_names)
        trees = tuple(ast.parse(path.read_text(encoding="utf-8")) for path in adapter_paths)
        branespace_imports = {
            reference.module_name
            for path in adapter_paths
            for reference in import_references(path)
            if reference.module_name.startswith("branespace.")
        }
        allowed_modules = {
            "branespace.data_layer.sqlite.agents.challenges.records",
            "branespace.data_layer.sqlite.computer_executions.evidence",
            "branespace.data_layer.sqlite.computer_executions.evidence_rows",
            "branespace.data_layer.sqlite.computer_executions.records",
            "branespace.data_layer.sqlite.computer_executions.shared_quarantine_evidence",
            "branespace.data_layer.sqlite.computer_executions.challenge_coordination",
            "branespace.data_layer.sqlite.substrate.events.store",
            "branespace.data_layer.sqlite.serialization.json_codec",
            "branespace.data_layer.sqlite.transactions.unit_of_work",
            "branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions",
            "branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges",
            "branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states",
            "branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata",
            # ADR-122/123: shared quarantine checks exact recorded Job/intent lineage.
            "branespace.kernel.domain.agents.sequential.contracts.sequential_recorded_job_metadata",
            "branespace.kernel.domain.computer.executions.execution_fact_primitives",
            "branespace.kernel.domain.computer.executions.execution_intent_facts",
            "branespace.kernel.domain.computer.executions.execution_operations",
            "branespace.kernel.domain.computer.executions.execution_results",
            "branespace.kernel.domain.computer.executions.execution_terminal_facts",
            "branespace.kernel.domain.computer.executions.supervised_challenges",
            "branespace.kernel.domain.computer.executions.supervision_primitives",
            "branespace.kernel.domain.substrate.events",
            "branespace.kernel.domain.extensions.runtime",
            "branespace.kernel.ports.computer.computer_executions",
            "branespace.kernel.ports.agents.sequential_run_challenges",
            "branespace.kernel.ports.substrate.transactions",
        }
        allowed_prefixes = tuple(allowed_modules)
        self.assertTrue(allowed_modules <= branespace_imports)
        self.assertTrue(
            all(imports_forbidden_prefix(name, allowed_prefixes) for name in branespace_imports)
        )
        fact_imports = {
            alias.name
            for tree in trees
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.module
            in {
                "branespace.kernel.domain.computer.executions.execution_fact_primitives",
                "branespace.kernel.domain.computer.executions.execution_intent_facts",
                "branespace.kernel.domain.computer.executions.execution_terminal_facts",
            }
            for alias in node.names
        }
        self.assertEqual(
            fact_imports,
            {
                "COMPUTER_EXECUTION_EVENT_SOURCE",
                "COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE",
                "COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE",
                "ComputerExecutionFactValidationError",
                "ComputerExecutionIntentFact",
                "ComputerExecutionTerminalFact",
                "parse_computer_execution_intent_fact",
                "parse_computer_execution_terminal_fact",
                "validate_computer_execution_intent_operation",
                "validate_computer_execution_terminal_operation",
            },
        )
        source = "\n".join(path.read_text(encoding="utf-8") for path in adapter_paths)
        self.assertNotIn("UNIQUE constraint failed", source)
        self.assertNotIn("SELECT *", source.upper())
        for forbidden in (
            "ComputerExecutionRequest",
            "ComputerExecutionResponse",
            "computer.resources.execution_bindings",
            "computer.resources.execution_limits_policies",
            "computer.resources.resource_declarations",
            "computer.resources.resource_descriptors",
            "computer.resources.resource_primitives",
            "computer.resources.resource_sealing",
            "plugin_runtime",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_baseline_allocates_only_execution_authority_and_reservation_tables(self) -> None:
        migration_path = (
            PACKAGE_ROOT / "data_layer/sqlite/migrations/baseline/0007_computer_execution.sql"
        )
        source = migration_path.read_text(encoding="utf-8")
        table_names = {
            match.group("name")
            for match in re.finditer(
                r"\bCREATE\s+TABLE\s+(?P<name>[a-z][a-z0-9_]*)",
                source,
                flags=re.IGNORECASE,
            )
        }

        self.assertEqual(
            table_names,
            {
                "computer_supervised_challenges",
                "computer_supervised_authorities",
                "computer_execution_operations",
                "computer_execution_physical_resource_reservations",
            },
        )
        for forbidden in (
            "computer_execution_bindings",
            "computer_execution_quarantines",
            "challenge_token",
            "token_hash",
            "request_json",
            "response_json",
            "binding_json",
            "stdout_bytes",
            "stderr_bytes",
            "exception_text",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)
