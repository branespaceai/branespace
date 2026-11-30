"""Accept the reviewed unsigned Actions archive and reproduce its fixed three-image selection."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import struct
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPOSITORY = "branespaceai/branespace"
IMAGE_NAMES = {"Branespace.exe":2, "BranespaceService.exe":2, "BranespaceInstaller.exe":3}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def api(endpoint):
    result = subprocess.run(["gh", "api", f"repos/{REPOSITORY}/{endpoint}"],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=90)
    require(result.returncode == 0, "GitHub could not return the selected unsigned build.")
    return result.stdout


def download(selection):
    run_id, artifact_id = selection["build_run"], selection["artifact_id"]
    run = json.loads(api(f"actions/runs/{run_id}"))
    require(run["repository"]["id"] == run["head_repository"]["id"] == 1416971183 and
            run["actor"]["id"] == 288442531 and run["id"] == run_id and run["run_attempt"] == 1 and
            run["head_sha"] == selection["build_commit"] and run["event"] == "push" and
            run["path"] == ".github/workflows/windows-unsigned-native.yml" and
            run["status"] == "completed" and run["conclusion"] == "success",
            "Unsigned native build was not the reviewed successful run.")
    artifact = json.loads(api(f"actions/artifacts/{artifact_id}"))
    require(artifact["id"] == artifact_id and artifact["name"] == "unsigned-native-" + str(run_id) and
            artifact["workflow_run"]["id"] == run_id and artifact["workflow_run"]["head_sha"] == selection["build_commit"] and
            artifact["size_in_bytes"] == selection["artifact_bytes"] and artifact["expired"] is False and
            artifact["digest"] == "sha256:" + selection["artifact_sha256"], "Unsigned artifact was not its selected archive.")
    return api(f"actions/artifacts/{artifact_id}/zip")


def verify(raw, selection, closure_raw):
    require(sha(raw) == selection["artifact_sha256"] and len(raw) == selection["artifact_bytes"],
            "The selected unsigned archive changed.")
    require(sha(closure_raw) == selection["inventory_sha256"], "The recorded native source selection changed.")
    require(selection["signature_limit"] == 3 and set(selection["entries"]) == set(IMAGE_NAMES),
            "Only the three fixed native executables are admitted.")
    closure = json.loads(closure_raw)
    observed = {}
    for name, entry in closure["sources"].items():
        source = (ROOT / "tools/web_shell/windows" / name).read_bytes()
        digest = sha(source)
        normalized = sha(source.replace(b"\r\n", b"\n"))
        require(entry["sha256"] == digest and entry["lf_sha256"] == normalized,
                "The immutable signer source differs from the exact native compiler input.")
        observed[name] = normalized
    require(len(observed) == 48 and
            sha(json.dumps(observed, sort_keys=True, separators=(",",":")).encode()) ==
            closure["source_lf_sha256"] == selection["source_lf_sha256"], "The 48-file source inventory differs.")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        expected = {"result.json", "source-closure.json"} | {
            f"build{iteration}/{name}" for iteration in (1,2) for name in (*IMAGE_NAMES,"entries.json")
        }
        require(len(archive.infolist()) == len(expected) and set(archive.namelist()) == expected and
                all(0 < member.file_size < 1_000_000 for member in archive.infolist()),
                "The native artifact member inventory or bounds differ.")
        require(archive.read("source-closure.json") == closure_raw, "The embedded source manifest differs.")
        report = json.loads(archive.read("result.json"))
        require(report["run_id"] == str(selection["build_run"]) and report["ci_commit"] == selection["build_commit"] and
                report["core_source"] == closure["core_source"] and report["inventory_sha256"] == sha(closure_raw) and
                report["source_lf_sha256"] == closure["source_lf_sha256"] and report["reproducible"] is True and
                report["signature_requests"] == 0 and report["publication_performed"] is False and
                report["qualification_claim"] is False and report["runner_os"] == "Windows" and report["runner_arch"] == "X64",
                "The independently reproduced native compiler record differs.")
        acquired = {}
        builds = [json.loads(archive.read(f"build{i}/entries.json")) for i in (1,2)]
        for name, subsystem in IMAGE_NAMES.items():
            contents = archive.read("build1/" + name)
            require(contents == archive.read("build2/" + name), "Independent compiler outputs disagree.")
            claim = {"sha256": sha(contents), "bytes": len(contents), "unsigned":True}
            require(selection["entries"][name] == {"sha256":claim["sha256"], "bytes":claim["bytes"]} and
                    all(row[name] == claim for row in (*builds, *report["entries"].values())),
                    "The executable does not match the selected SHA-256 or size.")
            pe = struct.unpack_from("<I", contents, 60)[0]
            optional = pe + 24
            require(contents[:2] == b"MZ" and 64 <= pe <= len(contents)-264 and
                    contents[pe:pe+4] == b"PE\0\0" and struct.unpack_from("<H",contents,pe+4)[0] == 0x8664 and
                    struct.unpack_from("<H",contents,optional)[0] == 0x20B and
                    struct.unpack_from("<H",contents,optional+68)[0] == subsystem and
                    struct.unpack_from("<H",contents,optional+70)[0] & 0x4160 == 0x4160 and
                    struct.unpack_from("<II",contents,optional+112+32) == (0,0),
                    "The native PE machine, subsystem, mitigations or unsigned state differ.")
            acquired[name] = contents
        return acquired


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline-archive", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    selection = json.loads((ROOT / "selection.json").read_bytes())
    closure = (ROOT / "source-closure.json").read_bytes()
    raw = args.offline_archive.read_bytes() if args.offline_archive else download(selection)
    inputs = verify(raw, selection, closure)
    if args.output:
        args.output.mkdir(exist_ok=False)
        for name, data in inputs.items():
            with (args.output / name).open("xb") as stream:
                stream.write(data)
    print("Matched three independent unsigned AMD64 images and all 48 native inputs.")


if __name__ == "__main__":
    main()
