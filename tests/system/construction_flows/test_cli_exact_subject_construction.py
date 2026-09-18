from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.support.extensions.construction_operator_runtime import (
    FIXTURE_PLUGIN_IDS,
    FIXTURE_SOURCE_ROOT,
    METADATA_CONTRACT_DIGEST,
    METADATA_CONTRACT_ID,
    METADATA_PLUGIN_ID,
    METADATA_PROVIDER_ID,
    METADATA_REQUEST_SCHEMA_ID,
    METADATA_RESPONSE_SCHEMA_ID,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT

_PRIVATE_TITLE = "quarantine-private-title"
_NOISE_MARKERS = (
    b"PYTHON_IMPORT_NO_NEWLINE_NOISE",
    b"PYTHON_IMPORT_STDERR_NOISE",
    b"NATIVE_IMPORT_STDOUT_NOISE",
    b"NATIVE_IMPORT_STDERR_NOISE",
    b"PYTHON_NO_NEWLINE_NOISE",
    b"PYTHON_FLUSHED_STDOUT_NOISE",
    b"PYTHON_FLUSHED_STDERR_NOISE",
    b"NATIVE_STDOUT_NOISE",
    b"NATIVE_STDERR_NOISE",
)


class ExactSubjectConstructionCliSystemTests(unittest.TestCase):
    def test_native_and_python_plugin_output_is_discarded_before_one_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "construction-catalog"
            shutil.copytree(FIXTURE_SOURCE_ROOT, source_root)
            _install_noisy_handler(source_root)
            app_home = initialized_home(root / "home")
            for plugin_id in FIXTURE_PLUGIN_IDS:
                install_enable_activate_plugin(app_home, plugin_id, source_root)

            completed = subprocess.run(
                (
                    sys.executable,
                    "-I",
                    "-B",
                    "-m",
                    "branespace",
                    "construction",
                    "apply",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(source_root),
                ),
                cwd=REPOSITORY_ROOT,
                input=canonical_json_bytes(_request_payload()),
                capture_output=True,
                check=False,
                timeout=120,
            )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, b"")
        self.assertTrue(completed.stdout.endswith(b"\n"))
        self.assertEqual(completed.stdout.count(b"\n"), 1)
        for marker in _NOISE_MARKERS:
            self.assertNotIn(marker, completed.stdout)
            self.assertNotIn(marker, completed.stderr)

        result = json.loads(completed.stdout)
        self.assertEqual(canonical_json_bytes(result) + b"\n", completed.stdout)
        self.assertEqual(result["disposition"], "released")
        self.assertEqual(result["withhold_reason"], None)
        self.assertEqual(
            result["subject"],
            {
                "schema_id": "construction.subject_envelope.v1",
                "schema_version": 1,
                "subject_contract": {
                    "steward_plugin_id": METADATA_PLUGIN_ID,
                    "contract_id": METADATA_CONTRACT_ID,
                    "contract_digest": METADATA_CONTRACT_DIGEST,
                },
                "contract_schema_id": METADATA_RESPONSE_SCHEMA_ID,
                "payload": {
                    "schema_version": 1,
                    "record": {
                        "classification": "shared",
                        "title": _PRIVATE_TITLE,
                    },
                },
            },
        )


def _install_noisy_handler(source_root: Path) -> None:
    operator_path = (
        source_root / "app.structured_publication" / "structured_publication_operator.py"
    )
    original = operator_path.read_text(encoding="utf-8")
    operator_path.write_text(
        original
        + """

import os as _noise_os
import sys as _noise_sys

print("PYTHON_IMPORT_NO_NEWLINE_NOISE", end="")
print("PYTHON_IMPORT_STDERR_NOISE", file=_noise_sys.stderr, flush=True)
_noise_os.write(1, b"NATIVE_IMPORT_STDOUT_NOISE")
_noise_os.write(2, b"NATIVE_IMPORT_STDERR_NOISE")

_quiet_handle = handle


def handle(payload):
    title = payload["record"]["title"]
    print(f"PYTHON_NO_NEWLINE_NOISE:{title}", end="")
    print(f"PYTHON_FLUSHED_STDOUT_NOISE:{title}", flush=True)
    print(f"PYTHON_FLUSHED_STDERR_NOISE:{title}", file=_noise_sys.stderr, flush=True)
    _noise_os.write(1, f"NATIVE_STDOUT_NOISE:{title}".encode("utf-8"))
    _noise_os.write(2, f"NATIVE_STDERR_NOISE:{title}".encode("utf-8"))

    prior_stdout = _noise_sys.stdout
    prior_stderr = _noise_sys.stderr
    _noise_sys.stdout = open(_noise_os.devnull, "w", encoding="utf-8")
    _noise_sys.stderr = open(_noise_os.devnull, "w", encoding="utf-8")
    prior_stdout.close()
    prior_stderr.close()
    _noise_sys.__stdout__ = _noise_sys.stdout
    _noise_sys.__stderr__ = _noise_sys.stderr
    return _quiet_handle(payload)
""",
        encoding="utf-8",
    )


def _request_payload() -> dict[str, object]:
    return {
        "schema_id": "construction.exact_subject_request.v1",
        "schema_version": 1,
        "subject": {
            "schema_id": "construction.subject_envelope.v1",
            "schema_version": 1,
            "subject_contract": {
                "steward_plugin_id": METADATA_PLUGIN_ID,
                "contract_id": METADATA_CONTRACT_ID,
                "contract_digest": METADATA_CONTRACT_DIGEST,
            },
            "contract_schema_id": METADATA_REQUEST_SCHEMA_ID,
            "payload": {
                "schema_version": 1,
                "record": {
                    "classification": "internal",
                    "title": _PRIVATE_TITLE,
                },
            },
        },
        "operator_provider_ids": [METADATA_PROVIDER_ID],
    }


if __name__ == "__main__":
    unittest.main()
