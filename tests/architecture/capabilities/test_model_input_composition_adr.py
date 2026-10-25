"""Accepted optional model-input composition preserves existing package boundaries."""

from __future__ import annotations

import ast
import inspect
import json
import re
import unittest

from branespace.kernel.domain.agents.sequential.contracts import sequential_lifecycle_contracts
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_status,
    markdown_section,
)


class ModelInputCompositionAdrTests(unittest.TestCase):
    def setUp(self):
        self.adr159 = next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text()
        self.adr123 = next(ADR_DIRECTORY.rglob("ADR-123-*.md")).read_text()
        self.register = (ADR_DIRECTORY / "README.md").read_text()
        self.companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        self.section = self.companion.split(
            "### Optional ordered-text composition (amended 2026-09-16)\n", 1
        )[1].split("\n## ", 1)[0]

    def test_amendment_is_accepted_reciprocal_and_scoped_to_existing_profiles(self):
        for text in (self.adr159, self.adr123):
            self.assertEqual(adr_status(text), "Accepted")
            self.assertIn("2026-09-16", markdown_section(text, "Status"))
        self.assertIn("123", adr_declared_amendment_targets(self.adr159))
        self.assertIn("Amended by ADR-159", markdown_section(self.adr123, "Status"))
        self.assertIn(
            "2026-09-16 ordered-text composition amendment",
            markdown_section(self.register, "Current Decision Spine"),
        )
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            self.assertIn(f"`{profile}`", self.section)
        original = (
            ADR_DIRECTORY
            / "companions/2026-07-26-dynamic-sequential-agent-run-and-computer-delegation-contract.md"
        ).read_text()
        self.assertIn("It does not change this flat callback, its selection v1", original)

    def test_optional_callback_preserves_custody_and_shares_the_existing_protocol(self):
        text = " ".join(self.section.split())
        for clause in (
            "branespace.plugin_api.runtime.agent_model_input_v1.AgentModelInputContextV1",
            "invoke_bound_composed_tool_model_inference(layout, generation, transcript=None)",
            "The IPC operation is `tool_model_composed_inference`",
            "exactly `layout`, `generation`, and `transcript_ordinal`",
            "share the existing model-call/proposal/result counters",
            "callback result v2 and callback error v2",
            "callback error role is exactly `tool_model_composed_inference`",
            "The IPC response retains the exact requested operation and ordinal",
            "same deferred result custody, final delivery window",
            'joined with exactly `"\\n\\n"`',
            "appends the unchanged admitted artifact blocks in their existing order",
            "composition itself authorizes no context omission or automatic retry",
            "introduces no new aggregate text cutoff or token-capacity guarantee",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, text)

    def test_selection_v2_adds_only_explicit_composition_to_original_provenance(self):
        spec = json.loads(re.search(r"```json\n(.*?)\n```", self.section, re.DOTALL)[1])
        self.assertEqual(spec["schema_id"], "agent.run.sequential.model_input_selection.v2")
        self.assertEqual(spec["schema_version"], 2)
        self.assertEqual(spec["text_composition"], "ordered_text.v1")
        self.assertEqual(
            set(spec["fields"]),
            sequential_lifecycle_contracts._MODEL_INPUT_SELECTION_FIELDS | {"text_composition"},
        )
        self.assertEqual(len(spec["fields"]), len(set(spec["fields"])))
        text = " ".join(self.section.split())
        for clause in (
            "exact canonical completed Recall Move",
            "unchanged model intent links that exact event",
            "Flat calls keep exact selection v1",
            "historical v1 facts are never upgraded",
            "No raw text, artifact bytes or opaque handle is persisted",
        ):
            self.assertIn(clause, text)


class InstructionModelInputAdrTests(unittest.TestCase):
    def setUp(self):
        self.adr159 = next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text()
        self.companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        self.section = self.companion.split(
            "## Explicit instruction selection (amended 2026-09-30)\n", 1
        )[1].split("\n### ", 1)[0]
        inventory = self.companion.split("## Frozen public package inventory\n", 1)[1]
        rows = json.loads(re.search(r"```json\n(.*?)\n```", inventory, re.DOTALL)[1])
        self.packages = {row["package"]["contract_id"]: row["package"] for row in rows}

    def test_instruction_amendment_is_accepted_reciprocal_and_bounded(self):
        self.assertEqual(adr_status(self.adr159), "Accepted")
        for number in ("071", "081", "123", "136"):
            with self.subTest(adr=number):
                self.assertIn(number, adr_declared_amendment_targets(self.adr159))
                text = next(ADR_DIRECTORY.rglob(f"ADR-{number}-*.md")).read_text()
                self.assertEqual(adr_status(text), "Accepted")
                status = markdown_section(text, "Status")
                self.assertIn("Amended by ADR-159", status)
                self.assertIn("2026-09-30 instruction-separation amendment", status)
        spine = markdown_section(
            (ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine"
        )
        self.assertIn("2026-09-30 instruction-separation amendment", spine)
        self.assertLess(len(self.adr159.splitlines()), 450)

    def test_new_model_shape_keeps_legacy_context_and_response(self):
        old = self.packages["model.infer.contextual_tools.v2"]
        new = self.packages["model.infer.contextual_tools.v3"]
        self.assertEqual(new["response_schema"], old["response_schema"])
        schema = new["request_schema"]["schema"]
        previous = old["request_schema"]["schema"]
        self.assertEqual(set(schema["properties"]), set(previous["properties"]) | {"instructions"})
        self.assertEqual(set(schema["required"]), set(previous["required"]) | {"instructions"})
        self.assertEqual(schema["properties"]["schema_version"], {"type": "integer", "const": 3})
        self.assertEqual(
            schema["properties"]["instructions"],
            {"type": "string", "minLength": 1},
        )
        for field in set(previous["properties"]) - {"schema_version"}:
            self.assertEqual(schema["properties"][field], previous["properties"][field])
        profile = "agent.run.sequential.conversation_contextual_function_tools_trusted_host."
        for role in ("request_schema", "response_schema"):
            self.assertEqual(
                self.packages[profile + "v3"][role], self.packages[profile + "v2"][role]
            )

    def test_instruction_selection_records_distinct_content_free_provenance(self):
        spec = json.loads(re.search(r"```json\n(.*?)\n```", self.section, re.DOTALL)[1])
        self.assertEqual(spec["schema_id"], "agent.run.sequential.model_input_selection.v3")
        self.assertEqual(spec["schema_version"], 3)
        self.assertEqual(spec["text_composition"], "ordered_text.v1")
        self.assertEqual(
            set(spec["fields"]),
            sequential_lifecycle_contracts._MODEL_INPUT_SELECTION_FIELDS
            | {"text_composition", "instruction_entries"},
        )
        self.assertEqual(len(spec["fields"]), len(set(spec["fields"])))
        text = " ".join(self.section.split())
        for clause in (
            "Unicode scalar values and are not whitespace-only",
            "resolved model budget, without a fixed byte or block ceiling",
            "Instruction handles are unique and disjoint from context handles",
            "Base and Memory handles cannot appear in instructions",
            "A transient handle alone confers no instruction status",
            "Core validates custody and selection, not semantic authorship",
            "contiguous one-based positions and `kind=transient`",
            "completed Recall identity and both false persistence flags",
            "No raw instruction/context text, artifact bytes or opaque handle is persisted",
            "Historical selections v1/v2, callbacks and public package bytes are unchanged",
            "no automatic grant copy, active-Run rewrite or old-contract upgrade",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, text)

    def test_optional_operation_keeps_shared_custody_and_finalizer_split(self):
        text = " ".join(self.section.split())
        for clause in (
            "branespace.plugin_api.runtime.agent_model_input_v2",
            "AgentModelInputContextV2",
            "invoke_bound_instruction_tool_model_inference(instructions, layout, generation, transcript=None)",
            "IPC operation is `tool_model_instruction_inference`",
            "exactly `instructions`, `layout`, `generation`, and `transcript_ordinal`",
            "shares the existing model-call/proposal/result counters",
            "callback result v2, callback error v2 and worker transport v2",
            "old profiles reject it and v3 rejects the flat/composed operations",
            'joins each with exactly `"\\n\\n"`',
            "context join becomes one text input followed by unchanged admitted artifacts",
            "Planning and finalization both use the split",
            "a draft answer and execution dossier remain contextual input",
            "native instruction channel on every call",
            "unsupported exact combinations reject before dispatch without flattening",
            "no role array, native payload, reasoning token or provider continuation field",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, text)


class TemporaryDebuggerAdrTests(unittest.TestCase):
    def setUp(self):
        self.owner = next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text()
        companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        self.section = " ".join(
            companion.split(
                "### Editable guidance and temporary debugger capture (amended 2026-09-30)\n",
                1,
            )[1]
            .split("\n### ", 1)[0]
            .split()
        )

    def test_capture_amendment_has_existing_owner_and_reciprocal_scope(self):
        self.assertEqual(adr_status(self.owner), "Accepted")
        self.assertLess(len(self.owner.splitlines()), 450)
        self.assertEqual(self.owner.count("Normative companion:"), 1)
        for number in ("071", "123"):
            self.assertIn(number, adr_declared_amendment_targets(self.owner))
            text = next(ADR_DIRECTORY.rglob(f"ADR-{number}-*.md")).read_text()
            self.assertEqual(adr_status(text), "Accepted")
            self.assertIn(
                "2026-09-30 temporary-debugger amendment", markdown_section(text, "Status")
            )
        spine = markdown_section(
            (ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine"
        )
        self.assertIn("2026-09-30 temporary-debugger amendment", spine)

    def test_capture_is_bounded_passive_and_separate_from_execution_custody(self):
        for clause in (
            "`(preset_id, preset_revision)` pair for a 15-minute process-owned lease",
            "disabled by default",
            "including callbacks in an already active matching Run",
            "snapshot expires 15 minutes after capture",
            "at most 64 entries and 16 MiB",
            "at most 1 MiB",
            "evicts oldest entries",
            "never truncated text presented as exact",
            "reads cannot extend leases or retention",
            "Access rejects expired copies immediately",
            "prunes idle expired copies on a best-effort basis",
            "not secure erasure or an exact physical-removal deadline",
            "Disable removes the matching lease and its entries",
            "Clear removes buffered entries while leaving capture enabled",
            "synchronous and linearized",
            "Shutdown/restart drops every lease and snapshot",
            "never change execution or settlement",
            "`prepared_not_sent`: it proves neither transmission, provider acceptance nor success",
            "no semantic secret-redaction or malicious-plugin-containment claim",
            "Execution custody still erases",
            "Durable selections and receipts remain content-free",
            "false payload-persistence flags",
            "missing capture remains unavailable rather than reconstructed or dispatched",
            "20 recent Runs and the first 256 Moves per Run",
            "snapshot capacity does not enlarge the canonical history window",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, self.section)

    def test_guidance_remains_plugin_settings_with_inert_bounded_presentation(self):
        for clause in (
            "optional planning and response guidance bounded to 8,192 Unicode scalar characters",
            "are not Core dispatch keys",
            '`x-branespace-ui: "multiline"`',
            "existing 65,536-byte canonical limit",
            "never inserted into the saved settings value",
            "object-property string schema without an enum",
            "validated then stripped before existing closed schema validation",
            "unsupported keywords still reject",
            "Optional inherited guidance remains absent until edited",
            "Current settings-revision and prepared/current authority fences remain unchanged",
            "including active work",
            "No next-Runs-only exemption",
        ):
            with self.subTest(clause=clause):
                self.assertIn(clause, self.section)


class ModelArgumentNormalizationAdrTests(unittest.TestCase):
    def test_optional_sdk_clarification_keeps_the_existing_owner_and_companion(self):
        owner = next(ADR_DIRECTORY.rglob("ADR-159-*.md")).read_text()
        self.assertEqual(adr_status(owner), "Accepted")
        self.assertLess(len(owner.splitlines()), 450)
        self.assertEqual(owner.count("Normative companion:"), 1)
        status = markdown_section(owner, "Status")
        self.assertIn("Current amendment metadata (owner-approved", status)
        row = next(
            line
            for line in status.splitlines()
            if line.startswith("| 2026-10-02/03, ADR-071/081/117/123/136/148/165 |")
        )
        self.assertIn(
            "pure public SDK for bounded lexical normalization of complete argument objects", row
        )
        self.assertIn("native schema codecs remain provider-owned and Core admission strict", row)
        self.assertIn("Old packages and other limits stay exact", row)
        self.assertIn(
            "2026-10-03 argument-normalization clarification",
            markdown_section((ADR_DIRECTORY / "README.md").read_text(), "Current Decision Spine"),
        )
        companion = (
            ADR_DIRECTORY / "companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        section = " ".join(
            companion.split(
                "### Optional provider argument normalization (clarified 2026-10-03)\n", 1
            )[1]
            .split("\n## ", 1)[0]
            .split()
        )
        for boundary in (
            "not installed in Core's proposal-admission parser",
            "never extracts a prefix or combines documents",
            "Duplicate decoded keys",
            "an ambiguous codec is unavailable",
            "no unchecked draft substitutes for mandatory review",
        ):
            with self.subTest(boundary=boundary):
                self.assertIn(boundary, section)

    def test_sdk_has_only_the_exact_pure_public_surface(self):
        from branespace.plugin_api.runtime.agent_tool_contributions_v1 import model_arguments

        self.assertEqual(
            model_arguments.__all__,
            ("ToolArgumentsJSONError", "normalize_tool_arguments_json"),
        )
        self.assertTrue(issubclass(model_arguments.ToolArgumentsJSONError, ValueError))
        self.assertEqual(
            tuple(inspect.signature(model_arguments.normalize_tool_arguments_json).parameters),
            ("raw", "max_bytes"),
        )
        tree = ast.parse(inspect.getsource(model_arguments))
        imports = {
            name
            for node in ast.walk(tree)
            for name in (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module]
                if isinstance(node, ast.ImportFrom)
                else []
            )
        }
        self.assertLessEqual(imports, {"__future__", "json", "re"})

    def test_optional_normalization_does_not_relax_core_json_admission(self):
        from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
        from branespace.kernel.domain.tools.agent.values.primitives import (
            AgentToolContractValidationError,
        )
        from branespace.plugin_api.runtime.agent_tool_contributions_v1.model_arguments import (
            normalize_tool_arguments_json,
        )

        source = "{x:123,}"
        with self.assertRaises(AgentToolContractValidationError):
            parse_bounded_json(source)
        normalized = normalize_tool_arguments_json(source, max_bytes=64)
        self.assertEqual(normalized, '{"x":123}')
        self.assertEqual(parse_bounded_json(normalized), {"x": 123})


if __name__ == "__main__":
    unittest.main()
