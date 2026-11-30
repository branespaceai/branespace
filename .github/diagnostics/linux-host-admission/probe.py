"""Short R&D observation of the unchanged Linux provider and its native host."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import platform
import signal
import sys
import tarfile
import tempfile
import time
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent
CORE = FIXTURE.parents[2]
CORE_BASE = "c55569d55ec4e6012710b8b1d4aa70dcd4f174ec"
PLUGINS_BASE = "a8c024329ed3669517bef5bb61a846fef10bc973"
PACKAGE = "branespace_computer_local_linux"
PACKAGE_TREE = "c2eaaa35c5d013ca2263c2269a8f72c836326e2b"
ARCHIVE_SHA256 = "9c0f809f277dd1b793ca8460bdeb0fa9ef695b8c508d7ffc623b5fc94d98b8ad"


def load_fixture(root: Path) -> None:
    archive = FIXTURE / "provider-source.tar.gz"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("provider archive digest mismatch")
    target = root / PACKAGE
    target.mkdir(mode=0o700)
    blobs = {}
    with tarfile.open(archive, "r:gz") as source:
        for member in source:
            if member.name.rstrip("/") == PACKAGE and member.isdir():
                continue
            path = Path(member.name)
            if not (
                member.isfile()
                and len(path.parts) == 2
                and path.parts[0] == PACKAGE
                and path.suffix == ".py"
                and path.stem.isidentifier()
                and path.name not in blobs
                and 0 < member.size < 100_000
            ):
                raise ValueError("unexpected source archive entry")
            body = source.extractfile(member).read()
            (target / path.name).write_bytes(body)
            header = f"blob {len(body)}\0".encode()
            blobs[path.name] = hashlib.sha1(header + body).digest()
    tree = b"".join(
        b"100644 " + name.encode("ascii") + b"\0" + digest
        for name, digest in sorted(blobs.items())
    )
    if hashlib.sha1(f"tree {len(tree)}\0".encode() + tree).hexdigest() != PACKAGE_TREE:
        raise ValueError("upstream Git source tree mismatch")
    sys.path[:0] = [str(CORE), str(root)]


def observe(operation):
    try:
        return {"observed": True}, operation()
    except Exception as exc:
        return {"observed": False, "error_class": type(exc).__name__}, None


def direct_child() -> dict[str, bool]:
    # This fixed, synthetic process is separate from every application/provider effect.
    out, out_write = os.pipe2(os.O_CLOEXEC)
    err, err_write = os.pipe2(os.O_CLOEXEC)
    pid = None
    reaped = False
    child = (
        "import os,sys;"
        "valid=(sys.argv[1:]==['two words','$literal'] and os.getsid(0)==os.getpid());"
        "os.write(1,b'out');os.write(2,b'err');sys.exit(17 if valid else 18)"
    )
    try:
        try:
            # The product's qualified private Popen branch uses fork+exec with
            # start_new_session. Portable Python need not expose posix_spawn's
            # distinct setsid extension, even when the kernel supports setsid.
            pid = os.fork()
            if pid == 0:
                try:
                    os.setsid()
                    with open(os.devnull, "rb") as stdin:
                        os.dup2(stdin.fileno(), 0)
                    os.dup2(out_write, 1)
                    os.dup2(err_write, 2)
                    os.execve(
                        sys.executable,
                        [sys.executable, "-I", "-S", "-B", "-c", child, "two words", "$literal"],
                        {"LC_ALL": "C"},
                    )
                finally:
                    os._exit(120)
        finally:
            os.close(out_write)
            os.close(err_write)
        until = time.monotonic() + 5.0
        status = None
        while time.monotonic() < until:
            status = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            if status is not None:
                break
            time.sleep(0.01)
        if status is None:
            raise TimeoutError("synthetic child deadline")
        child_id, raw = os.waitpid(pid, 0)
        reaped = True
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError as exc:
            sole_reap = exc.errno == errno.ECHILD
        else:
            sole_reap = False
        return {
            "waitid_without_reap": status.si_pid == pid and status.si_code == os.CLD_EXITED,
            "literal_argv_new_session_and_raw_exit": (
                status.si_status == 17 and child_id == pid
                and os.WIFEXITED(raw) and os.WEXITSTATUS(raw) == 17
            ),
            "exact_pid_reaped_once": sole_reap,
            "separate_eof_streams": os.read(out, 4) == b"out" and os.read(err, 4) == b"err"
            and os.read(out, 1) == b"" and os.read(err, 1) == b"",
        }
    finally:
        if pid is not None and not reaped:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
        os.close(out)
        os.close(err)


class RegistrationRecorder:
    def __init__(self) -> None:
        self.calls = []

    def provide_capability(self, **kwargs) -> None:
        self.calls.append("provide")

    def declare_computer_resource_resolver(self, **kwargs) -> None:
        self.calls.append("resource")

    def declare_provider_contract(self, **kwargs) -> None:
        self.calls.append("contract")


def run() -> dict[str, object]:
    from branespace.app.runtime.computer.linux_host import resolve_local_linux_computer_host_facts
    from branespace_computer_local_linux import runtime
    from branespace_computer_local_linux.launch import _qualified_popen_launch_implementation
    from branespace_computer_local_linux.principal import observe_principal
    from branespace_computer_local_linux.resources import resolve_local_linux_current_user_resource

    uname = os.uname()
    identity = runtime._observe_interpreter_identity()
    kernel = (uname.sysname, uname.release, uname.version, uname.machine)
    os_release = platform.freedesktop_os_release()
    fields = {}
    for row in Path("/proc/thread-self/status").read_text("ascii", errors="replace").splitlines():
        name, _, value = row.partition(":")
        if name in {"CapInh", "CapPrm", "CapEff", "CapAmb", "NoNewPrivs"}:
            fields[name] = value.strip()
    core, host = observe(resolve_local_linux_computer_host_facts)
    if host is not None:
        core["matches_uname"] = (
            host.platform_family, host.platform_release, host.platform_build, host.architecture
        ) == ("linux", *kernel[1:])
    provider_principal, _ = observe(observe_principal)
    resource, descriptor = observe(resolve_local_linux_current_user_resource)
    if descriptor is not None:
        resource["matches_uname"] = (
            descriptor.platform_family, descriptor.platform_release, descriptor.platform_build,
            descriptor.architecture,
        ) == ("linux", *kernel[1:])
    record = RegistrationRecorder()
    registration, _ = observe(lambda: runtime.register(record))
    registration["declarations"] = record.calls
    primitive, values = observe(direct_child)
    return {
        "core_source": CORE_BASE, "provider_source": PLUGINS_BASE, "provider_tree": PACKAGE_TREE,
        "os": [os_release["ID"], os_release["VERSION_ID"]],
        "kernel": kernel, "python": identity, "glibc": platform.libc_ver(),
        "identity_observation": {
            "nonroot_real_effective": os.getuid() != 0 and os.geteuid() != 0,
            "real_effective_saved_uid_match": len(set(os.getresuid())) == 1,
            "real_effective_saved_gid_match": len(set(os.getresgid())) == 1,
            "inh_perm_eff_amb_capabilities_empty": all(
                int(fields[name], 16) == 0 for name in ("CapInh", "CapPrm", "CapEff", "CapAmb")
            ),
            "no_new_privs": fields["NoNewPrivs"],
        },
        "core_host_principal": core, "provider_principal": provider_principal,
        "provider_resource": resource,
        "interpreter_tuple_recognized": any(identity == i for i, _ in runtime._NATIVE_ENVELOPES),
        "kernel_tuple_recognized": any(kernel == k for _, k in runtime._NATIVE_ENVELOPES),
        "pair_recognized": (identity, kernel) in runtime._NATIVE_ENVELOPES,
        "private_positional_launcher_accepted": _qualified_popen_launch_implementation(),
        "unchanged_registration": registration, "synthetic_posix_primitives": primitive | (values or {}),
    }


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="rd-native-linux-") as dest:
        load_fixture(Path(dest))
        if sys.argv[1:] == ["--verify-fixture"]:
            from branespace.app.runtime.computer.linux_host import resolve_local_linux_computer_host_facts
            from branespace_computer_local_linux.runtime import register

            if not callable(register) or not callable(resolve_local_linux_computer_host_facts):
                raise ValueError("failed to load the pinned API")
            print("Matched exact source Git tree and loaded the Core and provider entry points.")
            return 0
        result = run()
    print("BRANESPACE_NATIVE_PROBE=" + json.dumps(result, sort_keys=True), flush=True)
    process = result["synthetic_posix_primitives"]
    return 0 if result["os"] == ["ubuntu", "24.04"] and all(v is True for v in process.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
