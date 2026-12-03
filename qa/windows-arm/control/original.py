"""Public release compatibility observation. All files are disposable; nothing is installed on the host."""

import argparse
import concurrent.futures
import ctypes as C
import hashlib
import json
import os
import struct
import subprocess
import sys
import sysconfig
import tempfile
import uuid
import zipfile
from pathlib import Path

ARM64, AMD64 = 0xAA64, 0x8664


def require(value):
    if not value:
        raise ValueError("observation did not match")


def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def image_machine(stream):
    require(stream.read(2) == b"MZ")
    stream.seek(0x3C)
    offset = int.from_bytes(stream.read(4), "little")
    require(0x40 <= offset <= 1024 * 1024)
    stream.seek(offset)
    require(stream.read(4) == b"PE\x00\x00")
    return int.from_bytes(stream.read(2), "little")


def context_and_architecture():
    import winreg
    from ctypes import wintypes as W

    os_version = sys.getwindowsversion()
    kernel = C.WinDLL("kernel32", use_last_error=True)
    adv = C.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.restype = W.HANDLE
    process = kernel.GetCurrentProcess()
    process_machine, native, attributes = W.WORD(), W.WORD(), W.DWORD()
    kernel.IsWow64Process2.argtypes = [W.HANDLE, C.POINTER(W.WORD), C.POINTER(W.WORD)]
    require(kernel.IsWow64Process2(process, C.byref(process_machine), C.byref(native)))
    kernel.GetMachineTypeAttributes.argtypes = [W.WORD, C.POINTER(W.DWORD)]
    require(kernel.GetMachineTypeAttributes(AMD64, C.byref(attributes)) == 0)

    adv.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)]
    adv.GetTokenInformation.argtypes = [W.HANDLE, W.DWORD, W.LPVOID, W.DWORD, C.POINTER(W.DWORD)]
    kernel.CloseHandle.argtypes = [W.HANDLE]
    token = W.HANDLE()
    require(adv.OpenProcessToken(process, 0x0008, C.byref(token)))  # TOKEN_QUERY

    def token_info(kind):
        size = W.DWORD()
        require(
            not adv.GetTokenInformation(token, kind, None, 0, C.byref(size))
            and C.get_last_error() == 122
        )
        require(0 < size.value <= 256 * 1024)
        data = C.create_string_buffer(size.value)
        require(adv.GetTokenInformation(token, kind, data, size, C.byref(size)))
        return data

    def token_dword(kind):
        return W.DWORD.from_buffer_copy(token_info(kind)).value

    try:
        elevation_type, elevated, session = token_dword(18), bool(token_dword(20)), token_dword(12)
        label = token_info(25)  # TOKEN_MANDATORY_LABEL starts with its SID pointer.
        label_sid = C.c_void_p.from_buffer(label)
        adv.GetSidSubAuthorityCount.argtypes, adv.GetSidSubAuthorityCount.restype = (
            [W.LPVOID],
            C.POINTER(C.c_ubyte),
        )
        adv.GetSidSubAuthority.argtypes, adv.GetSidSubAuthority.restype = (
            [W.LPVOID, W.DWORD],
            C.POINTER(W.DWORD),
        )
        count = adv.GetSidSubAuthorityCount(label_sid).contents.value
        require(0 < count <= 15)
        integrity = adv.GetSidSubAuthority(label_sid, count - 1).contents.value
    finally:
        require(kernel.CloseHandle(token))

    def system_value(path, key):
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY
        ) as handle:
            return winreg.QueryValueEx(handle, key)[0]

    edition = system_value(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "EditionID")
    uac = system_value(r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System", "EnableLUA")
    with open(sys.executable, "rb") as binary:
        machine = image_machine(binary)
    return {
        "nativeMachine": native.value,
        "processMachineReported": process_machine.value,
        "executableMachine": machine,
        "amd64UserMode": bool(attributes.value & 1),
        "productType": os_version.product_type,
        "build": os_version.build,
        "edition": edition
        if edition in {"Professional", "Enterprise", "Education", "Core"}
        else "other",
        "pythonVersion": list(sys.version_info[:3]),
        "pythonPlatform": sysconfig.get_platform(),
        "pointerBits": struct.calcsize("P") * 8,
        "uacEnabled": uac == 1,
        "elevated": elevated,
        "elevationType": {1: "default", 2: "full", 3: "limited"}.get(elevation_type, "other"),
        "mediumIntegrity": 0x2000 <= integrity < 0x3000,
        "sessionNonzero": session != 0,
    }


def credential_api_read():
    from ctypes import wintypes as W

    adv = C.WinDLL("advapi32", use_last_error=True)
    adv.CredReadW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.POINTER(W.LPVOID)]
    adv.CredFree.argtypes = [W.LPVOID]
    out = W.LPVOID()
    if adv.CredReadW("Branespace-QA-absent-" + uuid.uuid4().hex, 1, 0, C.byref(out)):
        adv.CredFree(out)  # Never dereference credential data, including an unexpected hit.
        return "unexpected-present"
    return {1168: "synthetic-name-absent", 1312: "no-logon-session"}.get(
        C.get_last_error(), "other-refusal"
    )


def main_child(role):
    import _sqlite3
    import _ssl
    import sqlite3
    import ssl
    import tkinter
    from importlib.metadata import version

    report = context_and_architecture()
    print(json.dumps({"stage": role + "-identity", **report}), flush=True)
    expected = ARM64 if role == "arm64" else AMD64
    require(
        report["nativeMachine"] == ARM64
        and report["executableMachine"] == expected
        and report["pointerBits"] == 64
    )
    require(
        report["productType"] == 1
        and report["build"] >= 22631
        and report["pythonVersion"] == [3, 14, 8]
    )
    require(report["pythonPlatform"] == ("win-arm64" if role == "arm64" else "win-amd64"))
    if role == "amd64":
        require(report["amd64UserMode"])
    with open(_sqlite3.__file__, "rb") as binary:
        require(image_machine(binary) == expected)
    with open(_ssl.__file__, "rb") as binary:
        require(image_machine(binary) == expected)
    db = sqlite3.connect(":memory:")
    try:
        require(db.execute("SELECT ? + 1", (41,)).fetchone() == (42,))
    finally:
        db.close()
    require(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).check_hostname and len(ssl.RAND_bytes(8)) == 8)
    print(
        json.dumps(
            {
                "stage": role + "-stdlib",
                "sqlite": sqlite3.sqlite_version,
                "openssl": ssl.OPENSSL_VERSION,
                "tclNoWindow": tkinter.Tcl().eval("info patchlevel"),
            }
        ),
        flush=True,
    )
    if role == "arm64":
        return
    import _cffi_backend
    import pydantic_core
    import pyodbc
    from cryptography.hazmat.primitives import hashes
    from pydantic import BaseModel

    from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
    from branespace.kernel.domain.substrate.secrets import SecretRef
    from branespace.kernel.ports.substrate.secrets import SecretBackendUnavailable

    class Sample(BaseModel):
        count: int

    require(Sample.model_validate({"count": "42"}).model_dump() == {"count": 42})
    hasher = hashes.Hash(hashes.SHA256())
    hasher.update(b"public synthetic probe")
    require(hasher.finalize() == hashlib.sha256(b"public synthetic probe").digest())
    require(
        version("branespace") == "0.1.0"
        and bool(_cffi_backend.__version__)
        and bool(pydantic_core.__version__)
    )
    try:
        result = (
            "unexpected-present"
            if default_secret_vault_registry().has_secret(
                SecretRef("os", "public_qa_" + uuid.uuid4().hex)
            )
            else "absent"
        )
    except SecretBackendUnavailable:
        result = "stock-os-namespace-unavailable"
    print(
        json.dumps(
            {
                "stage": "amd64-release",
                "core": version("branespace"),
                "cryptography": version("cryptography"),
                "pydantic": version("pydantic"),
                "pydanticCore": pydantic_core.__version__,
                "pyodbc": pyodbc.version,
                "odbc18Visible": "ODBC Driver 18 for SQL Server" in pyodbc.drivers(),
                "stockVaultRead": result,
                "windowsCredentialApi": credential_api_read(),
            }
        ),
        flush=True,
    )


def download(entry, directory):
    path = directory / entry["name"]
    require(not path.exists())
    subprocess.run(
        [
            "curl.exe",
            "--disable",
            "--fail",
            "--silent",
            "--show-error",
            "--proto",
            "=https",
            "--max-time",
            "45",
            "--max-filesize",
            str(entry["size"]),
            "--output",
            str(path),
            entry["url"],
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=50,
        check=True,
    )
    require(path.stat().st_size == entry["size"])
    with path.open("rb") as saved:
        require(digest(saved) == entry["sha256"])
    return path


def exercise(lock):
    require(sys.platform == "win32" and os.environ.get("RUNNER_TEMP"))
    with tempfile.TemporaryDirectory(
        prefix="public-arm64-", dir=os.environ["RUNNER_TEMP"], ignore_cleanup_errors=True
    ) as scratch:
        folder = Path(scratch)
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            files = list(pool.map(lambda item: download(item, folder), lock))
        print(
            json.dumps(
                {
                    "stage": "authenticated-public-inputs",
                    "files": len(files),
                    "bytes": sum(x["size"] for x in lock),
                }
            ),
            flush=True,
        )
        for role in ("arm64", "amd64"):
            dest = folder / role
            with zipfile.ZipFile(folder / f"python-3.14.8-{role}.zip") as archive:
                archive.extractall(dest)  # Entire original PSF archive is pinned and verified.
            if role == "amd64":
                wheels = [str(path) for path in files if path.suffix == ".whl"]
                bootstrap = "\n".join(
                    (
                        "from pathlib import Path",
                        "import runpy, sys",
                        "wheel, = (Path(sys.base_prefix) / 'Lib/ensurepip/_bundled').glob('pip-*.whl')",
                        "sys.path.insert(0, str(wheel))",
                        "runpy.run_module('pip', run_name='__main__')",
                    )
                )
                subprocess.run(
                    [
                        str(dest / "python.exe"),
                        "-I",
                        "-B",
                        "-c",
                        bootstrap,
                        "--isolated",
                        "--disable-pip-version-check",
                        "--no-input",
                        "install",
                        "--no-index",
                        "--no-cache-dir",
                        "--no-deps",
                        "--no-compile",
                        *wheels,
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=75,
                    check=True,
                    env={**os.environ, "PIP_CONFIG_FILE": os.devnull},
                )
            proc = subprocess.run(
                [
                    str(dest / "python.exe"),
                    "-I",
                    "-B",
                    str(Path(__file__).resolve()),
                    "--child",
                    role,
                ],
                timeout=35,
                stdin=subprocess.DEVNULL,
            )
            require(proc.returncode == 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", choices=("arm64", "amd64"))
    parser.add_argument("--lock", type=Path)
    args = parser.parse_args()
    try:
        if args.child:
            main_child(args.child)
        else:
            exercise(json.loads(args.lock.read_text(encoding="utf-8-sig")))
    except Exception as exc:
        print(
            json.dumps({"stage": args.child or "bootstrap", "failed": type(exc).__name__}),
            flush=True,
        )
        raise SystemExit(1) from None
