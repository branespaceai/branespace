"""Prepare or assemble build 9 with the selected Windows client and publisher."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import zipfile

HERE = Path(__file__).resolve().parent
SOURCE = "74a43a0805247e2894bb00e1aee76a9ace41f466"
PACKET = "d7492dbb6f6ead72281bae91d5593bc6ae7a7481021d9c8d6ba3581e0ca05e94"
NATIVE = "da13a30b42f153231653a41b8464cd3b6280e8e19b24039c9d8d645412507c5d"
TARGET = "891c883b4924db229c0ff8a50b8b546f684414e4c9034e8f98cd0d609fdfce2f"
PYTHON = "b147a5719d871f5b16b18a7da8533db1926f06018c2b00f1ecd20444f7a40057"
WHEEL = "4f82f278db9d5f1aa5d3cd7e4f0fd468d34c57da6aa73ef52d31ea91486ff813"
STARTER = "8e621abb6f0656afb1a13d3a52debc8f286eae27ab250f531c04ab139a7b116a"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, label):
    if not condition:
        raise ValueError(label)


def read(path):
    return json.loads(path.read_bytes())


def controller(work):
    """Bootstrap only the private, isolated interpreter used by this job."""
    data = work / "direct.zip"
    require(data.stat().st_size == 73842976 and digest(data) == PACKET, "packet identity")
    wheels = work / "wheels"
    wheels.mkdir()
    runtime = work / "control"
    runtime.mkdir()
    with zipfile.ZipFile(data) as archive:
        files = read_record = json.loads(archive.read("inputs.json"))["files"]
        require(len(files) == 45 and files["python.zip"] == PYTHON, "input inventory")
        for name in sorted(files):
            if not name.startswith("wheels/"):
                continue
            base = Path(name).name
            require(name == "wheels/" + base and base.endswith(".whl"), "wheel path")
            raw = archive.read(name)
            require(hashlib.sha256(raw).hexdigest() == read_record[name], "wheel identity")
            (wheels / base).write_bytes(raw)
        python_zip = work / "python.zip"
        python_zip.write_bytes(archive.read("python.zip"))
    require(digest(python_zip) == PYTHON and len(list(wheels.glob("*.whl"))) == 39, "controller inputs")
    with zipfile.ZipFile(python_zip) as bundle:
        bundle.extractall(runtime)
    pip_wheel, = wheels.glob("pip-*.whl")
    code = "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('pip',run_name='__main__')"
    subprocess.run([runtime / "python.exe", "-I", "-B", "-c", code, pip_wheel, "--isolated",
                    "--disable-pip-version-check", "install", "--no-index", "--no-deps",
                    "--no-compile", "--no-cache-dir", "--only-binary=:all:", *sorted(wheels.glob("*.whl"))],
                   check=True, timeout=180)


def build(phase, work, product):
    require(sys.platform == "win32" and sys.version_info[:3] == (3, 14, 8)
            and sysconfig.get_platform() == "win-arm64" and sys.getwindowsversion().product_type == 1
            and sys.getwindowsversion().build >= 22631, "native Windows 11 Arm client")
    process, machine = ctypes.c_ushort(), ctypes.c_ushort()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.IsWow64Process2.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(ctypes.c_ushort)]
    require(kernel.IsWow64Process2(ctypes.c_void_p(-1), ctypes.byref(process), ctypes.byref(machine))
            and process.value == 0 and machine.value == 0xAA64, "native process identity")
    require(os.environ["GITHUB_REPOSITORY"] == "branespaceai/branespace"
            and os.environ["GITHUB_REPOSITORY_ID"] == "1416971183"
            and os.environ["GITHUB_RUN_ATTEMPT"] == "1", "release repository")
    require(subprocess.check_output(["git", "-C", str(product), "rev-parse", "HEAD"], text=True).strip() == SOURCE
            and not subprocess.check_output(["git", "-C", str(product), "status", "--porcelain"]), "product checkout")
    import branespace
    require(Path(branespace.__file__).resolve().is_relative_to(Path(sys.base_prefix) / "Lib/site-packages"),
            "controller must use the installed wheel")
    require(digest(HERE / "native-inputs-arm64.json") == NATIVE and digest(HERE / "target.json") == TARGET,
            "native input selection")
    selected = product / "tools/web_shell/windows/pipeline/native-inputs-arm64.json"
    require(not selected.exists(), "selection overlay path")
    shutil.copyfile(HERE / "native-inputs-arm64.json", selected)
    sys.path.insert(0, str(product))
    from tools.web_shell.windows.pipeline import assemble, native
    args = {"repository": product, "core_commit": SOURCE, "installation_owner": "direct", "revision": 9, "architecture": "arm64"}
    returned = work / "output"
    returned.mkdir()
    if phase == "prepare":
        out = work / "prep"
        report = native.prepare(**args, archive=work / "direct.zip", expected_sha256=PACKET, output=out)
        require(report["passed"] and report["packages"] == 39 and report["new_signatures"] == 0
                and report["revision"] == 9 and report["core_commit"] == SOURCE, "prepared runtime")
        lock = out / "records/desktop-inputs.json"
        inputs = read(lock)
        require(inputs["observed_host"]["windows_kind"] == "client" and inputs["observed_host"]["architecture"] == "arm64"
                and inputs["artifacts"]["core_wheel"]["sha256"] == "sha256:" + WHEEL
                and inputs["artifacts"]["starter_inventory"]["sha256"] == "sha256:" + read(HERE / "target.json")["starter_selection"]["inventory_sha256"]
                and report["desktop_inputs_sha256"] == digest(lock), "desktop runtime binding")
        shutil.copyfile(lock, returned / lock.name)
        shutil.copyfile(out / "prepared-runtime.zip", returned / "prepared-runtime.zip")
    else:
        seal = read(HERE / "seal.json")
        for name in ("prepared-runtime.zip", "release-inputs.zip"):
            require(digest(work / name) == seal[name], "sealed runtime inputs")
        out = work / "assembled"
        report = assemble.prepare(**args, output=out, source_archive=work / "direct.zip", source_sha256=PACKET,
                    prepared_archive=work / "prepared-runtime.zip", prepared_sha256=seal["prepared-runtime.zip"],
                    release_archive=work / "release-inputs.zip", release_sha256=seal["release-inputs.zip"],
                    compatibility_sha256=seal["compatibility"], production_target_path=HERE / "target.json",
                    production_target_sha256=TARGET)
        require(report["passed"] and report["assembly"]["relocation_verified"] and report["new_signatures"] == 0,
                "assembled and relocated runtime")
        for name in ("application.zip", "BranespaceInstaller.exe", "payload.json"):
            shutil.copyfile(out / "payload" / name, returned / name)
        manifest = read(returned / "payload.json")
        require(manifest["archive_sha256"] == digest(returned / "application.zip")
                and manifest["installer_sha256"] == digest(returned / "BranespaceInstaller.exe")
                and manifest["compatibility_sha256"] == seal["compatibility"][7:], "install payload")
    shutil.copyfile(out / "result.json", returned / "stock.json")
    receipt = {"phase": phase, "source": SOURCE, "revision": 9, "architecture": "arm64",
               "windowsBuild": sys.getwindowsversion().build, "run": int(os.environ["GITHUB_RUN_ID"]),
               "jobSource": os.environ["GITHUB_SHA"], "packet": PACKET,
               "files": {p.name: digest(p) for p in sorted(returned.iterdir())}}
    (returned / "native.json").write_text(json.dumps(receipt, sort_keys=True) + "\n", encoding="utf-8")
    with zipfile.ZipFile(work / "native-result.zip", "x", compression=zipfile.ZIP_STORED) as archive:
        for path in sorted(returned.iterdir()):
            archive.write(path, path.name)
    print("Genuine Windows 11 Arm", phase, "passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("controller", "prepare", "assemble"))
    parser.add_argument("work", type=Path)
    parser.add_argument("product", type=Path)
    opts = parser.parse_args()
    if opts.phase == "controller":
        controller(opts.work)
    else:
        build(opts.phase, opts.work.resolve(), opts.product.resolve())
