"""Disposable research build of an ARM64 Psycopg 3.3.6 binary wheel from upstream inputs."""

import argparse
import ctypes
import email
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import sysconfig
import tarfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path

LOCK_SHA = "b70acda41061e343489f821adad0c60ec7785a41de67a9fb205d68d8a175c168"
PSYCOPG = "a67654d1e7afbf9b3a619557838f62de1c790e7c"
VCPKG = "9eec002df1cd109f8f104cd966a763daf9751489"
TRIPLET = "arm64-windows-release"
PYTHON = "python-3.14.8-arm64.zip"
WHEEL = "psycopg_binary-3.3.6-cp314-cp314-win_arm64.whl"


def require(value, message):
    if not value:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pin_rows():
    path = Path(__file__).with_name("inputs.json")
    require(sha(path) == LOCK_SHA, "build input manifest changed")
    return json.loads(path.read_bytes())


def input_path(cache, name, pins):
    p = cache / name
    require(
        not p.is_symlink()
        and p.is_file()
        and p.stat().st_size == pins[name]["size"]
        and sha(p) == pins[name]["sha256"],
        f"original input changed: {name}",
    )
    return p


def download(cache):
    pins = pin_rows()
    cache.mkdir(parents=True, exist_ok=True)
    for name, row in pins.items():
        path = cache / name
        if not path.exists():
            with (
                urllib.request.urlopen(row["url"], timeout=90) as response,
                path.open("xb") as sink,
            ):
                shutil.copyfileobj(response, sink)
        input_path(cache, name, pins)
    print("AUTHENTICATED_PUBLIC_INPUTS", len(pins), flush=True)


def machine(raw):
    require(len(raw) >= 64 and raw[:2] == b"MZ", "missing executable header")
    (off,) = struct.unpack_from("<I", raw, 60)
    require(
        64 <= off <= len(raw) - 26
        and raw[off : off + 4] == b"PE\x00\x00"
        and struct.unpack_from("<H", raw, off + 24)[0] == 0x20B,
        "invalid PE32+ image",
    )
    return struct.unpack_from("<H", raw, off + 4)[0]


def native_preflight():
    require(
        sys.platform == "win32"
        and sys.version_info[:3] == (3, 14, 8)
        and sysconfig.get_platform() == "win-arm64",
        "native non-free-threaded ARM64 CPython 3.14.8 required",
    )
    p, n = ctypes.c_ushort(), ctypes.c_ushort()
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    fn = k.IsWow64Process2
    fn.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_ushort),
        ctypes.POINTER(ctypes.c_ushort),
    )
    fn.restype = ctypes.c_int
    require(
        fn(ctypes.c_void_p(-1), ctypes.byref(p), ctypes.byref(n))
        and (p.value, n.value) == (0, 0xAA64),
        "native OS/process mismatch",
    )
    loaded = Path(sys.executable)
    require(
        machine(loaded.read_bytes()) == 0xAA64
        and sha(loaded) == "e39f93877b18f23d8593c65ececef341a5b52b738f0495ef034452bee17e9d6b",
        "selected PSF executable mismatch",
    )


def stage(cache, out):
    pins = pin_rows()
    out.mkdir(parents=True, exist_ok=False)
    for name in ("psycopg-source.tar.gz", "vcpkg-source.tar.gz"):
        with tarfile.open(input_path(cache, name, pins)) as t:
            t.extractall(out, filter="data")
    src = out / f"psycopg-{PSYCOPG}"
    vcpkg = out / f"vcpkg-{VCPKG}"
    subprocess.run(
        [sys.executable, "-I", "-B", str(src / "tools/ci/copy_to_binary.py")], check=True
    )
    binary = src / "psycopg_binary"
    meta = tomllib.loads((binary / "pyproject.toml").read_text())
    require(
        meta["project"]["name"] == "psycopg-binary"
        and meta["project"]["version"] == "3.3.6"
        and {m["name"] for m in meta["tool"]["setuptools"]["ext-modules"]}
        == {"psycopg_binary._psycopg", "psycopg_binary.pq"}
        and '__impl__ = "binary"' in (binary / "psycopg_binary/pq.pyx").read_text(),
        "upstream packaging conversion differs",
    )
    stub = src / "tools/ci/pg_config_vcpkg_stub"
    module = stub / "pg_config_vcpkg_stub/__init__.py"
    text = module.read_text()
    for old, new, count in [
        ("import platform", "import sysconfig", 1),
        ('platform.machine() == "AMD64"', 'sysconfig.get_platform() == "win-arm64"', 1),
        ("x64-windows", "arm64-windows", 4),
    ]:
        require(text.count(old) == count, "upstream pg_config selector changed")
        text = text.replace(old, new)
    module.write_text(text, encoding="utf-8", newline="\n")
    overlay = out / "triplets"
    overlay.mkdir()
    base = (vcpkg / "triplets/arm64-windows.cmake").read_text()
    require(
        "set(VCPKG_TARGET_ARCHITECTURE arm64)" in base and "set(VCPKG_BUILD_TYPE" not in base,
        "triplet changed",
    )
    (overlay / f"{TRIPLET}.cmake").write_text(
        base + "\nset(VCPKG_BUILD_TYPE release)\n", encoding="utf-8", newline="\n"
    )
    require(
        json.loads((vcpkg / "ports/libpq/vcpkg.json").read_bytes())["version"] == "18.4",
        "libpq port changed",
    )
    with zipfile.ZipFile(input_path(cache, PYTHON, pins)) as z:
        require(
            "include/Python.h" in z.namelist()
            and "libs/python314.lib" in z.namelist()
            and machine(z.read("python.exe")) == 0xAA64,
            "PSF SDK unavailable",
        )
    fact = {
        "psycopgCommit": PSYCOPG,
        "vcpkgCommit": VCPKG,
        "pinSha256": LOCK_SHA,
        "stubSha256": sha(module),
        "tripletSha256": sha(overlay / f"{TRIPLET}.cmake"),
        "nativeSourceVersion": "3.3.6",
        "libpq": "18.4",
        "phase": "source-preflight",
    }
    (out / "source-check.json").write_text(json.dumps(fact, sort_keys=True, indent=2) + "\n")
    return src, vcpkg, overlay


def wheel_images(wheel):
    require(wheel.name == WHEEL, "incorrect wheel filename or architecture")
    with zipfile.ZipFile(wheel) as z:
        require(z.testzip() is None, "wheel CRC failure")
        names = z.namelist()
        require(len(names) == len(set(names)), "duplicate wheel entry")
        info = next(s for s in names if s.endswith(".dist-info/METADATA"))
        w = next(s for s in names if s.endswith(".dist-info/WHEEL"))
        meta = email.message_from_bytes(z.read(info))
        tags = email.message_from_bytes(z.read(w)).get_all("Tag")
        require(
            meta["Name"].lower().replace("_", "-") == "psycopg-binary"
            and meta["Version"] == "3.3.6"
            and tags == ["cp314-cp314-win_arm64"],
            "wheel identity mismatch",
        )
        images = {
            s: hashlib.sha256(z.read(s)).hexdigest()
            for s in names
            if s.lower().endswith((".dll", ".pyd", ".exe"))
        }
        require(all(machine(z.read(s)) == 0xAA64 for s in images), "mixed PE machine in wheel")
        require(
            any(
                s.lower().endswith(".dll") and Path(s).name.lower().startswith("libpq")
                for s in images
            )
            and {s.split("/")[-1].split(".")[0] for s in images if s.endswith(".pyd")}
            == {"_psycopg", "pq"},
            "missing binary distribution payload",
        )
        return images


def wheel_build(cache, out):
    native_preflight()
    src, vcpkg, overlay = stage(cache, out)
    pins = pin_rows()
    for name in pins:
        input_path(cache, name, pins)
    exe = vcpkg / "vcpkg.exe"
    shutil.copyfile(cache / "vcpkg-arm64.exe", exe)
    require(machine(exe.read_bytes()) == 0xAA64, "native vcpkg required")
    env = {
        **os.environ,
        "VCPKG_ROOT": str(vcpkg),
        "VCPKG_DISABLE_METRICS": "1",
        "VCPKG_BINARY_SOURCES": "clear",
        "VCPKG_DOWNLOADS": str(out / "downloads"),
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_NO_INDEX": "1",
        "PYTHONNOUSERSITE": "1",
        "SOURCE_DATE_EPOCH": "1735689600",
        "CL": "/Brepro",
        "LINK": "/Brepro",
    }

    def run(args, cwd=out, env_=None):
        subprocess.run(
            [str(s) for s in args], check=True, cwd=cwd, env=env if env_ is None else env_
        )

    run(
        [
            exe,
            "install",
            f"libpq:{TRIPLET}",
            "--host-triplet=" + TRIPLET,
            "--overlay-triplets=" + str(overlay),
            "--recurse",
            "--disable-metrics",
        ],
        vcpkg,
    )
    cfg = vcpkg / "installed" / TRIPLET
    require(
        (cfg / "lib/libpq.lib").is_file() and (cfg / "include/libpq").is_dir(),
        "libpq installation missing",
    )
    require(machine((cfg / "bin/libpq.dll").read_bytes()) == 0xAA64, "wrong libpq image")
    py = out / "venv/Scripts/python.exe"
    run([sys.executable, "-I", "-B", "-m", "venv", out / "venv"])
    env["PATH"] = str(py.parent) + os.pathsep + env["PATH"]
    toolrows = [
        cache / name
        for name in pins
        if name.endswith(".whl") and not name.startswith(("psycopg-", "tzdata-"))
    ]
    run([py, "-I", "-m", "pip", "install", "--no-index", "--no-deps", *toolrows])
    run(
        [
            py,
            "-I",
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--no-build-isolation",
            src / "tools/ci/pg_config_vcpkg_stub",
        ]
    )
    require(
        shutil.which("pg_config", path=env["PATH"])
        and Path(shutil.which("pg_config", path=env["PATH"])).parent == py.parent,
        "unexpected pg_config",
    )
    run(
        [
            py,
            "-I",
            "-m",
            "pip",
            "wheel",
            "--no-index",
            "--no-deps",
            "--no-build-isolation",
            "-w",
            out / "raw",
            src / "psycopg_binary",
        ]
    )
    run(
        [
            py,
            "-I",
            "-m",
            "delvewheel",
            "repair",
            "--add-path",
            cfg / "bin",
            "--no-mangle",
            "libiconv-2.dll;libwinpthread-1.dll",
            "-w",
            out / "wheel",
            out / "raw" / WHEEL,
        ]
    )
    wheel = out / "wheel" / WHEEL
    images = wheel_images(wheel)
    py2 = out / "verify/Scripts/python.exe"
    run([sys.executable, "-I", "-B", "-m", "venv", out / "verify"])
    verify_env = {
        **env,
        "PSYCOPG_IMPL": "binary",
        "PATH": os.pathsep.join(
            [
                str(py2.parent),
                str(Path(sys.executable).parent),
                str(Path(os.environ["SYSTEMROOT"]) / "System32"),
            ]
        ),
    }
    run(
        [
            py2,
            "-I",
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            *[cache / k for k in pins if k.startswith(("psycopg-3", "tzdata-"))],
            wheel,
        ],
        env_=verify_env,
    )
    probe = Path(__file__).with_name("driver_probe.py")
    run([py2, "-I", "-B", probe, out / "driver.json"], env_=verify_env)
    result = {
        "qualification": False,
        "source": json.loads((out / "source-check.json").read_bytes()),
        "wheel": WHEEL,
        "wheelSha256": sha(wheel),
        "images": images,
        "driver": json.loads((out / "driver.json").read_bytes()),
        "toolchain": {
            key: os.environ.get(key, "")
            for key in ("VCToolsVersion", "WindowsSDKVersion", "ImageVersion", "ImageOS")
        },
        "compilerSha256": sha(Path(shutil.which("cl.exe"))),
        "linkerSha256": sha(Path(shutil.which("link.exe"))),
    }
    (out / "result.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print("NATIVE_DRIVER_VERIFIED", sha(wheel), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["fetch", "preflight", "build"])
    p.add_argument("cache", type=Path)
    p.add_argument("out", type=Path, nargs="?")
    a = p.parse_args()
    if a.action == "fetch":
        download(a.cache.resolve())
    else:
        if a.out is None:
            p.error("a fresh output directory is required")
        if a.action == "preflight":
            stage(a.cache.resolve(), a.out.resolve())
            print("SOURCE_PREFLIGHT_PASSED")
        else:
            wheel_build(a.cache.resolve(), a.out.resolve())
