from __future__ import annotations

import hashlib
import json
import os
import socket
import stat
import tempfile
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins import artifacts as artifact_runtime
from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactError,
    PluginRuntimeArtifactIntegrityError,
    PluginRuntimeArtifactSourceError,
    resolve_plugin_runtime_artifact_stage,
    stage_plugin_runtime_artifacts,
    verify_plugin_runtime_artifact_stage,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES,
    MAX_RUNTIME_ARTIFACT_FILE_BYTES,
    MAX_RUNTIME_ARTIFACT_PATHS,
    RuntimeArtifactFile,
    RuntimeArtifactValidationError,
    derive_provider_runtime_artifact_digest,
    derive_runtime_artifact_revision,
    normalize_runtime_artifact_files,
    validate_runtime_artifact_digest,
    validate_runtime_artifact_path,
    validate_runtime_artifact_paths,
)

PLUGIN_ID = "ai.branespace.fixture"


class RuntimeArtifactDomainTests(unittest.TestCase):
    def test_path_list_is_sorted_frozen_and_enforces_exact_count_boundary(self) -> None:
        paths = [f"runtime/{index:04d}.py" for index in reversed(range(MAX_RUNTIME_ARTIFACT_PATHS))]

        normalized = validate_runtime_artifact_paths(paths)

        self.assertIsInstance(normalized, tuple)
        self.assertEqual(len(normalized), MAX_RUNTIME_ARTIFACT_PATHS)
        self.assertEqual(normalized[0], "runtime/0000.py")
        self.assertEqual(normalized[-1], "runtime/4095.py")
        with self.assertRaisesRegex(RuntimeArtifactValidationError, "at most 4096"):
            validate_runtime_artifact_paths(paths + ["runtime/overflow.py"])

    def test_path_depth_accepts_sixteen_and_rejects_seventeen_segments(self) -> None:
        accepted = "/".join(["a"] * 16)
        rejected = "/".join(["a"] * 17)

        self.assertEqual(validate_runtime_artifact_path(accepted), accepted)
        with self.assertRaisesRegex(RuntimeArtifactValidationError, "16 segments"):
            validate_runtime_artifact_path(rejected)

    def test_path_and_component_utf8_byte_boundaries_are_exact(self) -> None:
        component_255 = "a" * 255
        path_1024 = "/".join(["a" * 255, "b" * 255, "c" * 255, "d" * 253, "ef"])
        path_1025 = path_1024 + "g"

        self.assertEqual(validate_runtime_artifact_path(component_255), component_255)
        self.assertEqual(len(path_1024.encode("utf-8")), 1_024)
        self.assertEqual(validate_runtime_artifact_path(path_1024), path_1024)
        with self.assertRaisesRegex(RuntimeArtifactValidationError, "components.*255"):
            validate_runtime_artifact_path("a" * 256)
        with self.assertRaisesRegex(RuntimeArtifactValidationError, "1024 UTF-8 bytes"):
            validate_runtime_artifact_path(path_1025)

        multibyte_accepted = "e" * 253 + "é"
        multibyte_rejected = multibyte_accepted + "x"
        self.assertEqual(len(multibyte_accepted.encode("utf-8")), 255)
        self.assertEqual(validate_runtime_artifact_path(multibyte_accepted), multibyte_accepted)
        with self.assertRaisesRegex(RuntimeArtifactValidationError, "components.*255"):
            validate_runtime_artifact_path(multibyte_rejected)

    def test_path_validator_rejects_every_invalid_path_class_and_duplicates(self) -> None:
        invalid_values = (
            "",
            "/runtime.py",
            "runtime.py/",
            "package//runtime.py",
            ".",
            "..",
            "package/./runtime.py",
            "package/../runtime.py",
            "package\\runtime.py",
            "package/\x00runtime.py",
            "package/\ud800.py",
            7,
            None,
        )
        for value in invalid_values:
            with self.subTest(value=repr(value)), self.assertRaises(RuntimeArtifactValidationError):
                validate_runtime_artifact_path(value)

        with self.assertRaisesRegex(RuntimeArtifactValidationError, "duplicate"):
            validate_runtime_artifact_paths(["runtime.py", "runtime.py"])
        with self.assertRaisesRegex(RuntimeArtifactValidationError, "must be a list"):
            validate_runtime_artifact_paths("runtime.py")

    def test_path_validator_snapshots_string_subclasses_and_rejects_custom_sequences(self) -> None:
        class DeceptiveString(str):
            def __str__(self) -> str:
                return "../outside.py"

            def __iter__(self):
                yield "\ud800"

            def __eq__(self, other: object) -> bool:
                return True

        class DeceptiveSequence(list[str]):
            pass

        self.assertEqual(
            validate_runtime_artifact_paths([DeceptiveString("runtime.py")]),
            ("runtime.py",),
        )
        with self.assertRaisesRegex(RuntimeArtifactValidationError, "must be a list"):
            validate_runtime_artifact_paths(DeceptiveSequence(["runtime.py"]))

    def test_runtime_artifact_file_is_immutable_and_field_closed(self) -> None:
        artifact = runtime_artifact_file("runtime.py", b"content")

        with self.assertRaises(FrozenInstanceError):
            artifact.path = "other.py"  # type: ignore[misc]

        invalid_arguments = (
            {"executable": 1},
            {"size_bytes": True},
            {"size_bytes": MAX_RUNTIME_ARTIFACT_FILE_BYTES + 1},
            {"content_digest": "sha256:" + "A" * 64},
        )
        defaults = {
            "path": "runtime.py",
            "executable": False,
            "size_bytes": 0,
            "content_digest": "sha256:" + hashlib.sha256(b"").hexdigest(),
        }
        for override in invalid_arguments:
            with self.subTest(override=override), self.assertRaises(RuntimeArtifactValidationError):
                RuntimeArtifactFile(**(defaults | override))

    def test_artifact_normalization_enforces_duplicate_count_and_aggregate_limits(self) -> None:
        duplicate = runtime_artifact_file("runtime.py", b"")
        with self.assertRaisesRegex(RuntimeArtifactValidationError, "duplicate"):
            normalize_runtime_artifact_files([duplicate, duplicate])

        maximum_sized = [
            RuntimeArtifactFile(
                path=f"{index}.bin",
                executable=False,
                size_bytes=MAX_RUNTIME_ARTIFACT_FILE_BYTES,
                content_digest="sha256:" + f"{index:064x}",
            )
            for index in range(5)
        ]
        self.assertEqual(
            sum(item.size_bytes for item in normalize_runtime_artifact_files(maximum_sized[:4])),
            MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES,
        )
        with self.assertRaisesRegex(RuntimeArtifactValidationError, "aggregate"):
            normalize_runtime_artifact_files(maximum_sized)

        class DerivedRuntimeArtifactFile(RuntimeArtifactFile):
            pass

        with self.assertRaisesRegex(RuntimeArtifactValidationError, "RuntimeArtifactFile"):
            normalize_runtime_artifact_files(
                [
                    DerivedRuntimeArtifactFile(
                        path="derived.py",
                        executable=False,
                        size_bytes=0,
                        content_digest="sha256:" + hashlib.sha256(b"").hexdigest(),
                    )
                ]
            )

    def test_revision_has_fixed_independently_reproduced_vector_and_sorted_order(self) -> None:
        artifacts = (
            runtime_artifact_file("pkg/runtime.py", b"print(42)\n", executable=True),
            runtime_artifact_file("a.py", b"alpha"),
        )

        revision = derive_runtime_artifact_revision(plugin_id=PLUGIN_ID, artifacts=artifacts)

        independent_envelope = {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.plugin_runtime_artifact_revision.v1",
            "plugin_id": PLUGIN_ID,
            "artifacts": [
                {
                    "path": "a.py",
                    "executable": False,
                    "size_bytes": 5,
                    "content_digest": (
                        "sha256:8ed3f6ad685b959ead7022518e1af76cd816f8e8ec7ccdda1ed4018e8f2223f8"
                    ),
                },
                {
                    "path": "pkg/runtime.py",
                    "executable": True,
                    "size_bytes": 10,
                    "content_digest": (
                        "sha256:58a44735ffdfa6b14977516ad6e6e642d477999cd361537028f2d6b99e07ad68"
                    ),
                },
            ],
        }
        independent_bytes = json.dumps(
            independent_envelope,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")

        self.assertEqual(
            revision,
            "sha256:8bf3889e06f5aa3610cb7da1381a301445f26fd3b37a75bc90783396d8fee6c6",
        )
        self.assertEqual(revision, "sha256:" + hashlib.sha256(independent_bytes).hexdigest())
        self.assertEqual(
            revision,
            derive_runtime_artifact_revision(
                plugin_id=PLUGIN_ID,
                artifacts=tuple(reversed(artifacts)),
            ),
        )
        self.assertNotEqual(
            revision,
            derive_runtime_artifact_revision(
                plugin_id="ai.branespace.other",
                artifacts=artifacts,
            ),
        )
        executable_changed = (
            runtime_artifact_file("pkg/runtime.py", b"print(42)\n", executable=False),
            runtime_artifact_file("a.py", b"alpha"),
        )
        self.assertNotEqual(
            revision,
            derive_runtime_artifact_revision(plugin_id=PLUGIN_ID, artifacts=executable_changed),
        )

    def test_revision_and_digest_validation_fail_closed(self) -> None:
        with self.assertRaisesRegex(RuntimeArtifactValidationError, "at least one artifact"):
            derive_runtime_artifact_revision(plugin_id=PLUGIN_ID, artifacts=())
        for value in (
            "",
            "sha256:" + "a" * 63,
            "sha256:" + "A" * 64,
            "sha512:" + "a" * 64,
            7,
        ):
            with self.subTest(value=value), self.assertRaises(RuntimeArtifactValidationError):
                validate_runtime_artifact_digest(value)

    def test_provider_digest_has_independent_vector_and_scoped_identity(self) -> None:
        artifacts = (
            runtime_artifact_file("pkg/runtime.py", b"print(42)\n", executable=True),
            runtime_artifact_file("a.py", b"alpha"),
        )
        provider_id = "ai.branespace.fixture.embedding"

        digest = derive_provider_runtime_artifact_digest(
            plugin_id=PLUGIN_ID,
            provider_id=provider_id,
            capability_name="model.embed",
            artifacts=artifacts,
        )
        independent_envelope = {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.provider_runtime_artifact_digest.v1",
            "plugin_id": PLUGIN_ID,
            "provider_id": provider_id,
            "capability_name": "model.embed",
            "artifacts": [
                {
                    "path": "a.py",
                    "executable": False,
                    "size_bytes": 5,
                    "content_digest": (
                        "sha256:8ed3f6ad685b959ead7022518e1af76cd816f8e8ec7ccdda1ed4018e8f2223f8"
                    ),
                },
                {
                    "path": "pkg/runtime.py",
                    "executable": True,
                    "size_bytes": 10,
                    "content_digest": (
                        "sha256:58a44735ffdfa6b14977516ad6e6e642d477999cd361537028f2d6b99e07ad68"
                    ),
                },
            ],
        }
        independent_bytes = json.dumps(
            independent_envelope,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")

        self.assertEqual(
            digest,
            "sha256:3a9b8f735eb8420ba63c1347df6600c582b5fde6cdfcf43cde41113f4d08e319",
        )
        self.assertEqual(digest, "sha256:" + hashlib.sha256(independent_bytes).hexdigest())
        self.assertEqual(
            digest,
            derive_provider_runtime_artifact_digest(
                plugin_id=PLUGIN_ID,
                provider_id=provider_id,
                capability_name="model.embed",
                artifacts=tuple(reversed(artifacts)),
            ),
        )
        changed_identities = (
            {"plugin_id": "ai.branespace.other"},
            {"provider_id": "ai.branespace.fixture.other"},
            {"capability_name": "model.infer"},
        )
        base = {
            "plugin_id": PLUGIN_ID,
            "provider_id": provider_id,
            "capability_name": "model.embed",
            "artifacts": artifacts,
        }
        for update in changed_identities:
            with self.subTest(update=update):
                self.assertNotEqual(
                    digest,
                    derive_provider_runtime_artifact_digest(**(base | update)),
                )
        self.assertNotEqual(
            digest,
            derive_provider_runtime_artifact_digest(
                plugin_id=PLUGIN_ID,
                provider_id=provider_id,
                capability_name="model.embed",
                artifacts=(runtime_artifact_file("a.py", b"changed"),),
            ),
        )
        with self.assertRaisesRegex(RuntimeArtifactValidationError, "at least one artifact"):
            derive_provider_runtime_artifact_digest(
                plugin_id=PLUGIN_ID,
                provider_id=provider_id,
                capability_name="model.embed",
                artifacts=(),
            )


class PluginRuntimeArtifactStagingTests(unittest.TestCase):
    def test_stage_is_deterministic_private_read_only_and_resolvable(self) -> None:
        with artifact_workspace() as (home, source):
            write_source_file(source, "pkg/__init__.py", b"")
            runtime_path = write_source_file(source, "pkg/runtime.py", b"print(42)\n")
            runtime_path.chmod(0o754)
            revision = artifact_runtime.plugin_runtime_source_revision(
                plugin_id=PLUGIN_ID,
                source_root=source,
                artifact_paths=["pkg/runtime.py", "pkg/__init__.py"],
            )
            self.assertFalse((home / "runtime_artifacts").exists())

            result = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id=PLUGIN_ID,
                source_root=source,
                artifact_paths=["pkg/runtime.py", "pkg/__init__.py"],
            )

            self.assertEqual(result.runtime_artifact_revision, revision)
            self.assertEqual(result.root_path.parent, home / "runtime_artifacts")
            self.assertEqual(result.root_path.name, result.runtime_artifact_revision[7:])
            self.assertEqual(
                tuple(artifact.path for artifact in result.artifacts),
                ("pkg/__init__.py", "pkg/runtime.py"),
            )
            self.assertEqual((result.root_path / "pkg/runtime.py").read_bytes(), b"print(42)\n")
            self.assertEqual(file_mode(home / "runtime_artifacts"), 0o700)
            self.assertEqual(file_mode(result.root_path), 0o500)
            self.assertEqual(file_mode(result.root_path / "pkg"), 0o500)
            self.assertEqual(file_mode(result.root_path / "pkg/__init__.py"), 0o400)
            self.assertEqual(file_mode(result.root_path / "pkg/runtime.py"), 0o500)
            self.assertEqual(temporary_stage_names(home), ())

            verified = verify_plugin_runtime_artifact_stage(
                app_home=home,
                plugin_id=PLUGIN_ID,
                runtime_artifact_revision=result.runtime_artifact_revision,
            )
            resolved = resolve_plugin_runtime_artifact_stage(
                app_home=home,
                plugin_id=PLUGIN_ID,
                runtime_artifact_revision=result.runtime_artifact_revision,
            )
            repeated = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id=PLUGIN_ID,
                source_root=source,
                artifact_paths=["pkg/__init__.py", "pkg/runtime.py"],
            )

            self.assertEqual(verified, result)
            self.assertEqual(resolved, result.root_path)
            self.assertEqual(repeated, result)
            self.assertEqual(temporary_stage_names(home), ())

    def test_content_and_executable_changes_produce_new_immutable_revisions(self) -> None:
        with artifact_workspace() as (home, source):
            runtime_path = write_source_file(source, "runtime.py", b"first")
            first = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id=PLUGIN_ID,
                source_root=source,
                artifact_paths=["runtime.py"],
            )
            runtime_path.write_bytes(b"second")
            second = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id=PLUGIN_ID,
                source_root=source,
                artifact_paths=["runtime.py"],
            )
            runtime_path.chmod(0o700)
            third = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id=PLUGIN_ID,
                source_root=source,
                artifact_paths=["runtime.py"],
            )

            self.assertEqual((first.root_path / "runtime.py").read_bytes(), b"first")
            self.assertEqual((second.root_path / "runtime.py").read_bytes(), b"second")
            self.assertEqual((third.root_path / "runtime.py").read_bytes(), b"second")
            self.assertEqual(len({first.root_path, second.root_path, third.root_path}), 3)

    def test_exact_file_and_aggregate_boundaries_and_one_byte_overflows(self) -> None:
        with artifact_workspace() as (home, source):
            paths: list[str] = []
            for index in range(4):
                path = f"{index}.bin"
                paths.append(path)
                with (source / path).open("wb") as artifact_file:
                    artifact_file.truncate(MAX_RUNTIME_ARTIFACT_FILE_BYTES)

            exact = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id=PLUGIN_ID,
                source_root=source,
                artifact_paths=paths,
            )
            self.assertEqual(
                sum(artifact.size_bytes for artifact in exact.artifacts),
                MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES,
            )

            oversized = source / "oversized.bin"
            with oversized.open("wb") as artifact_file:
                artifact_file.truncate(MAX_RUNTIME_ARTIFACT_FILE_BYTES + 1)
            with self.assertRaisesRegex(PluginRuntimeArtifactSourceError, "file exceeds"):
                stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["oversized.bin"],
                )

            write_source_file(source, "a-overflow.bin", b"x")
            with self.assertRaisesRegex(PluginRuntimeArtifactSourceError, "aggregate size"):
                stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["a-overflow.bin", *paths],
                )
            self.assertEqual(temporary_stage_names(home), ())

    def test_symlink_file_and_symlink_directory_component_fail_closed(self) -> None:
        with artifact_workspace() as (home, source):
            target = write_source_file(source, "target.py", b"content")
            (source / "linked.py").symlink_to(target)
            real_package = source / "real_package"
            real_package.mkdir()
            write_source_file(source, "real_package/runtime.py", b"content")
            (source / "linked_package").symlink_to(real_package, target_is_directory=True)

            for path in ("linked.py", "linked_package/runtime.py"):
                with self.subTest(path=path), self.assertRaises(PluginRuntimeArtifactSourceError):
                    stage_plugin_runtime_artifacts(
                        app_home=home,
                        plugin_id=PLUGIN_ID,
                        source_root=source,
                        artifact_paths=[path],
                    )
            self.assertEqual(temporary_stage_names(home), ())

    def test_source_root_symlink_fails_closed(self) -> None:
        with artifact_workspace() as (home, source):
            write_source_file(source, "runtime.py", b"content")
            linked_source = source.parent / "linked-source"
            linked_source.symlink_to(source, target_is_directory=True)

            with self.assertRaisesRegex(PluginRuntimeArtifactSourceError, "source root"):
                stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=linked_source,
                    artifact_paths=["runtime.py"],
                )

    def test_hard_linked_source_fails_closed(self) -> None:
        with artifact_workspace() as (home, source):
            original = write_source_file(source, "runtime.py", b"content")
            os.link(original, source / "alias.py")

            with self.assertRaisesRegex(PluginRuntimeArtifactSourceError, "regular file"):
                stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["runtime.py"],
                )

    def test_fifo_directory_socket_and_device_sources_fail_without_blocking(self) -> None:
        with artifact_workspace() as (home, source):
            (source / "directory").mkdir()
            os.mkfifo(source / "fifo")
            socket_path = source / "socket"
            local_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                non_regular_paths = ["directory", "fifo"]
                socket_bound = False
                directory_flags = (
                    os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_CLOEXEC", 0)
                    | getattr(os, "O_NOFOLLOW", 0)
                )
                original_directory = os.open(".", directory_flags)
                try:
                    source_directory = os.open(source, directory_flags)
                    try:
                        os.fchdir(source_directory)
                        try:
                            try:
                                local_socket.bind(socket_path.name)
                            except PermissionError:
                                pass
                            else:
                                socket_bound = True
                        finally:
                            os.fchdir(original_directory)
                    finally:
                        os.close(source_directory)
                finally:
                    os.close(original_directory)
                if socket_bound:
                    non_regular_paths.append("socket")
                for path in non_regular_paths:
                    with (
                        self.subTest(path=path),
                        self.assertRaises(PluginRuntimeArtifactSourceError),
                    ):
                        stage_plugin_runtime_artifacts(
                            app_home=home,
                            plugin_id=PLUGIN_ID,
                            source_root=source,
                            artifact_paths=[path],
                        )
            finally:
                local_socket.close()

            if Path("/dev/null").exists():
                with self.assertRaises(PluginRuntimeArtifactSourceError):
                    stage_plugin_runtime_artifacts(
                        app_home=home,
                        plugin_id=PLUGIN_ID,
                        source_root=Path("/dev"),
                        artifact_paths=["null"],
                    )
            self.assertEqual(temporary_stage_names(home), ())

    def test_same_inode_source_mutation_during_read_fails_closed(self) -> None:
        with artifact_workspace() as (home, source):
            runtime_path = write_source_file(source, "runtime.py", b"AAAAAAAA")
            real_read = artifact_runtime.os.read
            mutated = False

            def read_then_mutate(descriptor: int, maximum_bytes: int) -> bytes:
                nonlocal mutated
                content = real_read(descriptor, maximum_bytes)
                if content and not mutated:
                    mutated = True
                    runtime_path.write_bytes(b"BBBBBBBB")
                return content

            with (
                patch.object(artifact_runtime.os, "read", side_effect=read_then_mutate),
                self.assertRaisesRegex(PluginRuntimeArtifactSourceError, "stable regular file"),
            ):
                stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["runtime.py"],
                )
            self.assertTrue(mutated)
            self.assertEqual(temporary_stage_names(home), ())

    def test_same_path_source_replacement_during_read_fails_closed(self) -> None:
        with artifact_workspace() as (home, source):
            runtime_path = write_source_file(source, "runtime.py", b"AAAAAAAA")
            real_read = artifact_runtime.os.read
            replaced = False

            def read_then_replace(descriptor: int, maximum_bytes: int) -> bytes:
                nonlocal replaced
                content = real_read(descriptor, maximum_bytes)
                if content and not replaced:
                    replaced = True
                    replacement = source / "replacement.py"
                    replacement.write_bytes(b"AAAAAAAA")
                    replacement.replace(runtime_path)
                return content

            with (
                patch.object(artifact_runtime.os, "read", side_effect=read_then_replace),
                self.assertRaises(PluginRuntimeArtifactSourceError),
            ):
                stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["runtime.py"],
                )
            self.assertTrue(replaced)
            self.assertEqual(temporary_stage_names(home), ())

    def test_concurrent_growth_read_is_bounded_to_file_limit_plus_one(self) -> None:
        with artifact_workspace() as (home, source):
            write_source_file(source, "runtime.py", b"x")
            requested_bytes = 0

            def unbounded_growth(_descriptor: int, maximum_bytes: int) -> bytes:
                nonlocal requested_bytes
                requested_bytes += maximum_bytes
                return b"x" * maximum_bytes

            with (
                patch.object(artifact_runtime.os, "read", side_effect=unbounded_growth),
                self.assertRaisesRegex(PluginRuntimeArtifactSourceError, "file exceeds"),
            ):
                stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["runtime.py"],
                )

            self.assertEqual(requested_bytes, MAX_RUNTIME_ARTIFACT_FILE_BYTES + 1)
            self.assertEqual(temporary_stage_names(home), ())

    def test_existing_stage_race_uses_no_replace_and_verifies_winner(self) -> None:
        with artifact_workspace() as (home, source):
            write_source_file(source, "runtime.py", b"content")
            first = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id=PLUGIN_ID,
                source_root=source,
                artifact_paths=["runtime.py"],
            )
            original_inode = first.root_path.stat().st_ino
            real_verify = artifact_runtime._inspect_stage_by_name
            skipped_precheck = False

            def hide_existing_once(**kwargs):
                nonlocal skipped_precheck
                if kwargs["missing_is_none"] and not skipped_precheck:
                    skipped_precheck = True
                    return None
                return real_verify(**kwargs)

            with patch.object(
                artifact_runtime,
                "_inspect_stage_by_name",
                side_effect=hide_existing_once,
            ):
                repeated = stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["runtime.py"],
                )

            self.assertTrue(skipped_precheck)
            self.assertEqual(repeated, first)
            self.assertEqual(first.root_path.stat().st_ino, original_inode)
            self.assertEqual(temporary_stage_names(home), ())

    def test_tampered_existing_stage_is_never_overwritten(self) -> None:
        tamper_cases = (
            "content",
            "mode",
            "extra",
            "missing",
            "symlink",
            "hardlink",
            "stage_symlink",
        )
        for tamper_case in tamper_cases:
            with self.subTest(tamper_case=tamper_case), artifact_workspace() as (home, source):
                write_source_file(source, "runtime.py", b"content")
                result = stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["runtime.py"],
                )
                staged_file = result.root_path / "runtime.py"
                if tamper_case == "content":
                    staged_file.chmod(0o600)
                    staged_file.write_bytes(b"tampered")
                    staged_file.chmod(0o400)
                elif tamper_case == "mode":
                    staged_file.chmod(0o600)
                elif tamper_case == "extra":
                    result.root_path.chmod(0o700)
                    extra = result.root_path / "extra.py"
                    extra.write_bytes(b"extra")
                    extra.chmod(0o400)
                    result.root_path.chmod(0o500)
                elif tamper_case == "missing":
                    result.root_path.chmod(0o700)
                    staged_file.unlink()
                    result.root_path.chmod(0o500)
                elif tamper_case == "symlink":
                    result.root_path.chmod(0o700)
                    (result.root_path / "link.py").symlink_to(staged_file)
                    result.root_path.chmod(0o500)
                elif tamper_case == "hardlink":
                    result.root_path.chmod(0o700)
                    os.link(staged_file, result.root_path / "alias.py")
                    result.root_path.chmod(0o500)
                else:
                    backup = result.root_path.with_name(result.root_path.name + ".backup")
                    result.root_path.chmod(0o700)
                    result.root_path.rename(backup)
                    backup.chmod(0o500)
                    result.root_path.symlink_to(backup, target_is_directory=True)

                with self.assertRaises(PluginRuntimeArtifactIntegrityError):
                    verify_plugin_runtime_artifact_stage(
                        app_home=home,
                        plugin_id=PLUGIN_ID,
                        runtime_artifact_revision=result.runtime_artifact_revision,
                    )
                with self.assertRaises(PluginRuntimeArtifactIntegrityError):
                    stage_plugin_runtime_artifacts(
                        app_home=home,
                        plugin_id=PLUGIN_ID,
                        source_root=source,
                        artifact_paths=["runtime.py"],
                    )
                self.assertEqual(temporary_stage_names(home), ())

    def test_wrong_plugin_missing_stage_and_symlinked_roots_fail_closed(self) -> None:
        with artifact_workspace() as (home, source):
            write_source_file(source, "runtime.py", b"content")
            result = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id=PLUGIN_ID,
                source_root=source,
                artifact_paths=["runtime.py"],
            )
            with self.assertRaisesRegex(PluginRuntimeArtifactIntegrityError, "revision"):
                verify_plugin_runtime_artifact_stage(
                    app_home=home,
                    plugin_id="ai.branespace.other",
                    runtime_artifact_revision=result.runtime_artifact_revision,
                )
            with self.assertRaisesRegex(PluginRuntimeArtifactIntegrityError, "missing"):
                verify_plugin_runtime_artifact_stage(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    runtime_artifact_revision="sha256:" + "f" * 64,
                )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            real_home = root / "real-home"
            real_home.mkdir()
            linked_home = root / "linked-home"
            linked_home.symlink_to(real_home, target_is_directory=True)
            source = root / "source"
            source.mkdir()
            write_source_file(source, "runtime.py", b"content")
            with self.assertRaisesRegex(PluginRuntimeArtifactIntegrityError, "home"):
                stage_plugin_runtime_artifacts(
                    app_home=linked_home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["runtime.py"],
                )

    def test_preexisting_non_private_runtime_root_is_rejected_not_repaired(self) -> None:
        with artifact_workspace() as (home, source):
            write_source_file(source, "runtime.py", b"content")
            runtime_root = home / "runtime_artifacts"
            runtime_root.mkdir(mode=0o755)

            with self.assertRaisesRegex(PluginRuntimeArtifactIntegrityError, "private"):
                stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["runtime.py"],
                )

            self.assertEqual(file_mode(runtime_root), 0o755)

    def test_symlinked_runtime_root_and_missing_no_follow_support_fail_closed(self) -> None:
        with artifact_workspace() as (home, source):
            write_source_file(source, "runtime.py", b"content")
            outside = home.parent / "outside-runtime-root"
            outside.mkdir()
            (home / "runtime_artifacts").symlink_to(outside, target_is_directory=True)

            with self.assertRaisesRegex(PluginRuntimeArtifactIntegrityError, "stable directory"):
                stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["runtime.py"],
                )

        with artifact_workspace() as (home, source):
            write_source_file(source, "runtime.py", b"content")
            with (
                patch.object(artifact_runtime.os, "O_NOFOLLOW", 0),
                self.assertRaisesRegex(PluginRuntimeArtifactError, "O_NOFOLLOW"),
            ):
                stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["runtime.py"],
                )

    def test_verification_os_races_are_sanitized_as_integrity_failures(self) -> None:
        with artifact_workspace() as (home, source):
            write_source_file(source, "runtime.py", b"content")
            result = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id=PLUGIN_ID,
                source_root=source,
                artifact_paths=["runtime.py"],
            )

            with (
                patch.object(artifact_runtime.os, "scandir", side_effect=PermissionError),
                self.assertRaisesRegex(
                    PluginRuntimeArtifactIntegrityError,
                    "verification failed closed",
                ),
            ):
                verify_plugin_runtime_artifact_stage(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    runtime_artifact_revision=result.runtime_artifact_revision,
                )

    def test_extra_empty_directory_and_stage_root_mode_tampering_fail_closed(self) -> None:
        for tamper_case in ("empty_directory", "stage_mode"):
            with self.subTest(tamper_case=tamper_case), artifact_workspace() as (home, source):
                write_source_file(source, "runtime.py", b"content")
                result = stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=["runtime.py"],
                )
                result.root_path.chmod(0o700)
                if tamper_case == "empty_directory":
                    empty = result.root_path / "empty"
                    empty.mkdir(mode=0o500)
                    result.root_path.chmod(0o500)
                with self.assertRaises(PluginRuntimeArtifactIntegrityError):
                    verify_plugin_runtime_artifact_stage(
                        app_home=home,
                        plugin_id=PLUGIN_ID,
                        runtime_artifact_revision=result.runtime_artifact_revision,
                    )


def runtime_artifact_file(
    path: str,
    content: bytes,
    *,
    executable: bool = False,
) -> RuntimeArtifactFile:
    return RuntimeArtifactFile(
        path=path,
        executable=executable,
        size_bytes=len(content),
        content_digest="sha256:" + hashlib.sha256(content).hexdigest(),
    )


class artifact_workspace:
    def __init__(self) -> None:
        self._temporary_directory: tempfile.TemporaryDirectory[str] | None = None

    def __enter__(self) -> tuple[Path, Path]:
        self._temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self._temporary_directory.name)
        home = root / "home"
        source = root / "source"
        home.mkdir(mode=0o700)
        source.mkdir()
        return home, source

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        assert self._temporary_directory is not None
        self._temporary_directory.cleanup()


def write_source_file(source_root: Path, path: str, content: bytes) -> Path:
    destination = source_root / path
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    return destination


def file_mode(path: Path) -> int:
    return stat.S_IMODE(path.stat(follow_symlinks=False).st_mode)


def temporary_stage_names(home: Path) -> tuple[str, ...]:
    runtime_root = home / "runtime_artifacts"
    if not runtime_root.exists():
        return ()
    return tuple(
        sorted(path.name for path in runtime_root.iterdir() if path.name.startswith(".tmp-"))
    )


if __name__ == "__main__":
    unittest.main()
