from __future__ import annotations

import ast
import unittest
from pathlib import Path

from tests.support.architecture.paths import (
    PACKAGE_ROOT,
    python_source_files,
)
from tests.support.architecture.source_references import (
    text_symbol_references,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_memory_active_generation_pin_resolver_reference_has_one_exact_coordinator(
        self,
    ) -> None:
        allowed_prefix = (
            "app",
            "services",
            "extensions",
            "runtime",
        )
        allowed_paths = {
            Path("app/services/memory/operation_coordination/active_generation/admission.py"),
            Path(
                "app/services/memory/operation_coordination/active_generation/binding_resolution.py"
            ),
            Path(
                "app/services/memory/operation_coordination/active_generation/"
                "participant_materialization.py"
            ),
            Path(
                "app/services/memory/operation_coordination/active_generation/"
                "profile_participant_admission.py"
            ),
        }
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if (
                relative_path.parts[: len(allowed_prefix)] == allowed_prefix
                or relative_path in allowed_paths
            ):
                continue
            offenders.extend(
                text_symbol_references(
                    path,
                    ("MemoryActiveGenerationPinResolverReference",),
                )
            )

        self.assertEqual(offenders, [])

    def test_memory_provider_database_composition_is_confined_to_exact_memory_bridges(
        self,
    ) -> None:
        allowed_prefix = ("app", "services", "memory", "provider_databases")
        allowed_paths = {
            Path("app/services/memory/operation_databases/database_facets.py"),
            Path("app/services/memory/operation_databases/profile_database_facets.py"),
            # This existing Memory owner validates the selected database facet
            # from its exact participant facts; the facet stays host-private.
            Path("app/services/memory/operation_coordination/plans/participant_facts.py"),
            Path("app/services/memory/operation_coordination/active_generation/admission.py"),
            Path(
                "app/services/memory/operation_coordination/active_generation/binding_resolution.py"
            ),
            Path("app/services/memory/operation_coordination/active_generation/lane_database.py"),
            Path(
                "app/services/memory/operation_coordination/active_generation/"
                "profile_database_admission.py"
            ),
            Path(
                "app/services/memory/operation_coordination/active_generation/"
                "profile_database_cleanup.py"
            ),
            Path(
                "app/services/memory/operation_coordination/active_generation/"
                "profile_participant_admission.py"
            ),
            Path(
                "app/services/memory/operation_coordination/active_generation/profile_validation.py"
            ),
            Path("app/services/memory/revectorizations/provider/context.py"),
            Path("app/services/memory/revectorizations/execution/reacquisition.py"),
            # ADR-121 gives one operation-specific runner the exact private facet.
            Path("app/services/memory/revectorizations/execution/runner.py"),
            # ADR-149 gives the dedicated local manager one exact private facet.
            Path("app/services/memory/management/service.py"),
        }
        internal_symbols = (
            "MemoryProviderDatabaseContext",
            "MemoryProviderDatabaseOperation",
            "MemoryProviderDatabaseOperationSnapshot",
            "MemoryProviderDatabaseSessionMode",
            "branespace.app.services.memory.provider_databases.dtos",
            "_PreparedMemoryProviderDatabase",
            "_PreparedMemoryActiveGenerationPinDatabase",
            "_open_memory_provider_database",
            "_prepare_memory_active_generation_pin_database",
            "_prepare_memory_revectorization_active_generation_pin_database",
            "_prepare_memory_provider_database",
            "_read_prepared_memory_active_generation_pin_database",
        )
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[: len(allowed_prefix)] == allowed_prefix:
                continue
            if relative_path in allowed_paths:
                continue
            offenders.extend(text_symbol_references(path, internal_symbols))

        facet_root = PACKAGE_ROOT / "app" / "services" / "memory" / "provider_databases"
        for path in sorted(facet_root.glob("*.py")):
            offenders.extend(
                text_symbol_references(
                    path,
                    (
                        "ProviderInvocationContext",
                        "branespace.app.cli",
                        "branespace.surfaces.http",
                    ),
                )
            )
        package_path = facet_root / "__init__.py"
        package_tree = ast.parse(package_path.read_text(encoding="utf-8"))
        package_statements = tuple(
            node
            for node in package_tree.body
            if not (
                isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            )
            and not (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "__all__"
                and isinstance(node.value, ast.Tuple)
                and not node.value.elts
            )
        )
        if package_statements:
            offenders.append(
                "memory/provider_databases/__init__.py must keep the raw Task 7 seam private"
            )

        for path in sorted(facet_root.glob("*.py")):
            offenders.extend(
                text_symbol_references(
                    path,
                    ("branespace.app.services.memory.operation_databases.database_facets",),
                )
            )

        self.assertEqual(offenders, [])

    def test_memory_profile_database_bridge_never_owns_lower_task_7_authority(self) -> None:
        path = (
            PACKAGE_ROOT
            / "app"
            / "services"
            / "memory"
            / "operation_databases"
            / "profile_database_facets.py"
        )
        tree = ast.parse(path.read_text(encoding="utf-8"))
        forbidden_package = "branespace.app.services.memory.provider_databases"
        forbidden_modules = {
            f"{forbidden_package}.commands",
            f"{forbidden_package}.queries",
        }
        forbidden_module_members = {
            "commands",
            "provider_databases",
            "queries",
        }
        forbidden_names = {
            "MemoryProviderDatabaseContext",
            "MemoryProviderDatabaseOperation",
            "_MemoryProfileProviderDatabaseOperation",
            "_PreparedMemoryProviderDatabase",
            "_PreparedMemoryProfileProviderDatabase",
            "_open_memory_provider_database",
            "_open_memory_profile_provider_database",
            "_prepare_memory_provider_database",
            "_prepare_memory_profile_provider_database",
            "_revalidate_prepared_memory_provider_database",
            "_revalidate_prepared_memory_profile_provider_database",
            "_profile_provider_database_for_claimed_effect",
        }
        offenders = []
        for node in ast.walk(tree):
            forbidden_reference = False
            if isinstance(node, ast.Import):
                forbidden_reference = any(
                    alias.name == forbidden_package or alias.name in forbidden_modules
                    for alias in node.names
                )
            elif isinstance(node, ast.ImportFrom):
                imported_names = {alias.name for alias in node.names}
                forbidden_reference = (
                    node.module in forbidden_modules
                    or (
                        node.module == forbidden_package
                        and bool(imported_names & (forbidden_module_members | forbidden_names))
                    )
                    or bool(imported_names & forbidden_names)
                    or (
                        node.module == "branespace.app.services.memory"
                        and "provider_databases" in imported_names
                    )
                )
            elif isinstance(node, ast.Name):
                forbidden_reference = node.id in forbidden_names
            elif isinstance(node, ast.Attribute):
                forbidden_reference = node.attr in (forbidden_module_members | forbidden_names)
            if forbidden_reference:
                offenders.append(f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}")

        self.assertEqual(offenders, [])

    def test_lower_profile_database_authority_is_confined_to_capsule_composition(self) -> None:
        allowed_prefix = ("app", "services", "memory", "provider_databases")
        allowed_paths = {
            Path("app/services/memory/operation_databases/profile_database_facets.py"),
            Path("app/services/memory/operation_coordination/active_generation/admission.py"),
            Path(
                "app/services/memory/operation_coordination/active_generation/binding_resolution.py"
            ),
            Path("app/services/memory/operation_coordination/active_generation/lane_database.py"),
            Path("app/services/memory/operation_coordination/active_generation/lane_state.py"),
            Path(
                "app/services/memory/operation_coordination/active_generation/"
                "profile_database_admission.py"
            ),
            Path(
                "app/services/memory/operation_coordination/active_generation/"
                "profile_database_cleanup.py"
            ),
            Path(
                "app/services/memory/operation_coordination/active_generation/profile_validation.py"
            ),
        }
        forbidden_names = {
            "_MemoryProfileProviderDatabaseOperation",
            "_PreparedMemoryProfileProviderDatabase",
            "_open_memory_profile_provider_database",
            "_prepare_memory_profile_provider_database",
            "_revalidate_prepared_memory_profile_provider_database",
        }
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if (
                relative_path.parts[: len(allowed_prefix)] == allowed_prefix
                or relative_path in allowed_paths
            ):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                referenced_names: tuple[str, ...] = ()
                if isinstance(node, ast.ImportFrom):
                    referenced_names = tuple(alias.name for alias in node.names)
                elif isinstance(node, ast.Name):
                    referenced_names = (node.id,)
                elif isinstance(node, ast.Attribute):
                    referenced_names = (node.attr,)
                if any(name in forbidden_names for name in referenced_names):
                    offenders.append(f"{relative_path}:{node.lineno}")

        self.assertEqual(offenders, [])
