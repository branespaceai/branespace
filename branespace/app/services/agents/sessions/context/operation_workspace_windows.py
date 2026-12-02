"""Private NTFS handle custody for the operation-local workspace (ADR-147)."""

from __future__ import annotations

import ntpath
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.plugins.artifact_windows import validate_windows_component
from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi
from branespace.bootstrap.windows.custody import ensure_private_home, private_directory

from . import operation_workspace as workspace

_ERROR = "turn output workspace custody changed."


def _private_facts(api, handle):
    facts = api.facts(handle)  # Rejects reparse points, devices, hard links and pending deletion.
    api.no_named_streams(handle, facts)
    acl = api.security.describe(handle)
    user = api.security.process_user
    # Windows mkdir(0700) grants its owner, SYSTEM and local Administrators.
    # OWNER RIGHTS refers to the verified owner; ordinary output files inherit
    # these ACEs. The retained parent prevents inherited access changing roots.
    private_sids = {user, "S-1-3-4", "S-1-5-18", "S-1-5-32-544"}
    if (
        acl.owner != user
        or not acl.control & 4
        or (facts.directory and not acl.control & 0x1000)
        or not acl.entries
        or any(sid not in private_sids or kind not in {0, 1} for sid, _, kind, _ in acl.entries)
    ):
        raise workspace.AgentSessionOperationWorkspaceError(_ERROR)
    return facts, acl


def _directory(stack, home, api, parent, path, *, create=False, exist_ok=False):
    if create:
        # All named ancestors are already held without delete sharing.
        try:
            path.mkdir(mode=0o700, exist_ok=exist_ok)
        except FileExistsError as exc:
            raise workspace.AgentSessionOperationWorkspaceError(
                "turn operation workspace already exists."
            ) from exc
    handle = stack.enter_context(home.api.opened(parent, path.name, directory=True))
    _private_facts(api, handle)
    return handle


@dataclass(frozen=True)
class _PreparedInputs:
    api: WindowsArtifactApi
    handle: int
    name_limit: int
    identities: tuple[tuple[int, bytes], ...]

    def validate_input_name(self, name: str) -> None:
        if ntpath.isreserved(name) or ntpath.basename(name) != name:
            raise workspace.AgentSessionOperationWorkspaceError(
                "turn input artifact name is unsafe."
            )
        if len(name.encode("utf-16-le")) // 2 > self.name_limit:
            raise workspace.AgentSessionOperationWorkspaceError(
                "turn input artifact name exceeds the filesystem component limit."
            )

    def write_input(self, name: str, raw: bytes) -> None:
        with (
            self.api.security.descriptor("mutable") as descriptor,
            self.api.opened(
                self.handle, name, directory=False, create=True, descriptor=descriptor
            ) as file,
        ):
            self.api.write(file, raw)
            self.api.flush(file)
            facts, _ = _private_facts(self.api, file)
            if facts.size != len(raw) or self.api.read(file, len(raw)) != raw:
                raise workspace.AgentSessionOperationWorkspaceError(
                    "turn input artifact size changed."
                )
            with self.api.opened(self.handle, name, directory=False, metadata_only=True) as named:
                if self.api.facts(named) != facts or self.api.facts(file) != facts:
                    raise workspace.AgentSessionOperationWorkspaceError(
                        "turn input file custody changed."
                    )


@contextmanager
def _directories(root: Path, *, create: bool):
    home_path = root.parent.parent
    if create:
        ensure_private_home(home_path, ())
    api = WindowsArtifactApi()
    with private_directory(home_path) as home, ExitStack() as stack:
        parent = _directory(
            stack, home, api, home.handle, root.parent, create=create, exist_ok=True
        )
        turn = _directory(stack, home, api, parent, root, create=create)
        inputs = None
        if create:
            inputs = _directory(stack, home, api, turn, root / "inputs", create=True)
            _directory(stack, home, api, turn, root / "work", create=True)
        outputs = _directory(stack, home, api, turn, root / "outputs", create=create)
        handles = (home.handle, parent, turn, outputs)
        anchored = tuple(_private_facts(api, handle) for handle in handles)
        yield home.api, api, inputs, outputs, tuple(facts.identity for facts, _acl in anchored)
        # Creating/mutating children can change directory timestamps; the
        # retained directory identities and access must still be identical.
        for handle, (initial, access) in zip(handles, anchored, strict=True):
            current, current_access = _private_facts(api, handle)
            if current.identity != initial.identity or current_access != access:
                raise workspace.AgentSessionOperationWorkspaceError(_ERROR)


@contextmanager
def prepared_directories(root: Path):
    with _directories(root, create=True) as (_, api, inputs, _, identities):
        yield _PreparedInputs(api, inputs, api.local_volume(inputs), identities)


def snapshot(operation, *, collect):
    """Hold all files through the final check. Metadata inspection reads no bytes."""
    with _directories(operation.root, create=False) as (native, api, _, outputs, identities):
        expected = (operation._outputs_device, operation._outputs_inode)
        volume, identifier = identities[-1]
        if (
            identities != operation._windows_directory_identities
            or (volume, int.from_bytes(identifier, "little")) != expected
        ):
            raise workspace.AgentSessionOperationWorkspaceError(_ERROR)
        before = _private_facts(api, outputs)
        names = workspace._bounded_canonical_output_names(native.names(outputs))
        if len({name.casefold() for name in names}) != len(names):
            raise workspace.AgentSessionOperationWorkspaceError("turn output names must be unique.")
        with ExitStack() as stack:
            total = 0
            held = []
            drafts = []
            for name in names:
                validate_windows_component(name)
                # A normal data handle denies write and delete sharing until
                # every sibling has been checked and the final scan is complete.
                file = stack.enter_context(api.opened(outputs, name, directory=False))
                state = _private_facts(api, file)
                size = state[0].size
                if size > workspace.MAX_WORKSPACE_OUTPUT_FILE_BYTES:
                    raise workspace.AgentSessionOperationWorkspaceError(
                        "turn output file exceeds the workspace limit."
                    )
                total += size
                if total > workspace.MAX_WORKSPACE_OUTPUT_AGGREGATE_BYTES:
                    raise workspace.AgentSessionOperationWorkspaceError(
                        "turn output aggregate exceeds the workspace limit."
                    )
                raw = None
                if collect:
                    raw = api.read(file, size)
                    if len(raw) != size:
                        raise workspace.AgentSessionOperationWorkspaceError(_ERROR)
                    drafts.append(workspace._output_draft(len(drafts) + 1, name, raw))
                held.append((name, file, state, raw))

            for _, file, state, raw in held:
                if raw is not None and api.read(file, state[0].size) != raw:
                    raise workspace.AgentSessionOperationWorkspaceError(_ERROR)
            for name, file, state, _ in held:
                with api.opened(outputs, name, directory=False) as named:
                    if _private_facts(api, named) != state or _private_facts(api, file) != state:
                        raise workspace.AgentSessionOperationWorkspaceError(_ERROR)
            if (
                workspace._bounded_canonical_output_names(native.names(outputs)) != names
                or _private_facts(api, outputs) != before
            ):
                raise workspace.AgentSessionOperationWorkspaceError(_ERROR)
            return workspace.AgentSessionOperationWorkspaceOutputBudget(
                frozenset(names), total
            ), tuple(drafts)
