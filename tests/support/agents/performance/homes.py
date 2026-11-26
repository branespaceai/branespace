"""Byte-verified input restoration for an explicitly owned disposable fixture.

All generated plugin paths stay at the same work location. Each measured run
starts in a new process after restoring the complete directory, which also
prevents warmed authority/fact objects from leaking between samples.
"""

import fcntl
import json
import os
import re
import shutil
import stat
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

_MARKER = "branespace-fixed-prompt-fixture.v1"


def _manifest(directory):
    result = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError("A fixed fixture cannot contain symbolic links.")
        if path.is_file():
            result[str(path.relative_to(directory))] = sha256(path.read_bytes()).hexdigest()
    return result


class FixedHomes:
    def __init__(self, root):
        self.root = Path(root).absolute()
        if self.root.is_symlink() or self.root.resolve() != self.root:
            raise ValueError("The fixture root must be a physical absolute path.")
        marker = json.loads((self.root / "owner.json").read_text())
        if marker.get("schema_id") != _MARKER or marker.get("root") != str(self.root):
            raise ValueError("This directory is not an owned prompt fixture.")
        self.work = self.root / "work"

    @classmethod
    def create(cls, root):
        root = Path(root).resolve()
        root.mkdir(mode=0o700, parents=True, exist_ok=False)
        (root / "owner.json").write_text(
            json.dumps(dict(schema_id=_MARKER, root=str(root), fixture_id=str(uuid4()))) + "\n"
        )
        os.chmod(root / "owner.json", 0o600)
        (root / "work").mkdir(mode=0o700)
        (root / "snapshots").mkdir(mode=0o700)
        return cls(root)

    @contextmanager
    def exclusive(self):
        """Hold across restore, child execution and shutdown, never just copying."""
        with (self.root / "runner.lock").open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Another run owns this disposable fixture.") from None
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _snapshot(self, name, artifact=None):
        if name not in {"small", "large", "short"}:
            raise ValueError("Unknown fixed home scale.")
        if artifact is None:
            extended = self.root / "length-seeds" / name
            if (extended / "manifest.json").exists():
                return extended
            return self.root / "snapshots" / name
        if type(artifact) is not str or re.fullmatch(r"[0-9a-f]{64}", artifact) is None:
            raise ValueError("Prepared input requires an exact source artifact.")
        return self.root / "prepared" / artifact / name

    def capture(self, name, *, artifact=None, length_seed=False):
        """Caller must stop all fixture writers before capturing input state."""
        snapshot = (
            self.root / "length-seeds" / name if length_seed else self._snapshot(name, artifact)
        )
        manifest = _manifest(self.work)
        if any(path.endswith(("-wal", "-journal")) for path in manifest):
            raise RuntimeError("Close fixture database writers before snapshotting.")
        snapshot.mkdir(mode=0o700, parents=True)
        shutil.copytree(self.work, snapshot / "work")
        if _manifest(snapshot / "work") != manifest:
            raise RuntimeError("Fixture input changed while it was captured.")
        (snapshot / "manifest.json").write_text(json.dumps(manifest, sort_keys=True) + "\n")
        return self.identity(name, artifact=artifact)

    def identity(self, name, *, artifact=None):
        manifest = (self._snapshot(name, artifact) / "manifest.json").read_bytes()
        return sha256(manifest).hexdigest()

    def restore(self, name, *, artifact=None):
        snapshot = self._snapshot(name, artifact)
        manifest = json.loads((snapshot / "manifest.json").read_text())
        if _manifest(snapshot / "work") != manifest:
            raise RuntimeError("The fixed input snapshot was changed.")
        if self.work.is_symlink():
            raise RuntimeError("The disposable work directory was replaced by a link.")
        # Activated fixture artifacts intentionally have read-only directories.
        # Relax only this owned disposable tree before removing its last run.
        for directory, children, _ in os.walk(self.work):
            path = Path(directory)
            if path.is_symlink() or any((path / child).is_symlink() for child in children):
                raise RuntimeError("Disposable cleanup refuses linked directories.")
            os.chmod(path, stat.S_IMODE(path.stat().st_mode) | stat.S_IWUSR | stat.S_IXUSR)
        shutil.rmtree(self.work)
        shutil.copytree(snapshot / "work", self.work)
        if _manifest(self.work) != manifest:
            raise RuntimeError("Restored fixture differs from the fixed input.")
        return dict(
            scale=name,
            input_sha256=self.identity(name, artifact=artifact),
            restored_files=len(manifest),
        )

    def prepare_source(self, name, *, scenarios=False, role_set="tools"):
        """Admit changed code once, offline, then freeze its repeatable inputs.

        Each variant starts from the same untouched business-history seed.
        Normal storage maintenance may append admission facts/migrations, so it
        happens before snapshotting and outside every measured sample.
        """
        from branespace.app.runtime.storage.maintenance import maintain_selected_core
        from branespace.app.runtime.storage.selection import admitted_provider

        admitted_provider.cache_clear()
        if role_set not in {"tools", "full"} or role_set != "tools" and not scenarios:
            raise ValueError("Unknown fixed Profile role recipe.")
        artifact = admitted_provider(engine="sqlite").artifact_digest
        if scenarios:
            # Freeze the expanded fixture separately from the original Basic
            # baseline. Test-only source changes also invalidate this recipe.
            recipe = sha256(artifact.encode())
            recipe.update(role_set.encode())
            for path in sorted(Path(__file__).parent.glob("*.py")):
                recipe.update(path.name.encode())
                recipe.update(path.read_bytes())
            artifact = recipe.hexdigest()
        if not self._snapshot(name, artifact).exists():
            self.restore(name)
            metadata = json.loads((self.work / "case.json").read_text())
            # Length seeds may have used a new loopback port while retaining
            # the original case descriptor. Freeze the actual provider target
            # in the prepared recipe, never alter bytes after restoration.
            metadata["model_port"] = json.loads((self.work / "transport.json").read_text())["port"]
            (self.work / "case.json").write_text(json.dumps(metadata, indent=2) + "\n")
            maintain_selected_core(self.work / metadata["home"])
            if scenarios:
                from .scenarios import prepare

                prepare(self.work, role_set=role_set)
            self.capture(name, artifact=artifact)
        return artifact
