"""Bounded operation-local workspace custody for durable sequential turns."""

from __future__ import annotations

import mimetypes
import os
import stat
import unicodedata
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_MAX_AGGREGATE_CONTENT_BYTES,
    AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES,
    AGENT_RUN_ARTIFACT_MAX_COUNT,
    AGENT_RUN_ARTIFACT_MAX_DISPLAY_NAME_BYTES,
    AgentRunArtifactDraft,
    AgentRunArtifactPublication,
    AgentRunNativeImageArtifactDrafts,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AgentRunContractValidationError,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    validate_uuid,
)
from branespace.kernel.domain.substrate.objects import ObjectId

MAX_WORKSPACE_OUTPUT_FILES = AGENT_RUN_ARTIFACT_MAX_COUNT
MAX_WORKSPACE_OUTPUT_FILE_BYTES = AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES
MAX_WORKSPACE_OUTPUT_AGGREGATE_BYTES = AGENT_RUN_ARTIFACT_MAX_AGGREGATE_CONTENT_BYTES


class AgentSessionOperationWorkspaceError(RuntimeError):
    """Raised when exact workspace custody or output validation fails."""


def merge_agent_session_output_drafts(
    *,
    workspace: tuple[AgentRunArtifactDraft, ...],
    generated: AgentRunNativeImageArtifactDrafts,
) -> AgentRunArtifactPublication:
    """Merge both output lanes under one authoritative artifact budget."""

    try:
        if type(generated) is not AgentRunNativeImageArtifactDrafts:
            raise AgentRunContractValidationError("generated image artifact provenance is invalid.")
        return AgentRunArtifactPublication(
            generic_artifacts=workspace,
            native_image_artifacts=generated,
        )
    except AgentRunContractValidationError as exc:
        raise AgentSessionOperationWorkspaceError(
            "turn output artifacts exceed their shared publication bounds."
        ) from exc


@dataclass(frozen=True, slots=True)
class _CollectedOutput:
    name: str
    descriptor: int
    snapshot: tuple[int, ...]
    content: bytes


@dataclass(frozen=True, slots=True)
class AgentSessionOperationWorkspaceOutputBudget:
    """Bounded metadata snapshot of the exact prepared output directory."""

    names: frozenset[str]
    aggregate_bytes: int


@dataclass(frozen=True, slots=True)
class AgentSessionOperationWorkspace:
    root: Path
    inputs: Path
    work: Path
    outputs: Path
    _outputs_device: int
    _outputs_inode: int
    _windows_directory_identities: tuple[tuple[int, bytes], ...] = ()

    @classmethod
    def prepare(
        cls,
        *,
        home: Path | None,
        turn_id: str,
        attachments: tuple[AgentSessionTurnAttachment, ...],
    ) -> AgentSessionOperationWorkspace:
        exact_turn_id = validate_uuid("turn_id", turn_id)
        app_home = resolve_home(home)
        root = app_home / "agent-session-workspaces" / exact_turn_id
        inputs, work, outputs = root / "inputs", root / "work", root / "outputs"
        try:
            with _prepared_directories(root) as native:
                objects = LocalObjectStore(root=app_home / "objects")
                for attachment in attachments:
                    content = objects.get(ObjectId(attachment.content_object_id))
                    if len(content) != attachment.size_bytes:
                        raise AgentSessionOperationWorkspaceError(
                            "turn input artifact size changed."
                        )
                    name = _workspace_input_name(attachment, directory=inputs, native=native)
                    if native is None:
                        _write_new_regular_file(inputs / name, content)
                    else:
                        native.write_input(name, content)
                output_status = os.stat(outputs, follow_symlinks=False)
                if not stat.S_ISDIR(output_status.st_mode):
                    raise AgentSessionOperationWorkspaceError(
                        "turn output workspace is not a directory."
                    )
                return cls(
                    root=root,
                    inputs=inputs,
                    work=work,
                    outputs=outputs,
                    _outputs_device=output_status.st_dev,
                    _outputs_inode=output_status.st_ino,
                    _windows_directory_identities=native.identities if native is not None else (),
                )
        except AgentSessionOperationWorkspaceError:
            raise
        except Exception as exc:
            raise AgentSessionOperationWorkspaceError(
                "turn operation workspace could not be prepared."
            ) from exc

    def collect_output_drafts(self) -> tuple[AgentRunArtifactDraft, ...]:
        """Read one all-or-none bounded snapshot of direct regular-file outputs."""

        directory_descriptor: int | None = None
        collected_outputs: list[_CollectedOutput] = []
        try:
            _validate_workspace_layout(self)
            if os.name == "nt":
                from .operation_workspace_windows import snapshot

                return snapshot(self, collect=True)[1]
            _require_secure_workspace_primitives()
            directory_descriptor = _open_output_directory(self.outputs)
            initial_directory = os.fstat(directory_descriptor)
            _require_expected_output_directory(
                initial_directory,
                expected_device=self._outputs_device,
                expected_inode=self._outputs_inode,
            )
            _require_output_path_identity(
                self.outputs,
                initial_directory,
                expected_device=self._outputs_device,
                expected_inode=self._outputs_inode,
            )
            initial_directory_snapshot = _directory_snapshot(initial_directory)
            names = _list_output_names(directory_descriptor)
            aggregate = 0
            for name in names:
                collected = _collect_open_output_file(directory_descriptor, name)
                collected_outputs.append(collected)
                aggregate += len(collected.content)
                if aggregate > MAX_WORKSPACE_OUTPUT_AGGREGATE_BYTES:
                    raise AgentSessionOperationWorkspaceError(
                        "turn output aggregate exceeds the workspace limit."
                    )
            _require_stable_output_directory(
                directory_descriptor,
                path=self.outputs,
                names=names,
                initial_snapshot=initial_directory_snapshot,
                expected_device=self._outputs_device,
                expected_inode=self._outputs_inode,
            )
            for collected in collected_outputs:
                _revalidate_collected_output(directory_descriptor, collected)
            for collected in collected_outputs:
                _revalidate_collected_output_metadata(directory_descriptor, collected)
            _require_stable_output_directory(
                directory_descriptor,
                path=self.outputs,
                names=names,
                initial_snapshot=initial_directory_snapshot,
                expected_device=self._outputs_device,
                expected_inode=self._outputs_inode,
            )
            return tuple(
                _output_draft(position, collected.name, collected.content)
                for position, collected in enumerate(collected_outputs, start=1)
            )
        except AgentSessionOperationWorkspaceError:
            raise
        except Exception as exc:
            raise AgentSessionOperationWorkspaceError(
                "turn output workspace could not be collected."
            ) from exc
        finally:
            for collected in reversed(collected_outputs):
                os.close(collected.descriptor)
            if directory_descriptor is not None:
                os.close(directory_descriptor)

    def inspect_output_budget(self) -> AgentSessionOperationWorkspaceOutputBudget:
        """Inspect bounded output metadata without reading artifact content."""

        directory_descriptor: int | None = None
        try:
            _validate_workspace_layout(self)
            if os.name == "nt":
                from .operation_workspace_windows import snapshot

                return snapshot(self, collect=False)[0]
            _require_secure_workspace_primitives()
            directory_descriptor = _open_output_directory(self.outputs)
            initial_directory = os.fstat(directory_descriptor)
            _require_expected_output_directory(
                initial_directory,
                expected_device=self._outputs_device,
                expected_inode=self._outputs_inode,
            )
            _require_output_path_identity(
                self.outputs,
                initial_directory,
                expected_device=self._outputs_device,
                expected_inode=self._outputs_inode,
            )
            initial_directory_snapshot = _directory_snapshot(initial_directory)
            names = _list_output_names(directory_descriptor)
            snapshots: dict[str, tuple[int, ...]] = {}
            aggregate = 0
            for name in names:
                metadata = os.stat(
                    name,
                    dir_fd=directory_descriptor,
                    follow_symlinks=False,
                )
                _require_bounded_regular_output(metadata)
                snapshots[name] = _regular_file_snapshot(metadata)
                aggregate += metadata.st_size
                if aggregate > MAX_WORKSPACE_OUTPUT_AGGREGATE_BYTES:
                    raise AgentSessionOperationWorkspaceError(
                        "turn output aggregate exceeds the workspace limit."
                    )
            _require_stable_output_directory(
                directory_descriptor,
                path=self.outputs,
                names=names,
                initial_snapshot=initial_directory_snapshot,
                expected_device=self._outputs_device,
                expected_inode=self._outputs_inode,
            )
            for name, snapshot in snapshots.items():
                current = os.stat(
                    name,
                    dir_fd=directory_descriptor,
                    follow_symlinks=False,
                )
                _require_bounded_regular_output(current)
                if _regular_file_snapshot(current) != snapshot:
                    raise AgentSessionOperationWorkspaceError(
                        "turn output changed while it was being inspected."
                    )
            _require_stable_output_directory(
                directory_descriptor,
                path=self.outputs,
                names=names,
                initial_snapshot=initial_directory_snapshot,
                expected_device=self._outputs_device,
                expected_inode=self._outputs_inode,
            )
            return AgentSessionOperationWorkspaceOutputBudget(
                names=frozenset(names),
                aggregate_bytes=aggregate,
            )
        except AgentSessionOperationWorkspaceError:
            raise
        except Exception as exc:
            raise AgentSessionOperationWorkspaceError(
                "turn output workspace could not be inspected."
            ) from exc
        finally:
            if directory_descriptor is not None:
                os.close(directory_descriptor)


@contextmanager
def _prepared_directories(root: Path):
    if os.name == "nt":
        from .operation_workspace_windows import prepared_directories

        with prepared_directories(root) as native:
            yield native
        return
    _ensure_private_directory(root.parent)
    if root.exists() or root.is_symlink():
        raise AgentSessionOperationWorkspaceError("turn operation workspace already exists.")
    root.mkdir(mode=0o700)
    for name in ("inputs", "work", "outputs"):
        (root / name).mkdir(mode=0o700)
    yield None


def _output_draft(position: int, name: str, content: bytes) -> AgentRunArtifactDraft:
    return AgentRunArtifactDraft(
        position=position,
        display_name=name,
        media_type=mimetypes.guess_type(name, strict=False)[0] or "application/octet-stream",
        content=content,
    )


def _validate_workspace_layout(workspace: AgentSessionOperationWorkspace) -> None:
    paths = (workspace.root, workspace.inputs, workspace.work, workspace.outputs)
    if any(
        not path.is_absolute()
        or "\x00" in os.fspath(path)
        or Path(os.path.normpath(os.fspath(path))) != path
        for path in paths
    ):
        raise AgentSessionOperationWorkspaceError("turn workspace path is unsafe.")
    if (
        workspace.inputs != workspace.root / "inputs"
        or workspace.work != workspace.root / "work"
        or workspace.outputs != workspace.root / "outputs"
    ):
        raise AgentSessionOperationWorkspaceError("turn workspace layout is invalid.")


def _require_secure_workspace_primitives() -> None:
    for name in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK"):
        _required_workspace_flag(name)
    if (
        os.open not in os.supports_dir_fd
        or os.stat not in os.supports_dir_fd
        or os.stat not in os.supports_follow_symlinks
        or os.scandir not in os.supports_fd
    ):
        raise AgentSessionOperationWorkspaceError(
            "secure output workspace collection is unavailable on this platform."
        )


def _open_output_directory(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    flags |= _required_workspace_flag("O_DIRECTORY")
    flags |= _required_workspace_flag("O_NOFOLLOW")
    descriptor = os.open(path, flags)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISDIR(metadata.st_mode):
            raise AgentSessionOperationWorkspaceError("turn output workspace is not a directory.")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _list_output_names(directory_descriptor: int) -> tuple[str, ...]:
    with os.scandir(directory_descriptor) as entries:
        return _bounded_canonical_output_names(entry.name for entry in entries)


def _bounded_canonical_output_names(names: Iterable[str]) -> tuple[str, ...]:
    collected: list[str] = []
    normalized_names: set[str] = set()
    for name in names:
        if len(collected) >= MAX_WORKSPACE_OUTPUT_FILES:
            raise AgentSessionOperationWorkspaceError(
                "turn output file count exceeds the workspace limit."
            )
        normalized = _canonical_output_name(name)
        if normalized in normalized_names:
            raise AgentSessionOperationWorkspaceError(
                "turn output names must be unique after normalization."
            )
        normalized_names.add(normalized)
        if normalized != name:
            raise AgentSessionOperationWorkspaceError(
                "turn output name must use canonical Unicode normalization."
            )
        collected.append(normalized)
    return tuple(sorted(collected))


def _canonical_output_name(name: object) -> str:
    if type(name) is not str:
        raise AgentSessionOperationWorkspaceError("turn output name is unsafe.")
    normalized = unicodedata.normalize("NFC", name)
    if (
        not normalized
        or normalized != normalized.strip()
        or normalized in {".", ".."}
        or "/" in normalized
        or "\\" in normalized
        or any(not character.isprintable() for character in normalized)
    ):
        raise AgentSessionOperationWorkspaceError("turn output name is unsafe.")
    try:
        encoded = normalized.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise AgentSessionOperationWorkspaceError("turn output name is unsafe.") from None
    if len(encoded) > AGENT_RUN_ARTIFACT_MAX_DISPLAY_NAME_BYTES:
        raise AgentSessionOperationWorkspaceError("turn output name is too long.")
    return normalized


def _collect_open_output_file(
    directory_descriptor: int,
    name: str,
) -> _CollectedOutput:
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    flags |= _required_workspace_flag("O_NOFOLLOW")
    flags |= _required_workspace_flag("O_NONBLOCK")
    descriptor = os.open(name, flags, dir_fd=directory_descriptor)
    try:
        before = os.fstat(descriptor)
        _require_bounded_regular_output(before)
        content = _read_bounded_output(descriptor)
        if len(content) != before.st_size:
            raise AgentSessionOperationWorkspaceError(
                "turn output changed while it was being collected."
            )
        os.lseek(descriptor, 0, os.SEEK_SET)
        if _read_bounded_output(descriptor) != content:
            raise AgentSessionOperationWorkspaceError(
                "turn output changed while it was being collected."
            )
        after = os.fstat(descriptor)
        if _regular_file_snapshot(after) != _regular_file_snapshot(before):
            raise AgentSessionOperationWorkspaceError(
                "turn output changed while it was being collected."
            )
        named = os.stat(
            name,
            dir_fd=directory_descriptor,
            follow_symlinks=False,
        )
        _require_bounded_regular_output(named)
        if _regular_file_snapshot(named) != _regular_file_snapshot(after):
            raise AgentSessionOperationWorkspaceError(
                "turn output changed while it was being collected."
            )
        return _CollectedOutput(
            name=name,
            descriptor=descriptor,
            snapshot=_regular_file_snapshot(after),
            content=content,
        )
    except BaseException:
        os.close(descriptor)
        raise


def _revalidate_collected_output(
    directory_descriptor: int,
    collected: _CollectedOutput,
) -> None:
    os.lseek(collected.descriptor, 0, os.SEEK_SET)
    if _read_bounded_output(collected.descriptor) != collected.content:
        raise AgentSessionOperationWorkspaceError(
            "turn output changed while it was being collected."
        )
    _revalidate_collected_output_metadata(directory_descriptor, collected)


def _revalidate_collected_output_metadata(
    directory_descriptor: int,
    collected: _CollectedOutput,
) -> None:
    opened = os.fstat(collected.descriptor)
    _require_bounded_regular_output(opened)
    if _regular_file_snapshot(opened) != collected.snapshot:
        raise AgentSessionOperationWorkspaceError(
            "turn output changed while it was being collected."
        )
    named = os.stat(
        collected.name,
        dir_fd=directory_descriptor,
        follow_symlinks=False,
    )
    _require_bounded_regular_output(named)
    if _regular_file_snapshot(named) != collected.snapshot:
        raise AgentSessionOperationWorkspaceError(
            "turn output changed while it was being collected."
        )


def _read_bounded_output(descriptor: int) -> bytes:
    content = bytearray()
    while True:
        remaining = MAX_WORKSPACE_OUTPUT_FILE_BYTES + 1 - len(content)
        if remaining <= 0:
            raise AgentSessionOperationWorkspaceError(
                "turn output file exceeds the workspace limit."
            )
        chunk = os.read(descriptor, min(64 * 1024, remaining))
        if not chunk:
            return bytes(content)
        content.extend(chunk)


def _require_bounded_regular_output(metadata: os.stat_result) -> None:
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
        raise AgentSessionOperationWorkspaceError("turn outputs must be unlinked regular files.")
    if metadata.st_size > MAX_WORKSPACE_OUTPUT_FILE_BYTES:
        raise AgentSessionOperationWorkspaceError("turn output file exceeds the workspace limit.")


def _require_expected_output_directory(
    metadata: os.stat_result,
    *,
    expected_device: int,
    expected_inode: int,
) -> None:
    if not stat.S_ISDIR(metadata.st_mode) or (metadata.st_dev, metadata.st_ino) != (
        expected_device,
        expected_inode,
    ):
        raise AgentSessionOperationWorkspaceError("turn output workspace custody changed.")


def _require_output_path_identity(
    path: Path,
    opened: os.stat_result,
    *,
    expected_device: int,
    expected_inode: int,
) -> None:
    named = os.stat(path, follow_symlinks=False)
    _require_expected_output_directory(
        named,
        expected_device=expected_device,
        expected_inode=expected_inode,
    )
    if (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino):
        raise AgentSessionOperationWorkspaceError("turn output workspace custody changed.")


def _require_stable_output_directory(
    directory_descriptor: int,
    *,
    path: Path,
    names: tuple[str, ...],
    initial_snapshot: tuple[int, ...],
    expected_device: int,
    expected_inode: int,
) -> None:
    if _list_output_names(directory_descriptor) != names:
        raise AgentSessionOperationWorkspaceError(
            "turn output workspace changed while it was being collected."
        )
    current = os.fstat(directory_descriptor)
    if _directory_snapshot(current) != initial_snapshot:
        raise AgentSessionOperationWorkspaceError(
            "turn output workspace changed while it was being collected."
        )
    _require_expected_output_directory(
        current,
        expected_device=expected_device,
        expected_inode=expected_inode,
    )
    _require_output_path_identity(
        path,
        current,
        expected_device=expected_device,
        expected_inode=expected_inode,
    )


def _directory_snapshot(metadata: os.stat_result) -> tuple[int, ...]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_nlink,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _regular_file_snapshot(metadata: os.stat_result) -> tuple[int, ...]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_nlink,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _required_workspace_flag(name: str) -> int:
    value = getattr(os, name, None)
    if type(value) is not int or value == 0:
        raise AgentSessionOperationWorkspaceError(
            f"secure output workspace collection requires {name}."
        )
    return value


def _ensure_private_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(metadata.st_mode):
        raise AgentSessionOperationWorkspaceError("workspace parent is not a directory.")


def _workspace_input_name(
    attachment: AgentSessionTurnAttachment,
    *,
    directory: Path,
    native=None,
) -> str:
    name = attachment.display_name
    if Path(name).name != name or name in {".", ".."} or "\x00" in name:
        raise AgentSessionOperationWorkspaceError("turn input artifact name is unsafe.")
    workspace_name = f"{attachment.position:02d}-{name}"
    if native is not None:
        native.validate_input_name(workspace_name)
        return workspace_name
    try:
        name_limit = os.pathconf(directory, "PC_NAME_MAX")
    except (AttributeError, OSError, ValueError) as exc:
        raise AgentSessionOperationWorkspaceError(
            "turn input filesystem name limit is unavailable."
        ) from exc
    if type(name_limit) is not int or name_limit <= 0:
        raise AgentSessionOperationWorkspaceError(
            "turn input filesystem name limit is unavailable."
        )
    if len(os.fsencode(workspace_name)) > name_limit:
        raise AgentSessionOperationWorkspaceError(
            "turn input artifact name exceeds the filesystem component limit."
        )
    return workspace_name


def _write_new_regular_file(path: Path, content: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    try:
        view = memoryview(content)
        written = 0
        while written < len(view):
            count = os.write(descriptor, view[written:])
            if count <= 0:
                raise OSError("workspace input write made no progress")
            written += count
        os.fsync(descriptor)
        metadata = os.fstat(descriptor)
        named = os.stat(path, follow_symlinks=False)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_nlink != 1
            or (metadata.st_dev, metadata.st_ino) != (named.st_dev, named.st_ino)
        ):
            raise AgentSessionOperationWorkspaceError("workspace input file custody changed.")
    finally:
        os.close(descriptor)


__all__ = (
    "AgentSessionOperationWorkspace",
    "AgentSessionOperationWorkspaceError",
    "AgentSessionOperationWorkspaceOutputBudget",
    "MAX_WORKSPACE_OUTPUT_AGGREGATE_BYTES",
    "MAX_WORKSPACE_OUTPUT_FILE_BYTES",
    "MAX_WORKSPACE_OUTPUT_FILES",
    "merge_agent_session_output_drafts",
)
