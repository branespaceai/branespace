from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support.architecture.adr_corpus import ADR_DIRECTORY
from tests.support.architecture.boundary_references import (
    forbidden_call_references,
    runtime_loading_symbol_references,
)
from tests.support.architecture.import_references import (
    import_references,
    imported_module_names,
    imported_symbol_names,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import (
    HTTP_FEATURES_ROOT,
    PACKAGE_ROOT,
    python_source_files,
    write_temporary_source,
)
from tests.support.architecture.source_references import (
    text_symbol_references,
)


def _worker_has_unadmitted_service_access(source: str, *, allow_context_builder: bool) -> bool:
    """Admit only ADR-159's exact child facade import, not other service access."""

    tree = ast.parse(source)
    if allow_context_builder:
        tree.body = [
            node
            for node in tree.body
            if not (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module == "branespace.app.services.agents.tools.execution.worker_context"
                and len(node.names) == 1
                and node.names[0].name == "_build_function_tool_worker_context"
                and node.names[0].asname is None
            )
        ]
    return "branespace.app.services" in ast.unparse(tree)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_lifecycle_busy_admission_is_explicit_and_not_a_cross_process_claim(self):
        surface_decisions = ADR_DIRECTORY / "decisions/surfaces"

        def normalized(path: Path) -> str:
            return " ".join(path.read_text(encoding="utf-8").split())

        http = normalized(
            surface_decisions
            / "ADR-040-local-http-command-authority-and-bounded-idempotency-registry.md"
        )
        rollover = normalized(
            surface_decisions / "ADR-164-supervisor-owned-controlled-runtime-generation-rollover.md"
        )
        register = normalized(ADR_DIRECTORY / "README.md")
        self.assertIn("2026-09-24", http)
        self.assertIn("definite pre-effect 422", http)
        self.assertIn("plugin.agent_activity", http)
        self.assertIn("complete lifecycle command share one host-owned gate", http)
        self.assertIn("CLI lifecycle administration", http)
        self.assertIn("ADR-040's 2026-09-24", rollover)
        self.assertIn("ADR-040's 2026-09-24", register)

    def test_sequential_agent_worker_bootstrap_is_private_and_profile_specific(self) -> None:
        runtime_root = PACKAGE_ROOT / "app" / "runtime"
        recipe_path = runtime_root / "agent_worker/recipe.py"
        protocol_path = runtime_root / "agent_worker/protocol.py"
        process_path = runtime_root / "agent_worker/process.py"
        parent_path = runtime_root / "agent_worker/session.py"
        diagnostics_path = runtime_root / "agent_worker/diagnostics.py"

        recipe_imports = imported_module_names(recipe_path)
        self.assertTrue(recipe_imports)
        self.assertTrue(
            all(
                not imported.startswith("branespace.")
                or imported.startswith("branespace.kernel.domain.")
                for imported in recipe_imports
            )
        )
        combined_source = "".join(
            path.read_text(encoding="utf-8")
            for path in (recipe_path, protocol_path, process_path, parent_path)
        )
        for path in (
            recipe_path,
            protocol_path,
            process_path,
            parent_path,
            diagnostics_path,
        ):
            self.assertFalse(
                _worker_has_unadmitted_service_access(
                    path.read_text(encoding="utf-8"), allow_context_builder=path == process_path
                ),
                str(path),
            )
        # ADR-159 adds a profile-specific child facade over the existing guarded
        # transport. V4 shares only its inert sequencing/value validators; it
        # has no service composition or persistence dependencies.
        context_path = PACKAGE_ROOT / "app/services/agents/tools/execution/worker_context.py"
        self.assertTrue(
            all(
                not imported.startswith("branespace.")
                or imported.startswith("branespace.kernel.domain.")
                or imports_forbidden_prefix(
                    imported, ("branespace.app.runtime.agent_worker.context",)
                )
                or imported
                in {
                    "branespace.app.services.agents.tools.execution.protocol",
                    "branespace.app.services.agents.tools.execution.protocol.OPERATION_CALLBACKS",
                    "branespace.app.services.agents.tools.execution.protocol.operation_proposal_from_frame",
                    "branespace.app.services.agents.tools.execution.protocol.require_operation_callback",
                    "branespace.plugin_api.runtime.agent_tool_execution_context_v1.unified",
                    "branespace.plugin_api.runtime.agent_tool_execution_context_v1.unified.UnifiedToolModelCallbackResult",
                }
                for imported in imported_module_names(context_path)
            )
        )
        for forbidden in (
            "branespace.data_layer",
            "branespace.surfaces",
            "RuntimeRegistrationContext",
            "ProviderHandlerReference",
            "generic_capability",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, combined_source)

        parent_source = parent_path.read_text(encoding="utf-8")
        self.assertNotIn("importlib", parent_source)
        self.assertNotIn("runtime_import_scope", parent_source)
        self.assertIn('"-I"', parent_source)
        self.assertIn('"-B"', parent_source)

        process_tree = ast.parse(process_path.read_text(encoding="utf-8"))
        direct_handler_calls = [
            node
            for node in ast.walk(process_tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "handler"
        ]
        semantic_invokers = [
            node
            for node in process_tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_invoke_semantic_handler"
        ]
        self.assertEqual(len(semantic_invokers), 1)
        semantic_handler_calls = [
            node
            for node in ast.walk(semantic_invokers[0])
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "handler"
        ]
        self.assertEqual(direct_handler_calls, semantic_handler_calls)
        self.assertEqual(len(semantic_handler_calls), 1)
        self.assertEqual(len(semantic_handler_calls[0].args), 2)
        self.assertEqual(
            [
                argument.id
                for argument in semantic_handler_calls[0].args
                if isinstance(argument, ast.Name)
            ],
            ["request", "context"],
        )
        self.assertEqual(semantic_handler_calls[0].keywords, [])

        from branespace.app.runtime.agent_worker.protocol import _LAUNCH_FIELDS

        self.assertEqual(
            _LAUNCH_FIELDS
            & {
                "request",
                "settings",
                "plan",
                "callback_authority",
                "goal",
                "model",
                "memory",
                "computer",
            },
            frozenset(),
        )
        runtime_init = (runtime_root / "__init__.py").read_text(encoding="utf-8")
        self.assertNotIn("agent_run_worker", runtime_init)

    def test_worker_context_import_admission_does_not_admit_other_service_access(self) -> None:
        admitted = (
            "from branespace.app.services.agents.tools.execution.worker_context "
            "import _build_function_tool_worker_context\n"
        )
        self.assertFalse(
            _worker_has_unadmitted_service_access(admitted, allow_context_builder=True)
        )
        self.assertTrue(
            _worker_has_unadmitted_service_access(admitted, allow_context_builder=False)
        )
        for source in (
            admitted.replace("_build_function_tool_worker_context", "other_service"),
            admitted.replace("execution.worker_context", "preparation.tools"),
            admitted + "import branespace.app.services.extensions.runtime.loader\n",
            admitted + '__import__("branespace.app.services.extensions.runtime.loader")\n',
        ):
            with self.subTest(source=source):
                self.assertTrue(
                    _worker_has_unadmitted_service_access(source, allow_context_builder=True)
                )

    def test_activation_paths_do_not_populate_active_capability_registry_or_load_runtime(
        self,
    ) -> None:
        activation_paths = (
            PACKAGE_ROOT / "kernel" / "services" / "extensions" / "plugins" / "activation.py",
            PACKAGE_ROOT / "app/services/extensions/management/lifecycle/commands.py",
        )
        forbidden_symbols = (
            "ActiveCapabilityRegistry",
            "from_active_manifests",
            "register_active_manifest",
            "__import__",
            "importlib",
            "runpy",
            "subprocess",
        )
        offenders = []

        for path in activation_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_activated_contract_paths_do_not_populate_active_providers_or_load_runtime(
        self,
    ) -> None:
        activated_contract_paths = (
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "activated_contracts.py",
            PACKAGE_ROOT / "app/services/extensions/management/activated_contracts/__init__.py",
            PACKAGE_ROOT / "app/services/extensions/management/activated_contracts/dtos.py",
            PACKAGE_ROOT / "app/services/extensions/management/activated_contracts/queries.py",
            PACKAGE_ROOT / "app/server/features/extensions/plugin_management/composition.py",
            HTTP_FEATURES_ROOT / "extensions/plugin_management/contracts.py",
            HTTP_FEATURES_ROOT / "extensions/plugin_management/catalog_schemas.py",
            HTTP_FEATURES_ROOT / "extensions/plugin_management/routes.py",
        )
        forbidden_symbols = (
            "ActiveCapabilityRegistry",
            "from_active_manifests",
            "register_active_manifest",
            "__import__",
            "importlib",
            "runpy",
            "subprocess",
            "connect_plugin_database",
            "load_plugin_migrations",
            "run_plugin_migrations",
        )
        offenders = []

        for path in activated_contract_paths:
            if not path.exists():
                continue
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_runtime_loading_imports_are_confined_to_admitted_composition_paths(self) -> None:
        allowed_runtime_paths = {
            # ADR-122 admits its verified snapshot loader and only the exact
            # dedicated supervisor runtime-process symbol owners under app/runtime.
            Path("app/runtime/plugins/snapshot_imports.py"),
            # ADR-016/118: callback-owned imports from the same verified snapshot.
            Path("app/runtime/plugins/private_modules.py"),
            Path("app/runtime/computer/supervisor.py"),
            Path("app/runtime/computer/process.py"),
            Path("app/runtime/computer/proxy.py"),
            Path("app/runtime/computer/worker.py"),
            # ADR-123 admits only this closed, profile-specific worker bootstrap.
            Path("app/runtime/agent_worker/session.py"),
            Path("app/runtime/agent_worker/evidence.py"),
            Path("app/runtime/agent_worker/process.py"),
            Path("app/runtime/agent_worker/protocol.py"),
            Path("app/runtime/agent_worker/recipe.py"),
        }
        allowed_subprocess_paths = {
            # ADR-174/175: the concrete storage adapter owns bounded native
            # archive processes under the independent maintenance authority.
            # This admits subprocess custody only, never dynamic plugin loading.
            Path("data_layer/postgresql/database/native_tools.py"),
            Path("data_layer/mysql/runtime/archive.py"),
            Path("data_layer/sqlserver/runtime/archive.py"),
            # ADR-174: issuer and managed-service HTTPS share this exact bounded
            # request worker owner for DNS/TLS/cancellation custody.
            Path("app/runtime/managed/issuer_transport.py"),
            # ADR-162/164: exact Core/Shell bootstrap and child-process custody.
            Path("app/runtime/web_shell/supervisor.py"),
            Path("app/runtime/web_shell/processes.py"),
            # ADR-162: exact application lease transfer, native package-consumer
            # inventory and settled replacement guard. Subprocess custody only;
            # these files remain subject to the dynamic plugin-loading guard.
            Path("app/runtime/custody/application.py"),
            Path("app/runtime/custody/registrations.py"),
            Path("app/runtime/custody/application_guard.py"),
            # ADR-162 gives the desktop the reviewed native package handoff below.
            Path("app/runtime/desktop/application.py"),
            # ADR-162: signed app checks, native startup managers and admitted
            # OS/ABI observations. These are not plugin import entry points.
            Path("app/runtime/desktop/bundles.py"),
            Path("app/runtime/desktop/launchd.py"),
            Path("app/runtime/desktop/systemd.py"),
            Path("app/runtime/desktop/windows.py"),
            Path("app/runtime/web_shell/runtime_support.py"),
            # ADR-123: the Agent host adapts exact native job and process custody.
            Path("app/runtime/agent_worker/windows.py"),
            # Windows computer-worker native custody uses list2cmdline only.
            Path("app/runtime/computer_windows/native.py"),
            # ADR-160: bounded old-owner liveness evidence before credential closure.
            Path("app/runtime/oauth/writer_owner.py"),
        }
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path in allowed_runtime_paths:
                continue
            offenders.extend(
                runtime_loading_symbol_references(
                    path,
                    allow_subprocess=relative_path in allowed_subprocess_paths,
                    # ADR-175 native adapters compose their own database modules.
                    # Arbitrary/relative/plugin imports remain forbidden here.
                    allow_storage_imports=relative_path.parts[0] == "data_layer",
                )
            )

        self.assertEqual(offenders, [])

        desktop = PACKAGE_ROOT / "app/runtime/desktop/application.py"
        tree = ast.parse(desktop.read_text(encoding="utf-8"))
        (update,) = (
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "launch_application_update"
        )
        imports = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
            and (
                getattr(node, "module", None) == "subprocess"
                or any(alias.name == "subprocess" for alias in node.names)
            )
        ]
        self.assertEqual([ast.unparse(node) for node in imports], ["import subprocess"])
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        owner_nodes = set(ast.walk(update))
        uses = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Name) and node.id == "subprocess"
        ]
        self.assertTrue(all(node in owner_nodes for node in uses))
        self.assertCountEqual(
            [ast.unparse(parents[node]) for node in uses],
            ["subprocess.Popen", "subprocess.DEVNULL", "subprocess.DEVNULL", "subprocess.DEVNULL"],
        )

    def test_runtime_directory_cannot_hide_unadmitted_dynamic_imports(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "app/services/extensions/runtime/new_owner.py"
            source.parent.mkdir(parents=True)
            source.write_text("import importlib\nimportlib.import_module(module_name)\n")
            with (
                patch(__name__ + ".PACKAGE_ROOT", root),
                patch(__name__ + ".python_source_files", return_value=(source,)),
                self.assertRaises(AssertionError),
            ):
                self.test_runtime_loading_imports_are_confined_to_admitted_composition_paths()

    def test_windows_artifact_staging_preserves_closed_native_custody(self) -> None:
        adr = (
            ADR_DIRECTORY
            / "decisions/extensions"
            / "ADR-118-activated-runtime-artifact-revision-and-provider-contract-sidecar-boundary.md"
        ).read_text(encoding="utf-8")
        companion = (
            ADR_DIRECTORY
            / "companions/2026-07-11-runtime-artifact-revision-and-provider-contract-sidecar.md"
        ).read_text(encoding="utf-8")
        self.assertLessEqual(len(adr.splitlines()), 400)
        self.assertIn("In-place amended on 2026-09-30 with owner approval", adr)
        normalized = " ".join(companion.split())
        for clause in (
            "Windows does not reinterpret an existing POSIX revision",
            "a drive letter is not sufficient evidence",
            "do not case-fold, trim, or rewrite the artifact identity",
            "named streams are not admitted",
            "`NtCreateFile` relative to the retained parent directory handle",
            "Reject every reparse attribute",
            "Sharing is not proof against ACL mutation",
            "case-insensitive `.exe`, `.com`, `.bat`, or `.cmd` suffix",
            "non-impersonating process user SID as owner",
            "an impersonating thread",
            "exactly two non-inherited allow ACEs",
            "Acquire required write/security/delete handles before sealing",
            "close its child creation handles",
            "must not trigger deletion through the former temporary handle",
            "`FlushFileBuffers`",
            "`FileRenameInfo`, replacement disabled",
            "no missing stage is reconstructed from mutable source",
            "does not claim directory-fsync or power-loss durability",
            "mocks cannot establish these properties",
        ):
            self.assertIn(clause, normalized)
        register = (ADR_DIRECTORY / "README.md").read_text(encoding="utf-8")
        self.assertIn("2026-09-30 Windows amendment", register)

    def test_private_snapshot_imports_preserve_exact_authority_and_worker_provenance(self) -> None:
        from tools.repository.repository_paths import REPOSITORY_ROOT

        paths = (
            "docs/adr/decisions/extensions/ADR-016-runtime-loading-produces-active-provider-descriptors.md",
            "docs/adr/decisions/extensions/ADR-118-activated-runtime-artifact-revision-and-provider-contract-sidecar-boundary.md",
        )
        for relative in paths:
            document = (REPOSITORY_ROOT / relative).read_text(encoding="utf-8")
            self.assertIn("Accepted", document)
            self.assertIn("Clarified on 2026-09-25", document)
            self.assertIn("private", document)
            self.assertIn("provenance", document)
        companion = (
            REPOSITORY_ROOT
            / "docs/adr/companions/2026-07-11-runtime-artifact-revision-and-provider-contract-sidecar.md"
        ).read_text(encoding="utf-8")
        self.assertIn("clean-exec worker bootstrap retains its isolated", companion)
        self.assertIn("exact compiled-code provenance", companion)
        self.assertIn("permission, provider, or execution authority", companion)

    def test_subprocess_custody_admission_retains_dynamic_runtime_loading_guard(self) -> None:
        process_source = (
            "import subprocess as child\n"
            "from subprocess import run as launch\n"
            "child.Popen(command)\n"
            "launch(command)\n"
        )
        process_path = write_temporary_source(process_source)
        self.assertTrue(runtime_loading_symbol_references(process_path))
        self.assertEqual(runtime_loading_symbol_references(process_path, allow_subprocess=True), ())
        for source, expected in (
            (
                'import importlib as loader\nloader.import_module("plugin")\n',
                "importlib.import_module",
            ),
            (
                'from importlib import import_module as load\nload("plugin")\n',
                "importlib.import_module",
            ),
            ('__import__("plugin")\n', "__import__"),
            ('import runpy as runner\nrunner.run_module("plugin")\n', "runpy"),
            ('from runpy import run_path as execute\nexecute("plugin.py")\n', "runpy"),
        ):
            with self.subTest(source=source):
                offenders = runtime_loading_symbol_references(
                    write_temporary_source(process_source + source), allow_subprocess=True
                )
                self.assertTrue(any(expected in offender for offender in offenders), offenders)

    def test_provider_handler_callables_stay_confined_to_app_plugin_runtime_service(
        self,
    ) -> None:
        allowed_prefix = (
            "app",
            "services",
            "extensions",
            "runtime",
        )
        allowed_paths = {
            Path("app/services/governance/capabilities/invocations/queries.py"),
            # ADR-016: exact handler selection within the existing invocation owner.
            Path("app/services/governance/capabilities/invocations/handler_selection.py"),
            # ADR-016: the selected handler executes only through this existing
            # capability-admission, currentness and scoped-context membrane.
            Path("app/services/governance/capabilities/invocations/membrane.py"),
            # ADR-081/095 (2026-10-25): exact model request measurement and
            # separately authorized compaction/summary bindings. These retain
            # selected handler custody; they do not load or elect plugin code.
            Path("app/services/models/context/provider.py"),
            Path("app/services/models/context/measurement.py"),
            Path("app/services/models/context/summary.py"),
            Path("app/services/models/context/composition.py"),
            # ADR-116 derives and revalidates the dedicated agent/model binding here.
            Path("app/services/agents/runs/core/bindings.py"),
            Path("app/services/agents/runs/memory_aware/outer_evidence.py"),
            Path("app/services/agents/runs/memory_aware/outer_evidence_values.py"),
            # ADR-123 rejects an ordinary handler through one exact host-custody seam.
            Path("app/services/agents/runs/sequential/execution/host/custody.py"),
            # ADR-125 seals one exact selected-v2 handler during private preflight.
            Path("app/services/agents/runs/sequential/construction/preparation/preflight.py"),
            # ADR-124 binds and revalidates exact handlers in private flow custody.
            Path("app/services/construction_flows/operator_bindings.py"),
            Path("app/services/construction_flows/operator_evidence.py"),
            # ADR-121 derives the exact Memory provider database facet binding here.
            Path("app/services/memory/provider_databases/queries.py"),
            # ADR-121 prepares and revalidates the exact selected Memory handler here.
            Path("app/services/memory/operation_coordination/plans/currentness.py"),
            Path("app/services/memory/operation_coordination/plans/models.py"),
            Path("app/services/memory/operation_coordination/plans/runtime_evidence.py"),
            # ADR-121 reacquires the exact Job-bound Memory handler here.
            Path("app/services/memory/revectorizations/execution/reacquisition.py"),
            # ADR-121/123: the bound Memory pair retains and rechecks opaque
            # retention-handler identity; this preparation never invokes it.
            Path("app/services/agents/runs/sequential/memory/preparation/child_authority.py"),
            # ADR-131 revalidates one exact provider handler before its bounded
            # account-scoped metadata read; it never invokes that handler.
            Path("app/services/models/provider_account_catalog/queries.py"),
            # ADR-159's immutable Profile metadata preserves mounted handler
            # identity as opaque custody; this owner does not invoke handlers.
            Path("app/services/agents/tools/preparation/snapshot.py"),
            # ADR-156/161: sealed, authority-affine Relevance invocation and currentness.
            Path("app/services/relevance/query/invocations.py"),
            # ADR-156: the membrane's selected handler receives this sealed,
            # operation-bound context wrapper, revoked when the callback exits.
            Path("app/services/relevance/runtime/query_invocation.py"),
            Path("app/services/relevance/sources/routes.py"),
            # ADR-170: exact channel selection enters the existing invocation
            # membrane with live route/operation custody and registered contracts.
            Path("app/services/governance/remote_channels/commands.py"),
            # ADR-159: exact finite Profile preparation, current selection and invocation.
            Path("app/services/agents/tools/preparation/model.py"),
            Path("app/services/agents/tools/authority/admission.py"),
            Path("app/services/agents/tools/preparation/tools.py"),
            Path("app/services/agents/tools/native/bound_invocations.py"),
            Path("app/services/agents/tools/native/provider_options.py"),
            # ADR-159: prepared MCP catalog metadata retains exact opaque handler custody.
            Path("app/services/governance/connections/catalog/bindings.py"),
            # ADR-121/159: detached Recall/Observe configuration preserves opaque identity.
            Path("app/services/memory/operation_authority/prepared_pair_snapshot.py"),
        }
        forbidden_symbols = (
            "ProviderHandlerReference",
            "ProviderHandler",
            "provider_handlers",
        )
        # ADR-071/159 resolves one registered model leaf for reviewed model checks.
        # ADR-123 compares a previously sealed native tool with the same mounted snapshot.
        # Neither owner calls a provider handler or elects another implementation.
        handler_reads = {
            Path("app/services/agents/tools/native/model_checks.py"): (
                "model_check_route",
                "runtime.provider_handlers",
                {"callable(handler.handler)", "handler=route.handler"},
                ("ProviderHandlerReference,", "handler: ProviderHandlerReference"),
            ),
            Path("app/services/agents/runs/sequential/execution/currentness/runtime.py"): (
                "_inspect_sequential_native_tool_runtime_currentness",
                "fresh.provider_handlers",
                {"(resolved.handler, fresh.provider_handlers)"},
                (),
            ),
        }
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path in handler_reads:
                source = path.read_text(encoding="utf-8")
                tree = ast.parse(source)
                function_name, expression, expected_uses, declarations = handler_reads[
                    relative_path
                ]
                self.assertEqual(source.count("provider_handlers"), 1)
                self.assertCountEqual(
                    [line.strip() for line in source.splitlines() if "ProviderHandler" in line],
                    declarations,
                )
                (owner,) = [
                    node
                    for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == function_name
                ]
                parents = {
                    child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)
                }
                reads = [
                    node
                    for node in parents
                    if isinstance(node, ast.Attribute) and node.attr == "provider_handlers"
                ]
                self.assertEqual([ast.unparse(node) for node in reads], [expression])
                self.assertIn(reads[0], set(ast.walk(owner)))
                uses = [
                    ast.unparse(parent)
                    for node, parent in parents.items()
                    if isinstance(node, ast.Attribute) and node.attr == "handler"
                ]
                self.assertCountEqual(uses, expected_uses)
                for node, parent in parents.items():
                    if (
                        isinstance(node, ast.keyword)
                        and ast.unparse(node) == "handler=route.handler"
                    ):
                        self.assertIsInstance(parent, ast.Call)
                        self.assertEqual(ast.unparse(parent.func), "ModelMeasurementSession")
                continue
            if relative_path.parts[: len(allowed_prefix)] == allowed_prefix:
                continue
            if relative_path in allowed_paths:
                continue
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_kernel_data_and_surfaces_do_not_import_plugin_runtime_loader(self) -> None:
        forbidden_prefixes = ("branespace.app.services.extensions.runtime",)
        boundary_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            PACKAGE_ROOT / "surfaces",
        )
        offenders = []

        for root in boundary_roots:
            for path in root.rglob("*.py"):
                for reference in import_references(path):
                    if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                        offenders.append(
                            f"{path.relative_to(PACKAGE_ROOT)} imports "
                            f"{reference.module_name} on line {reference.lineno}"
                        )

        self.assertEqual(offenders, [])

    def test_source_activation_and_activated_contract_paths_do_not_runtime_load(self) -> None:
        inert_paths = (
            PACKAGE_ROOT / "app" / "runtime" / "plugins/manifest_io.py",
            PACKAGE_ROOT / "app" / "runtime" / "plugins/sources.py",
            PACKAGE_ROOT / "app/services/extensions/management/lifecycle/commands.py",
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "activation_preflight.py",
            PACKAGE_ROOT / "kernel" / "services" / "extensions" / "plugins" / "activation.py",
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "activated_contracts.py",
            PACKAGE_ROOT / "app/services/extensions/management/activated_contracts/queries.py",
        )
        forbidden_symbols = (
            "load_plugin_runtime_providers",
            "RuntimeRegistrationContext",
            "importlib",
            "__import__",
            "runpy",
            "subprocess",
        )
        offenders = []

        for path in inert_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_kernel_activation_does_not_import_plugin_migration_sqlite_boundary(self) -> None:
        activation_path = (
            PACKAGE_ROOT / "kernel" / "services" / "extensions" / "plugins" / "activation.py"
        )
        forbidden_symbols = (
            "branespace.data_layer",
            "connect_plugin_database",
            "load_plugin_migrations",
            "plugin_database_path",
            "run_plugin_migrations",
        )
        text = activation_path.read_text(encoding="utf-8")
        offenders = [
            forbidden_symbol for forbidden_symbol in forbidden_symbols if forbidden_symbol in text
        ]

        self.assertEqual(offenders, [])

    def test_no_plugin_phase_or_activated_contract_projection_table_or_lifecycle_cache_is_declared(
        self,
    ) -> None:
        migration_root = PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations"
        forbidden_symbols = (
            "activated_plugin_contracts",
            "activated_contracts",
            "plugin_phase_status",
            "projection_phase",
        )
        offenders = []

        for path in sorted(migration_root.rglob("*.sql")):
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])

    def test_activation_preflight_dependency_solver_uses_bounded_iteration(self) -> None:
        preflight_path = (
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "activation_preflight.py"
        )
        tree = ast.parse(preflight_path.read_text(encoding="utf-8"))
        offenders = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.While)
            and isinstance(node.test, ast.Constant)
            and node.test.value is True
        ]

        self.assertEqual(offenders, [])

    def test_activation_preflight_remains_filesystem_and_runtime_inert(self) -> None:
        preflight_path = (
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "activation_preflight.py"
        )
        forbidden_imports = (
            "importlib",
            "os",
            "pathlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_calls = (
            "__import__",
            "compile",
            "eval",
            "exec",
            "open",
        )
        forbidden_methods = (
            "exists",
            "glob",
            "is_dir",
            "is_file",
            "iterdir",
            "mkdir",
            "open",
            "read_bytes",
            "read_text",
            "rglob",
            "unlink",
            "write_bytes",
            "write_text",
        )

        offenders = []
        for imported_name in imported_module_names(preflight_path):
            if imports_forbidden_prefix(imported_name, forbidden_imports):
                offenders.append(
                    f"{preflight_path.relative_to(PACKAGE_ROOT)} imports {imported_name}"
                )
        offenders.extend(
            forbidden_call_references(
                preflight_path,
                forbidden_calls=forbidden_calls,
                forbidden_methods=forbidden_methods,
            )
        )

        self.assertEqual(offenders, [])

    def test_plugin_source_discovery_only_checks_migration_file_presence(self) -> None:
        source_path = PACKAGE_ROOT / "app" / "runtime" / "plugins/sources.py"
        forbidden_imports = (
            "importlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_calls = (
            "__import__",
            "compile",
            "eval",
            "exec",
            "open",
        )
        forbidden_methods = (
            "open",
            "read_bytes",
            "read_text",
            "write_bytes",
            "write_text",
        )

        offenders = []
        for imported_name in imported_module_names(source_path):
            if imports_forbidden_prefix(imported_name, forbidden_imports):
                offenders.append(f"{source_path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
        offenders.extend(
            forbidden_call_references(
                source_path,
                forbidden_calls=forbidden_calls,
                forbidden_methods=forbidden_methods,
            )
        )

        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_lifecycle_install_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "common" / "administration.py"
        forbidden_symbols = (
            "SQLiteEventStore",
            "SQLitePluginLifecycleStore",
            "SQLiteUnitOfWork",
            "PluginLifecycleService",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertIn("run_plugins_install", cli_path.read_text())
        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_lifecycle_change_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "common" / "administration.py"
        forbidden_symbols = (
            "SQLiteEventStore",
            "SQLitePluginLifecycleStore",
            "SQLiteUnitOfWork",
            "PluginLifecycleService",
            "PluginLifecycleValidationError",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertIn("run_plugins_activate", cli_path.read_text())
        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_list_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "common" / "administration.py"
        forbidden_symbols = (
            "discover_source_plugins",
            "PluginLifecycleReadError",
            "read_plugin_lifecycle_records",
            "PluginLifecycleRecord",
            "PluginLifecycleState",
            "SourcePluginRecord",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertIn("run_plugins_list", cli_path.read_text())
        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_preflight_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "common" / "administration.py"
        forbidden_symbols = (
            "build_activation_preflight_report",
            "discover_activation_manifest_candidates",
            "discover_source_plugins",
            "read_plugin_lifecycle_records",
            "ActivationManifestCandidate",
            "PluginActivationPreflightReport",
            "PluginActivationPreflightRecord",
            "PluginLifecycleReadError",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertIn("run_plugins_preflight", cli_path.read_text())
        self.assertEqual(offenders, [])

    def test_plugin_settings_schema_catalog_remains_runtime_and_settings_write_inert(
        self,
    ) -> None:
        catalog_paths = (
            PACKAGE_ROOT / "app/services/extensions/management/settings_schemas/queries.py",
            PACKAGE_ROOT / "app/server/features/extensions/plugin_management/settings_schemas.py",
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "settings_schema_catalog.py",
            HTTP_FEATURES_ROOT / "extensions/plugin_management/routes.py",
        )
        forbidden_imports = (
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.governance.local_access.command_idempotency",
            "branespace.app.services.extensions.runtime",
            "branespace.data_layer",
            "branespace.kernel.services.capabilities.registry",
            "branespace.kernel.services.jobs",
            "branespace.kernel.services.permissions",
            "branespace.kernel.services.substrate.settings",
            "importlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_symbols = (
            "CommandPolicy",
            "EventAppender",
            "JobService",
            "PermissionGrant",
            "SettingService",
            "SQLiteSettingStore",
            "__import__",
            "compile",
            "dispatch_action",
            "eval",
            "exec",
            "invoke_capability_provider",
            "load_plugin_runtime_providers",
            "register_provider",
            "reserve_command_idempotency",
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
