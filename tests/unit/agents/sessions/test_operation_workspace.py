from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from branespace.app.services.agents.sessions.context import operation_workspace
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
    AgentSessionOperationWorkspaceError,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES,
    AgentRunArtifactDraft,
    AgentRunNativeImageArtifactDrafts,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment


class AgentSessionOperationWorkspaceTests(unittest.TestCase):
    def test_materializes_exact_inputs_and_collects_bounded_regular_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            content = b"image-bytes"
            stored = LocalObjectStore(root=home / "objects").put(content)
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000147",
                attachments=(
                    AgentSessionTurnAttachment(
                        position=1,
                        artifact_id="00000000-0000-4000-8000-000000000001",
                        artifact_version_id="00000000-0000-4000-8000-000000000002",
                        content_object_id=stored.object_id.value,
                        display_name="picture.png",
                        media_type="image/png",
                        size_bytes=len(content),
                    ),
                ),
            )
            self.assertEqual((workspace.inputs / "01-picture.png").read_bytes(), content)
            (workspace.outputs / "summary.pdf").write_bytes(b"%PDF-result")

            drafts = workspace.collect_output_drafts()

        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0].display_name, "summary.pdf")
        self.assertEqual(drafts[0].media_type, "application/pdf")
        self.assertEqual(drafts[0].content, b"%PDF-result")

    def test_inspects_bounded_canonical_output_budget_without_rejecting_empty_file(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000155",
                attachments=(),
            )
            (workspace.outputs / "empty.txt").write_bytes(b"")
            (workspace.outputs / "result.txt").write_bytes(b"safe")

            budget = workspace.inspect_output_budget()

        self.assertEqual(budget.names, frozenset({"empty.txt", "result.txt"}))
        self.assertEqual(budget.aggregate_bytes, 4)

    def test_output_budget_inspection_stops_at_count_limit_before_stat_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000156",
                attachments=(),
            )
            for ordinal in range(operation_workspace.MAX_WORKSPACE_OUTPUT_FILES + 1):
                (workspace.outputs / f"result-{ordinal}.txt").write_bytes(b"safe")

            with self.assertRaisesRegex(
                AgentSessionOperationWorkspaceError,
                "file count exceeds",
            ):
                workspace.inspect_output_budget()

    def test_output_budget_inspection_rejects_noncanonical_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000157",
                attachments=(),
            )
            (workspace.outputs / "e\u0301.txt").write_bytes(b"safe")

            with self.assertRaisesRegex(
                AgentSessionOperationWorkspaceError,
                "canonical Unicode normalization",
            ):
                workspace.inspect_output_budget()

    def test_workspace_image_output_does_not_gain_native_image_size_privileges(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000158",
                attachments=(),
            )
            (workspace.outputs / "generated.png").write_bytes(
                _png_of_size(operation_workspace.MAX_WORKSPACE_OUTPUT_FILE_BYTES + 1)
            )

            with self.assertRaises(AgentSessionOperationWorkspaceError):
                workspace.collect_output_drafts()

    def test_rejects_a_symlink_output_instead_of_following_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000148",
                attachments=(),
            )
            outside = Path(tmpdir) / "outside.txt"
            outside.write_text("private", encoding="utf-8")
            os.symlink(outside, workspace.outputs / "result.txt")

            with self.assertRaises(AgentSessionOperationWorkspaceError):
                workspace.collect_output_drafts()

    def test_rejects_output_directory_replaced_with_symlink_before_collection(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000149",
                attachments=(),
            )
            original_outputs = workspace.root / "detached-outputs"
            workspace.outputs.rename(original_outputs)
            outside = Path(tmpdir) / "outside"
            outside.mkdir()
            (outside / "private.txt").write_text("private", encoding="utf-8")
            os.symlink(outside, workspace.outputs)

            with self.assertRaises(AgentSessionOperationWorkspaceError):
                workspace.collect_output_drafts()

    def test_rejects_output_directory_replaced_after_its_descriptor_is_opened(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000150",
                attachments=(),
            )
            (workspace.outputs / "result.txt").write_text("safe", encoding="utf-8")
            detached_outputs = workspace.root / "detached-outputs"
            outside = Path(tmpdir) / "outside"
            outside.mkdir()
            (outside / "result.txt").write_text("private", encoding="utf-8")
            original_list_output_names = operation_workspace._list_output_names
            replaced = False

            def replace_after_listing(descriptor: int) -> tuple[str, ...]:
                nonlocal replaced
                names = original_list_output_names(descriptor)
                if not replaced:
                    replaced = True
                    workspace.outputs.rename(detached_outputs)
                    os.symlink(outside, workspace.outputs)
                return names

            with (
                mock.patch.object(
                    operation_workspace,
                    "_list_output_names",
                    side_effect=replace_after_listing,
                ),
                self.assertRaises(AgentSessionOperationWorkspaceError),
            ):
                workspace.collect_output_drafts()
            self.assertTrue(replaced)

    def test_rejects_prefixed_multibyte_input_name_beyond_filesystem_limit(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            content = b"input"
            stored = LocalObjectStore(root=home / "objects").put(content)
            display_name = ("é" * 125) + ".txt"
            prefixed_name = f"01-{display_name}"
            name_limit = os.pathconf(home, "PC_NAME_MAX")
            if len(os.fsencode(prefixed_name)) <= name_limit:
                self.skipTest("filesystem component limit does not expose this boundary")

            with self.assertRaisesRegex(
                AgentSessionOperationWorkspaceError,
                "filesystem component limit",
            ):
                AgentSessionOperationWorkspace.prepare(
                    home=home,
                    turn_id="00000000-0000-4000-8000-000000000154",
                    attachments=(
                        AgentSessionTurnAttachment(
                            position=1,
                            artifact_id="00000000-0000-4000-8000-000000000011",
                            artifact_version_id=("00000000-0000-4000-8000-000000000012"),
                            content_object_id=stored.object_id.value,
                            display_name=display_name,
                            media_type="text/plain",
                            size_bytes=len(content),
                        ),
                    ),
                )

    def test_rejects_output_name_swapped_to_a_symlink_after_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000151",
                attachments=(),
            )
            output = workspace.outputs / "result.txt"
            output.write_text("safe", encoding="utf-8")
            outside = Path(tmpdir) / "outside.txt"
            outside.write_text("evil", encoding="utf-8")
            original_read = os.read
            swapped = False

            def swap_after_read(descriptor: int, count: int) -> bytes:
                nonlocal swapped
                content = original_read(descriptor, count)
                if content and not swapped:
                    swapped = True
                    output.unlink()
                    os.symlink(outside, output)
                return content

            with (
                mock.patch.object(
                    operation_workspace.os,
                    "read",
                    side_effect=swap_after_read,
                ),
                self.assertRaises(AgentSessionOperationWorkspaceError),
            ):
                workspace.collect_output_drafts()
            self.assertTrue(swapped)

    def test_rejects_output_that_grows_during_the_bounded_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000152",
                attachments=(),
            )
            output = workspace.outputs / "result.txt"
            output.write_bytes(b"safe")
            original_read = os.read
            grown = False
            returned_bytes = 0

            def grow_after_read(descriptor: int, count: int) -> bytes:
                nonlocal grown, returned_bytes
                content = original_read(descriptor, count)
                returned_bytes += len(content)
                if content and not grown:
                    grown = True
                    with output.open("r+b") as stream:
                        stream.truncate(operation_workspace.MAX_WORKSPACE_OUTPUT_FILE_BYTES * 8)
                return content

            with (
                mock.patch.object(
                    operation_workspace.os,
                    "read",
                    side_effect=grow_after_read,
                ),
                self.assertRaises(AgentSessionOperationWorkspaceError),
            ):
                workspace.collect_output_drafts()
            self.assertTrue(grown)
            self.assertLessEqual(
                returned_bytes,
                operation_workspace.MAX_WORKSPACE_OUTPUT_FILE_BYTES + 1,
            )

    def test_rejects_same_size_output_rewrite_during_collection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000153",
                attachments=(),
            )
            output = workspace.outputs / "result.txt"
            output.write_bytes(b"safe")
            original_read = os.read
            rewritten = False

            def rewrite_after_read(descriptor: int, count: int) -> bytes:
                nonlocal rewritten
                content = original_read(descriptor, count)
                if content and not rewritten:
                    rewritten = True
                    output.write_bytes(b"evil")
                return content

            with (
                mock.patch.object(
                    operation_workspace.os,
                    "read",
                    side_effect=rewrite_after_read,
                ),
                self.assertRaises(AgentSessionOperationWorkspaceError),
            ):
                workspace.collect_output_drafts()
            self.assertTrue(rewritten)

    def test_stops_output_enumeration_after_the_fifth_name(self) -> None:
        yielded = 0

        def many_names():
            nonlocal yielded
            for position in range(100):
                yielded += 1
                if yielded > 5:
                    self.fail("output enumeration continued beyond MAX+1 entries")
                yield f"result-{position}.txt"

        with self.assertRaisesRegex(
            AgentSessionOperationWorkspaceError,
            "file count",
        ):
            operation_workspace._bounded_canonical_output_names(many_names())
        self.assertEqual(yielded, 5)

    def test_rejects_noncanonical_output_names_before_reading(self) -> None:
        unsafe_names = ("bad\\name.txt", " padded.txt", "line\nbreak.txt")
        for position, unsafe_name in enumerate(unsafe_names, start=160):
            with self.subTest(name=unsafe_name), tempfile.TemporaryDirectory() as tmpdir:
                home = ensure_home(Path(tmpdir) / ".branespace")
                workspace = AgentSessionOperationWorkspace.prepare(
                    home=home,
                    turn_id=f"00000000-0000-4000-8000-{position:012d}",
                    attachments=(),
                )
                (workspace.outputs / unsafe_name).write_bytes(b"unsafe")

                with self.assertRaisesRegex(
                    AgentSessionOperationWorkspaceError,
                    "output name",
                ):
                    workspace.collect_output_drafts()

    def test_rejects_noncanonical_unicode_and_normalized_duplicate_names(self) -> None:
        decomposed = "e\N{COMBINING ACUTE ACCENT}.txt"
        with self.assertRaisesRegex(
            AgentSessionOperationWorkspaceError,
            "canonical Unicode normalization",
        ):
            operation_workspace._bounded_canonical_output_names((decomposed,))
        with self.assertRaisesRegex(
            AgentSessionOperationWorkspaceError,
            "unique after normalization",
        ):
            operation_workspace._bounded_canonical_output_names(("é.txt", decomposed))

    def test_rejects_mixed_snapshot_when_an_earlier_output_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            workspace = AgentSessionOperationWorkspace.prepare(
                home=home,
                turn_id="00000000-0000-4000-8000-000000000170",
                attachments=(),
            )
            first = workspace.outputs / "a.txt"
            second = workspace.outputs / "b.txt"
            first.write_bytes(b"A-old")
            second.write_bytes(b"B-old")
            original_collect = operation_workspace._collect_open_output_file
            mutated = False

            def mutate_before_second(
                directory_descriptor: int,
                name: str,
            ):
                nonlocal mutated
                if name == "b.txt" and not mutated:
                    mutated = True
                    first.write_bytes(b"A-new")
                    second.write_bytes(b"B-new")
                return original_collect(directory_descriptor, name)

            with (
                mock.patch.object(
                    operation_workspace,
                    "_collect_open_output_file",
                    side_effect=mutate_before_second,
                ),
                self.assertRaises(AgentSessionOperationWorkspaceError),
            ):
                workspace.collect_output_drafts()
            self.assertTrue(mutated)

    def test_merges_workspace_and_generated_outputs_under_one_ordered_budget(self) -> None:
        merged = operation_workspace.merge_agent_session_output_drafts(
            workspace=(_draft(1, "notes.txt", b"notes", "text/plain"),),
            generated=AgentRunNativeImageArtifactDrafts(
                (_draft(1, "generated.png", _png(b"image"), "image/png"),)
            ),
        )

        self.assertEqual(
            tuple((draft.position, draft.display_name) for draft in merged),
            ((1, "notes.txt"), (2, "generated.png")),
        )

    def test_shared_merge_rejects_duplicate_count_and_aggregate_conflicts(self) -> None:
        conflicts = (
            {
                "workspace": (_draft(1, "é.png", b"one", "image/png"),),
                "generated": AgentRunNativeImageArtifactDrafts(
                    (
                        _draft(
                            1,
                            "e\N{COMBINING ACUTE ACCENT}.png",
                            _png(b"two"),
                            "image/png",
                        ),
                    )
                ),
            },
            {
                "workspace": tuple(
                    _draft(position, f"workspace-{position}.txt", b"x", "text/plain")
                    for position in range(1, 4)
                ),
                "generated": AgentRunNativeImageArtifactDrafts(
                    tuple(
                        _draft(
                            position,
                            f"generated-{position}.png",
                            _png(b"x"),
                            "image/png",
                        )
                        for position in range(1, 3)
                    )
                ),
            },
            {
                "workspace": (_draft(1, "one.bin", b"x"),),
                "generated": AgentRunNativeImageArtifactDrafts(
                    (
                        _draft(
                            1,
                            "one.png",
                            _png_of_size(AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES),
                            "image/png",
                        ),
                        _draft(
                            2,
                            "two.png",
                            _png_of_size(AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES),
                            "image/png",
                        ),
                    )
                ),
            },
        )
        for conflict in conflicts:
            with (
                self.subTest(names=tuple(d.display_name for d in conflict["workspace"])),
                self.assertRaises(AgentSessionOperationWorkspaceError),
            ):
                operation_workspace.merge_agent_session_output_drafts(**conflict)

    def test_mixed_publication_accepts_exact_sixteen_mebibyte_native_boundary(self) -> None:
        generated = AgentRunNativeImageArtifactDrafts(
            (
                _draft(
                    1,
                    "one.png",
                    _png_of_size(AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES),
                    "image/png",
                ),
                _draft(
                    2,
                    "two.png",
                    _png_of_size(AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES),
                    "image/png",
                ),
            )
        )

        publication = operation_workspace.merge_agent_session_output_drafts(
            workspace=(),
            generated=generated,
        )

        self.assertEqual(len(publication), 2)
        self.assertEqual(sum(len(draft.content) for draft in publication), 16 * 1024 * 1024)


def _draft(
    position: int,
    display_name: str,
    content: bytes,
    media_type: str = "application/octet-stream",
) -> AgentRunArtifactDraft:
    return AgentRunArtifactDraft(
        position=position,
        display_name=display_name,
        media_type=media_type,
        content=content,
    )


def _png(payload: bytes) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + payload


def _png_of_size(size: int) -> bytes:
    return _png(b"x" * (size - 8))


if __name__ == "__main__":
    unittest.main()
