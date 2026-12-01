"""Verify only the reviewed private tag, input selection and one authorized run."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

REPOSITORY = "branespaceai/branespace"
REPO_ID = 1416971183
OWNER_ID = 288442531
ROOT = Path(__file__).resolve().parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def api(path):
    endpoint = f"repos/{REPOSITORY}" + ("/" + path if path else "")
    data = subprocess.run(["gh", "api", endpoint],
                          stdin=subprocess.DEVNULL, capture_output=True, check=False, timeout=30)
    require(data.returncode == 0, "GitHub could not verify the private ref.")
    return json.loads(data.stdout)


def receipt(selection, commit, run_id):
    return {"purpose": "private Windows signing", "commit": commit, "tag": selection["tag"],
            "selection_sha256": hashlib.sha256((ROOT / "selection.json").read_bytes()).hexdigest(),
            "signature_limit": selection["signature_limit"], "permitted_run_id": run_id,
            "permitted_attempt": 1}


def identical(left, right):
    return json.dumps(left, sort_keys=True, ensure_ascii=True) == json.dumps(right, sort_keys=True, ensure_ascii=True)


def check_shape(environment, repository, release, ref, selection):
    tag = selection["tag"]
    conditions = {
        "GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted",
        "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_REPOSITORY_ID": str(REPO_ID),
        "GITHUB_ACTOR_ID": str(OWNER_ID), "GITHUB_TRIGGERING_ACTOR": "ivansivak86",
        "GITHUB_REF_TYPE": "tag", "GITHUB_REF": "refs/tags/" + tag,
        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ATTEMPT": "1",
    }
    require(all(environment.get(key) == value for key, value in conditions.items()),
            "This host, actor, ref or attempt is ineligible.")
    commit, run_id = environment["GITHUB_SHA"], environment["GITHUB_RUN_ID"]
    require(re.fullmatch("[a-f0-9]{40}", commit) and re.fullmatch("[1-9][0-9]{0,18}", run_id),
            "Missing immutable source or run identity.")
    require(repository["id"] == REPO_ID and repository["private"] is True and
            repository["full_name"] == REPOSITORY, "Require the original private repository.")
    require(release["tag_name"] == tag and release["draft"] is False and release["prerelease"] is True and
            release["immutable"] is True and release["target_commitish"] == commit and release["assets"] == [],
            "The release must be the exact locked private marker with no attachments.")
    require(ref["ref"] == "refs/tags/" + tag and ref["object"]["type"] == "commit" and
            ref["object"]["sha"] == commit, "The immutable tag does not point directly at the selected commit.")
    return commit, int(run_id)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("policy", "wait", "confirm"))
    args = parser.parse_args()
    selection = json.loads((ROOT / "selection.json").read_bytes())
    tag = selection["tag"]
    require(re.fullmatch(r"internal-windows-sign-[a-z0-9-]{12,64}", tag),
            "Unexpected private operation tag.")
    repository = api("")
    ref = api("git/ref/tags/" + tag)
    expires = time.monotonic() + (180 if args.mode == "wait" else 0)
    while True:
        release = api("releases/tags/" + tag)
        commit, run_id = check_shape(os.environ, repository, release, ref, selection)
        if args.mode == "policy":
            print("Verified the locked private source and its fixed authority scope.")
            return
        try:
            intent = json.loads(release["body"])
        except (TypeError, ValueError):
            raise ValueError("The release has no reviewed signing receipt.") from None
        if identical(intent, receipt(selection, commit, run_id)):
            print("Verified the exact reviewed signing run, input digest and signature ceiling.")
            return
        require(identical(intent, receipt(selection, commit, None)),
                "The private signing receipt is already bound to another run or input selection.")
        require(time.monotonic() < expires, "No exact run approval was recorded within the allotted time.")
        time.sleep(4)


if __name__ == "__main__":
    main()
