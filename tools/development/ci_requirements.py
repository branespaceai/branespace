"""Version constraints for disposable CI. Each platform resolves its own wheels."""

import os
import platform
import sys
import tomllib
from pathlib import Path

from branespace import __version__


def locks_root(repo_root: Path, version: str) -> Path:
    if Path(version).name != version or version in {"", ".", ".."}:
        raise ValueError(f"invalid Core version coordinate: {version!r}")
    return repo_root / "docs" / "release" / "locks" / version


DEVELOPMENT_LOCK = (
    locks_root(Path(__file__).resolve().parents[2], __version__)
    / "pylock.dev-macos-arm64-py314.toml"
)


def pinned_versions(lock: Path = DEVELOPMENT_LOCK, *, exclude: frozenset[str] = frozenset()) -> str:
    packages = tomllib.loads(lock.read_text(encoding="utf-8"))["packages"]
    return "".join(
        f"{p['name']}=={p['version']}\n" for p in packages if p["name"].lower() not in exclude
    )


def write_native_constraints(target: str) -> None:
    if target == "win32":
        machine = "AMD64"
    elif target == "darwin":
        machine = {"arm64": "arm64", "x64": "x86_64"}[os.environ["TEST_ARCHITECTURE"]]
    else:
        raise SystemExit(f"Unknown native CI target: {target}")
    if (sys.platform, platform.machine(), sys.version_info[:3]) != (target, machine, (3, 14, 5)):
        raise SystemExit(
            f"Unexpected native CI host: {sys.platform} {platform.machine()} {sys.version}"
        )
    output = Path(os.environ["RUNNER_TEMP"]) / "native-test-constraints.txt"
    output.write_text(pinned_versions(), encoding="utf-8")


if __name__ == "__main__":
    write_native_constraints(sys.argv[1])
