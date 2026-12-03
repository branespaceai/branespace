"""Build the pinned PyCA source using the stock native Windows Arm toolchain."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile

ROOT = Path(__file__).parent
SPEC = json.loads((ROOT / "sources.json").read_bytes())
TRIPLE = "aarch64-pc-windows-msvc"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked(argv, **kwargs):
    return subprocess.run([str(x) for x in argv], check=True, stdin=subprocess.DEVNULL, **kwargs)


def public_source(row, folder):
    dest = folder / row["name"]
    assert not dest.exists()
    checked(
        [
            "curl.exe",
            "--disable",
            "--fail",
            "--silent",
            "--show-error",
            "--location",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--max-time",
            "90",
            "--max-filesize",
            str(row["size"]),
            "--output",
            dest,
            row["url"],
        ]
    )
    assert dest.stat().st_size == row["size"] and sha(dest) == row["sha256"]
    return dest


def extract_tar(path, dest):
    with tarfile.open(path) as archive:
        archive.extractall(dest, filter="data")


def abs_python_files(executable):
    return checked(
        [
            executable,
            "-I",
            "-B",
            "-c",
            "import struct,sys,sysconfig;print(sysconfig.get_platform(),struct.calcsize('P'),sys.version_info[:3])",
        ],
        capture_output=True,
        text=True,
    ).stdout.strip()


def main():
    assert sys.platform == "win32" and os.environ.get("VSCMD_ARG_TGT_ARCH", "").lower() == "arm64"
    scratch = Path(os.environ["RUNNER_TEMP"]) / "branespace-native-cryptography"
    scratch.mkdir()
    output = Path(os.environ["RUNNER_TEMP"]) / "branespace-cryptography-return"
    output.mkdir()
    source = scratch / "source"
    source.mkdir()
    begin = time.monotonic()
    records = {}

    def stage(name):
        records[name] = round(time.monotonic() - begin, 3)
        print("STAGE " + name + " " + str(records[name]), flush=True)
        (output / "stages.json").write_text(json.dumps(records, indent=2) + "\n")

    with ThreadPoolExecutor(5) as pool:
        files = list(pool.map(lambda row: public_source(row, source), SPEC["inputs"]))
    stage("public-inputs-authenticated")
    python_home = scratch / "python"
    python_home.mkdir()
    with zipfile.ZipFile(source / "python-3.14.8-arm64.zip") as archive:
        archive.extractall(python_home)
    arm = python_home / "python.exe"
    assert abs_python_files(arm) == "win-arm64 8 (3, 14, 8)"
    rust = checked(["rustc", "-vV"], text=True, capture_output=True).stdout
    assert "host: " + TRIPLE in rust
    perl = checked(["perl", "-e", "print $^O"], capture_output=True, text=True).stdout
    assert perl == "MSWin32"
    sdk = checked(["where.exe", "cl.exe"], capture_output=True, text=True).stdout.splitlines()[0]
    tools = {
        "rust": rust.strip().splitlines(),
        "msvcTarget": os.environ["VSCMD_ARG_TGT_ARCH"],
        "msvcToolset": os.environ.get("VCToolsVersion"),
        "sdk": os.environ.get("WindowsSDKVersion"),
        "perl": checked(["perl", "-e", "print $]"], capture_output=True, text=True).stdout,
        "runnerImage": os.environ.get("ImageVersion"),
        "msvcCompilerSha256": sha(Path(sdk)),
    }
    (output / "tools.json").write_text(json.dumps(tools, indent=2, sort_keys=True) + "\n")
    stage("native-toolchain")
    extract_tar(source / "cryptography-46.0.7.tar.gz", scratch)
    extract_tar(source / "openssl-3.5.10.tar.gz", scratch)
    crypto = scratch / "cryptography-46.0.7"
    openssl = scratch / "openssl-3.5.10"
    prefix = scratch / "openssl-arm64"
    assert sha(crypto / "Cargo.lock") == SPEC["cargoLock"]
    env = {
        **os.environ,
        "CARGO_HOME": str(scratch / "cargo"),
        "CARGO_TARGET_DIR": str(scratch / "target"),
        "CARGO_BUILD_TARGET": TRIPLE,
        "PYO3_PYTHON": str(arm),
        "OPENSSL_STATIC": "1",
        "OPENSSL_DIR": str(prefix),
        "PIP_CONFIG_FILE": os.devnull,
        "PYTHONDONTWRITEBYTECODE": "1",
        "CARGO_TERM_COLOR": "never",
    }
    bootstrap = "from pathlib import Path\nimport runpy,sys\nwheel,=(Path(sys.base_prefix)/'Lib/ensurepip/_bundled').glob('pip-*.whl')\nsys.path.insert(0,str(wheel))\nrunpy.run_module('pip',run_name='__main__')"
    pip = [
        arm,
        "-I",
        "-B",
        "-c",
        bootstrap,
        "--isolated",
        "--disable-pip-version-check",
        "--no-input",
    ]
    wheels = [x for x in files if x.suffix == ".whl"]
    checked(
        [*pip, "install", "--no-index", "--no-cache-dir", "--no-deps", "--no-compile", *wheels],
        env=env,
    )
    checked(
        [
            "cargo",
            "fetch",
            "--locked",
            "--target",
            TRIPLE,
            "--manifest-path",
            crypto / "Cargo.toml",
        ],
        cwd=crypto,
        env=env,
    )
    env["CARGO_NET_OFFLINE"] = "true"
    stage("locked-rust-sources-and-arm-python-tools")
    checked(
        [
            "perl",
            "Configure",
            "VC-WIN64-ARM",
            "no-shared",
            "no-tests",
            "no-apps",
            "--libdir=lib",
            f"--prefix={prefix}",
            f"--openssldir={prefix}/ssl",
        ],
        cwd=openssl,
        env=env,
    )
    checked(["nmake.exe", "/nologo", "build_libs"], cwd=openssl, env=env)
    checked(["nmake.exe", "/nologo", "install_dev"], cwd=openssl, env=env)
    (lib,) = prefix.rglob("libcrypto.lib")
    assert (lib.parent / "libssl.lib").is_file() and (prefix / "include/openssl/ssl.h").is_file()
    env["OPENSSL_LIB_DIR"] = str(lib.parent)
    env["OPENSSL_INCLUDE_DIR"] = str(prefix / "include")
    stage("static-native-openssl")
    dist = scratch / "wheel"
    dist.mkdir()
    env["PATH"] = str(python_home / "Scripts") + os.pathsep + env["PATH"]
    checked(
        [
            *pip,
            "wheel",
            "--no-cache-dir",
            "--no-index",
            "--no-deps",
            "--no-build-isolation",
            "--wheel-dir",
            dist,
            "--config-settings=build-args=--features=pyo3/abi3-py311",
            crypto,
        ],
        cwd=crypto,
        env=env,
    )
    (wheel,) = dist.glob("*.whl")
    assert wheel.name == "cryptography-46.0.7-cp311-abi3-win_arm64.whl"
    assert sha(crypto / "Cargo.lock") == SPEC["cargoLock"]
    stage("native-wheel")
    checked(
        [*pip, "install", "--no-cache-dir", "--no-index", "--no-deps", "--no-compile", wheel],
        env=env,
    )
    checked([arm, "-I", "-B", ROOT / "verify_native.py", output / "verified.json"], env=env)
    shutil.copyfile(wheel, output / wheel.name)
    (output / "sha256.txt").write_text(sha(wheel) + "  " + wheel.name + "\n")
    stage("installed-cryptography-verified")


if __name__ == "__main__":
    main()
