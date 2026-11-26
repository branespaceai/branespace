"""Own a separate Oracle test container; never accept a production DSN.

The generated password stays in private fixture files and child environment.
Container identity, ownership label, loopback port and mounts are checked before
any test is launched or any owned container is removed.
"""

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
from pathlib import Path

_LABEL = "ai.branespace.disposable-prompt-tests"
_IMAGE = "container-registry.oracle.com/database/free:latest"


def _write(path, value):
    with path.open("x", encoding="utf-8") as stream:
        os.chmod(path, 0o600)
        stream.write(value)


def _docker(*args):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60)
    if result.returncode:
        # Docker output and inspect Env can contain generated credentials.
        raise RuntimeError("Disposable Oracle container command failed.")
    return result.stdout.strip()


def start(directory):
    directory = Path(directory).resolve()
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    nonce = secrets.token_hex(16)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    password = "Fixture" + secrets.token_hex(20) + "9"
    _write(directory / "credentials.json", json.dumps({"user": "sys", "password": password}))
    _write(directory / "container.env", "ORACLE_PWD=" + password + "\n")
    image = _docker("image", "inspect", _IMAGE, "--format", "{{.Id}}")
    _write(directory / "launch.json", json.dumps(dict(nonce=nonce, image_id=image, port=port)))
    container = _docker(
        "create",
        "--pull=never",
        "--name",
        "brane-prompt-tests-" + nonce[:12],
        "--label",
        _LABEL + "=" + nonce,
        "--publish",
        f"127.0.0.1:{port}:1521",
        "--memory",
        "4g",
        "--cpus",
        "2",
        "--shm-size",
        "1g",
        "--pids-limit",
        "1024",
        "--env-file",
        str(directory / "container.env"),
        image,
    )
    metadata = dict(
        schema_version=1,
        container_id=container,
        nonce=nonce,
        image_id=image,
        port=port,
        service_name="FREEPDB1",
    )
    _write(directory / "container.json", json.dumps(metadata, indent=2) + "\n")
    (directory / "container.env").unlink()
    _docker("start", container)
    return inspect_owned(directory)


def inspect_owned(directory):
    directory = Path(directory).resolve()
    metadata = json.loads((directory / "container.json").read_text())
    # Select only non-secret fields, never the container environment.
    shape = (
        '{"id":{{json .Id}},"name":{{json .Name}},"image":{{json .Image}},"labels":{{json .Config.Labels}},'
        '"ports":{{json .HostConfig.PortBindings}},"mounts":{{json .Mounts}},'
        '"running":{{json .State.Running}},"health":'
        '{{if .State.Health}}{{json .State.Health.Status}}{{else}}"none"{{end}}}'
    )
    actual = json.loads(_docker("inspect", metadata["container_id"], "--format", shape))
    require_owned(metadata, actual)
    if actual["running"] and actual["health"] == "healthy":
        ready = directory / "ready.json"
        if not ready.exists():
            _write(ready, json.dumps({"port": metadata["port"], "service_name": "FREEPDB1"}))
    return dict(
        container_id=actual["id"],
        container_name=actual["name"].removeprefix("/"),
        port=metadata["port"],
        running=actual["running"],
        health=actual["health"],
    )


def require_owned(metadata, actual):
    if (
        metadata.get("schema_version") != 1
        or actual["id"] != metadata["container_id"]
        or actual["name"] != "/brane-prompt-tests-" + metadata["nonce"][:12]
        or actual["image"] != metadata["image_id"]
        or actual["labels"].get(_LABEL) != metadata["nonce"]
        or actual["ports"]
        != {"1521/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(metadata["port"])}]}
        or any(mount.get("Type") == "bind" for mount in actual["mounts"])
        or metadata["port"] == 1521
    ):
        raise RuntimeError("Oracle target is not this isolated disposable test container.")


def test_environment(directory):
    status = inspect_owned(directory)
    if not status["running"] or status["health"] != "healthy":
        raise RuntimeError("Disposable Oracle is not healthy yet.")
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("BRANESPACE_TEST_ORACLE_")
    }
    environment["BRANESPACE_TEST_ORACLE_FIXTURE"] = str(Path(directory).resolve())
    return environment


def stop(directory):
    status = inspect_owned(directory)
    _docker("rm", "--force", "--volumes", status["container_name"])
    return {"removed_owned_test_container": True}


class NetworkRoundTrips:
    """Read native counters outside timing; subtract the observer's own calls.

    The remaining value covers clients of the isolated container, including
    any Docker health probe during the window. It is an observed upper bound
    for the prompt, not a guess from driver execute/fetch call counts.
    """

    def __init__(self, directory):
        self.directory = Path(directory)
        self._before = self._after = None

    def __enter__(self):
        import oracledb

        status = inspect_owned(self.directory)
        credentials = json.loads((self.directory / "credentials.json").read_text())
        self._connection = oracledb.connect(
            user=credentials["user"],
            password=credentials["password"],
            host="127.0.0.1",
            port=status["port"],
            service_name="FREEPDB1",
            mode=oracledb.AUTH_MODE_SYSDBA,
        )
        self._connection.call_timeout = 5000
        self._cursor = self._connection.cursor()
        return self

    def __exit__(self, *error):
        try:
            self._cursor.close()
        finally:
            self._connection.close()

    def _counts(self):
        return self._cursor.execute(
            "SELECT (SELECT value FROM v$sysstat WHERE name=:metric),"
            "(SELECT m.value FROM v$mystat m JOIN v$statname n ON n.statistic#=m.statistic# "
            "WHERE n.name=:metric) FROM dual",
            metric="SQL*Net roundtrips to/from client",
        ).fetchone()

    def begin(self):
        self._before = self._counts()

    def finish(self):
        self._after = self._counts()

    def report(self):
        if self._before is None or self._after is None:
            raise RuntimeError("Native network counters require both endpoints.")
        total, observer = (
            after - before for before, after in zip(self._before, self._after, strict=True)
        )
        if min(total, observer, total - observer) < 0:
            raise RuntimeError("Native network counters changed their lifetime.")
        return dict(
            round_trips_upper_bound=total - observer,
            observer_round_trips=observer,
            scope="isolated Oracle container clients; may include Docker health probes",
        )


def run_tests(directory, names):
    """Bound the owned native batch and expose test-level progress."""
    environment = test_environment(directory)
    try:
        return subprocess.run(
            [sys.executable, "-m", "unittest", "-v", *names],
            env=environment,
            timeout=5400,
        ).returncode
    except subprocess.TimeoutExpired:
        raise RuntimeError("Disposable Oracle tests exceeded their 90-minute bound.") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "status", "stop", "test", "seed", "matrix"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("tests", nargs="*")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--sqlite-root", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.action in {"seed", "matrix"}:
        from .oracle_homes import build, measure_matrix

        if (
            args.root is None
            or args.sqlite_root is None
            or args.action == "matrix"
            and args.output is None
        ):
            parser.error(
                "Native matrix requires its owned root, SQLite reference and output directory."
            )
        result = (
            build(args.root, args.directory, args.sqlite_root)
            if args.action == "seed"
            else measure_matrix(args.root, args.directory, args.sqlite_root, args.output)
        )
        print(json.dumps(result, indent=2))
        raise SystemExit(1 if result.get("failures") else 0)
    if args.action == "test":
        if not args.tests or any(not name.startswith("tests.") for name in args.tests):
            parser.error("Supply explicit unittest names.")
        raise SystemExit(run_tests(args.directory, args.tests))
    function = {"start": start, "status": inspect_owned, "stop": stop}[args.action]
    print(json.dumps(function(args.directory)))


if __name__ == "__main__":
    main()
