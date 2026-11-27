"""Same-user native Open may hand one browser an exact plugin recovery operation."""

import hashlib
import hmac
import re
import secrets
import time

from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    locked,
    read_json,
    write_bytes,
)

from .preparation_recovery import load_preparation

_FILE = "plugin-record-preparation-open.json"
_LOCK = "plugin-record-preparation-open.lock"
_SCHEMA = "branespace.native_preparation_open.v1"
_LIFETIME_SECONDS = 120
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def _digest(text):
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _subject(retained):
    return hashlib.sha256(
        json_bytes({"intent": retained.intent.to_payload(), "origin": retained.shell_origin})
    ).hexdigest()


def _grant(path, subject):
    try:
        grant = read_json(path)
    except FileNotFoundError:
        return None
    except DesktopServiceError as error:
        if str(error) == "invalid_service_file":
            # A fresh native Open can replace a malformed invitation. The
            # separately verified preparation still owns the exact decision.
            return None
        raise
    keys = {"schema", "subject", "issued_at", "revision", "claim_digest", "monitor_digest"}
    if (
        set(grant) != keys
        or grant["schema"] != _SCHEMA
        or grant["subject"] != subject
        or type(grant["issued_at"]) is not int
        or type(grant["revision"]) is not int
        or grant["revision"] < 1
        or any(
            value is not None
            and (type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None)
            for value in (grant["claim_digest"], grant["monitor_digest"])
        )
    ):
        return None
    return grant


def native_preparation_launch(home, *, shell_origin):
    """Issue only through explicit native Open on a retained, offline preparation."""
    retained = load_preparation(home)
    if retained is None or retained.runtime_ready or retained.phase == "completed":
        return None
    if retained.shell_origin != shell_origin:
        return None
    location = home / "runs"
    path = location / _FILE
    with locked(location / _LOCK):
        if load_preparation(home) != retained:
            return None
        subject = _subject(retained)
        previous = _grant(path, subject)
        claim = secrets.token_urlsafe(32)
        grant = {
            "schema": _SCHEMA,
            "subject": subject,
            "issued_at": int(time.time()),
            "revision": retained.revision,
            "claim_digest": _digest(claim),
            "monitor_digest": previous["monitor_digest"] if previous else None,
        }
        write_bytes(path, json_bytes(grant), replace=True)
    return f"{shell_origin}/plugin-update-recovery#branespace_update_recovery={claim}"


def exchange_native_preparation_claim(
    home, *, shell_origin, token, expected_intent=None, settled_only=False
):
    """Consume one current native invitation. Its result cannot authorize ordinary Core work."""
    if type(token) is not str or _TOKEN.fullmatch(token) is None:
        return None
    location = home / "runs"
    path = location / _FILE
    retained = load_preparation(home)
    if (
        retained is None
        or retained.shell_origin != shell_origin
        or (expected_intent is not None and retained.intent != expected_intent)
        or (settled_only and not (retained.runtime_ready or retained.phase == "completed"))
        or not path.exists()
    ):
        return None
    try:
        with locked(location / _LOCK):
            grant = _grant(path, _subject(retained))
            if (
                grant is None
                or grant["claim_digest"] is None
                or not hmac.compare_digest(_digest(token), grant["claim_digest"])
                or not 0 <= int(time.time()) - grant["issued_at"] < _LIFETIME_SECONDS
                or retained.revision < grant["revision"]
                or (
                    retained.revision != grant["revision"]
                    and not (retained.runtime_ready or retained.phase == "completed")
                )
                or load_preparation(home) != retained
            ):
                return None
            monitor = secrets.token_urlsafe(32)
            write_bytes(
                path,
                json_bytes({**grant, "claim_digest": None, "monitor_digest": _digest(monitor)}),
                replace=True,
            )
    except DesktopServiceError as error:
        if str(error) == "service_busy":
            return None
        raise
    return {
        "request_id": retained.intent.request_id,
        "plugin_id": retained.intent.plugin_id,
        "version": retained.intent.version,
        "monitor_token": monitor,
    }


def read_preparation_status(home, *, token, shell_origin):
    """Read the exact operation bound to this credential and original Shell Origin."""
    if type(token) is not str or _TOKEN.fullmatch(token) is None:
        return None
    retained = load_preparation(home)
    if retained is None or shell_origin != retained.shell_origin:
        return None
    candidate = _digest(token)
    if hmac.compare_digest(candidate, retained.intent.monitor_token_digest):
        return retained
    grant = _grant(home / "runs" / _FILE, _subject(retained))
    if (
        grant
        and grant["monitor_digest"]
        and hmac.compare_digest(candidate, grant["monitor_digest"])
    ):
        return retained
    return None
