from __future__ import annotations

import errno
import json
import os
import select
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins import artifact_filesystem
from branespace.app.runtime.plugins import artifacts as rt_art
from branespace.app.runtime.storage import packages as storage_pkgs
from branespace.app.runtime.storage.package_manifest import storage_api_digest
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.backups import commands as bk_cmd
from branespace.app.services.backups import queries as bk_qry
from branespace.app.services.backups.dtos import NodeSnapshotError
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage import runtime as storage_rt
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.core_storage_v1 import CORE_STORAGE_CONTRACT
from tests.integration.extensions.runtime_core.test_plugin_runtime_artifacts import (
    file_mode,
    write_source_file,
)
from tests.support.extensions.runtime_loading import (
    append_activation_success,
    install_enabled,
    load_manifest,
    write_manifest,
)
from tests.unit.app.server.test_storage_lifecycle import _PACKAGE

PLUGIN_ID = "ai.branespace.fixture.darwin_publication"
NESTED = ("pkg/__init__.py", "pkg/sub/deep/mod.py", "bin/entry.sh")
_REPO_ROOT = Path(__file__).resolve().parents[4]
_MOD = "tests.integration.extensions.runtime_core.test_plugin_darwin_artifact_publication"


def _populate_source(root: Path, *, marker: str = "v1") -> Path:
    write_source_file(root, "pkg/__init__.py", b"from .sub.deep.mod import VALUE\n")
    write_source_file(root, "pkg/sub/deep/mod.py", f"VALUE = {marker!r}\n".encode())
    write_source_file(root, "bin/entry.sh", b"#!/bin/sh\nexit 0\n").chmod(0o755)
    return root


def _write_storage_package(root: Path, provider_id: str) -> Path:
    write_source_file(root, "fixture.py", _PACKAGE.encode())
    manifest = {
        "schema": "branespace.core-storage-package.v1",
        "provider_id": provider_id,
        "engine": "synthetic",
        "profile": "personal-core.v1",
        "contract_id": CORE_STORAGE_CONTRACT,
        "factory": "fixture:personal",
        "api_digest": storage_api_digest(),
        "destination_kind": "coordinates",
        "destination": "config/core-storage.destination.json",
        "artifacts": ["fixture.py"],
        "dependencies": {},
    }
    write_source_file(root, "storage-provider.json", json.dumps(manifest).encode())
    return root


def _ident(path: Path) -> tuple[int, int]:
    st = path.lstat()
    return (st.st_dev, st.st_ino)


def _stage(home: Path, source: Path, paths: tuple[str, ...] = NESTED):
    return rt_art.stage_plugin_runtime_artifacts(
        app_home=home, plugin_id=PLUGIN_ID, source_root=source, artifact_paths=paths
    )


def _is_published_stage_fd(home: Path, fd: int, mode: int) -> bool:
    rt = home / "runtime_artifacts"
    if mode != 0o500 or not rt.exists():
        return False
    ino = os.fstat(fd).st_ino
    return any(not c.name.startswith(".tmp") and c.lstat().st_ino == ino for c in rt.iterdir())


def _spawn_contended_worker(role: str, home: Path, extra: str) -> subprocess.Popen[str]:
    r_fd, w_fd = os.pipe()
    try:
        cmd = [sys.executable, "-B", "-m", _MOD, "--worker", role, str(w_fd), str(home), extra]
        proc = subprocess.Popen(
            cmd,
            cwd=_REPO_ROOT,
            pass_fds=(w_fd,),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    finally:
        os.close(w_fd)
    ready = False
    try:
        ready = bool(select.select([r_fd], [], [], 10.0)[0]) and os.read(r_fd, 1) == b"1"
    finally:
        os.close(r_fd)
    if not ready:
        try:
            _out, err = proc.communicate(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            _out, err = proc.communicate(timeout=5.0)
        raise AssertionError(
            f"worker {role} did not hit runtime_artifacts flock contention (exit={proc.returncode}): {err}"
        )
    return proc


def _worker_main(argv: list[str]) -> int:
    import fcntl

    role = argv[0]
    if role == "crash_before_seal":
        home, source, paths = Path(argv[1]), Path(argv[2]), tuple(argv[3:])
        real_fchmod = os.fchmod

        def crash_on_root(fd: int, mode: int) -> None:
            if _is_published_stage_fd(home, fd, mode):
                os._exit(88)
            real_fchmod(fd, mode)

        os.fchmod = crash_on_root  # type: ignore[assignment]
        _stage(home, source, paths)
        return 0

    ready_fd, home, arg = int(argv[1]), Path(argv[2]), argv[3]
    expected_op = fcntl.LOCK_SH if role == "read_once" else fcntl.LOCK_EX
    rt_ident = _ident(home / "runtime_artifacts")
    real_flock = fcntl.flock
    signaled, ready_open = False, True

    def tracked_flock(fd: int, op: int) -> None:
        nonlocal signaled, ready_open
        st = os.fstat(fd)
        if not signaled and (st.st_dev, st.st_ino) == rt_ident:
            if op != expected_op:
                raise AssertionError(f"unexpected flock operation {op} != {expected_op}")
            try:
                real_flock(fd, expected_op | fcntl.LOCK_NB)
            except BlockingIOError:
                os.write(ready_fd, b"1")
                os.close(ready_fd)
                ready_open = False
                signaled = True
            else:
                real_flock(fd, fcntl.LOCK_UN)
                raise AssertionError("expected runtime_artifacts flock contention")
        real_flock(fd, op)

    try:
        with patch.object(fcntl, "flock", side_effect=tracked_flock):
            if role == "read_once":
                kw = {"app_home": home, "plugin_id": PLUGIN_ID, "runtime_artifact_revision": arg}
                rt_art.verify_plugin_runtime_artifact_stage(**kw)
                snap = rt_art.snapshot_plugin_runtime_artifact_stage(**kw)
                res = rt_art.resolve_plugin_runtime_artifact_stage(**kw)
                payload: object = {"mode": file_mode(res), "files": len(snap.contents)}
            elif role == "compete_publish":
                payload = list(_ident(_stage(home, Path(arg)).root_path))
            else:
                raise ValueError(f"unknown worker role: {role}")
        if not signaled:
            raise AssertionError("runtime_artifacts flock was never invoked")
        print(json.dumps(payload))
        return 0
    finally:
        if ready_open:
            os.close(ready_fd)


@unittest.skipUnless(sys.platform == "darwin", "macOS runtime artifact publication")
class DarwinRuntimeArtifactPublicationTests(unittest.TestCase):
    def test_nested_stage_publication_on_non_0700_home_preserves_winning_inode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, source = Path(tmp), _populate_source(Path(tmp) / "source")
            uhome = root / "umask-home"
            uhome.mkdir(mode=0o755)
            uhome.chmod(0o755)
            first = _stage(uhome, source)
            self.assertEqual(file_mode(uhome / "runtime_artifacts"), 0o700)
            for rel in ("", "pkg", "pkg/sub", "pkg/sub/deep", "bin"):
                self.assertEqual(
                    file_mode(first.root_path / rel if rel else first.root_path), 0o500
                )
            self.assertEqual(file_mode(first.root_path / "pkg/__init__.py"), 0o400)
            self.assertEqual(file_mode(first.root_path / "bin/entry.sh"), 0o500)
            self.assertEqual(_ident(_stage(uhome, source).root_path), _ident(first.root_path))
            self.assertEqual(
                [p.name for p in (uhome / "runtime_artifacts").iterdir()], [first.root_path.name]
            )

    def test_deterministic_lock_overlap_blocks_readers_and_competitors_during_unsealed_window(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, source = Path(tmp), _populate_source(Path(tmp) / "source")
            (root / "probe").mkdir(mode=0o700)
            rev = _stage(root / "probe", source).runtime_artifact_revision
            stage_name = rev.removeprefix("sha256:")
            home = root / "overlap-home"
            home.mkdir(mode=0o755)
            in_win, release = threading.Event(), threading.Event()
            real_fchmod, winner, pub_err = os.fchmod, [], []

            def hold_root(fd: int, mode: int) -> None:
                if _is_published_stage_fd(home, fd, mode):
                    in_win.set()
                    # The parent bounds each child handshake and always releases in finally.
                    release.wait()
                real_fchmod(fd, mode)

            def run_primary() -> None:
                try:
                    winner.append(_ident(_stage(home, source).root_path))
                except BaseException as exc:  # pragma: no cover
                    pub_err.append(exc)

            procs: list[subprocess.Popen[str]] = []
            with patch.object(rt_art.os, "fchmod", side_effect=hold_root):
                thread = threading.Thread(target=run_primary)
                thread.start()
                try:
                    self.assertTrue(in_win.wait(timeout=10.0))
                    self.assertEqual(file_mode(home / "runtime_artifacts" / stage_name), 0o700)
                    for role, arg in (("read_once", rev), ("compete_publish", str(source))):
                        procs.append(_spawn_contended_worker(role, home, arg))
                    self.assertEqual([p.poll() for p in procs], [None, None])
                    self.assertEqual(file_mode(home / "runtime_artifacts" / stage_name), 0o700)
                finally:
                    release.set()
                    thread.join(timeout=10.0)
                    outs = [(*p.communicate(timeout=10.0), p.returncode) for p in procs]

            self.assertEqual((pub_err, len(winner)), ([], 1))
            for _out, err, code in outs:
                self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(outs[0][0]), {"mode": 0o500, "files": 3})
            self.assertEqual(tuple(json.loads(outs[1][0])), winner[0])
            self.assertEqual([p.name for p in (home / "runtime_artifacts").iterdir()], [stage_name])

    def test_owned_scratch_cleanup_is_scoped_and_preserves_legacy_or_non_scratch_entries(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home, source = ensure_home(root / "home"), _populate_source(root / "source")
            rt = home / "runtime_artifacts"
            rt.mkdir(mode=0o700)
            owned, legacy = rt / (".tmp-d1-" + "a" * 32), rt / (".tmp-" + "b" * 32)
            write_source_file(owned, "nested/f.py", b"x = 1\n").chmod(0o400)
            (owned / "nested").chmod(0o500)
            legacy.mkdir(mode=0o700)

            staged = _stage(home, source)
            self.assertEqual((owned.exists(), legacy.is_dir()), (False, True))

            second, bad = rt / (".tmp-d1-" + "e" * 32), rt / (".tmp-d1-" + "f" * 32)
            second.mkdir(mode=0o700)
            bad.write_bytes(b"bad")
            rt_fd = os.open(rt, os.O_RDONLY | os.O_DIRECTORY)
            try:
                for name, ident in ((staged.root_path.name, None), (second.name, (0, 0))):
                    with self.assertRaises(rt_art.PluginRuntimeArtifactIntegrityError):
                        artifact_filesystem._discard_scratch_stage(
                            rt_fd, name, expected_identity=ident
                        )
                with self.assertRaises(rt_art.PluginRuntimeArtifactIntegrityError):
                    artifact_filesystem._sweep_owned_darwin_scratch(rt_fd)
                self.assertEqual((staged.root_path.is_dir(), second.is_dir()), (True, True))
                bad.unlink()
                self.assertEqual(
                    artifact_filesystem._sweep_owned_darwin_scratch(rt_fd), (second.name,)
                )
            finally:
                os.close(rt_fd)
            self.assertEqual((second.exists(), legacy.is_dir()), (False, True))

    def test_interrupted_seal_and_partial_io_refuse_until_live_maintenance_recovery(self) -> None:
        import fcntl

        with tempfile.TemporaryDirectory() as tmp:
            root, src = Path(tmp), _populate_source(Path(tmp) / "early-src")
            (root / "early-home").mkdir(mode=0o700)
            fds_before = set(os.listdir("/dev/fd"))
            with (
                patch.object(
                    rt_art, "_capture_verified_source_files", side_effect=OSError(errno.EIO, "x")
                ),
                self.assertRaises(rt_art.PluginRuntimeArtifactError),
            ):
                _stage(root / "early-home", src)
            self.assertEqual(set(os.listdir("/dev/fd")), fds_before)

            eio_home, real_fchmod = root / "eio-home", os.fchmod
            eio_home.mkdir(mode=0o700)

            def fail_seal(fd: int, mode: int) -> None:
                if _is_published_stage_fd(eio_home, fd, mode):
                    raise OSError(errno.EIO, "seal failed")
                real_fchmod(fd, mode)

            with (
                patch.object(rt_art.os, "fchmod", side_effect=fail_seal),
                self.assertRaisesRegex(rt_art.PluginRuntimeArtifactError, "was published"),
            ):
                _stage(eio_home, src)

            home = ensure_home(root / "home")
            initialize_selected_core(home)
            pkg_src = _write_storage_package(root / "pkg", "fixture.keep")
            pin = storage_pkgs.admit_storage_package(
                home, pkg_src, storage_pkgs.inspect_storage_package(pkg_src)[1]
            )

            proot = root / "plugins"
            pdir = _populate_source(proot / "target", marker="persisted")
            write_source_file(pdir, "entry_mod.py", b"def register(context):\n    return None\n")
            mpath = write_manifest(
                pdir / "plugin.json", plugin_id=PLUGIN_ID, entrypoint="entry_mod:register"
            )
            apaths = (*NESTED, "entry_mod.py")
            mpath.write_text(
                json.dumps(
                    json.loads(mpath.read_text(encoding="utf-8"))
                    | {"runtime_artifacts": list(apaths)}
                ),
                encoding="utf-8",
            )
            manifest = load_manifest(mpath)
            rev = _stage(ensure_home(root / "probe"), pdir, apaths).runtime_artifact_revision
            unsealed = home / "runtime_artifacts" / rev.removeprefix("sha256:")

            with closing(connect_database(database_path(home))) as conn:
                install_enabled(SQLitePluginLifecycleStore(conn), mpath)
                append_activation_success(
                    SQLiteEventStore(conn), mpath, manifest, runtime_artifact_revision=rev
                )
                conn.commit()
            db_before = database_path(home).read_bytes()

            cmd = [
                sys.executable,
                "-B",
                "-m",
                _MOD,
                "--worker",
                "crash_before_seal",
                str(home),
                str(pdir),
                *apaths,
            ]
            run = subprocess.run(cmd, cwd=_REPO_ROOT, capture_output=True, text=True, check=False)
            self.assertEqual((run.returncode, file_mode(unsealed)), (88, 0o700), run.stderr)
            uid = _ident(unsealed)

            stage_kw = {
                "app_home": home,
                "plugin_id": PLUGIN_ID,
                "runtime_artifact_revision": rev,
            }
            for fn in (
                rt_art.verify_plugin_runtime_artifact_stage,
                rt_art.snapshot_plugin_runtime_artifact_stage,
                rt_art.resolve_plugin_runtime_artifact_stage,
            ):
                with self.assertRaises(rt_art.PluginRuntimeArtifactIntegrityError):
                    fn(**stage_kw)
            with self.assertRaises(rt_art.PluginRuntimeArtifactIntegrityError):
                _stage(home, pdir, apaths)
            with self.assertRaisesRegex(NodeSnapshotError, rev):
                bk_cmd.create_node_snapshot(
                    app_home=home, destination=root / "bad", node_is_stopped=True
                )

            def recover(**kw):
                return rt_art.recover_plugin_runtime_artifact_stage(
                    **(stage_kw | {"source_root": pdir, "artifact_paths": apaths} | kw)
                )

            with (
                storage_rt.personal_storage_runtime(home, require_existing=True),
                self.assertRaises(CoreStorageUnavailable),
            ):
                recover()

            other, moved = ensure_home(root / "other"), root / "moved"
            initialize_selected_core(other)
            with storage_rt.personal_storage_maintenance(home, require_existing=True) as stale:
                home.rename(moved)
                other.rename(home)
                try:
                    with (
                        storage_rt.personal_storage_runtime(home, require_existing=True),
                        self.assertRaises(CoreStorageUnavailable),
                    ):
                        recover(custody=stale)
                finally:
                    home.rename(other)
                    moved.rename(home)

            with storage_rt.personal_storage_maintenance(home, require_existing=True) as unlocked:
                assert unlocked._native is not None
                fcntl.flock(unlocked._native[1], fcntl.LOCK_UN)
                with self.assertRaises(CoreStorageUnavailable):
                    recover(custody=unlocked)

            lsrc = root / "lsrc"
            lsrc.symlink_to(pdir, target_is_directory=True)
            for bad_src in (unsealed, home / "runtime_artifacts", home, home / "runs", lsrc):
                with self.assertRaises(rt_art.PluginRuntimeArtifactSourceError):
                    recover(source_root=bad_src)

            sdir = home / "runtime_artifacts" / (".tmp-d1-" + "d" * 32)
            sdir.mkdir(mode=0o700)
            efile = unsealed / "entry_mod.py"
            saved = efile.read_bytes()
            efile.chmod(0o600)
            efile.write_bytes(b"tampered\n")
            efile.chmod(0o400)
            with self.assertRaises(rt_art.PluginRuntimeArtifactIntegrityError):
                recover()
            self.assertEqual((file_mode(unsealed), sdir.is_dir()), (0o700, True))
            efile.chmod(0o600)
            efile.write_bytes(saved)
            efile.chmod(0o400)

            with (
                patch.object(rt_art.os, "fsync", side_effect=OSError(errno.EIO, "io")),
                self.assertRaisesRegex(
                    rt_art.PluginRuntimeArtifactError, "I/O error during recovery seal"
                ),
            ):
                recover()
            unsealed.chmod(0o700)

            rec = recover()
            self.assertEqual(
                (
                    rec.runtime_artifact_revision,
                    file_mode(unsealed),
                    _ident(unsealed),
                    sdir.is_dir(),
                ),
                (rev, 0o500, uid, True),
            )
            sdir.rmdir()

            snap_ok, restored = root / "ok-snap", root / "restored"
            bk_cmd.create_node_snapshot(app_home=home, destination=snap_ok, node_is_stopped=True)
            bk_qry.verify_node_snapshot(snap_ok)
            bk_cmd.restore_node_snapshot(snapshot_path=snap_ok, app_home=restored)
            self.assertEqual(
                (database_path(home).read_bytes(), storage_pkgs.list_storage_packages(restored)),
                (db_before, (pin,)),
            )
            for target_home in (home, restored):
                storage_pkgs.admitted_package(target_home, "fixture.keep", fresh=True)
                with load_plugin_runtime_providers(
                    home=target_home, plugin_source_roots=(proot,)
                ) as loaded:
                    self.assertEqual(
                        [r.plugin_id for r in loaded.plugin_results if r.state.value == "loaded"],
                        [PLUGIN_ID],
                    )

            pkg_stage = home / "runtime_artifacts" / pin.artifact_digest
            pkg_id = _ident(pkg_stage)
            pkg_stage.chmod(0o700)
            with self.assertRaises(CoreStorageUnavailable):
                storage_pkgs.admit_storage_package(home, pkg_src, pin.artifact_digest)
            with self.assertRaises(CoreStorageUnavailable):
                storage_pkgs.admitted_package(home, "fixture.keep", fresh=True)
            rt_art.recover_plugin_runtime_artifact_stage(
                app_home=home,
                plugin_id="fixture.keep",
                runtime_artifact_revision="sha256:" + pin.artifact_digest,
                source_root=pkg_src,
                artifact_paths=("storage-provider.json", "fixture.py"),
            )
            self.assertEqual((file_mode(pkg_stage), _ident(pkg_stage)), (0o500, pkg_id))
            self.assertEqual(
                storage_pkgs.admit_storage_package(home, pkg_src, pin.artifact_digest), pin
            )
            self.assertTrue(
                callable(storage_pkgs.admitted_package(home, "fixture.keep", fresh=True)[1])
            )

            reg_src = _populate_source(
                home
                / "data"
                / "registry-acquisition"
                / "packages"
                / ("a" * 64)
                / "catalog"
                / PLUGIN_ID,
                marker="persisted",
            )
            write_source_file(reg_src, "entry_mod.py", (pdir / "entry_mod.py").read_bytes())
            unsealed.chmod(0o700)
            recover(source_root=reg_src)
            self.assertEqual((file_mode(unsealed), _ident(unsealed)), (0o500, uid))

    def test_snapshot_guard_rejects_unsettled_entries_and_linux_preseals_before_rename(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = ensure_home(root / "home")
            initialize_selected_core(home)
            staged = _stage(home, _populate_source(root / "source"))
            rt = home / "runtime_artifacts"
            for idx, case in enumerate(("scratch", "publish", "parent", "stage")):
                with self.subTest(bad_case=case):
                    extra: Path | None = None
                    if case == "scratch":
                        extra = rt / (".tmp-d1-" + "c" * 32)
                        extra.mkdir(mode=0o700)
                    elif case == "publish":
                        extra = write_source_file(rt, ".publish-orphan", b"{}")
                        extra.chmod(0o400)
                    elif case == "parent":
                        rt.chmod(0o500)
                    else:
                        staged.root_path.chmod(0o555)
                    try:
                        with self.assertRaises(NodeSnapshotError):
                            bk_cmd.create_node_snapshot(
                                app_home=home, destination=root / f"b{idx}", node_is_stopped=True
                            )
                    finally:
                        rt.chmod(0o700)
                        staged.root_path.chmod(0o500)
                        if extra is not None:
                            if extra.is_dir():
                                extra.rmdir()
                            else:
                                extra.chmod(0o600)
                                extra.unlink()

            lhome, observed = ensure_home(root / "linux-home"), []

            def fake_linux_rename(*, parent_descriptor: int, source_name: str, **_: object) -> bool:
                st = os.stat(source_name, dir_fd=parent_descriptor, follow_symlinks=False)
                observed.append(stat.S_IMODE(st.st_mode))
                raise rt_art.PluginRuntimeArtifactIntegrityError("stop after pre-seal")

            with (
                patch.object(rt_art.sys, "platform", "linux"),
                patch.object(artifact_filesystem.sys, "platform", "linux"),
                patch.object(rt_art, "rename_directory_no_replace", side_effect=fake_linux_rename),
                self.assertRaisesRegex(rt_art.PluginRuntimeArtifactIntegrityError, "pre-seal"),
            ):
                _stage(lhome, _populate_source(root / "linux-src"))
            self.assertEqual(
                (observed, list((lhome / "runtime_artifacts").iterdir())), ([0o500], [])
            )


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        raise SystemExit(_worker_main(sys.argv[2:]))
    unittest.main()
