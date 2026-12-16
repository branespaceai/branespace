from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tools.compatibility import provider_snapshot_provenance as provenance
from tools.release_foundation.errors import ReleaseValidationError

_GIT = "/usr/bin/git"


class ProviderSnapshotProvenanceTests(unittest.TestCase):
    def test_verifies_both_closed_provider_snapshot_identities(self) -> None:
        for snapshot in provenance.SNAPSHOT_NAMES:
            with self.subTest(snapshot=snapshot), tempfile.TemporaryDirectory() as temporary:
                scenario = _scenario(Path(temporary).resolve(), snapshot=snapshot)

                coordinates = scenario.verify()

                self.assertEqual(
                    coordinates.public_mapping(),
                    {
                        "source_manifest_sha256": _digest(scenario.manifest_bytes),
                        "activated_manifest_digest": manifest_contract_digest(
                            PluginManifest.from_source_mapping(
                                json.loads(scenario.manifest_bytes.decode("utf-8"))
                            )
                        ),
                        "runtime_artifact_revision": scenario.runtime_artifact_revision,
                    },
                )
                receipt = scenario.receipt()
                self.assertEqual(set(receipt), _TOP_LEVEL_FIELDS)
                self.assertNotIn("core_pin", json.dumps(receipt).casefold())

    def test_cli_emits_only_the_three_canonical_coordinates(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            scenario = _scenario(Path(temporary).resolve())
            stdout = io.StringIO()
            stderr = io.StringIO()

            with (
                patch.object(provenance, "REPOSITORY_ROOT", scenario.runtime_repository),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                result = provenance.main(
                    [
                        "verify",
                        "--runtime-pin",
                        scenario.runtime_pin,
                        "--snapshot",
                        scenario.snapshot,
                        "--provider-repository",
                        str(scenario.provider_repository),
                        "--provider-pin",
                        scenario.provider_pin,
                    ]
                )

            self.assertEqual(result, 0)
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(
                stdout.getvalue(),
                json.dumps(
                    scenario.verify().public_mapping(),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                + "\n",
            )

    def test_rejects_duplicate_and_unknown_sidecar_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            scenario = _scenario(Path(temporary).resolve())
            scenario.sidecar_path.write_bytes(
                b'{"schema_id":"duplicate","schema_id":"duplicate","schema_version":1}'
            )
            scenario.commit_runtime()

            with self.assertRaisesRegex(ReleaseValidationError, "not strict JSON"):
                scenario.verify()

        with tempfile.TemporaryDirectory() as temporary:
            scenario = _scenario(Path(temporary).resolve())
            receipt = scenario.receipt()
            receipt["unexpected"] = True
            scenario.write_receipt(receipt)
            scenario.commit_runtime()

            with self.assertRaisesRegex(ReleaseValidationError, "fields are not closed"):
                scenario.verify()

    def test_rejects_duplicate_keys_in_the_raw_provider_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            scenario = _scenario(Path(temporary).resolve())
            scenario.manifest_path.write_bytes(
                b'{"id":"ai.branespace.provider.openai","id":"ai.branespace.provider.openai"}'
            )
            scenario.provider_pin = _commit(scenario.provider_repository)
            receipt = scenario.receipt()
            receipt["origin"]["commit"] = scenario.provider_pin
            scenario.write_receipt(receipt)
            scenario.commit_runtime()

            with self.assertRaisesRegex(ReleaseValidationError, "provider manifest.*strict JSON"):
                scenario.verify()

    def test_raw_provider_manifest_defines_the_exact_fixture_whitelist(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            scenario = _scenario(Path(temporary).resolve())
            manifest = json.loads(scenario.manifest_bytes.decode("utf-8"))
            manifest["runtime_artifacts"].append("new_runtime.py")
            (scenario.provider_repository / "new_runtime.py").write_text(
                "def register(_context):\n    return None\n",
                encoding="utf-8",
            )
            scenario.manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                encoding="utf-8",
            )
            scenario.provider_pin = _commit(scenario.provider_repository)
            receipt = scenario.receipt()
            receipt["origin"]["commit"] = scenario.provider_pin
            scenario.write_receipt(receipt)
            scenario.commit_runtime()

            with self.assertRaisesRegex(ReleaseValidationError, "raw manifest whitelist"):
                scenario.verify()

    def test_rejects_extra_or_missing_fixture_material(self) -> None:
        cases = ("extra", "missing")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                scenario = _scenario(Path(temporary).resolve())
                if case == "extra":
                    (scenario.fixture_root / "extra.py").write_text(
                        "extra = True\n",
                        encoding="utf-8",
                    )
                else:
                    (scenario.fixture_root / "support.py").unlink()
                scenario.commit_runtime()

                with self.assertRaisesRegex(ReleaseValidationError, "exact manifest whitelist"):
                    scenario.verify()

    def test_rejects_unsafe_or_duplicate_fixture_paths(self) -> None:
        cases = ("unsafe", "duplicate")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                scenario = _scenario(Path(temporary).resolve())
                receipt = scenario.receipt()
                files = receipt["fixture"]["files"]
                if case == "unsafe":
                    files[0]["path"] = "../escape.py"
                else:
                    files[1] = dict(files[0])
                scenario.write_receipt(receipt)
                scenario.commit_runtime()

                with self.assertRaises(ReleaseValidationError):
                    scenario.verify()

    def test_rejects_exact_byte_mode_size_and_digest_drift(self) -> None:
        mutations = ("bytes", "mode", "size", "digest", "provider_bytes")
        for mutation in mutations:
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temporary:
                scenario = _scenario(Path(temporary).resolve())
                if mutation == "bytes":
                    (scenario.fixture_root / "support.py").write_text(
                        "VALUE = 'drift'\n",
                        encoding="utf-8",
                    )
                elif mutation == "mode":
                    (scenario.fixture_root / "provider_runtime.py").chmod(0o644)
                elif mutation in {"size", "digest"}:
                    receipt = scenario.receipt()
                    item = next(
                        value
                        for value in receipt["fixture"]["files"]
                        if value["path"] == "support.py"
                    )
                    if mutation == "size":
                        item["size_bytes"] += 1
                    else:
                        item["sha256"] = "sha256:" + "0" * 64
                    scenario.write_receipt(receipt)
                else:
                    (scenario.provider_repository / "support.py").write_text(
                        "VALUE = 'new pinned provider bytes'\n",
                        encoding="utf-8",
                    )
                    scenario.provider_pin = _commit(scenario.provider_repository)
                    receipt = scenario.receipt()
                    receipt["origin"]["commit"] = scenario.provider_pin
                    scenario.write_receipt(receipt)
                scenario.commit_runtime()

                with self.assertRaisesRegex(ReleaseValidationError, "bytes, mode, or receipt"):
                    scenario.verify()

    def test_revalidates_worktree_currentness_after_git_object_comparison(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            scenario = _scenario(Path(temporary).resolve())
            real_read = provenance.git_capture.read_pinned_file
            mutated = False

            def mutate_after_manifest(repository, relative):
                nonlocal mutated
                result = real_read(repository, relative)
                if (
                    not mutated
                    and repository.role == "provider_snapshot_origin"
                    and relative.as_posix() == "plugin.json"
                ):
                    mutated = True
                    (scenario.provider_repository / "support.py").write_text(
                        "VALUE = 'late drift'\n",
                        encoding="utf-8",
                    )
                return result

            with (
                patch.object(
                    provenance.git_capture,
                    "read_pinned_file",
                    side_effect=mutate_after_manifest,
                ),
                self.assertRaises(ReleaseValidationError),
            ):
                scenario.verify()
            self.assertTrue(mutated)

    def test_rejects_runtime_artifact_revision_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            scenario = _scenario(Path(temporary).resolve())
            receipt = scenario.receipt()
            receipt["fixture"]["runtime_artifact_revision"] = "sha256:" + "0" * 64
            scenario.write_receipt(receipt)
            scenario.commit_runtime()

            with self.assertRaisesRegex(ReleaseValidationError, "revision drifted"):
                scenario.verify()

    def test_rejects_dirty_or_inexact_runtime_and_provider_pins(self) -> None:
        cases = ("runtime_pin", "provider_pin", "runtime_dirty", "provider_dirty")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                scenario = _scenario(Path(temporary).resolve())
                runtime_pin = scenario.runtime_pin
                provider_pin = scenario.provider_pin
                if case == "runtime_pin":
                    runtime_pin = "0" * 40
                elif case == "provider_pin":
                    provider_pin = "0" * 40
                elif case == "runtime_dirty":
                    (scenario.fixture_root / "support.py").write_text(
                        "VALUE = 'dirty'\n",
                        encoding="utf-8",
                    )
                else:
                    (scenario.provider_repository / "support.py").write_text(
                        "VALUE = 'dirty'\n",
                        encoding="utf-8",
                    )

                with self.assertRaises(ReleaseValidationError):
                    provenance.verify_provider_snapshot_provenance(
                        runtime_repository=scenario.runtime_repository,
                        runtime_pin=runtime_pin,
                        snapshot=scenario.snapshot,
                        provider_repository=scenario.provider_repository,
                        provider_pin=provider_pin,
                    )

    def test_rejects_symlinked_fixture_material_and_relative_repository_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            scenario = _scenario(Path(temporary).resolve())
            target = scenario.fixture_root / "support.py"
            target.unlink()
            target.symlink_to(scenario.provider_repository / "support.py")

            with self.assertRaises(ReleaseValidationError):
                scenario.verify()

        with tempfile.TemporaryDirectory() as temporary:
            scenario = _scenario(Path(temporary).resolve())
            with self.assertRaisesRegex(ReleaseValidationError, "must be absolute"):
                provenance.verify_provider_snapshot_provenance(
                    runtime_repository=scenario.runtime_repository,
                    runtime_pin=scenario.runtime_pin,
                    snapshot=scenario.snapshot,
                    provider_repository=Path("relative-provider"),
                    provider_pin=scenario.provider_pin,
                )


@dataclass(slots=True)
class _Scenario:
    snapshot: str
    plugin_id: str
    runtime_repository: Path
    provider_repository: Path
    runtime_pin: str
    provider_pin: str
    manifest_bytes: bytes
    runtime_artifact_revision: str

    @property
    def sidecar_path(self) -> Path:
        return (
            self.runtime_repository / provenance.PROVENANCE_RELATIVE_ROOT / f"{self.snapshot}.json"
        )

    @property
    def fixture_root(self) -> Path:
        return self.runtime_repository / provenance.fixture_root_for_snapshot(self.snapshot)

    @property
    def manifest_path(self) -> Path:
        return self.provider_repository / "plugin.json"

    def receipt(self) -> dict[str, object]:
        return json.loads(self.sidecar_path.read_text(encoding="utf-8"))

    def write_receipt(self, value: dict[str, object]) -> None:
        self.sidecar_path.write_text(
            json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            encoding="utf-8",
        )

    def commit_runtime(self) -> None:
        self.runtime_pin = _commit(self.runtime_repository)

    def verify(self) -> provenance.ProviderSnapshotCoordinates:
        return provenance.verify_provider_snapshot_provenance(
            runtime_repository=self.runtime_repository,
            runtime_pin=self.runtime_pin,
            snapshot=self.snapshot,
            provider_repository=self.provider_repository,
            provider_pin=self.provider_pin,
        )


def _scenario(base: Path, *, snapshot: str = "provider.openai") -> _Scenario:
    plugin_id = f"ai.branespace.{snapshot}"
    provider = _repository(base / "provider")
    manifest = {
        "id": plugin_id,
        "name": f"{snapshot} provenance fixture",
        "version": "1.0.0",
        "type": "provider",
        "entrypoints": {"python": "provider_runtime:register"},
        "capabilities": {
            "provides": [{"name": "model.infer", "risk_class": "high"}],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": ["migrations/001_fixture.sql"],
        "settings_schema": {"type": "object", "additionalProperties": False},
        "runtime_artifacts": ["provider_runtime.py", "support.py"],
    }
    manifest_bytes = (
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")
    provider.joinpath("plugin.json").write_bytes(manifest_bytes)
    provider.joinpath("provider_runtime.py").write_bytes(
        b"from support import VALUE\n\ndef register(_context):\n    return VALUE\n"
    )
    provider.joinpath("provider_runtime.py").chmod(0o755)
    provider.joinpath("support.py").write_bytes(b"VALUE = 'exact'\n")
    provider.joinpath("migrations").mkdir()
    provider.joinpath("migrations/001_fixture.sql").write_bytes(
        b"CREATE TABLE fixture (id TEXT PRIMARY KEY);\n"
    )
    provider.joinpath("README.md").write_bytes(b"Not part of the runtime snapshot.\n")
    provider_pin = _commit(provider)

    runtime = _repository(base / "runtime")
    fixture_root = runtime / provenance.fixture_root_for_snapshot(snapshot)
    fixture_root.mkdir(parents=True)
    files: list[dict[str, object]] = []
    runtime_files: list[tuple[str, bool, bytes]] = []
    for relative in sorted(
        ("plugin.json", "provider_runtime.py", "support.py", "migrations/001_fixture.sql")
    ):
        source = provider / relative
        target = fixture_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        executable = relative == "provider_runtime.py"
        target.chmod(0o755 if executable else 0o644)
        contents = source.read_bytes()
        files.append(
            {
                "path": relative,
                "executable": executable,
                "size_bytes": len(contents),
                "sha256": _digest(contents),
            }
        )
        if relative in manifest["runtime_artifacts"]:
            runtime_files.append((relative, executable, contents))
    runtime_revision = _independent_runtime_revision(plugin_id, runtime_files)
    sidecar = {
        "schema_id": provenance.SCHEMA_ID,
        "schema_version": provenance.SCHEMA_VERSION,
        "snapshot_role": provenance.SNAPSHOT_ROLE,
        "origin": {
            "repository_id": snapshot,
            "commit": provider_pin,
            "plugin_root": ".",
        },
        "fixture": {
            "root": provenance.fixture_root_for_snapshot(snapshot).as_posix(),
            "plugin_id": plugin_id,
            "files": files,
            "runtime_artifact_revision": runtime_revision,
        },
    }
    sidecar_path = runtime / provenance.PROVENANCE_RELATIVE_ROOT / f"{snapshot}.json"
    sidecar_path.parent.mkdir(parents=True)
    sidecar_path.write_text(
        json.dumps(sidecar, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    runtime_pin = _commit(runtime)
    return _Scenario(
        snapshot=snapshot,
        plugin_id=plugin_id,
        runtime_repository=runtime,
        provider_repository=provider,
        runtime_pin=runtime_pin,
        provider_pin=provider_pin,
        manifest_bytes=manifest_bytes,
        runtime_artifact_revision=runtime_revision,
    )


def _repository(path: Path) -> Path:
    path.mkdir(mode=0o700)
    _git(path, "init", "--initial-branch=main")
    _git(path, "config", "user.name", "Snapshot Provenance Test")
    _git(path, "config", "user.email", "snapshot@example.invalid")
    return path


def _commit(repository: Path) -> str:
    _git(repository, "add", "--all")
    _git(repository, "commit", "--quiet", "--message", "fixture")
    return _git(repository, "rev-parse", "HEAD").stdout.strip()


def _git(repository: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        (_GIT, "-C", str(repository), "-c", "maintenance.auto=false", *arguments),
        check=True,
        capture_output=True,
        text=True,
    )


def _digest(contents: bytes) -> str:
    return "sha256:" + hashlib.sha256(contents).hexdigest()


def _independent_runtime_revision(
    plugin_id: str,
    files: list[tuple[str, bool, bytes]],
) -> str:
    artifacts = [
        {
            "path": path,
            "executable": executable,
            "size_bytes": len(contents),
            "content_digest": _digest(contents),
        }
        for path, executable, contents in sorted(files)
    ]
    envelope = {
        "canonical_json_protocol": "branespace.canonical_json.v1",
        "digest_protocol": "branespace.plugin_runtime_artifact_revision.v1",
        "plugin_id": plugin_id,
        "artifacts": artifacts,
    }
    canonical = json.dumps(
        envelope,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return _digest(canonical)


_TOP_LEVEL_FIELDS = {
    "schema_id",
    "schema_version",
    "snapshot_role",
    "origin",
    "fixture",
}


if __name__ == "__main__":
    unittest.main()
