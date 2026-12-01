"""Verify the frozen public HTTP handler on two valid, single-presentation renewals."""

import hashlib
import tempfile
from pathlib import Path

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.process import run_captured_process_result
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.legal.web_shell_legal_support import capture_regular_file
from tools.web_shell.runtime_harness.runtime_setup import closed_environment

_REPOSITORY = Path(__file__).resolve().parents[3]
_SOURCE = Path("tests/support/http")
_WORKER = "installed_renewal.py"
_FIXTURES = (_WORKER, "selected_shell.py")
_INPUTS = (
    "compatibility_record",
    "compatibility_lock",
    "shell_archive",
    "core_wheel",
    "integration_contract",
)


def _digest(contents):
    return "sha256:" + hashlib.sha256(contents).hexdigest()


def require_installed_binding_denials(context: AcceptanceContext) -> dict[str, object]:
    if context.installed_python is None:
        raise WebShellAcceptanceError("installed browser-binding interpreter is unavailable")
    try:
        verify_exact_pinned_worktree(
            _REPOSITORY, context.spec.runtime_pin, "browser-binding worker"
        )
        with tempfile.TemporaryDirectory(prefix="brane-binding-") as directory:
            root = Path(directory).resolve()
            sources = {}
            for name in _FIXTURES:
                body = capture_regular_file(
                    _REPOSITORY / _SOURCE / name, role=name, maximum=64 * 1024
                )
                selected = root / name
                selected.write_bytes(body)
                selected.chmod(0o400)
                sources[name] = _digest(body)
            inputs = {key + "_sha256": context.captures[key].sha256 for key in _INPUTS}
            result = run_captured_process_result(
                (
                    str(context.installed_python),
                    "-I",
                    "-B",
                    str(root / _WORKER),
                    *(str(context.captures[key].path) for key in _INPUTS),
                    inputs["compatibility_record_sha256"],
                ),
                cwd=root,
                environment=closed_environment(root, development_registry_url=None),
                timeout_seconds=90,
                maximum_stdout_bytes=4096,
                maximum_stderr_bytes=2048,
                child_umask=0o077,
                label="installed browser-binding HTTP check",
            )
            if result.returncode or result.stderr:
                raise WebShellAcceptanceError("installed browser-binding HTTP check failed")
            return validated_receipt(result.stdout, inputs, context.spec.runtime_pin, sources)
    except (OSError, ValueError, ReleaseValidationError) as exc:
        raise WebShellAcceptanceError("installed browser-binding HTTP check unavailable") from exc


def validated_receipt(raw, inputs, commit, sources):
    """Compare original worker bytes, including every public field and its exact JSON type."""
    expected = {
        "schema": "branespace.installed_browser_renewal_check.v1",
        "source_commit": commit,
        "fixture_sha256": sources,
        **inputs,
        "ordinary_registration_count": 1,
        "valid_unique_renewal_signatures": 2,
        "renewal_requests_received": 2,
        "server_signature_checks": 1,
        "consumed_fresh_challenges": 2,
        "new_authority_grants": 0,
        "cold_sqlite_binding_inventory_unchanged": True,
        "owned_threads_settled": 2,
        "owned_listeners_closed": 2,
        "wire_responses": [
            {
                "status": 401,
                "code": "proof_invalid",
                "no_store": True,
                "exact_error_envelope": True,
            },
            {
                "status": 409,
                "code": "challenge_consumed",
                "no_store": True,
                "exact_error_envelope": True,
            },
        ],
    }
    if type(raw) is not bytes or raw != canonical_json_bytes(expected) + b"\n":
        raise WebShellAcceptanceError(
            "installed browser-binding HTTP receipt differs from its selection"
        )
    return {
        "installed_endpoint_receipt_sha256": _digest(raw),
        "installed_verifier_denial_http_status": 401,
        "installed_preconsumed_http_status": 409,
        "installed_new_authority_grants": 0,
        "installed_cold_binding_unchanged": True,
    }
