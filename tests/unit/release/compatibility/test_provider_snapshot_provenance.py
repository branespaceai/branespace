from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tools.compatibility import provider_snapshot_provenance as provenance
from tools.release_foundation.errors import ReleaseValidationError

_GIT = "/usr/bin/git"


class ProviderSnapshotProvenanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        root = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.template = _scenario(root)

    def scenario(self, snapshot: str = "provider.openai") -> _Scenario:
        """Each mutation gets its own working files, index and Git objects."""
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        if snapshot != self.template.snapshot:
            return _scenario(root, snapshot=snapshot)
        return replace(
            self.template,
            runtime_repository=shutil.copytree(
                self.template.runtime_repository, root / "runtime", symlinks=True
            ),
            provider_repository=shutil.copytree(
                self.template.provider_repository, root / "provider", symlinks=True
            ),
        )

    def test_verifies_both_closed_provider_snapshot_identities(self) -> None:
        for snapshot in provenance.SNAPSHOT_NAMES:
            with self.subTest(snapshot=snapshot):
                scenario = self.scenario(snapshot)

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
        scenario = self.scenario()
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
            stdout.getvalue(), _canonical_json(scenario.verify().public_mapping()) + "\n"
        )

    def test_rejects_duplicate_and_unknown_sidecar_fields(self) -> None:
        scenario = self.scenario()
        scenario.sidecar_path.write_bytes(
            b'{"schema_id":"duplicate","schema_id":"duplicate","schema_version":1}'
        )
        scenario.commit_runtime()

        with self.assertRaisesRegex(ReleaseValidationError, "not strict JSON"):
            scenario.verify()

        scenario = self.scenario()
        receipt = scenario.receipt()
        receipt["unexpected"] = True
        scenario.write_receipt(receipt)
        scenario.commit_runtime()

        with self.assertRaisesRegex(ReleaseValidationError, "fields are not closed"):
            scenario.verify()

    def test_rejects_duplicate_keys_in_the_raw_provider_manifest(self) -> None:
        scenario = self.scenario()
        scenario.manifest_path.write_bytes(
            b'{"id":"ai.branespace.provider.openai","id":"ai.branespace.provider.openai"}'
        )
        scenario.commit_provider()
        scenario.commit_runtime()

        with self.assertRaisesRegex(ReleaseValidationError, "provider manifest.*strict JSON"):
            scenario.verify()

    def test_raw_provider_manifest_defines_the_exact_fixture_whitelist(self) -> None:
        scenario = self.scenario()
        manifest = json.loads(scenario.manifest_bytes.decode("utf-8"))
        manifest["runtime_artifacts"].append("new_runtime.py")
        (scenario.provider_repository / "new_runtime.py").write_text(
            "def register(_context):\n    return None\n",
            encoding="utf-8",
        )
        scenario.manifest_path.write_text(_canonical_json(manifest), encoding="utf-8")
        scenario.commit_provider()
        scenario.commit_runtime()

        with self.assertRaisesRegex(ReleaseValidationError, "raw manifest whitelist"):
            scenario.verify()

    def test_rejects_extra_or_missing_fixture_material(self) -> None:
        for case in ("extra", "missing"):
            with self.subTest(case=case):
                scenario = self.scenario()
                if case == "extra":
                    (scenario.fixture_root / "extra.py").write_text(
                        "extra = True\n", encoding="utf-8"
                    )
                else:
                    (scenario.fixture_root / "support.py").unlink()
                scenario.commit_runtime()

                with self.assertRaisesRegex(ReleaseValidationError, "exact manifest whitelist"):
                    scenario.verify()

    def test_rejects_unsafe_or_duplicate_fixture_paths(self) -> None:
        for case in ("unsafe", "duplicate"):
            with self.subTest(case=case):
                scenario = self.scenario()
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
        for mutation in ("bytes", "mode", "size", "digest", "provider_bytes"):
            with self.subTest(mutation=mutation):
                scenario = self.scenario()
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
                    scenario.commit_provider()
                scenario.commit_runtime()

                with self.assertRaisesRegex(ReleaseValidationError, "bytes, mode, or receipt"):
                    scenario.verify()

    def test_revalidates_worktree_currentness_after_git_object_comparison(self) -> None:
        scenario = self.scenario()
        target = scenario.provider_repository / "support.py"
        with self.assertRaises(ReleaseValidationError):
            scenario.verify_with_late_change(target)
        self.assertEqual(target.read_text(), "late drift")

    def test_rejects_runtime_artifact_revision_drift(self) -> None:
        scenario = self.scenario()
        receipt = scenario.receipt()
        receipt["fixture"]["runtime_artifact_revision"] = "sha256:" + "0" * 64
        scenario.write_receipt(receipt)
        scenario.commit_runtime()

        with self.assertRaisesRegex(ReleaseValidationError, "revision drifted"):
            scenario.verify()

    def test_rejects_dirty_or_inexact_runtime_and_provider_pins(self) -> None:
        for case in ("runtime_pin", "provider_pin", "runtime_dirty", "provider_dirty"):
            with self.subTest(case=case):
                scenario = self.scenario()
                if case == "runtime_pin":
                    scenario.runtime_pin = "0" * 40
                elif case == "provider_pin":
                    scenario.provider_pin = "0" * 40
                else:
                    root = (
                        scenario.fixture_root
                        if case == "runtime_dirty"
                        else scenario.provider_repository
                    )
                    (root / "support.py").write_text("VALUE = 'dirty'\n", encoding="utf-8")

                with self.assertRaises(ReleaseValidationError):
                    scenario.verify()

    def test_rejects_symlinked_fixture_material_and_relative_repository_paths(self) -> None:
        scenario = self.scenario()
        target = scenario.fixture_root / "support.py"
        target.unlink()
        target.symlink_to(scenario.provider_repository / "support.py")

        with self.assertRaises(ReleaseValidationError):
            scenario.verify()

        scenario = self.scenario()
        scenario.provider_repository = Path("relative-provider")
        with self.assertRaisesRegex(ReleaseValidationError, "must be absolute"):
            scenario.verify()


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
        self.sidecar_path.write_text(_canonical_json(value), encoding="utf-8")

    def commit_provider(self) -> None:
        self.provider_pin = _commit(self.provider_repository)
        receipt = self.receipt()
        receipt["origin"]["commit"] = self.provider_pin
        self.write_receipt(receipt)

    def commit_runtime(self) -> None:
        self.runtime_pin = _commit(self.runtime_repository)

    def verify_with_late_change(self, target: Path) -> None:
        capture = provenance.verify_and_capture_worktree

        def mutate_after_capture(root, *args, **kwargs):
            result = capture(root, *args, **kwargs)
            if root == target.parent:
                target.write_text("late drift", encoding="utf-8")
            return result

        with patch.object(provenance, "verify_and_capture_worktree", mutate_after_capture):
            self.verify()

    def verify(self) -> provenance.ProviderSnapshotCoordinates:
        return provenance.verify_provider_snapshot_provenance(
            runtime_repository=self.runtime_repository,
            runtime_pin=self.runtime_pin,
            snapshot=self.snapshot,
            provider_repository=self.provider_repository,
            provider_pin=self.provider_pin,
        )


def _scenario(
    base: Path, *, snapshot: str = "provider.openai", support_file: str = "support.py"
) -> _Scenario:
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
        "runtime_artifacts": ["provider_runtime.py", support_file],
    }
    manifest_bytes = (
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")
    provider.joinpath("plugin.json").write_bytes(manifest_bytes)
    provider.joinpath("provider_runtime.py").write_bytes(
        b"from support import VALUE\n\ndef register(_context):\n    return VALUE\n"
    )
    provider.joinpath("provider_runtime.py").chmod(0o755)
    provider.joinpath(support_file).write_bytes(b"VALUE = 'exact'\n")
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
        ("plugin.json", "provider_runtime.py", support_file, "migrations/001_fixture.sql")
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
    sidecar_path.write_text(_canonical_json(sidecar), encoding="utf-8")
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


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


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
    return _digest(_canonical_json(envelope).encode("utf-8"))


_TOP_LEVEL_FIELDS = {
    "schema_id",
    "schema_version",
    "snapshot_role",
    "origin",
    "fixture",
}


if __name__ == "__main__":
    unittest.main()
