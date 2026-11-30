"""One reviewed operation; effects never run during plugin registration."""

import contextlib
import os
import re
import shutil
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path

from . import inspection, platforms
from .contracts import CONTRACT_DIGESTS
from .network import SetupUnavailable, download, model_name, pull

PLUGIN_ID = "ai.branespace.provider.ollama"


def register(context):
    for action, handler in (("inspect", inspect), ("setup", setup)):
        capability = "ollama.runtime." + action
        provider = PLUGIN_ID + "." + action
        context.provide_capability(
            provider_id=provider,
            capability_name=capability,
            risk_class="low" if action == "inspect" else "high",
            handler=handler,
        )
        context.declare_provider_contract(
            provider_id=provider,
            steward_plugin_id=PLUGIN_ID,
            contract_id=capability + ".v1",
            contract_digest=CONTRACT_DIGESTS[capability],
        )


def reporter(context):
    def progress(stage, completed_bytes=0, total_bytes=0, model=""):
        # This scoped callback rechecks host authority/cancellation on every
        # stage and download chunk; a revoked callback stops further effects.
        context.emit_activity(
            "ollama.setup.progress",
            {
                "stage": stage,
                "completed_bytes": completed_bytes,
                "total_bytes": total_bytes,
                "model": model,
            },
        )

    return progress


def inspect(request, context):
    require_direct_review(request, context, "inspect")
    return {"schema_version": 1, "plan": inspection.inspect(request.payload, reporter(context))}


@contextlib.contextmanager
def exclusive_install():
    root = Path.home() / ".cache" / "branespace"
    root.mkdir(parents=True, exist_ok=True)
    path = root / "ollama-setup.lock"
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"0")
            os.lseek(descriptor, 0, 0)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def validate_plan(plan):
    system, arch = platforms.host()
    if system == "unsupported" or (system, arch) != (plan["platform"], plan["architecture"]):
        raise SetupUnavailable()
    if plan["install_path"] != str(platforms.destination(system)):
        raise SetupUnavailable()
    for key in ("inference_model", "embedding_model"):
        model_name(plan[key])
    if plan["runtime_state"] not in ("missing", "installed", "ready"):
        raise SetupUnavailable()
    if plan["runtime_state"] == "missing":
        version = plan["release_version"]
        name = platforms.asset_name(system, arch)
        if (
            not re.fullmatch(r"v[0-9][0-9A-Za-z.\-]{0,63}", version)
            or plan["asset_name"] != name
            or plan["asset_url"]
            != f"https://github.com/ollama/ollama/releases/download/{version}/{name}"
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", plan["asset_sha256"])
        ):
            raise SetupUnavailable()
    return system


def setup(request, context):
    require_direct_review(request, context, "setup")
    if set(request.payload) != {"plan"}:
        raise SetupUnavailable()
    plan = request.payload["plan"]
    system = validate_plan(plan)
    progress = reporter(context)
    with exclusive_install():
        progress("verifying")
        version = inspection.runtime_status()
        runtime = platforms.existing_runtime(system)
        native_started = False
        if not version:
            if plan["runtime_state"] == "ready":
                raise SetupUnavailable()  # State changed since review; never broaden effects.
            if plan["runtime_state"] == "installed":
                if runtime != plan["runtime_path"]:
                    raise SetupUnavailable()
            else:
                if runtime:
                    raise SetupUnavailable()  # An installation appeared after review.
                size = plan["asset_bytes"] + sum(
                    max(0, plan[key]) for key in ("inference_bytes", "embedding_bytes")
                )
                if shutil.disk_usage(Path.home()).free < size:
                    raise SetupUnavailable()
                with tempfile.TemporaryDirectory(prefix="branespace-ollama-download-") as temporary:
                    archive = Path(temporary) / plan["asset_name"]
                    download(plan, archive, progress)
                    runtime = platforms.install(plan, archive, progress)
                    # The official Windows installer launches the app itself.
                    # Wait for that daemon; never race it with a second server.
                    native_started = system == "windows"
            if not inspection.runtime_status() and not native_started:
                platforms.start(plan, runtime, progress)
            deadline = time.monotonic() + 60
            while not inspection.runtime_status():
                progress("starting")
                if time.monotonic() >= deadline:
                    raise SetupUnavailable()
                time.sleep(0.5)
        for key, capability in (
            ("inference_model", "completion"),
            ("embedding_model", "embedding"),
        ):
            progress("verifying", model=plan[key])
            if not inspection.has_model(plan[key], capability):
                pull(plan[key], progress)
            if not inspection.has_model(plan[key], capability):
                raise SetupUnavailable()
        progress("verifying")
        if not inspection.runtime_status():
            raise SetupUnavailable()
    return {
        "schema_version": 1,
        "state": "ready",
        "inference_model": plan["inference_model"],
        "embedding_model": plan["embedding_model"],
    }


def require_direct_review(request, context, action):
    binding = getattr(context, "operation_binding_context", None)
    if (
        getattr(request, "command_name", None) != "onboarding.ollama." + action
        or getattr(request, "caller_plugin_id", None) != "local.node.operator"
        or getattr(request, "command_origin", None) not in ("local.http", "local.cli")
        or not isinstance(binding, Mapping)
        or set(binding) != {"schema_id", "operation_id", "action", "authority_scope_digest"}
        or binding["schema_id"] != "onboarding.ollama.setup.authority.v1"
        or binding["operation_id"] != getattr(request, "invocation_id", None)
        or binding["action"] != action
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", binding["authority_scope_digest"])
    ):
        raise SetupUnavailable()
