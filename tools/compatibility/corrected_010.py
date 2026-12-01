"""Fixed product and reviewed verifier identities for the first stable release."""

from __future__ import annotations

import hashlib
import json
import subprocess
import zipfile
from pathlib import Path

CORE = "7090bd59cf6956125ba3679070330ab82a862c18"
PLUGINS = "acfb2b91762cb536f21ee5b95687e2b001a0cb2a"
WEB = "b37c9cbeb52afa842320769a535f96fdfd19005b"
LOCK = "f2e198e74d1a2b0efa2e8e61764b34f886874ae117e0fd79be7e159f36bd73a0"
WHEEL = "26ebd6c50d338d98faf07c2a30a76af95d15a0a17354de53c43e604573b57196"
SDIST = "a446342158f4325ed675da501537af3a873e86672999477e62a1bdc0c25677a8"
SHELL = "45f636efa8b202e05656d97ef09d5a83d10d55142376c4144054487a8524cabc"
PROCEDURES = "76f2ad892a88c93b30668bf89569f3dc90f71ff1fb73c8cbaabbd40f230e4b59"
REGISTRY_PATH = "docs/release/qualification/0.1.0-acceptance-procedures.json"
PACKAGE_TREE = "d58a30c8c9f2dbace106819e1b5ede77e90f454d"
INSTALLED_FILES = 4178
INSTALLED_INVENTORY = "b82e3b32e73b969f7942706e7395d4bc67545dfe590fb26e5a19daa252248f59"
AUDITED_INDEX = "1a942503ed4dbbf89bf556c3d06e8867e49ae384aed87c7760c2b66e21e9683a"
BASELINE = "232944c4c7dcbfdf89c5677f3f18fedb6b76c2d2ec20c87702caf44773be999a"
RULE = "branespace.first_stable_corrected_verification.v1"
G = "60991ed53600e4a4b6e5a8b89c794382af675976"
APPROVED = {
    "sigkill": "75a614a8d01ebb5a1d57ca78522799201232e245",
    "sqlite": "5adebb97a9cb196e7241117d8ae8ef54354a3690",
    "sigterm": "ee679f9c98c85a90d758a6d189918260cb92f8bc",
    "nonlive": G,
}
REVIEWED_TOOLS = {
    "tools/four_role_acceptance_support/http_surface.py",
    "tools/release_support/non_live.py",
    "tools/repository/test-modules-unit.toml",
    "tools/repository/test-tiers.toml",
}
SUBJECT = {
    "core": CORE,
    "plugins": PLUGINS,
    "web": WEB,
    "compatibility_lock_sha256": LOCK,
    "wheel_sha256": WHEEL,
    "sdist_sha256": SDIST,
    "shell_archive_sha256": SHELL,
    "procedures_sha256": PROCEDURES,
}
ROOT = Path(__file__).resolve().parents[2]


class VerificationError(ValueError):
    """The supplied bytes do not establish the requested claim."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def json_value(raw: bytes) -> dict:
    def unique(pairs):
        items = dict(pairs)
        require(len(items) == len(pairs), "duplicate JSON key")
        return items

    value = json.loads(raw, object_pairs_hook=unique)
    require(type(value) is dict, "expected a JSON object")
    return value


def read(path: Path, expected: str) -> bytes:
    require(path.is_file() and not path.is_symlink(), f"expected regular file: {path.name}")
    raw = path.read_bytes()
    require(sha(raw) == expected, f"digest mismatch: {path.name}")
    return raw


def frozen_inputs(lock: Path, wheel: Path, sdist: Path) -> tuple[dict, dict]:
    from tools.compatibility.compatibility_lock import (
        validate_acceptance_procedures_bytes,
        validate_compatibility_lock_bytes,
    )

    read(wheel, WHEEL)
    read(sdist, SDIST)
    actual_lock = validate_compatibility_lock_bytes(read(lock, LOCK))
    registry = validate_acceptance_procedures_bytes(read(ROOT / REGISTRY_PATH, PROCEDURES))
    require(len(registry["procedures"]) == 48, "original 48 procedures required")
    return actual_lock, registry


def installed_inventory(wheel: Path, site: Path) -> dict:
    read(wheel, WHEEL)
    require(
        not site.is_symlink()
        and (site / "branespace").is_dir()
        and not (site / "branespace").is_symlink(),
        "missing regular installation",
    )
    rows = []
    with zipfile.ZipFile(wheel) as archive:
        files = sorted(
            n for n in archive.namelist() if n.startswith("branespace/") and not n.endswith("/")
        )
        require(len(files) == len(set(files)) == INSTALLED_FILES, "wrong frozen wheel inventory")
        paths = list((site / "branespace").rglob("*"))
        require(all(not p.is_symlink() for p in paths), "linked installed package member")
        actual = {p.relative_to(site).as_posix() for p in paths if p.is_file()}
        require(actual == set(files), "installed package inventory differs from the wheel")
        for name in files:
            digest = sha(archive.read(name))
            read(site / name, digest)
            rows.append(f"{name} {digest}\n")
    digest = sha("".join(rows).encode())
    require(digest == INSTALLED_INVENTORY, "wrong installed inventory digest")
    return {"package_files": len(rows), "inventory_sha256": digest}


def git(repo: Path, *args: str) -> bytes:
    cmd = ["git", "--no-replace-objects", "-C", str(repo), *args]
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def verify_sources(repositories: list[Path]) -> dict:
    """Read Git objects, including modes, without running any code from the supplied repos."""
    results = {}
    for name, commit in APPROVED.items():
        for repo in repositories:
            try:
                git(repo, "merge-base", "--is-ancestor", CORE, commit)
            except subprocess.CalledProcessError:
                continue
            break
        else:
            raise VerificationError(f"missing reviewed history for {name}: {commit}")
        require(
            git(repo, "rev-parse", f"{commit}:branespace").decode().strip() == PACKAGE_TREE,
            "changed product tree",
        )
        require(
            git(repo, "rev-parse", f"{CORE}:branespace").decode().strip() == PACKAGE_TREE,
            "wrong source tree",
        )
        paths = git(repo, "diff", "--no-renames", "--name-only", "-z", CORE, commit).split(b"\0")[
            :-1
        ]
        for path in paths:
            text = path.decode()
            require(
                (text.startswith("tests/") and text.endswith(".py")) or text in REVIEWED_TOOLS,
                f"unapproved difference at {text}",
            )
        delta = git(
            repo, "diff", "--raw", "--full-index", "--no-abbrev", "--no-renames", "-z", CORE, commit
        )
        results[name] = {
            "commit": commit,
            "changed_paths": len(paths),
            "git_raw_diff_sha256": sha(delta),
        }
    return results
