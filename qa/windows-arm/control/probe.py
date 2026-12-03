"""Independent read-only observations, preserving the prior observer and each genuine outcome."""

import concurrent.futures
import ctypes as C
import hashlib
import importlib.util
import json
import os
import platform
from pathlib import Path
import struct
import subprocess
import sys
import sysconfig
import traceback
import uuid
import zipfile

ROOT = Path(__file__).parent
SPEC = json.loads((ROOT / "probe-inputs.json").read_bytes())
spec = importlib.util.spec_from_file_location("original", ROOT / "original.py")
original = importlib.util.module_from_spec(spec)
spec.loader.exec_module(original)


def measure(fn):
    try:
        return {"ok": True, "value": fn()}
    except Exception as exc:
        calls = [
            {"file": Path(f.filename).name, "line": f.lineno, "function": f.name}
            for f in traceback.extract_tb(exc.__traceback__)
            if Path(f.filename).name in {"original.py", "probe.py"} and f.name != "measure"
        ]
        return {
            "ok": False,
            "errorType": type(exc).__name__,
            "where": calls[-3:],
            "winerror": getattr(exc, "winerror", None),
        }


def windows_arch():
    k = C.WinDLL("kernel32", use_last_error=True)
    proc = C.c_uint16()
    native = C.c_uint16()
    k.GetCurrentProcess.restype = C.c_void_p
    h = k.GetCurrentProcess()
    k.IsWow64Process2.argtypes = [C.c_void_p, C.POINTER(C.c_uint16), C.POINTER(C.c_uint16)]
    k.IsWow64Process2.restype = C.c_int32
    if not k.IsWow64Process2(h, C.byref(proc), C.byref(native)):
        raise C.WinError(C.get_last_error())
    with Path(sys.executable).open("rb") as exe:
        machine = original.image_machine(exe)
    w = sys.getwindowsversion()
    return {
        "native": native.value,
        "reportedProcess": proc.value,
        "exe": machine,
        "abi": sysconfig.get_platform(),
        "platformSystem": platform.system(),
        "platformMachine": platform.machine(),
        "bits": 8 * struct.calcsize("P"),
        "version": list(sys.version_info[:3]),
        "osBuild": w.build,
        "productType": w.product_type,
    }


def emulation_attribute():
    k = C.WinDLL("kernel32", use_last_error=True)
    attributes = C.c_uint32()
    k.GetMachineTypeAttributes.argtypes = [C.c_uint16, C.POINTER(C.c_uint32)]
    k.GetMachineTypeAttributes.restype = C.c_int32
    hr = k.GetMachineTypeAttributes(0x8664, C.byref(attributes))
    return {"hresult": hr, "userModeEnabled": bool(attributes.value & 1) if hr == 0 else None}


def token_dword(native_read, handle, kind, native_error):
    item, usage = C.c_uint32(), C.c_uint32()
    if not native_read(handle, kind, C.byref(item), 4, C.byref(usage)):
        raise native_error()
    if usage.value != 4:
        raise ValueError("unexpected DWORD length")
    return item.value


def token_conditions():
    import winreg
    from ctypes import wintypes as W

    kernel = C.WinDLL("kernel32", use_last_error=True)
    adv = C.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.restype = W.HANDLE
    kernel.CloseHandle.argtypes = [W.HANDLE]
    h = W.HANDLE()
    adv.OpenProcessToken.argtypes = [W.HANDLE, C.c_uint32, C.POINTER(W.HANDLE)]
    adv.OpenProcessToken.restype = C.c_int32
    if not adv.OpenProcessToken(kernel.GetCurrentProcess(), 8, C.byref(h)):
        raise C.WinError(C.get_last_error())
    adv.GetTokenInformation.argtypes = [
        W.HANDLE,
        C.c_int32,
        C.c_void_p,
        C.c_uint32,
        C.POINTER(C.c_uint32),
    ]
    adv.GetTokenInformation.restype = C.c_int32

    def fixed(kind):
        return token_dword(adv.GetTokenInformation, h, kind, lambda: C.WinError(C.get_last_error()))

    try:
        elevation_type = fixed(18)
        elevated = fixed(20)
        session = fixed(12)
    finally:
        kernel.CloseHandle(h)
    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System",
        0,
        winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
    ) as key:
        uac = winreg.QueryValueEx(key, "EnableLUA")[0]
    return {
        "elevationType": elevation_type,
        "elevated": bool(elevated),
        "sessionNonzero": session != 0,
        "uacEnabled": uac == 1,
    }


def stdlib():
    import _sqlite3, _ssl, sqlite3, ssl, tkinter

    pes = {}
    for module in [_sqlite3, _ssl]:
        with open(module.__file__, "rb") as f:
            pes[module.__name__] = original.image_machine(f)
    db = sqlite3.connect(":memory:")
    try:
        assert db.execute("SELECT ? + 1", (41,)).fetchone() == (42,)
    finally:
        db.close()
    assert ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).check_hostname and len(ssl.RAND_bytes(8)) == 8
    return {
        "PE": pes,
        "sqlite": sqlite3.sqlite_version,
        "openssl": ssl.OPENSSL_VERSION,
        "tcl": tkinter.Tcl().eval("info patchlevel"),
    }


def h1_runtime():
    from importlib.metadata import version
    import _cffi_backend, pydantic_core, pyodbc
    from cryptography.hazmat.primitives import hashes
    from pydantic import BaseModel

    class Sample(BaseModel):
        count: int

    assert Sample.model_validate({"count": "42"}).model_dump() == {"count": 42}
    h = hashes.Hash(hashes.SHA256())
    h.update(b"public synthetic probe")
    assert h.finalize() == hashlib.sha256(b"public synthetic probe").digest()
    assert (
        version("branespace") == "0.1.0"
        and bool(_cffi_backend.__version__)
        and bool(pydantic_core.__version__)
    )
    return {
        "core": version("branespace"),
        "cryptography": version("cryptography"),
        "pydantic": version("pydantic"),
        "pydanticCore": pydantic_core.__version__,
        "pyodbc": pyodbc.version,
        "odbc18Visible": "ODBC Driver 18 for SQL Server" in pyodbc.drivers(),
    }


def vault():
    from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
    from branespace.kernel.domain.substrate.secrets import SecretRef
    from branespace.kernel.ports.substrate.secrets import SecretBackendUnavailable

    try:
        return (
            "unexpected-present"
            if default_secret_vault_registry().has_secret(
                SecretRef("os", "public_qa_" + uuid.uuid4().hex)
            )
            else "absent"
        )
    except SecretBackendUnavailable:
        return "stock-os-namespace-unavailable"


def accepted(role, document):
    identity = document["architecture"]
    std = document["stdlib"]
    if not identity["ok"] or not std["ok"]:
        return False
    x = identity["value"]
    machine = 0xAA64 if role == "arm64" else 0x8664
    if not (
        x["osBuild"] >= 22631
        and x["productType"] == 1
        and x["native"] == 0xAA64
        and x["exe"] == machine
        and x["bits"] == 64
        and x["version"] == [3, 14, 8]
        and x["abi"] == ("win-arm64" if role == "arm64" else "win-amd64")
        and set(std["value"]["PE"].values()) == {machine}
    ):
        return False
    return role == "arm64" or (
        document["runtime"]["ok"]
        and document["emulation"]["ok"]
        and document["emulation"]["value"]["userModeEnabled"] is True
    )


def child(role, out):
    result = {"role": role}

    def preserve(label, fn):
        result[label] = measure(fn)
        print(json.dumps({label: result[label], "role": role}), flush=True)
        out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")

    preserve("originalObserver", original.context_and_architecture)
    preserve("architecture", windows_arch)
    preserve("emulation", emulation_attribute)
    preserve("userContext", token_conditions)
    preserve("stdlib", stdlib)
    if role == "amd64":
        preserve("runtime", h1_runtime)
        preserve("stockVault", vault)
        preserve("windowsCredentialApi", original.credential_api_read)
    result["componentsVerified"] = accepted(role, result)
    out.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    return result["componentsVerified"]


def run():
    assert sys.platform == "win32" and os.environ.get("RUNNER_TEMP")
    folder = Path(os.environ["RUNNER_TEMP"]) / "branespace-arm-capabilities"
    folder.mkdir()
    out = Path(os.environ["RUNNER_TEMP"]) / "branespace-capability-return"
    out.mkdir()
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        files = list(pool.map(lambda row: original.download(row, folder), SPEC))
    results = []
    for role in ["arm64", "amd64"]:
        dest = folder / role
        dest.mkdir()
        try:
            with zipfile.ZipFile(folder / f"python-3.14.8-{role}.zip") as z:
                z.extractall(dest)
            if role == "amd64":
                bootstrap = "from pathlib import Path\nimport sys,runpy\nw,=(Path(sys.base_prefix)/'Lib/ensurepip/_bundled').glob('pip-*.whl')\nsys.path.insert(0,str(w))\nrunpy.run_module('pip',run_name='__main__')"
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
                        "--no-deps",
                        "--no-cache-dir",
                        "--no-compile",
                        *[str(x) for x in files if x.suffix == ".whl"],
                    ],
                    check=True,
                    timeout=30,
                )
            result = subprocess.run(
                [
                    str(dest / "python.exe"),
                    "-I",
                    "-B",
                    str(Path(__file__)),
                    role,
                    str(out / (role + ".json")),
                ],
                timeout=18,
            )
            results.append(result.returncode == 0)
        except Exception as exc:
            print(json.dumps({"role": role, "runnerErrorType": type(exc).__name__}), flush=True)
            results.append(False)
    return all(results)


if __name__ == "__main__":
    raise SystemExit(
        0 if (child(sys.argv[1], Path(sys.argv[2])) if len(sys.argv) == 3 else run()) else 1
    )
