"""Per-user official runtime installation; never modify a package-manager install."""

import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath

from .network import SetupUnavailable
from .process import run_owned, setup_environment


def host():
    system = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}.get(
        platform.system(), "unsupported"
    )
    arch = {"aarch64": "arm64", "arm64": "arm64", "AMD64": "amd64", "x86_64": "amd64"}.get(
        platform.machine(), "unsupported"
    )
    if arch == "unsupported":
        system = "unsupported"
    if system == "macos" and int(platform.mac_ver()[0].split(".")[0]) < 14:
        system = "unsupported"
    if system == "windows" and sys.getwindowsversion().build < 19045:
        system = "unsupported"
    return system, arch


def destination(system):
    if system == "macos":
        return Path.home() / "Applications" / "Ollama.app"
    if system == "windows":
        local = os.environ.get("LOCALAPPDATA")
        if not local or not Path(local).is_absolute():
            raise SetupUnavailable()
        return Path(local) / "Programs" / "Ollama"
    if system == "linux":
        return Path.home() / ".local" / "share" / "branespace" / "ollama"
    raise SetupUnavailable()


def executable(system, target):
    return (
        target
        / (
            {"macos": "Contents/Resources/ollama", "windows": "ollama.exe", "linux": "bin/ollama"}[
                system
            ]
        )
    )


def existing_runtime(system):
    candidates = [shutil.which("ollama")]
    if system == "macos":
        candidates.extend(
            [
                "/Applications/Ollama.app/Contents/Resources/ollama",
                str(executable(system, destination(system))),
            ]
        )
    elif system in ("linux", "windows"):
        candidates.append(str(executable(system, destination(system))))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate).resolve())
    return ""


def asset_name(system, arch):
    if system == "macos":
        return "Ollama-darwin.zip"
    if system == "windows":
        return "OllamaSetup.exe"
    if system == "linux":
        return f"ollama-linux-{arch}.tar.zst"
    raise SetupUnavailable()


def safe_zip(archive):
    with zipfile.ZipFile(archive) as z:
        total = 0
        for item in z.infolist():
            path = PurePosixPath(item.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in item.filename or not path.parts:
                raise SetupUnavailable()
            if path.parts[0] not in ("Ollama.app", "__MACOSX"):
                raise SetupUnavailable()
            total += item.file_size
            if total > 8 * 1024**3:
                raise SetupUnavailable()
            if stat.S_ISLNK(item.external_attr >> 16):
                link = z.read(item).decode()
                target = os.path.normpath(str(path.parent / link))
                if PurePosixPath(link).is_absolute() or not target.startswith("Ollama.app/"):
                    raise SetupUnavailable()


def install(plan, archive, progress):
    system, arch = host()
    target = destination(system)
    if (
        (system, arch, str(target))
        != (plan["platform"], plan["architecture"], plan["install_path"])
        or target.exists()
        or target.is_symlink()
    ):
        raise SetupUnavailable()
    progress("installing")
    if system == "windows":
        # Fixed native installer; interactive native approval is part of review.
        shell = Path(os.environ["SYSTEMROOT"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        env = {**setup_environment(), "BRANESPACE_OLLAMA_INSTALLER": str(archive)}
        run_owned(
            [
                str(shell),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "if ((Get-AuthenticodeSignature -LiteralPath "
                "$env:BRANESPACE_OLLAMA_INSTALLER).Status -ne 'Valid') { exit 1 }",
            ],
            progress,
            env=env,
        )
        run_owned([str(archive), "/CURRENTUSER", "/DIR=" + str(target)], progress, timeout=1800)
    elif system == "macos":
        safe_zip(archive)
        with tempfile.TemporaryDirectory(prefix="ollama-verified-") as temporary:
            run_owned(["/usr/bin/ditto", "-x", "-k", str(archive), temporary], progress)
            app = Path(temporary) / "Ollama.app"
            run_owned(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], progress)
            run_owned(["/usr/sbin/spctl", "--assess", "--type", "execute", str(app)], progress)
            target.parent.mkdir(parents=True, exist_ok=True)
            # Exclusive directory creation: never replace an existing app.
            target.mkdir()
            shutil.copytree(app, target, dirs_exist_ok=True, symlinks=True)
    elif system == "linux":
        target.mkdir(parents=True)
        with tarfile.open(archive, "r|zst") as tar:
            total = 0
            for member in tar:
                total += max(0, member.size)
                if total > 12 * 1024**3 or PurePosixPath(member.name).parts[0] not in (
                    "bin",
                    "lib",
                ):
                    raise SetupUnavailable()
                progress("installing")
                tar.extract(member, target, filter="data")
    else:
        raise SetupUnavailable()
    result = executable(system, target)
    if not result.is_file():
        raise SetupUnavailable()
    return str(result)


def start(plan, runtime, progress):
    progress("starting")
    system, _ = host()
    if system == "macos" and ".app/Contents/Resources/ollama" in runtime:
        app = runtime.split(".app/Contents/Resources/ollama")[0] + ".app"
        run_owned(["/usr/bin/open", "-a", app], lambda *_: progress("starting"), timeout=30)
        return
    # A user-approved local daemon intentionally survives Core. It has no shell
    # command, arbitrary flags, inherited cloud credentials, or remote listener.
    env = {
        key: os.environ[key]
        for key in (
            "HOME",
            "USERPROFILE",
            "LOCALAPPDATA",
            "SYSTEMROOT",
            "TMPDIR",
            "TEMP",
            "OLLAMA_MODELS",
        )
        if key in os.environ
    }
    env.update({"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_NO_CLOUD": "1"})
    process = subprocess.Popen(
        [runtime, "serve"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        start_new_session=system != "windows",
    )
    # Popen owns the short-lived observation; this is a persistent runtime, not
    # an invocation child whose successful lifetime ends with setup.
    time.sleep(0.2)
    if process.poll() is not None:
        raise SetupUnavailable()
    threading.Thread(target=process.wait, name="ollama-daemon-reaper", daemon=True).start()
