"""Closed setup destinations, bounded reads and cancellation between chunks."""

import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

RELEASE_API = "https://api.github.com/repos/ollama/ollama/releases/latest"
LOOPBACK = "http://127.0.0.1:11434"
RELEASE_URL = re.compile(
    r"https://github\.com/ollama/ollama/releases/download/v[0-9][0-9A-Za-z.\-]*/[A-Za-z0-9.\-]+"
)
MODEL_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}:[a-z0-9][a-z0-9._-]{0,63}")


class SetupUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Ollama setup could not confirm completion.")


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = urllib.parse.urlsplit(newurl)
        # Only the fixed GitHub release-asset handoff may redirect. API and
        # loopback redirects never forward a setup request elsewhere.
        if not (
            RELEASE_URL.fullmatch(req.full_url)
            and new.scheme == "https"
            and new.hostname == "release-assets.githubusercontent.com"
            and new.port in (None, 443)
            and not new.username
            and not new.password
        ):
            fp.close()
            raise SetupUnavailable()
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def allowed(url):
    return (
        url == RELEASE_API
        or RELEASE_URL.fullmatch(url)
        or re.fullmatch(
            r"https://registry\.ollama\.ai/v2/library/[a-z0-9_-]+/manifests/[a-z0-9._-]+", url
        )
        or url
        in {LOOPBACK + path for path in ("/api/version", "/api/tags", "/api/show", "/api/pull")}
    )


def open_request(url, payload=None):
    if not allowed(url):
        raise SetupUnavailable()
    headers = {"User-Agent": "Branespace-Ollama-Setup", "Accept": "application/json"}
    body = None if payload is None else json.dumps(payload, allow_nan=False).encode()
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers)
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), Redirects()).open(
        request, timeout=10
    )


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise SetupUnavailable()
        value[key] = item
    return value


def decode(raw):
    def invalid_constant(value):
        raise SetupUnavailable()

    value = json.loads(raw, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    if not isinstance(value, dict):
        raise SetupUnavailable()
    return value


def read_json(url, payload=None):
    raw = bytearray()
    deadline = time.monotonic() + 20
    with open_request(url, payload) as response:
        while True:
            chunk = response.read1(65_536)
            if not chunk:
                break
            raw.extend(chunk)
            if len(raw) > 4_194_304 or time.monotonic() >= deadline:
                raise SetupUnavailable()
    return decode(bytes(raw))


def download(plan, target, progress):
    total = plan["asset_bytes"]
    if type(total) is not int or not 1 <= total <= 8 * 1024**3:
        raise SetupUnavailable()
    digest, completed, deadline = hashlib.sha256(), 0, time.monotonic() + 3600
    progress("downloading", 0, total)
    with open_request(plan["asset_url"]) as response, target.open("xb") as stream:
        while True:
            if time.monotonic() >= deadline:
                raise SetupUnavailable()
            chunk = response.read1(1_048_576)
            if not chunk:
                break
            completed += len(chunk)
            if completed > total:
                raise SetupUnavailable()
            progress("downloading", completed, total)
            digest.update(chunk)
            stream.write(chunk)
    if completed != total or "sha256:" + digest.hexdigest() != plan["asset_sha256"]:
        raise SetupUnavailable()


def model_name(value):
    if type(value) is not str or not MODEL_NAME.fullmatch(value) or "cloud" in value.split(":")[1]:
        raise SetupUnavailable()
    return value


def model_size(name):
    model, tag = model_name(name).split(":")
    data = read_json(f"https://registry.ollama.ai/v2/library/{model}/manifests/{tag}")
    parts = [data["config"], *data["layers"]]
    if len(parts) > 1024 or any(
        type(part.get("size")) is not int or part["size"] < 0 for part in parts
    ):
        raise SetupUnavailable()
    return sum(part["size"] for part in parts)


def pull(name, progress):
    model_name(name)
    deadline = time.monotonic() + 7200
    progress("pulling", 0, 0, name)
    pending = bytearray()
    records = 0
    done, total = 0, 0
    with open_request(LOOPBACK + "/api/pull", {"model": name, "stream": True}) as response:
        while True:
            if time.monotonic() >= deadline:
                raise SetupUnavailable()
            chunk = response.read1(65_536)
            if not chunk:
                raise SetupUnavailable()
            pending.extend(chunk)
            while b"\n" in pending:
                raw, _, remaining = pending.partition(b"\n")
                pending = bytearray(remaining)
                records += 1
                if len(raw) > 65_536 or records > 1_000_000:
                    raise SetupUnavailable()
                event = decode(bytes(raw))
                if "error" in event:
                    raise SetupUnavailable()
                done, total = event.get("completed", 0), event.get("total", 0)
                if any(type(x) is not int or not 0 <= x <= 2**53 - 1 for x in (done, total)):
                    raise SetupUnavailable()
                progress("pulling", done, total, name)
                if event.get("status") == "success":
                    return
            if len(pending) > 65_536:
                raise SetupUnavailable()
            progress("pulling", done, total, name)
