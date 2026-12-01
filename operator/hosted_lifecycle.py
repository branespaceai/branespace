"""Exercise a previously reviewed, signed cask only on an empty GitHub-hosted macOS guest."""

import argparse
import hashlib
import json
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

APP = Path("/Applications/Branespace.app")
BREW = "/opt/homebrew/bin/brew"
CASK = "branespaceai/tap/branespace"
TEAM = "5CB3KJH4XF"
MARKER_TITLE = "Disposable managed installation rehearsal"


def require(condition, text):
    if not condition:
        raise ValueError(text)


def sha(file):
    digest = hashlib.sha256()
    with file.open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            digest.update(block)
    return digest.hexdigest()


def run(*args, permit_stdout=False, timeout=240):
    result = subprocess.run(
        list(map(str, args)),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError(
            f"{Path(args[0]).name} {args[1]} returned {result.returncode}"
        )
    if permit_stdout:
        return result.stdout
    return None


def host():
    require(
        os.environ.get("GITHUB_ACTIONS") == "true"
        and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
        and os.environ.get("GITHUB_REPOSITORY") == "branespaceai/branespace"
        and os.getuid() != 0,
        "only the disposable GitHub-hosted Core runner may install this cask",
    )
    require(
        run("/usr/bin/sw_vers", "-productVersion", permit_stdout=True).strip()
        == b"27.0.1"
        and run("/usr/bin/sw_vers", "-buildVersion", permit_stdout=True).strip()
        == b"26A434"
        and run("/usr/bin/uname", "-m", permit_stdout=True).strip() == b"arm64"
        and run("/usr/sbin/spctl", "--status", permit_stdout=True).strip()
        == b"assessments enabled",
        "different native host or assessment policy",
    )
    require(
        not APP.exists() and not APP.is_symlink(), "host already contains Branespace"
    )
    run("/usr/bin/sudo", "-n", "/usr/bin/true")
    run("/bin/launchctl", "print", f"gui/{os.getuid()}")
    version = run(BREW, "--version", permit_stdout=True).splitlines()[0].decode()
    require(
        re.fullmatch(r"Homebrew [0-9]+\.[0-9]+\.[0-9]+", version) is not None
        and tuple(map(int, version[9:].split("."))) >= (7, 0, 10),
        "unsupported stock Homebrew",
    )
    return version


def cask_spec(raw, inputs):
    require(
        set(raw)
        == {
            "version",
            "revision",
            "cask_sha256",
            "image_sha256",
            "distribution_sha256",
        },
        "unknown cask selection fields",
    )
    require(
        re.fullmatch(
            r"(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}", raw["version"]
        )
        and type(raw["revision"]) is int
        and 0 < raw["revision"] <= 9999,
        "invalid cask coordinates",
    )
    require(
        all(
            re.fullmatch(r"[a-f0-9]{64}", raw[k])
            for k in ("cask_sha256", "image_sha256", "distribution_sha256")
        ),
        "invalid independent input SHA-256",
    )
    holding = inputs / (raw["version"] + "-" + str(raw["revision"]))
    cask = holding / "branespace.rb"
    require(
        not cask.is_symlink()
        and cask.resolve(strict=True) == cask
        and sha(cask) == raw["cask_sha256"],
        "cask changed",
    )
    image = holding / "Branespace.dmg"
    parts = sorted(holding.glob("image.part-*"))
    if parts:
        require(
            not image.exists() and len(parts) <= 64,
            "conflicting or excessive image chunks",
        )
        target = Path(
            tempfile.mkdtemp(prefix="verified-cask-", dir=os.environ["RUNNER_TEMP"])
        ).resolve()
        image = target / "Branespace.dmg"
        with image.open("xb") as writer:
            for i, part in enumerate(parts):
                require(
                    part == holding / f"image.part-{i:03d}"
                    and part.resolve(strict=True) == part
                    and part.is_file()
                    and 0 < part.stat().st_size <= 32 * 1024**2,
                    "invalid image chunk",
                )
                with part.open("rb") as reader:
                    shutil.copyfileobj(reader, writer)
    if image.exists():
        require(
            not image.is_symlink()
            and image.resolve(strict=True) == image
            and sha(image) == raw["image_sha256"],
            "cached input differs",
        )
    return cask, image


def tap_update(source, cask):
    shutil.copyfile(cask, source / "Casks/branespace.rb")
    run("/usr/bin/git", "-C", source, "add", "--", "Casks/branespace.rb")
    run(
        "/usr/bin/git",
        "-c",
        "user.name=Release Rehearsal",
        "-c",
        "user.email=fixture@invalid",
        "-C",
        source,
        "commit",
        "-qm",
        "Select independently verified release cask",
    )


def read_recipe(spec, image):
    info = json.loads(
        run(BREW, "info", "--json=v2", "--cask", CASK, permit_stdout=True)
    )["casks"][0]
    version = spec["version"]
    revision = spec["revision"]
    expect = f"https://branespace.ai/downloads/{version}/macos-27.0.1/arm64/{revision}/homebrew/Branespace.dmg"
    kinds = {k for row in info["artifacts"] for k in row}
    require(
        info["full_token"] == CASK
        and info["url"] == expect
        and info["version"] == f"{version},{revision}"
        and info["sha256"] == spec["image_sha256"]
        and kinds == {"stage_only", "postflight_steps", "uninstall_preflight_steps"},
        "cask coordinates or privileged hook set changed",
    )
    cache = Path(
        run(BREW, "--cache", "--cask", CASK, permit_stdout=True).decode().strip()
    )
    require(
        cache.parent.resolve().is_relative_to(
            Path(os.environ["HOMEBREW_CACHE"]).resolve()
        ),
        "Brew returned a path outside the disposable cache",
    )
    if image.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        with cache.open("xb") as writer, image.open("rb") as reader:
            shutil.copyfileobj(reader, writer)
    # With a preloaded private artifact Brew verifies its own normal cache entry.
    run(BREW, "fetch", "--cask", CASK)
    require(
        cache.is_file() and sha(cache) == spec["image_sha256"],
        "actual manager download differs",
    )
    run("/usr/bin/codesign", "--verify", "--strict", cache)
    run("/usr/bin/xcrun", "stapler", "validate", cache)
    readback = plistlib.loads(
        run(
            "/usr/sbin/spctl",
            "--assess",
            "--type",
            "open",
            "--context",
            "context:primary-signature",
            "--ignore-cache",
            "--no-cache",
            "--raw",
            cache,
            permit_stdout=True,
        )
    )
    require(
        readback.get("assessment:verdict") is True
        and readback.get("assessment:authority", {}).get("assessment:authority:source")
        == "Notarized Developer ID",
        "Gatekeeper did not accept the managed image",
    )


def installed(spec):
    require(
        APP.is_dir() and not APP.is_symlink() and APP.stat().st_uid == 0,
        "missing protected installation",
    )
    run("/usr/bin/codesign", "--verify", "--deep", "--strict", APP)
    signed = subprocess.run(
        ["/usr/bin/codesign", "-d", "--verbose=4", APP],
        capture_output=True,
        check=True,
        timeout=30,
    )
    require(
        f"TeamIdentifier={TEAM}".encode() in signed.stderr.splitlines(),
        "installed team differs",
    )
    record = APP / "Contents/Resources/distribution.json"
    require(
        sha(record) == spec["distribution_sha256"],
        "secret-free distribution record differs",
    )
    cfg = json.loads(record.read_bytes())
    require(
        cfg["installation_owner"] == "homebrew"
        and cfg["origin"] == "https://branespace.ai"
        and cfg["channel"] == "production"
        and cfg["version"] == spec["version"]
        and cfg["revision"] == spec["revision"],
        "installed application has different ownership or packaging",
    )
    run(APP / "Contents/MacOS/BranespaceCLI", "--version")


def session_cli(cli, home, *args, permit_stdout=False):
    catalog = cli.parents[1] / "Resources/plugins/stewards"
    require(
        catalog.resolve(strict=True) == catalog and catalog.is_dir(),
        "packaged Core steward catalog is unavailable",
    )
    return run(
        cli,
        "agent-sessions",
        *args,
        "--home",
        home,
        "--plugin-source-root",
        catalog,
        permit_stdout=permit_stdout,
    )


def create_session(cli, home):
    created = session_cli(
        cli,
        home,
        "create",
        "--idempotency-key",
        "native-rehearsal-create",
        permit_stdout=True,
    )
    ids = [
        json.loads(line.split(b": ", 1)[1])
        for line in created.splitlines()
        if line.startswith(b"session_id: ")
    ]
    require(
        len(ids) == 1 and str(UUID(ids[0])) == ids[0],
        "new rehearsal session ID unavailable",
    )
    session = ids[0]
    session_cli(
        cli,
        home,
        "rename",
        session,
        MARKER_TITLE,
        "--idempotency-key",
        "native-rehearsal-rename",
    )
    return session


def check_session(cli, home, session):
    rows = session_cli(cli, home, "show", session, permit_stdout=True).splitlines()
    require(
        b"title: " + json.dumps(MARKER_TITLE).encode() in rows
        and b"session_id: " + json.dumps(session).encode() in rows,
        "durable session changed",
    )


def selected_database(home, session):
    database = home / "data/branespace.sqlite3"
    require(
        database.resolve(strict=True) == database and database.is_file(),
        "selected Core database is absent or indirect",
    )
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
        require(
            connection.execute("pragma integrity_check").fetchone() == ("ok",),
            "database integrity failed",
        )
        row = connection.execute(
            "SELECT s.title_override, s.revision, e.id FROM conversation_agent_sessions s "
            "JOIN events e ON e.id = s.latest_event_id WHERE s.conversation_id = ?",
            (session,),
        ).fetchone()
    require(
        row is not None and row[0] == MARKER_TITLE and row[1] > 1,
        "session projection or latest durable event is missing",
    )
    return (database.stat().st_dev, database.stat().st_ino, row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--selection-sha256", required=True)
    args = parser.parse_args()
    # Before reading recipes, credentials or application files, enforce the real throwaway host.
    software = host()
    inputs = args.selection.parent.resolve(strict=True)
    require(
        args.selection.resolve(strict=True) == args.selection
        and sha(args.selection) == args.selection_sha256,
        "independent native selector differs",
    )
    document = json.loads(args.selection.read_bytes())
    require(
        set(document) == {"schema", "ordered_casks"}
        and document["schema"] == "branespace.private_homebrew_rehearsal.v1"
        and isinstance(document["ordered_casks"], list)
        and 1 <= len(document["ordered_casks"]) <= 2,
        "invalid signed lifecycle selection",
    )
    specs = document["ordered_casks"]
    if len(specs) == 2:
        old, new = specs
        require(
            (*map(int, old["version"].split(".")), old["revision"])
            < (*map(int, new["version"].split(".")), new["revision"])
            and old["image_sha256"] != new["image_sha256"]
            and old["distribution_sha256"] != new["distribution_sha256"],
            "a true upgrade requires two distinct signed managed builds",
        )
    entries = [cask_spec(spec, inputs) for spec in specs]
    area = Path(
        tempfile.mkdtemp(prefix="brane-native-", dir=os.environ["RUNNER_TEMP"])
    ).resolve()
    os.environ.update(
        HOMEBREW_CACHE=str(area / "cache"),
        HOMEBREW_LOGS=str(area / "logs"),
        HOMEBREW_NO_AUTO_UPDATE="1",
        HOMEBREW_NO_INSTALL_CLEANUP="1",
        HOMEBREW_NO_ANALYTICS="1",
        HOMEBREW_NO_ENV_HINTS="1",
    )
    source = area / "tap"
    (source / "Casks").mkdir(parents=True)
    run("/usr/bin/git", "init", "-q", source)
    tap_update(source, entries[0][0])
    run(BREW, "tap", "branespaceai/tap", source.as_uri())
    run(BREW, "trust", "--cask", CASK)
    read_recipe(specs[0], entries[0][1])
    run(BREW, "install", "--cask", CASK)
    installed(specs[0])
    home = area / "isolated-home"
    cli = APP / "Contents/MacOS/BranespaceCLI"
    run(cli, "init", "--home", home)
    run(cli, "doctor", "--home", home)
    session = create_session(cli, home)
    check_session(cli, home, session)
    durable = selected_database(home, session)
    if len(specs) == 2:
        tap_update(source, entries[1][0])
        manager_tap = Path(
            run(BREW, "--repo", "branespaceai/tap", permit_stdout=True).decode().strip()
        )
        run("/usr/bin/git", "-C", manager_tap, "pull", "--ff-only")
        read_recipe(specs[1], entries[1][1])
        run(BREW, "upgrade", "--cask", CASK)
        installed(specs[1])
        run(cli, "doctor", "--home", home)
        check_session(cli, home, session)
        require(
            selected_database(home, session) == durable,
            "upgrade lost the selected database",
        )
    run(BREW, "reinstall", "--cask", CASK)
    installed(specs[-1])
    run(cli, "doctor", "--home", home)
    check_session(cli, home, session)
    require(
        selected_database(home, session) == durable,
        "reinstall lost the selected database",
    )
    run(BREW, "uninstall", "--cask", CASK)
    require(
        not APP.exists()
        and not APP.is_symlink()
        and selected_database(home, session) == durable,
        "uninstall did not preserve the data home",
    )
    print(
        json.dumps(
            {
                "homebrew": software,
                "first_install": True,
                "reinstall": True,
                "uninstall": True,
                "signed_upgrade": len(specs) == 2,
                "same_database_after_uninstall": True,
                "same_durable_session_and_event_after_uninstall": True,
                "background_consumers": 0,
                "public_tap_used": False,
                "application_installed_on_personal_host": False,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        raise SystemExit(f"Hosted Homebrew gate stopped: {exc}")
