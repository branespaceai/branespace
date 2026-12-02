"""ADR-147 output and accepted-input custody on an ordinary Windows filesystem."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi
from branespace.app.services.agents.sessions.context import operation_workspace as workspace
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment


def _extended_path(path: Path) -> Path:
    return Path("\\\\?\\" + str(path))


@unittest.skipUnless(os.name == "nt", "requires native Windows filesystem handles")
class WindowsOperationWorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = Path(tempfile.mkdtemp())
        # Preserve ordinary product paths. Some legal NTFS component names
        # put the test tree over MAX_PATH under CI's temporary directory.
        cls.addClassCleanup(shutil.rmtree, _extended_path(scratch))
        cls.home = ensure_home(scratch / "personal")

    def prepare(self, *attachments):
        return workspace.AgentSessionOperationWorkspace.prepare(
            home=self.home, turn_id=str(uuid4()), attachments=attachments
        )

    def attachment(self, name, content):
        stored = LocalObjectStore(root=self.home / "objects").put(content)
        return AgentSessionTurnAttachment(
            position=1,
            artifact_id=str(uuid4()),
            artifact_version_id=str(uuid4()),
            content_object_id=stored.object_id.value,
            display_name=name,
            media_type="text/plain",
            size_bytes=len(content),
        )

    def test_empty_output_and_one_real_text_are_collected(self):
        operation = self.prepare()
        self.assertEqual(operation.collect_output_drafts(), ())
        self.assertEqual(operation.inspect_output_budget().names, frozenset())
        (operation.outputs / "résumé.txt").write_bytes(b"synthetic answer")
        with mock.patch.object(WindowsArtifactApi, "read", side_effect=AssertionError):
            budget = operation.inspect_output_budget()
        self.assertEqual(budget.names, {"résumé.txt"})
        self.assertEqual(budget.aggregate_bytes, 16)
        (draft,) = operation.collect_output_drafts()
        self.assertEqual(
            (draft.position, draft.display_name, draft.media_type, draft.content),
            (1, "résumé.txt", "text/plain", b"synthetic answer"),
        )

    def test_new_and_replaced_parent_cannot_supply_a_different_output(self):
        operation = self.prepare()
        detached = operation.root.with_name(str(uuid4()))
        operation.root.rename(detached)
        operation.root.mkdir(mode=0o700)
        # Reuse the original outputs directory. Its own file ID still matches;
        # the prepared turn directory's identity must refuse this new parent.
        (detached / "outputs").rename(operation.outputs)
        for read in (operation.collect_output_drafts, operation.inspect_output_budget):
            with self.assertRaises(workspace.AgentSessionOperationWorkspaceError):
                read()

    def test_junction_hard_link_and_alternate_stream_are_refused(self):
        other = self.home / str(uuid4())
        other.mkdir(mode=0o700)
        (other / "original.txt").write_bytes(b"synthetic elsewhere")
        for kind in ("junction", "hardlink", "alternate-stream"):
            with self.subTest(kind=kind):
                operation = self.prepare()
                item = operation.outputs / "item"
                if kind == "junction":
                    subprocess.run(
                        ["cmd.exe", "/d", "/c", "mklink", "/J", str(item), str(other)],
                        check=True,
                        capture_output=True,
                    )
                elif kind == "hardlink":
                    os.link(other / "original.txt", item)
                else:
                    item.write_bytes(b"synthetic visible")
                    Path(str(item) + ":extra").write_bytes(b"synthetic hidden")
                for read in (operation.collect_output_drafts, operation.inspect_output_budget):
                    with self.assertRaises(workspace.AgentSessionOperationWorkspaceError):
                        read()

    def test_files_are_stable_while_read_and_new_sibling_refuses_the_snapshot(self):
        operation = self.prepare()
        item = operation.outputs / "result.txt"
        item.write_bytes(b"original")
        read = WindowsArtifactApi.read
        observed = []

        def change_during_read(api, handle, maximum):
            raw = read(api, handle, maximum)
            if not observed:
                # The actual open handle denies write and deletion of the file.
                with self.assertRaises(PermissionError):
                    item.write_bytes(b"modified")
                with self.assertRaises(PermissionError):
                    item.rename(operation.outputs / "renamed.txt")
                (operation.outputs / "new.txt").write_bytes(b"synthetic")
                observed.append(True)
            return raw

        with (
            mock.patch.object(WindowsArtifactApi, "read", change_during_read),
            self.assertRaises(workspace.AgentSessionOperationWorkspaceError),
        ):
            operation.collect_output_drafts()
        self.assertEqual(observed, [True])
        self.assertEqual(item.read_bytes(), b"original")

    def test_count_file_and_aggregate_limits_reject_without_reading_file_bodies(self):
        for counts, length, message in (
            (workspace.MAX_WORKSPACE_OUTPUT_FILES + 1, 0, "file count exceeds"),
            (1, workspace.MAX_WORKSPACE_OUTPUT_FILE_BYTES + 1, "file exceeds"),
            (3, workspace.MAX_WORKSPACE_OUTPUT_FILE_BYTES, "aggregate exceeds"),
        ):
            with self.subTest(message=message):
                operation = self.prepare()
                for index in range(counts):
                    with (operation.outputs / f"{index}.txt").open("wb") as file:
                        file.truncate(length)
                with (
                    mock.patch.object(WindowsArtifactApi, "read", side_effect=AssertionError),
                    self.assertRaisesRegex(workspace.AgentSessionOperationWorkspaceError, message),
                ):
                    operation.inspect_output_budget()
                with self.assertRaisesRegex(workspace.AgentSessionOperationWorkspaceError, message):
                    operation.collect_output_drafts()

    def test_accepted_attachment_uses_actual_utf16_volume_limit_and_exact_bytes(self):
        raw = b"first line\r\nsecond line\x1a\x00"
        for name in ("notes.txt", "東京-😀.txt", "é" * 125 + ".txt"):
            with self.subTest(name=name):
                operation = self.prepare(self.attachment(name, raw))
                written = operation.inputs / ("01-" + name)
                self.assertEqual(_extended_path(written).read_bytes(), raw)
                self.assertEqual(operation.collect_output_drafts(), ())
        with self.assertRaisesRegex(
            workspace.AgentSessionOperationWorkspaceError, "filesystem component limit"
        ):
            self.prepare(self.attachment("a" * 249 + ".txt", raw))
