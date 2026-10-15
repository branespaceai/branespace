"""Small synthetic asset manifest; deliberately not a release qualification fixture."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path

RUNTIME_ROOT = Path(__file__).resolve().parents[4] / "shell" / "runtime"


def runtime(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, RUNTIME_ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def write_fixture(root: Path) -> dict:
    runtime("_web_shell_windows")
    contract = runtime("_web_shell_artifact")
    payloads = {
        "index.html": b"<!doctype html><p>asset fixture</p>",
        "assets/app.js": b"'fixture';",
    }
    for name, content in payloads.items():
        path = root / "dist" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    assets = tuple(
        contract.FileRecord(name, len(body), "sha256:" + hashlib.sha256(body).hexdigest())
        for name, body in sorted(payloads.items())
    )
    digest = "sha256:" + "1" * 64
    server = tuple(contract.FileRecord(name, 1, digest) for name in contract.SERVER_SOURCE_PATHS)
    manifest = {
        "schema_id": contract.SCHEMA_ID,
        "schema_version": contract.SCHEMA_VERSION,
        "artifact": {"version": "fixture"},
        "source": {"commit": "1" * 40},
        "build": {
            "command": ["fixture"],
            "package_json_path": "provenance/package.json",
            "package_json_sha256": digest,
            "package_lock_path": "provenance/package-lock.json",
            "package_lock_sha256": digest,
            "qualified_build_receipt": None,
            "dependency_sbom": {
                "format": "spdx-json-2.3",
                "path": "provenance/dependencies.spdx.json",
                "sha256": digest,
            },
            "node": {
                "implementation": "node",
                "version": "fixture",
                "platform": "fixture",
                "architecture": "fixture",
            },
            "npm": {"implementation": "npm", "version": "fixture"},
        },
        "assets": {
            "files": [record.as_manifest_value() for record in assets],
            "file_count": len(assets),
            "total_bytes": sum(record.size for record in assets),
            "tree_sha256": contract.record_tree_sha256(assets),
        },
        "server": {
            "path": "server.py",
            "files": [record.as_manifest_value() for record in server],
            "source_sha256": digest,
            "tree_sha256": contract.record_tree_sha256(server),
            "runtime": {
                "implementation": "cpython",
                "version": "fixture",
                "platform": "fixture",
                "architecture": "fixture",
            },
        },
        "integration_contract": {
            "bundle_path": contract.INTEGRATION_CONTRACT_BUNDLE_PATH,
            "id": contract.INTEGRATION_CONTRACT_ID,
            "version": 2,
            "sha256": digest,
        },
        "support": {
            "operating_systems": [
                {"name": "fixture", "version": "fixture", "architecture": "fixture"}
            ],
            "browsers": [
                {
                    "name": "safari",
                    "version": "fixture",
                    "build": "fixture",
                    "bundle_identifier": "fixture",
                    "safaridriver_version": "fixture",
                    **dict.fromkeys(
                        (
                            "safari_executable_sha256",
                            "safari_info_plist_sha256",
                            "safaridriver_binary_sha256",
                            "safaridriver_version_output_sha256",
                        ),
                        digest,
                    ),
                }
            ],
        },
        "legal": dict.fromkeys(
            (
                "dependency_bundle_manifest",
                "license",
                "copyright",
                "licensing",
                "notice",
                "third_party_notices",
                "license_texts",
            )
        ),
    }
    content = contract.canonical_json_bytes(manifest)
    contract.load_manifest_bytes(content)
    (root / "manifest.json").write_bytes(content)
    return manifest
