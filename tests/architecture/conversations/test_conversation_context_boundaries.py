from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support.architecture.http_routes import (
    registered_http_route_path_methods,
)
from tests.support.architecture.import_references import imported_module_names
from tests.support.architecture.paths import (
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    PROJECT_ROOT,
    python_source_and_plugin_manifest_files_under,
    python_source_files,
    repository_source_and_plugin_manifest_files,
)
from tests.support.architecture.source_references import text_symbol_references
from tests.support.architecture.web_shell import (
    shell_web_source_map,
)

_MANAGED_IDENTITY_PREFIX = "/api/v1/managed/contexts/{context_id}"
_MANAGED_IDENTITY_ROUTES = {
    HTTP_SURFACE_ROOT / "features/governance/managed_conversations/routes.py": frozenset(
        (_MANAGED_IDENTITY_PREFIX + "/conversations" + suffix, "post")
        for suffix in (
            "/create",
            "/query",
            "/presets/query",
            "/operations/{operation_id}/inspect",
            "/metadata-operations/{operation_id}/inspect",
            "/{conversation_id}/archive",
            "/{conversation_id}/delete",
            "/{conversation_id}/history",
            "/{conversation_id}/inspect",
            "/{conversation_id}/rename",
            "/{conversation_id}/restore",
            "/{conversation_id}/turns",
        )
    ),
    HTTP_SURFACE_ROOT / "features/governance/managed_queue/routes.py": frozenset(
        (
            _MANAGED_IDENTITY_PREFIX + "/conversations/{conversation_id}/inputs" + suffix,
            "post",
        )
        for suffix in (
            "/query",
            "/enqueue",
            "/control",
            "/recipient",
            "/{input_id}/inspect",
            "/{input_id}/edit",
            "/{input_id}/reorder",
            "/{input_id}/remove",
        )
    ),
}


def _without_managed_identity_selector(path: Path, route: str, method: str) -> str:
    # ADR-173/174's exact managed resource routes use a workspace identity
    # selector. ADR-134 queue controls add no model-context preview authority.
    # Keep every suffix visible and do not admit other owner/method/path triples.
    if (route, method) in _MANAGED_IDENTITY_ROUTES.get(path, frozenset()):
        return route.removeprefix(_MANAGED_IDENTITY_PREFIX)
    return route


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_context_writers_own_authority_without_independent_authority_reads(self):
        from inspect import signature

        from branespace.app.services.models.context.journal import ContextJournal
        from branespace.kernel.ports.models.context_journal import ContextStorageSession

        context = (
            PROJECT_ROOT / "docs/adr/decisions/conversations/"
            "ADR-095-conversation-stage-ownership-boundary.md"
        ).read_text()
        storage = (
            PROJECT_ROOT / "docs/adr/decisions/substrate/"
            "ADR-175-startup-selected-core-storage-adapters.md"
        ).read_text()
        register = (PROJECT_ROOT / "docs/adr/README.md").read_text()
        self.assertIn("Context-writer amendment", register)
        self.assertIn("Context begin and publication each own one serialized transaction", context)
        self.assertIn("without a second transport observing the pre-commit state", storage)
        self.assertIn("require_authority", signature(ContextJournal.begin).parameters)
        for owner in (ContextJournal, ContextJournal.begin):
            self.assertNotIn("require_current", signature(owner).parameters)
        self.assertTrue(callable(ContextStorageSession.apply_context_begin))
        self.assertTrue(callable(ContextStorageSession.context_currentness_facts))

    def test_native_measurement_owns_authority_and_preparation_is_not_dispatch(self):
        register = (PROJECT_ROOT / "docs/adr/README.md").read_text()
        model = (
            PROJECT_ROOT / "docs/adr/decisions/models/"
            "ADR-071-model-inference-capability-and-provider-boundary.md"
        ).read_text()
        context = (
            PROJECT_ROOT / "docs/adr/decisions/conversations/"
            "ADR-095-conversation-stage-ownership-boundary.md"
        ).read_text()
        self.assertIn("measurement-ownership clarification", register)
        self.assertIn("native measurement owns fresh disclosure", model)
        self.assertIn("Host measurement callbacks own native disclosure", context)
        self.assertIn("actual model dispatch rechecks the prepared request", context)

    def test_context_admission_has_one_owner_and_explicit_fact_policy(self):
        context = (
            PROJECT_ROOT / "docs/adr/decisions/conversations/"
            "ADR-095-conversation-stage-ownership-boundary.md"
        ).read_text()
        register = (PROJECT_ROOT / "docs/adr/README.md").read_text()
        self.assertIn("one explicit detached-fact read contract", register)
        self.assertIn("Context policy still\nruns after that callback", context)
        self.assertIn("Empty host tool exchange data has no retention effect", register)

    def test_compaction_metadata_does_not_grant_later_source_or_effect_authority(self):
        decision = (
            PROJECT_ROOT / "docs/adr/decisions/conversations/"
            "ADR-095-conversation-stage-ownership-boundary.md"
        ).read_text()
        register = (PROJECT_ROOT / "docs/adr/README.md").read_text()
        for clause in (
            "metadata supplied at admitted compaction dispatch",
            "No source\ntext, source identity or permission verdict is included",
            "source loading, model disclosure and durable publication retain their",
        ):
            self.assertIn(clause, decision)
        self.assertIn("no permission verdict is cached", register)

    def test_invocation_provenance_workflows_require_supplied_storage_ports(self):
        from inspect import Parameter, signature

        from branespace.app.services.agents.conversations.messages import (
            capability_result_messages,
            message_graph,
        )
        from branespace.app.services.agents.conversations.provenance import (
            capability_result_provenance_queries,
            model_capability_causality,
            model_provenance_queries,
            turn_step_chain,
        )

        for module, names in (
            (capability_result_messages, ("append_capability_result_message",)),
            (
                message_graph,
                (
                    "record_text_blocks_message_with_capability_invocation_relation_for_conversation",
                ),
            ),
            (
                capability_result_provenance_queries,
                (
                    "inspect_message_capability_result_provenance",
                    "inspect_capability_invocation_message_links",
                ),
            ),
            (
                model_provenance_queries,
                ("inspect_message_model_provenance", "inspect_model_invocation_message_links"),
            ),
            (
                model_capability_causality,
                (
                    "record_model_capability_request_causality",
                    "inspect_model_invocation_capability_request_links",
                    "inspect_capability_invocation_model_request_links",
                ),
            ),
            (turn_step_chain, ("inspect_turn_step_chain",)),
        ):
            for name in names:
                self.assertIs(
                    signature(getattr(module, name)).parameters["storage_provider"].default,
                    Parameter.empty,
                )
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(
                    imported.startswith("branespace.app.runtime.storage.selection"), imported
                )

    def test_trusted_local_conversation_commands_have_no_http_shell_or_plugin_runtime_surface(
        self,
    ) -> None:
        forbidden_python_roots = (
            PROJECT_ROOT / "branespace" / "app" / "server",
            HTTP_SURFACE_ROOT,
            PROJECT_ROOT / "plugins",
        )
        forbidden_symbols = (
            "create_text_message",
            "inspect_conversation",
            "inspect_message",
            "CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND",
            "kernel.conversations.create_text_message",
            "core.message.content.v1",
        )

        checked_files: list[str] = []
        for root in forbidden_python_roots:
            for path in python_source_and_plugin_manifest_files_under(root):
                relative = str(path.relative_to(PROJECT_ROOT))
                checked_files.append(relative)
                source = path.read_text(encoding="utf-8")
                if path.suffix == ".py":
                    # The generic name list_conversations is also a private
                    # managed metadata operation. Forbid the actual legacy
                    # service family (including aliased imports) instead.
                    legacy = "branespace.app.services.agents.conversations"
                    self.assertFalse(
                        any(
                            name == legacy or name.startswith(legacy + ".")
                            for name in imported_module_names(path)
                        ),
                        relative,
                    )
                for symbol in forbidden_symbols:
                    with self.subTest(path=relative, symbol=symbol):
                        self.assertNotIn(symbol, source)

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            relative = str(Path("shell") / "web" / "src" / relative_path)
            checked_files.append(relative)
            for symbol in forbidden_symbols:
                with self.subTest(path=relative, symbol=symbol):
                    self.assertNotIn(symbol, source)

        self.assertTrue(checked_files)

    def test_conversation_model_turn_has_no_http_or_web_shell_surface(self) -> None:
        forbidden_terms = (
            "model-turn",
            "run_conversation_model_turn",
            "CONVERSATION_MODEL_TURN_COMMAND",
            "kernel.conversations.model_turn",
            "core.message.used_as_model_invocation_input",
            "core.message.generated_by_model_invocation",
        )
        offenders = []

        http_root = HTTP_SURFACE_ROOT
        for path in python_source_and_plugin_manifest_files_under(http_root):
            relative = path.relative_to(PROJECT_ROOT)
            source = path.read_text(encoding="utf-8")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                if any(term.casefold() in route_path.casefold() for term in forbidden_terms):
                    offenders.append(f"{relative} registers {method} {route_path}")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_conversation_model_turn_provenance_inspection_has_no_http_or_web_shell_surface(
        self,
    ) -> None:
        forbidden_terms = (
            "conversations/provenance",
            "inspect_message_model_provenance",
            "inspect_model_invocation_message_links",
            "MessageModelProvenanceInspectResult",
            "ModelInvocationMessageLinksInspectResult",
        )
        offenders = []

        http_root = HTTP_SURFACE_ROOT
        for path in python_source_and_plugin_manifest_files_under(http_root):
            relative = path.relative_to(PROJECT_ROOT)
            source = path.read_text(encoding="utf-8")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                if any(term.casefold() in route_path.casefold() for term in forbidden_terms):
                    offenders.append(f"{relative} registers {method} {route_path}")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_capability_result_message_recording_has_no_http_shell_or_tool_runtime(
        self,
    ) -> None:
        forbidden_terms = (
            "append-capability-result-message",
            "capability-result-message",
            "append_capability_result_message",
            "inspect_message_capability_result_provenance",
            "inspect_capability_invocation_message_links",
            "CapabilityResultMessageAppendResult",
            "MessageCapabilityResultProvenanceInspectResult",
            "CapabilityInvocationMessageLinksInspectResult",
            "CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND",
            "kernel.conversations.append_capability_result_message",
            "generated_by_capability_invocation",
        )
        checked_roots = (
            HTTP_SURFACE_ROOT,
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "app" / "services" / "models" / "inference",
            PACKAGE_ROOT / "app/services/governance/capabilities/invocations",
            PACKAGE_ROOT / "app/services/extensions/runtime",
        )
        offenders = []

        for root in checked_roots:
            for path in python_source_and_plugin_manifest_files_under(root):
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{relative} contains {term}")
                if HTTP_SURFACE_ROOT in path.parents:
                    for route_path, method in sorted(registered_http_route_path_methods(path)):
                        normalized_route_path = route_path.casefold()
                        if "conversation" in normalized_route_path and (
                            "capability" in normalized_route_path
                            or "result" in normalized_route_path
                            or "tool" in normalized_route_path
                        ):
                            offenders.append(f"{relative} registers {method} {route_path}")

        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").rglob("*.sql")
        )
        for term in (
            "capability_result_messages",
            "tool_messages",
            "tool_results",
            "capability_result_provenance",
        ):
            if term in migration_text:
                offenders.append(f"sqlite migrations contain {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_local_main_conversation_adds_no_http_shell_context_or_transcript_surface(
        self,
    ) -> None:
        local_main_relation_type = "core.conversations.local_main_conversation"
        forbidden_terms = (
            local_main_relation_type,
            "main_conversation_messages",
            "conversation_messages_latest",
            "current_conversation_id",
            "active_conversation_id",
            "context_composition",
            "compose_context",
            "memory_retrieval",
            "agent_inbox",
        )
        expected_relation_reference_paths = frozenset(
            {
                Path("branespace/app/services/agents/conversations/contracts/identities.py"),
                Path("plugins/core.conversations/plugin.json"),
            }
        )
        http_web_shell_api_terms = (
            "LocalMainConversation",
            "MainConversation",
            "ensure_local_main_conversation",
            "localMainConversation",
            "localMainConversationClient",
            "local-main",
            "local_main_conversation",
            "main-conversation",
            "mainConversation",
            "read_local_main_conversation_latest_window",
            "read_local_main_conversation_older_window",
        )
        offenders = []
        relation_reference_paths = set()

        # ADR-147/148/159 admit explicit conversation-context authority for durable
        # Agentic turns. ADR-088/095's frozen local-main bridge gains none of it.
        offenders.extend(
            text_symbol_references(
                PACKAGE_ROOT / "app/services/agents/conversations/messages/main_conversation.py",
                ("conversation_context",),
            )
        )

        for path in python_source_files():
            relative = path.relative_to(PROJECT_ROOT)
            if "generated" in relative.parts:
                continue
            source = path.read_text(encoding="utf-8")
            if local_main_relation_type in source:
                relation_reference_paths.add(relative)
            for term in forbidden_terms:
                if term == local_main_relation_type:
                    continue
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        plugin_root = PROJECT_ROOT / "plugins"
        for path in sorted(plugin_root.rglob("*")):
            if not path.is_file() or path.suffix not in {".py", ".json"}:
                continue
            relative = path.relative_to(PROJECT_ROOT)
            if "__pycache__" in relative.parts or "generated" in relative.parts:
                continue
            source = path.read_text(encoding="utf-8")
            if local_main_relation_type in source:
                relation_reference_paths.add(relative)
            for term in forbidden_terms:
                if term == local_main_relation_type:
                    continue
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            relative = Path("shell") / "web" / "src" / relative_path
            if "generated" in relative.parts:
                continue
            normalized_relative = str(relative).casefold()
            if local_main_relation_type in source:
                relation_reference_paths.add(relative)
            for term in forbidden_terms:
                if term == local_main_relation_type:
                    continue
                if term.casefold() in normalized_relative:
                    offenders.append(f"{relative} path contains {term}")
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(frozenset(relation_reference_paths), expected_relation_reference_paths)

        http_roots = (
            HTTP_SURFACE_ROOT,
            PACKAGE_ROOT / "app" / "server",
        )
        for path in sorted(
            path for root in http_roots if root.exists() for path in root.rglob("*.py")
        ):
            relative = path.relative_to(PROJECT_ROOT)
            if "__pycache__" in relative.parts or "generated" in relative.parts:
                continue
            normalized_relative = str(relative).casefold()
            source = path.read_text(encoding="utf-8")
            for term in http_web_shell_api_terms:
                if term.casefold() in normalized_relative:
                    offenders.append(f"{relative} path contains {term}")
                if term in source:
                    offenders.append(f"{relative} contains {term}")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                normalized_route_path = route_path.casefold()
                normalized_route_path_kebab = normalized_route_path.replace("_", "-")
                normalized_route_path_compact = (
                    normalized_route_path.replace("/", "").replace("-", "").replace("_", "")
                )
                if "conversation" in normalized_route_path and "main" in normalized_route_path:
                    offenders.append(f"{relative} registers {method} {route_path}")
                if (
                    normalized_route_path_kebab in {"/api/v1/main", "/main"}
                    or normalized_route_path_kebab.startswith("/api/v1/main/")
                    or normalized_route_path_kebab.startswith("/main/")
                    or "/local-main" in normalized_route_path_kebab
                    or "/main-conversation" in normalized_route_path_kebab
                    or "/conversations/default" in normalized_route_path_kebab
                    or "/conversation/default" in normalized_route_path_kebab
                    or any(
                        term in normalized_route_path_compact
                        for term in (
                            "localmain",
                            "mainconversation",
                            "defaultconversation",
                            "conversationdefault",
                            "conversationsdefault",
                        )
                    )
                ):
                    offenders.append(f"{relative} registers {method} {route_path}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            relative = Path("shell") / "web" / "src" / relative_path
            if "generated" in relative.parts:
                continue
            normalized_relative = str(relative).casefold()
            for term in http_web_shell_api_terms:
                if term.casefold() in normalized_relative:
                    offenders.append(f"{relative} path contains {term}")
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_local_main_context_guard_rejects_context_authority_leaking_into_bridge(self) -> None:
        owner = PACKAGE_ROOT / "app/services/agents/conversations/messages/main_conversation.py"
        read_text = Path.read_text

        def source_with_context(path, *args, **kwargs):
            source = read_text(path, *args, **kwargs)
            return (
                source + "\nconversation_context_authority = object()\n"
                if path == owner
                else source
            )

        with (
            patch.object(Path, "read_text", source_with_context),
            self.assertRaisesRegex(
                AssertionError, "main_conversation.py references conversation_context"
            ),
        ):
            self.test_local_main_conversation_adds_no_http_shell_context_or_transcript_surface()

    def test_context_preview_adds_no_kernel_http_shell_provider_or_model_turn_drift(
        self,
    ) -> None:
        forbidden_kernel_terms = (
            "context_preview",
            "preview_context_for_conversation",
            "ContextPreviewResult",
            "CONVERSATION_CONTEXT_PREVIEW_COMMAND",
        )
        offenders = []

        for path in python_source_files():
            if (PACKAGE_ROOT / "kernel") not in path.parents:
                continue
            source = path.read_text(encoding="utf-8")
            for term in forbidden_kernel_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        http_roots = (
            HTTP_SURFACE_ROOT,
            PACKAGE_ROOT / "app" / "server",
        )
        http_terms = (
            "context_preview",
            "preview_context_for_conversation",
            "ContextPreviewResult",
            "CONVERSATION_CONTEXT_PREVIEW_COMMAND",
            "conversations/context",
            "context/preview",
        )
        for path in sorted(
            path for root in http_roots if root.exists() for path in root.rglob("*.py")
        ):
            source = path.read_text(encoding="utf-8")
            for term in http_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                normalized_route_path = _without_managed_identity_selector(
                    path, route_path, method
                ).casefold()
                if "conversation" in normalized_route_path and "context" in normalized_route_path:
                    offenders.append(
                        f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                    )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            relative = Path("shell") / "web" / "src" / relative_path
            for term in http_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        model_turn_source = (
            PACKAGE_ROOT / "app/services/agents/conversations/turns/model_turns.py"
        ).read_text(encoding="utf-8")
        for term in (
            "context_preview",
            "preview_context_for_conversation",
            "ContextPreviewResult",
            "CONVERSATION_CONTEXT_PREVIEW_COMMAND",
        ):
            if term in model_turn_source:
                offenders.append(f"model_turns.py contains {term}")

        model_inference_root = PACKAGE_ROOT / "app" / "services" / "models" / "inference"
        for path in sorted(model_inference_root.rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            for term in forbidden_kernel_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        provider_terms = (
            "invoke_prepared_model_inference_provider",
            "invoke_local_model_inference",
            "prepare_model_inference_provider_invocation",
        )
        context_preview_source = (
            PACKAGE_ROOT / "app/services/agents/conversations/turns/context_preview.py"
        ).read_text(encoding="utf-8")
        for term in provider_terms:
            if term in context_preview_source:
                offenders.append(f"context_preview.py contains {term}")

        self.assertEqual(offenders, [])

    def test_context_bound_conversation_model_turn_has_no_http_shell_or_runtime_context_surface(
        self,
    ) -> None:
        forbidden_terms = (
            "context-model-turn",
            "run_context_bound_conversation_model_turn",
            "CONVERSATION_CONTEXT_MODEL_TURN_COMMAND",
            "kernel.conversations.context_model_turn",
            "ContextBoundConversationModelTurnResult",
        )
        offenders = []

        http_roots = (
            HTTP_SURFACE_ROOT,
            PACKAGE_ROOT / "app" / "server",
        )
        for path in sorted(
            path for root in http_roots if root.exists() for path in root.rglob("*.py")
        ):
            source = path.read_text(encoding="utf-8")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                normalized_route_path = _without_managed_identity_selector(
                    path, route_path, method
                ).casefold()
                if "conversation" in normalized_route_path and "context" in normalized_route_path:
                    offenders.append(
                        f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                    )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_managed_identity_selector_matches_exact_registered_route_identities(self):
        for owner, admitted in _MANAGED_IDENTITY_ROUTES.items():
            with self.subTest(owner=owner.relative_to(PROJECT_ROOT)):
                self.assertEqual(registered_http_route_path_methods(owner), admitted)
                for route, method in admitted:
                    self.assertEqual(
                        _without_managed_identity_selector(owner, route, method),
                        route.removeprefix(_MANAGED_IDENTITY_PREFIX),
                    )

    def test_managed_identity_selector_keeps_unadmitted_routes_visible(self):
        for owner, admitted in _MANAGED_IDENTITY_ROUTES.items():
            for route, _ in admitted:
                for path, candidate, method in (
                    (owner, route, "get"),
                    (owner.parent / "schemas.py", route, "post"),
                    (owner, route + "/context/preview", "post"),
                    (owner, route + "/unknown", "post"),
                ):
                    with self.subTest(owner=owner.name, route=candidate, method=method):
                        self.assertEqual(
                            _without_managed_identity_selector(path, candidate, method), candidate
                        )

    def test_both_context_guards_reject_unadmitted_managed_route_extensions(self):
        guards = (
            self.test_context_preview_adds_no_kernel_http_shell_provider_or_model_turn_drift,
            self.test_context_bound_conversation_model_turn_has_no_http_shell_or_runtime_context_surface,
        )
        original = registered_http_route_path_methods
        owners = tuple(_MANAGED_IDENTITY_ROUTES)
        conversation_prefix = _MANAGED_IDENTITY_PREFIX + "/conversations/{conversation_id}"
        cases = (
            (owners[0], conversation_prefix + "/context/preview", "post"),
            (owners[1], conversation_prefix + "/inputs/context/preview", "post"),
            (owners[1], conversation_prefix + "/inputs/promote", "post"),
            (owners[1], conversation_prefix + "/inputs/query", "get"),
            (owners[1].parent / "schemas.py", conversation_prefix + "/inputs/query", "post"),
        )
        for owner, route, method in cases:

            def with_unadmitted_route(path, *, owner=owner, route=route, method=method):
                registered = original(path)
                return registered | {(route, method)} if path == owner else registered

            for guard in guards:
                with (
                    self.subTest(
                        guard=guard.__name__, owner=owner.name, route=route, method=method
                    ),
                    patch(__name__ + ".registered_http_route_path_methods", with_unadmitted_route),
                    self.assertRaisesRegex(AssertionError, "registers"),
                ):
                    guard()

    def test_context_bound_conversation_model_turn_does_not_add_profile_or_runtime_context_terms(
        self,
    ) -> None:
        checked_paths = (
            PACKAGE_ROOT / "app/services/agents/conversations/turns/context_model_turns.py",
            PACKAGE_ROOT / "app" / "cli" / "commands" / "agentic" / "conversation_parsers.py",
            PACKAGE_ROOT / "app" / "cli" / "commands" / "agentic" / "conversations.py",
            PACKAGE_ROOT / "app" / "cli" / "presenters" / "rendering_conversations.py",
        )
        forbidden_terms = (
            "ContextAssemblyProfile",
            "ContextBindingPlan",
            "ContextPacket",
            "ContextTrace",
            "context_profile",
            "context_binding_plan",
            "context.contributor",
            "context.composer",
            "load_plugin_runtime_providers",
        )
        offenders = []
        for path in checked_paths:
            source = path.read_text(encoding="utf-8")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        self.assertEqual(offenders, [])

    def test_message_authorship_source_contract_adds_no_runtime_behavior(self) -> None:
        relation_type = "core.message.authored_by"
        allowed_manifest_path = PROJECT_ROOT / "plugins" / "core.conversations" / "plugin.json"
        allowed_non_runtime_roots = (
            PROJECT_ROOT / "docs",
            PROJECT_ROOT / "tests",
        )

        offenders: list[str] = []
        for path in repository_source_and_plugin_manifest_files():
            if any(path.is_relative_to(root) for root in allowed_non_runtime_roots):
                continue
            if path == allowed_manifest_path:
                continue
            if relation_type in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(PROJECT_ROOT)))

        self.assertEqual(offenders, [])

    def test_capability_result_message_relation_literal_stays_contract_scoped(
        self,
    ) -> None:
        relation_type = "core.message.generated_by_capability_invocation"
        allowed_manifest_path = PROJECT_ROOT / "plugins" / "core.conversations" / "plugin.json"
        allowed_contract_path = (
            PROJECT_ROOT / "branespace/app/services/agents/conversations/contracts/identities.py"
        )
        allowed_non_runtime_roots = (
            PROJECT_ROOT / "docs",
            PROJECT_ROOT / "tests",
        )

        offenders: list[str] = []
        for path in repository_source_and_plugin_manifest_files():
            if any(path.is_relative_to(root) for root in allowed_non_runtime_roots):
                continue
            if path in {allowed_manifest_path, allowed_contract_path}:
                continue
            if relation_type in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(PROJECT_ROOT)))

        self.assertEqual(offenders, [])

    def test_conversation_read_queries_add_no_conversation_specific_migrations(
        self,
    ) -> None:
        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").rglob("*.sql")
        )

        # ADR-134's conversation_turns_by_run index is execution custody, not a
        # second transcript table. Check table declarations rather than substrings
        # in indexes, triggers or comments.
        table_names = tuple(
            match.group("name").casefold()
            for match in re.finditer(
                r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?P<name>[a-z][a-z0-9_]*)",
                migration_text,
                flags=re.IGNORECASE,
            )
        )
        self.assertTrue(table_names)

        forbidden_terms = (
            "conversation_messages",
            "conversation_timeline",
            "message_content",
            "current_conversation",
            "conversation_turns",
            "model_turns",
            "message_model_provenance",
            "model_invocation_message_links",
        )
        for term in forbidden_terms:
            with self.subTest(term=term):
                self.assertEqual([name for name in table_names if term in name], [])

    def test_conversation_model_turn_does_not_add_transcript_or_history_tables(
        self,
    ) -> None:
        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").rglob("*.sql")
        )
        table_names = tuple(
            match.group("name").casefold()
            for match in re.finditer(
                r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?P<name>[a-z][a-z0-9_]*)",
                migration_text,
                flags=re.IGNORECASE,
            )
        )
        self.assertTrue(table_names)

        forbidden_terms = (
            "conversation_messages",
            "message_transcript",
            "chat_messages",
            "assistant_messages",
            "conversation_history",
            "message_roles",
            "message_participants",
        )
        for term in forbidden_terms:
            with self.subTest(term=term):
                self.assertFalse(any(term in table_name for table_name in table_names))

    def test_conversation_append_window_adds_no_http_shell_model_or_transcript_surface(
        self,
    ) -> None:
        forbidden_relation_type = "core.conversation.has_message"
        forbidden_source_roots = (
            PACKAGE_ROOT / "surfaces",
            PACKAGE_ROOT / "app" / "server",
        )
        checked_files = []
        offenders = []

        for path in python_source_and_plugin_manifest_files_under(PACKAGE_ROOT):
            if not any(
                root.exists() and path.is_relative_to(root) for root in forbidden_source_roots
            ):
                continue
            relative = path.relative_to(PROJECT_ROOT)
            checked_files.append(str(relative))
            source = path.read_text(encoding="utf-8")
            if forbidden_relation_type in source:
                offenders.append(f"{relative} contains {forbidden_relation_type}")

        self.assertTrue(checked_files)
        self.assertEqual(offenders, [])

        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").rglob("*.sql")
        )

        self.assertIn("relation_adjacency", migration_text)
        for term in ("conversation_messages", "message_text"):
            with self.subTest(term=term):
                self.assertNotIn(term, migration_text)
