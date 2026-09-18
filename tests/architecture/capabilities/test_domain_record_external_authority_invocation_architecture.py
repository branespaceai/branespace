from __future__ import annotations

import ast
import unittest
from pathlib import Path

from tools.repository.repository_paths import REPOSITORY_ROOT

_PRELIGHT_PATH = (
    REPOSITORY_ROOT
    / "branespace"
    / "app"
    / "services"
    / "capabilities"
    / "invocation_preflights"
    / "queries.py"
)
_TRACE_PATH = (
    REPOSITORY_ROOT
    / "branespace"
    / "app"
    / "services"
    / "capabilities"
    / "invocation_traces"
    / "commands.py"
)
_DEDICATED_ROUTER_PATH = (
    REPOSITORY_ROOT / "branespace" / "app" / "services" / "domain_records" / "external_authority.py"
)
_DOMAIN_RECORD_SERVICE_ROOT = _DEDICATED_ROUTER_PATH.parent
_CAPABILITY_IDENTITIES = (
    (
        "branespace.kernel.domain.domain_records.external_authority",
        "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME",
    ),
    (
        "branespace.kernel.domain.domain_records.plugin_local_authority",
        "DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME",
    ),
    (
        "branespace.kernel.domain.relevance.query_v1",
        "RELEVANCE_QUERY_CAPABILITY_NAME",
    ),
)


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _assigned_names(tree: ast.Module, target_name: str) -> frozenset[str]:
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(
            isinstance(target, ast.Name) and target.id == target_name for target in node.targets
        ):
            continue
        return frozenset(child.id for child in ast.walk(node.value) if isinstance(child, ast.Name))
    raise AssertionError(f"missing assignment for {target_name}")


def _imports(tree: ast.Module) -> tuple[tuple[str, tuple[str, ...]], ...]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((alias.name, ()) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            found.append((node.module, tuple(alias.name for alias in node.names)))
    return tuple(found)


class ExternalDomainRecordAuthorityInvocationArchitectureTests(unittest.TestCase):
    def test_generic_and_trace_fences_share_the_kernel_owned_exact_identity(self) -> None:
        expectations = (
            (_PRELIGHT_PATH, "_GENERIC_CAPABILITY_INVOCATION_EXCLUSIONS"),
            (_TRACE_PATH, "_DEDICATED_NON_GENERIC_TRACE_CAPABILITIES"),
        )
        for path, assignment_name in expectations:
            with self.subTest(path=path, assignment_name=assignment_name):
                tree = _tree(path)
                imports = _imports(tree)
                assigned = _assigned_names(tree, assignment_name)
                for owner, constant in _CAPABILITY_IDENTITIES:
                    with self.subTest(owner=owner, constant=constant):
                        owner_imports = tuple(names for module, names in imports if module == owner)
                        self.assertEqual(owner_imports, ((constant,),))
                        self.assertIn(constant, assigned)

    def test_generic_surfaces_do_not_import_or_dispatch_the_dedicated_router(self) -> None:
        generic_root = REPOSITORY_ROOT / "branespace" / "app" / "services" / "capabilities"
        forbidden_module = "branespace.app.services.domain_records.external_authority"
        for path in sorted(generic_root.rglob("*.py")):
            with self.subTest(path=path):
                modules = tuple(module for module, _names in _imports(_tree(path)))
                self.assertNotIn(forbidden_module, modules)

    def test_only_the_dedicated_domain_record_router_crosses_its_handler_seal(self) -> None:
        handler_accesses = []
        for path in sorted(_DOMAIN_RECORD_SERVICE_ROOT.glob("*.py")):
            for node in ast.walk(_tree(path)):
                if isinstance(node, ast.Attribute) and node.attr == "_handler_callable":
                    handler_accesses.append(path)
        self.assertTrue(handler_accesses)
        self.assertEqual(set(handler_accesses), {_DEDICATED_ROUTER_PATH})

        dedicated_calls = {
            node.func.id
            for node in ast.walk(_tree(_DEDICATED_ROUTER_PATH))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertTrue(
            {
                "invoke_capability_provider",
                "invoke_capability_provider_with_trace",
                "invoke_prepared_capability_provider",
                "invoke_provider_handler",
            }.isdisjoint(dedicated_calls)
        )


if __name__ == "__main__":
    unittest.main()
