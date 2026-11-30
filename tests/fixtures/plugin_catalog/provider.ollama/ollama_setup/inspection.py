"""Read-only local facts and a review of exact official runtime/model downloads."""

import platform
import re
import shutil
from contextlib import suppress
from pathlib import Path

from . import platforms
from .network import (
    LOOPBACK,
    RELEASE_API,
    RELEASE_URL,
    SetupUnavailable,
    model_name,
    model_size,
    read_json,
)


def runtime_status():
    try:
        value = read_json(LOOPBACK + "/api/version")
        if not isinstance(value.get("version"), str) or not re.fullmatch(
            r"[0-9][0-9A-Za-z.\-]{0,63}", value["version"]
        ):
            raise SetupUnavailable()
        return value["version"]
    except OSError, ValueError, SetupUnavailable:
        return ""


def has_model(name, capability):
    try:
        tags = read_json(LOOPBACK + "/api/tags")
        candidates = tags.get("models", [])
        if not isinstance(candidates, list) or any(
            not isinstance(item, dict) for item in candidates
        ):
            raise SetupUnavailable()
        if not any(
            item.get("name") == name
            and not item.get("remote_host")
            and not item.get("remote_model")
            for item in candidates
        ):
            return False
        details = read_json(LOOPBACK + "/api/show", {"model": name})
        capabilities = details.get("capabilities", [])
        return (
            isinstance(capabilities, list)
            and all(isinstance(item, str) for item in capabilities)
            and capability in capabilities
            and not details.get("remote_host")
            and not details.get("remote_model")
        )
    except OSError, ValueError, SetupUnavailable:
        return False


def inspect(request, progress):
    if (
        set(request) != {"inference_model", "embedding_model", "include_release"}
        or type(request["include_release"]) is not bool
    ):
        raise SetupUnavailable()
    inference, embedding = (
        model_name(request["inference_model"]),
        model_name(request["embedding_model"]),
    )
    progress("inspecting")
    system, arch = platforms.host()
    version = runtime_status()
    runtime = platforms.existing_runtime(system)
    state = "ready" if version else "installed" if runtime else "missing"
    inference_ready = bool(version) and has_model(inference, "completion")
    embedding_ready = bool(version) and has_model(embedding, "embedding")
    plan = {
        "platform": system,
        "architecture": arch,
        "host_label": platform.node(),
        "runtime_state": state,
        "runtime_version": version,
        "runtime_path": runtime,
        "install_path": str(platforms.destination(system)) if system != "unsupported" else "",
        "asset_name": "",
        "asset_url": "",
        "asset_sha256": "",
        "asset_bytes": 0,
        "release_version": "",
        "native_approval_required": system == "windows" and state == "missing",
        "inference_model": inference,
        "embedding_model": embedding,
        "inference_ready": inference_ready,
        "embedding_ready": embedding_ready,
        "inference_bytes": 0 if inference_ready else -1,
        "embedding_bytes": 0 if embedding_ready else -1,
        "free_disk_bytes": shutil.disk_usage(Path.home()).free,
    }
    if request["include_release"]:
        for role in ("inference", "embedding"):
            if not plan[role + "_ready"]:
                # Unknown download sizes are explicit in the review.
                with suppress(OSError, ValueError, KeyError, SetupUnavailable):
                    plan[role + "_bytes"] = model_size(plan[role + "_model"])
        if state == "missing" and system != "unsupported":
            if Path(plan["install_path"]).exists():
                plan["runtime_state"] = "needs_attention"
                return plan
            release = read_json(RELEASE_API)
            version = release.get("tag_name")
            name = platforms.asset_name(system, arch)
            if (
                type(version) is not str
                or not re.fullmatch(r"v[0-9][0-9A-Za-z.\-]{0,63}", version)
                or release.get("draft")
                or release.get("prerelease")
            ):
                raise SetupUnavailable()
            matches = [a for a in release["assets"] if a.get("name") == name]
            if len(matches) != 1:
                raise SetupUnavailable()
            asset = matches[0]
            url, digest, size = asset["browser_download_url"], asset.get("digest"), asset["size"]
            if (
                url != f"https://github.com/ollama/ollama/releases/download/{version}/{name}"
                or not RELEASE_URL.fullmatch(url)
                or type(digest) is not str
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                or type(size) is not int
                or not 1 <= size <= 8 * 1024**3
            ):
                raise SetupUnavailable()
            plan.update(
                release_version=version,
                asset_name=name,
                asset_url=url,
                asset_sha256=digest,
                asset_bytes=size,
            )
    return plan
