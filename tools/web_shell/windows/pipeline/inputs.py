"""Acquire exact public build inputs; no dependency resolution or credential use."""

from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.chocolatey import verifier
from tools.web_shell.windows.preparation import tree

HERE = Path(__file__).resolve().parent
NUGET_INPUT = "nuget.commandline.nupkg"


def build_selection(installation_owner: str, revision: int, architecture: str = "x86_64") -> dict:
    if (
        type(installation_owner) is not str
        or installation_owner not in {"direct", "chocolatey"}
        or architecture not in {"x86_64", "arm64"}
        or (architecture == "arm64" and installation_owner != "direct")
        or type(revision) is not int
        or not 1 <= revision <= 9999
    ):
        raise ReleaseValidationError("An explicit Windows owner and package revision are required")
    selected = {"installation_owner": installation_owner, "revision": revision}
    if architecture == "arm64":
        selected["architecture"] = architecture
    return selected


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def public_url(value: str) -> None:
    if value == verifier.PACKAGE_URL:
        return
    url = urllib.parse.urlsplit(value)
    if (
        url.scheme != "https"
        or url.netloc not in {"files.pythonhosted.org", "www.python.org"}
        or not url.path.startswith(("/packages/", "/ftp/python/"))
        or url.query
        or url.fragment
    ):
        raise ReleaseValidationError("Build input is not a selected public dependency download")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ReleaseValidationError("Pinned build downloads cannot redirect")


def download(url: str, expected: str, destination: Path) -> None:
    public_url(url)
    if re.fullmatch(r"[0-9a-f]{64}", expected) is None:
        raise ReleaseValidationError("Build input SHA-256 is invalid")
    # Refuse an existing output before contacting the network. A failed download
    # remains available for inspection and is never automatically resumed/retried.
    with destination.open("xb") as sink:
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(url, timeout=30) as response:
            total = 0
            while raw := response.read(1024 * 1024):
                total += len(raw)
                if total > tree.MAX_FILE_BYTES:
                    raise ReleaseValidationError("Build input exceeds its file bound")
                sink.write(raw)
    if digest(destination) != expected:
        raise ReleaseValidationError("Downloaded build input differs from its selected hash")
    destination.chmod(0o600)


def native_selection(repository: Path, architecture: str = "x86_64") -> dict:
    build_selection("direct", 1, architecture)
    name = "native-inputs-arm64.json" if architecture == "arm64" else "native-inputs.json"
    path = HERE / name
    if not path.is_file():
        raise ReleaseValidationError(
            "No signed native input has been selected for this architecture"
        )
    selection = json.loads(path.read_bytes())
    if architecture == "arm64" and (
        selection.get("architecture") != "arm64"
        or not {"arm64/native_sources.py", "arm64/native.patch"}
        <= selection["sources_lf_sha256"].keys()
    ):
        raise ReleaseValidationError(
            "The signed ARM64 input does not bind its native compiler sources"
        )
    for name, expected in selection["sources_lf_sha256"].items():
        tree.tree_paths({name: b""})
        raw = (repository / "tools/web_shell/windows" / name).read_bytes()
        if hashlib.sha256(tree.native_source_bytes(name, raw)).hexdigest() != expected:
            raise ReleaseValidationError(
                "Native source changed; select a newly signed native build before preparation"
            )
    return selection


def native_images(
    repository: Path, artifact: Path, architecture: str = "x86_64"
) -> dict[str, bytes]:
    selection = native_selection(repository, architecture)
    root = artifact / "branespace-application-signing/signed-native"
    observed = json.loads((root / "native-inputs.json").read_bytes())
    if set(observed) != {
        "schema",
        "qualified",
        "publication_eligible",
        "source_revision",
        "signer_sha256",
        "entries",
    } | ({"architecture"} if architecture == "arm64" else set()) or any(
        observed[k] != selection[k] for k in observed
    ):
        raise ReleaseValidationError("Signed native artifact differs from its selected record")
    result = {}
    for name, claim in selection["entries"].items():
        raw = (root / name).read_bytes()
        if len(raw) != claim["bytes"] or hashlib.sha256(raw).hexdigest() != claim["sha256"]:
            raise ReleaseValidationError("Signed native image differs from its selected bytes")
        result[name] = raw
    return result
