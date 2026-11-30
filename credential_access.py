"""Access-only SSL.com CodeSignTool diagnostic for the restricted hosted runner."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path

TOOL_URL = "https://github.com/SSLcom/CodeSignTool/releases/download/v1.3.2/CodeSignTool-v1.3.2.zip"
TOOL_BYTES = 31_515_855
TOOL_SHA256 = "f14b1e1ef14bfa1fd00279c363aab0debbf5dcfba0e4bcdce5d22bb771de0e3a"
JAR = "jar/code_sign_tool-1.3.2.jar"
PROPERTIES = "conf/code_sign_tool.properties"
SECRET_NAMES = (
    "ESIGNER_USERNAME",
    "ESIGNER_PASSWORD",
    "ESIGNER_CREDENTIAL_ID",
    "ESIGNER_TOTP_SECRET",
)
OAUTH_CODES = (
    "invalid_grant",
    "invalid_client",
    "unauthorized_client",
    "invalid_scope",
    "access_denied",
    "invalid_request",
    "unsupported_grant_type",
    "server_error",
    "temporarily_unavailable",
)


def summarize_response(returncode: int, output: str) -> dict[str, object]:
    """Expose closed facts only, including vendors that report errors with exit zero."""
    codes = [
        code
        for code in OAUTH_CODES
        if re.search(r"(?<![a-z0-9_])" + code + r"(?![a-z0-9_])", output, re.I)
    ]
    if "provided authorization grant is invalid" in output.lower() and "invalid_grant" not in codes:
        codes.append("invalid_grant")
    error = bool(codes) or bool(re.search(r"\b(error|exception|failed)\b", output, re.I))
    details = all(
        re.search(r"(?m)^- " + label + r": \S", output)
        for label in ("Subject DN", "Certificate Expiry", "Issuer DN")
    )
    return {
        "vendor_exit_code": returncode,
        "oauth_error_codes": codes,
        "reported_error": error,
        "certificate_details_returned": bool(details),
        "passed": returncode == 0 and bool(details) and not error,
    }


def inspect_credential(
    java: Path,
    tool: Path,
    username: str,
    password: str,
    credential_id: str,
) -> dict[str, object]:
    environment = dict(os.environ)
    for name in SECRET_NAMES:
        environment.pop(name, None)
    environment["CODE_SIGN_TOOL_PATH"] = str(tool)
    try:
        result = subprocess.run(
            [
                str(java),
                "-jar",
                str(tool / JAR),
                "credential_info",
                "-username=" + username,
                "-password=" + password,
                "-credential_id=" + credential_id,
            ],
            cwd=tool,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"passed": False, "timed_out": True}
    except OSError:
        return {"passed": False, "tool_start_failed": True}
    output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    return summarize_response(result.returncode, output)


def prepare_tool(work: Path) -> Path:
    archive = work / "vendor.zip"
    digest = hashlib.sha256()
    count = 0
    with urllib.request.urlopen(TOOL_URL, timeout=30) as response, archive.open("xb") as sink:
        while chunk := response.read(1024 * 1024):
            count += len(chunk)
            if count > TOOL_BYTES:
                raise ValueError("Vendor archive size differs")
            digest.update(chunk)
            sink.write(chunk)
    if count != TOOL_BYTES or digest.hexdigest() != TOOL_SHA256:
        raise ValueError("Vendor archive identity differs")
    tool = work / "vendor"
    tool.mkdir()
    with zipfile.ZipFile(archive) as source:
        for name in (JAR, PROPERTIES):
            destination = tool / name
            destination.parent.mkdir()
            with destination.open("xb") as sink:
                sink.write(source.read(name))
    properties = (tool / PROPERTIES).read_text(encoding="utf-8")
    if not all(
        line in properties.splitlines()
        for line in (
            "OAUTH2_ENDPOINT=https://login.ssl.com/oauth2/token",
            "CSC_API_ENDPOINT=https://cs.ssl.com",
        )
    ):
        raise ValueError("Vendor production endpoints differ")
    return tool


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    required_environment = {
        "GITHUB_ACTIONS": "true",
        "RUNNER_ENVIRONMENT": "github-hosted",
        "GITHUB_REPOSITORY": "branespaceai/branespace",
        "GITHUB_REPOSITORY_ID": "1416971183",
        "GITHUB_ACTOR_ID": "288442531",
        "GITHUB_TRIGGERING_ACTOR": "ivansivak86",
        "GITHUB_REF_TYPE": "tag",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_REF": "refs/tags/internal-windows-signer-info-20261130-8227eab72a90",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "OS": "Windows_NT",
    }
    if any(os.environ.get(k) != v for k, v in required_environment.items()):
        raise SystemExit("Use the restricted hosted access-only diagnostic")
    if not args.output.is_absolute() or args.output.exists():
        raise SystemExit("Select a fresh absolute diagnostic directory")
    args.output.mkdir()
    report: dict[str, object] = {
        "qualified": False,
        "access_inspection_only": True,
        "passed": False,
        "signatures_requested": 0,
        "release_published": False,
        "tool": "CodeSignTool-1.3.2",
        "stage": "inputs",
    }
    credentials = [os.environ.pop(name, "") for name in SECRET_NAMES[:3]]
    os.environ.pop("ESIGNER_TOTP_SECRET", None)
    try:
        if not all(credentials):
            raise ValueError("Credential inputs are incomplete")
        java_home = os.environ.get("JAVA_HOME_17_X64", "")
        java = Path(java_home) / "bin" / "java.exe"
        if not java_home or not java.is_file():
            raise ValueError("Hosted Java 17 runtime is unavailable")
        report["stage"] = "prepare-vendor-client"
        tool = prepare_tool(args.output)
        report["vendor_archive_sha256"] = TOOL_SHA256
        report["credential_id_supplied"] = True
        report["stage"] = "inspect-explicit-credential"
        report.update(inspect_credential(java, tool, *credentials))
        if report["passed"]:
            report["stage"] = "certificate-info-received"
    except Exception:
        # Exceptions and vendor diagnostics may include arguments or account data.
        report["passed"] = False
    finally:
        credentials.clear()
        for name in SECRET_NAMES:
            os.environ.pop(name, None)
        for name in ("vendor", "vendor.zip"):
            target = args.output / name
            try:
                if target.is_dir():
                    shutil.rmtree(target)
                elif target.exists():
                    target.unlink()
            except OSError:
                report["cleanup_failed"] = True
                report["passed"] = False
        encoded = json.dumps(report, indent=2) + "\n"
        (args.output / "result.json").write_text(encoded, encoding="utf-8")
        print(encoded, end="")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
