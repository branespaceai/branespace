from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace import __version__
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.backups import commands as snapshot_commands
from branespace.app.services.backups import queries as snapshot_queries
from branespace.app.services.backups.commands import (
    create_node_snapshot,
    restore_node_snapshot,
)
from branespace.app.services.backups.dtos import NodeSnapshotError
from branespace.app.services.backups.queries import verify_node_snapshot
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
    initialize_database_with_result,
    inspect_database,
    load_migrations,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PluginMigration,
    connect_plugin_database,
    plugin_database_path,
    run_plugin_migrations,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.support.substrate.cli import LocalCliTestCase

_PLUGIN_ID = "ai.branespace.fixture.snapshot_memory"
_PLUGIN_MANIFEST_DIGEST = "sha256:" + "a" * 64
_UPGRADED_PLUGIN_MANIFEST_DIGEST = "sha256:" + "b" * 64
_PLUGIN_V1_MIGRATION = PluginMigration(
    migration_path="migrations/0001_snapshot.sql",
    sql="""
    CREATE TABLE snapshot_parents (
        id INTEGER PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE snapshot_children (
        id INTEGER PRIMARY KEY,
        parent_id INTEGER NOT NULL REFERENCES snapshot_parents(id),
        value TEXT NOT NULL
    );
    INSERT INTO snapshot_parents VALUES (1, 'retained fact');
    INSERT INTO snapshot_children VALUES (1, 1, 'valid');
    """,
)
_PLUGIN_V2_MIGRATION = PluginMigration(
    migration_path="migrations/0002_forward_only.sql",
    sql="""
    CREATE TABLE snapshot_upgrade_marker (
        id INTEGER PRIMARY KEY,
        note TEXT NOT NULL
    );
    UPDATE snapshot_parents SET value = 'post-upgrade' WHERE id = 1;
    INSERT INTO snapshot_upgrade_marker VALUES (1, 'forward-only');
    """,
)


def canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def minimal_compatibility_lock_bytes() -> bytes:
    repositories = {
        "agentic_engine": "agentic_engine",
        "core": "branespace",
        "macos_computer_resource": "agentic_computer_resource_local",
        "memory": "memory",
        "ollama_provider": "provider.ollama",
        "openai_provider": "provider.openai",
        "public_text_link_filter": "provider.public_text_link_filter",
        "spatial_local_lexical": "spatial.local_lexical",
    }
    value = {
        "artifacts": {},
        "catalogs": {},
        "dependency_locks": {},
        "memory_candidate_probe": {},
        "models": {},
        "ollama": {},
        "operator_documents": {},
        "plugins": {},
        "provider_sidecars": {},
        "qualified_host": {},
        "release": {
            "channel": "internal_private_engineering_rc",
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "product": "branespace",
            "support_envelope": "macos_arm64_single_node_loopback.v1",
            "version": __version__,
        },
        "schema_id": "branespace.release_compatibility_lock.v1",
        "schema_version": 1,
        "source_pins": {
            role: {
                "commit": hashlib.sha1(role.encode(), usedforsecurity=False).hexdigest(),
                "repository_id": repository_id,
            }
            for role, repository_id in repositories.items()
        },
    }
    return canonical_json_bytes(value)


class OfflineNodeSnapshotTests(LocalCliTestCase):
    def test_operation_workspace_root_is_optional_and_omitted_from_v1_snapshot(
        self,
    ) -> None:
        for source_workspace_exists in (False, True):
            with (
                self.subTest(source_workspace_exists=source_workspace_exists),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                root = Path(tmpdir)
                home = self._initialize_home(root / "home")
                workspace_root = home / "agent-session-workspaces"
                if source_workspace_exists:
                    workspace_root.mkdir(mode=0o700)
                    output = workspace_root / "turn-id" / "outputs"
                    output.mkdir(mode=0o700, parents=True)
                    unpublished = output / "unpublished.txt"
                    unpublished.write_text("transient output\n", encoding="utf-8")
                    unpublished.chmod(0o600)
                snapshot = root / "snapshot"

                create_node_snapshot(
                    app_home=home,
                    destination=snapshot,
                    node_is_stopped=True,
                )
                inspected = verify_node_snapshot(snapshot)
                manifest = json.loads((snapshot / "manifest.json").read_bytes())
                restored = root / "restored"
                restore_node_snapshot(snapshot_path=snapshot, app_home=restored)

                self.assertEqual(manifest["format"], "branespace.offline_node_snapshot.v1")
                self.assertEqual(manifest["excluded_roots"], ["logs", "runs", "secrets"])
                self.assertEqual(
                    manifest["recreated_empty_roots"],
                    ["logs", "runs", "secrets"],
                )
                self.assertNotIn(
                    "agent-session-workspaces",
                    manifest["included_roots"],
                )
                self.assertFalse(
                    any(
                        entry.path == "agent-session-workspaces"
                        or entry.path.startswith("agent-session-workspaces/")
                        for entry in (*inspected.directories, *inspected.files)
                    )
                )
                self.assertFalse((restored / "agent-session-workspaces").exists())

                workspace = AgentSessionOperationWorkspace.prepare(
                    home=restored,
                    turn_id="00000000-0000-4000-8000-000000000148",
                    attachments=(),
                )
                self.assertTrue(workspace.inputs.is_dir())
                self.assertTrue(workspace.work.is_dir())
                self.assertTrue(workspace.outputs.is_dir())

    def test_create_validates_optional_operation_workspace_root_custody(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            workspace_root = home / "agent-session-workspaces"
            workspace_root.mkdir(mode=0o700)
            workspace_root.chmod(0o777)

            with self.assertRaisesRegex(NodeSnapshotError, "custody is not private"):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=True,
                )

    def test_round_trip_preserves_durable_state_and_recreates_exclusions_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._seed_full_home(root)
            compatibility_lock = root / "compatibility-lock.json"
            compatibility_lock.write_bytes(minimal_compatibility_lock_bytes())
            snapshot = root / "snapshot"

            created = create_node_snapshot(
                app_home=home,
                destination=snapshot,
                node_is_stopped=True,
                compatibility_lock_path=compatibility_lock,
            )
            inspected = verify_node_snapshot(snapshot)
            restored = root / "restored"
            result = restore_node_snapshot(snapshot_path=snapshot, app_home=restored)

            self.assertEqual(created.snapshot_path, snapshot.resolve())
            self.assertEqual(result.home_path, restored.resolve())
            self.assertEqual(inspected.core_version, __version__)
            self.assertEqual(
                inspected.compatibility_lock_sha256,
                hashlib.sha256(compatibility_lock.read_bytes()).hexdigest(),
            )
            self.assertEqual(len(inspected.databases[0].migration_ledger), 23)
            self.assertEqual((restored / "config" / "node.json").read_text(), "durable config\n")
            self.assertEqual(
                (restored / "runtime_artifacts" / "fixture" / "runtime.py").read_text(), "x = 1\n"
            )
            object_files = tuple((restored / "objects" / "sha256").glob("*/*"))
            self.assertEqual(len(object_files), 1)
            self.assertEqual(object_files[0].read_bytes(), b"durable object")
            for excluded_root in ("logs", "runs", "secrets"):
                self.assertTrue((restored / excluded_root).is_dir())
                self.assertEqual(tuple((restored / excluded_root).iterdir()), ())
            self.assertEqual(self._plugin_rows(restored), ((1, "retained fact"),))
            for path in (restored, *restored.rglob("*")):
                self.assertEqual(path.lstat().st_mode & 0o077, 0, path)

    def test_cli_create_verify_and_restore_use_the_public_command_spelling(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            snapshot = root / "snapshot"
            restored = root / "restored"

            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "backup",
                    "create",
                    "--home",
                    str(home),
                    "--destination",
                    str(snapshot),
                    "--confirm-stopped",
                ]
            )
            verify_code, verify_stdout, verify_stderr = self.run_cli(
                ["backup", "verify", "--snapshot", str(snapshot)]
            )
            restore_code, restore_stdout, restore_stderr = self.run_cli(
                [
                    "backup",
                    "restore",
                    "--snapshot",
                    str(snapshot),
                    "--home",
                    str(restored),
                ]
            )

            self.assertEqual((create_code, verify_code, restore_code), (0, 0, 0))
            self.assertEqual(create_stderr + verify_stderr + restore_stderr, "")
            self.assertIn("Stopped-node snapshot created", create_stdout)
            self.assertIn("Stopped-node snapshot verified", verify_stdout)
            self.assertIn("Stopped-node snapshot restored", restore_stdout)
            self.assertTrue(database_path(restored).is_file())

    def test_rollback_restores_a_pre_upgrade_snapshot_without_down_migrations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._seed_full_home(root)
            snapshot = root / "pre-upgrade-snapshot"
            rollback_home = root / "rollback-home"

            create_node_snapshot(
                app_home=home,
                destination=snapshot,
                node_is_stopped=True,
            )
            pre_upgrade = verify_node_snapshot(snapshot)

            plugin_path = plugin_database_path(home, plugin_id=_PLUGIN_ID)
            with closing(connect_plugin_database(plugin_path)) as connection:
                applied_count = run_plugin_migrations(
                    connection,
                    plugin_id=_PLUGIN_ID,
                    plugin_version="2.0.0",
                    manifest_digest=_UPGRADED_PLUGIN_MANIFEST_DIGEST,
                    migrations=(_PLUGIN_V1_MIGRATION, _PLUGIN_V2_MIGRATION),
                )
            self.assertEqual(applied_count, 1)
            post_upgrade_object = LocalObjectStore(root=home / "objects").put(
                b"post-upgrade object"
            )
            runtime_stage = home / "runtime_artifacts" / "fixture"
            runtime_file = runtime_stage / "runtime.py"
            runtime_stage.chmod(0o700)
            runtime_file.chmod(0o600)
            runtime_file.write_text("x = 2\n", encoding="utf-8")
            runtime_file.chmod(0o400)
            runtime_stage.chmod(0o500)

            self.assertEqual(self._plugin_migration_count(home), 2)
            self.assertEqual(self._plugin_rows(home), ((1, "post-upgrade"),))
            self.assertTrue(self._plugin_table_exists(home, "snapshot_upgrade_marker"))
            self.assertTrue(
                (
                    home
                    / "objects"
                    / "sha256"
                    / post_upgrade_object.object_id.value[:2]
                    / post_upgrade_object.object_id.value
                ).is_file()
            )
            self.assertEqual(runtime_file.read_text(encoding="utf-8"), "x = 2\n")

            restore_node_snapshot(snapshot_path=snapshot, app_home=rollback_home)

            self.assertEqual(pre_upgrade.core_version, __version__)
            self.assertEqual(self._plugin_migration_count(rollback_home), 1)
            self.assertEqual(self._plugin_rows(rollback_home), ((1, "retained fact"),))
            self.assertFalse(self._plugin_table_exists(rollback_home, "snapshot_upgrade_marker"))
            rollback_objects = tuple((rollback_home / "objects" / "sha256").glob("*/*"))
            self.assertEqual(len(rollback_objects), 1)
            self.assertEqual(rollback_objects[0].read_bytes(), b"durable object")
            self.assertEqual(
                (rollback_home / "runtime_artifacts" / "fixture" / "runtime.py").read_text(
                    encoding="utf-8"
                ),
                "x = 1\n",
            )

            core_inspection = inspect_database(database_path(rollback_home))
            self.assertTrue(core_inspection.reachable)
            self.assertIsNone(core_inspection.migration_problem)
            self.assertEqual(
                core_inspection.latest_migration,
                load_migrations()[-1].version,
            )
            self.assertEqual(
                initialize_database_with_result(rollback_home).applied_count,
                0,
            )
            with closing(
                connect_plugin_database(plugin_database_path(rollback_home, plugin_id=_PLUGIN_ID))
            ) as connection:
                self.assertEqual(
                    run_plugin_migrations(
                        connection,
                        plugin_id=_PLUGIN_ID,
                        plugin_version="1.0.0",
                        manifest_digest=_PLUGIN_MANIFEST_DIGEST,
                        migrations=(_PLUGIN_V1_MIGRATION,),
                    ),
                    0,
                )

            # Rollback is isolated restoration; the forward-migrated source remains intact.
            self.assertEqual(self._plugin_migration_count(home), 2)
            self.assertEqual(self._plugin_rows(home), ((1, "post-upgrade"),))
            self.assertEqual(runtime_file.read_text(encoding="utf-8"), "x = 2\n")

    def test_create_requires_explicit_stopped_node_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")

            with self.assertRaisesRegex(NodeSnapshotError, "explicit confirmation"):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=False,
                )

    def test_create_rejects_arbitrary_noncanonical_or_wrong_release_locks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            compatibility_lock = root / "compatibility-lock.json"
            valid_value = json.loads(minimal_compatibility_lock_bytes())
            wrong_release = dict(valid_value)
            wrong_release["release"] = {
                **valid_value["release"],
                "version": "0.1.0rc0",
            }
            wrong_source_pin = json.loads(minimal_compatibility_lock_bytes())
            wrong_source_pin["source_pins"]["core"] = {
                "commit": "f" * 39,
                "repository_id": "not-branespace",
            }
            boolean_schema_version = json.loads(minimal_compatibility_lock_bytes())
            boolean_schema_version["schema_version"] = True
            cases = {
                "arbitrary": b'{"release":"fixture"}\n',
                "noncanonical": json.dumps(valid_value, indent=2).encode("utf-8"),
                "wrong-release": canonical_json_bytes(wrong_release),
                "wrong-source-pin": canonical_json_bytes(wrong_source_pin),
                "boolean-schema-version": canonical_json_bytes(boolean_schema_version),
            }

            for label, content in cases.items():
                with self.subTest(label=label):
                    compatibility_lock.write_bytes(content)
                    with self.assertRaisesRegex(NodeSnapshotError, "compatibility lock"):
                        create_node_snapshot(
                            app_home=home,
                            destination=root / "snapshot",
                            node_is_stopped=True,
                            compatibility_lock_path=compatibility_lock,
                        )

    def test_compatibility_lock_requires_the_current_exact_source_pin_inventory(self) -> None:
        current = json.loads(minimal_compatibility_lock_bytes())
        snapshot_commands._validate_release_compatibility_lock_bytes(canonical_json_bytes(current))

        stale_four_role = json.loads(minimal_compatibility_lock_bytes())
        stale_four_role["source_pins"] = {
            role: stale_four_role["source_pins"][role]
            for role in (
                "agentic_engine",
                "core",
                "macos_computer_resource",
                "memory",
            )
        }
        missing_role = json.loads(minimal_compatibility_lock_bytes())
        del missing_role["source_pins"]["openai_provider"]
        extra_role = json.loads(minimal_compatibility_lock_bytes())
        extra_role["source_pins"]["future_provider"] = {
            "commit": "f" * 40,
            "repository_id": "provider.future",
        }

        for label, value in {
            "stale-four-role": stale_four_role,
            "missing-role": missing_role,
            "extra-role": extra_role,
        }.items():
            with (
                self.subTest(label=label),
                self.assertRaisesRegex(NodeSnapshotError, "source-pin set"),
            ):
                snapshot_commands._validate_release_compatibility_lock_bytes(
                    canonical_json_bytes(value)
                )

    def test_create_refuses_a_non_private_home_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            home.chmod(0o755)

            with self.assertRaisesRegex(NodeSnapshotError, "mode 0700"):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=True,
                )

    def test_create_refuses_an_active_core_database_read_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            connection = sqlite3.connect(database_path(home), isolation_level=None)
            try:
                connection.execute("BEGIN")
                connection.execute("SELECT version FROM kernel_migrations LIMIT 1").fetchone()
                with self.assertRaisesRegex(NodeSnapshotError, "every process is stopped"):
                    create_node_snapshot(
                        app_home=home,
                        destination=root / "snapshot",
                        node_is_stopped=True,
                    )
            finally:
                connection.execute("ROLLBACK")
                connection.close()

    def test_create_refuses_a_detectable_sqlite_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            sidecar = database_path(home).with_name("branespace.sqlite3-journal")
            sidecar.write_bytes(b"stale or active journal")
            sidecar.chmod(0o600)

            with self.assertRaisesRegex(NodeSnapshotError, "SQLite sidecar"):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=True,
                )

    @unittest.skipUnless(hasattr(os, "symlink"), "symbolic links require a POSIX-like host")
    def test_create_refuses_a_symbolic_link_in_an_included_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            target = root / "outside"
            target.write_text("outside", encoding="utf-8")
            (home / "config" / "link").symlink_to(target)

            with self.assertRaisesRegex(NodeSnapshotError, "symbolic links"):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=True,
                )

    @unittest.skipUnless(hasattr(os, "link"), "hard links require a POSIX-like host")
    def test_create_refuses_a_hard_link_in_an_included_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            first = home / "config" / "first"
            second = home / "config" / "second"
            first.write_text("linked", encoding="utf-8")
            first.chmod(0o600)
            os.link(first, second)

            with self.assertRaisesRegex(NodeSnapshotError, "hard-linked"):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=True,
                )

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFOs require a POSIX-like host")
    def test_create_refuses_an_unsafe_file_type_in_an_included_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            os.mkfifo(home / "config" / "pipe", 0o600)

            with self.assertRaisesRegex(NodeSnapshotError, "unsafe file type"):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=True,
                )

    def test_create_refuses_a_corrupt_content_addressed_object(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            stored = LocalObjectStore(root=home / "objects").put(b"expected")
            digest = stored.object_id.value
            object_path = home / "objects" / "sha256" / digest[:2] / digest
            object_path.write_bytes(b"tampered")
            object_path.chmod(0o600)

            with self.assertRaisesRegex(NodeSnapshotError, "object filename or hash"):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=True,
                )

    def test_create_refuses_a_plugin_database_foreign_key_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._seed_full_home(root)
            plugin_path = plugin_database_path(home, plugin_id=_PLUGIN_ID)
            with closing(sqlite3.connect(plugin_path, isolation_level=None)) as connection:
                connection.execute("PRAGMA foreign_keys = OFF")
                connection.execute("INSERT INTO snapshot_children VALUES (2, 999, 'broken')")

            with self.assertRaisesRegex(NodeSnapshotError, "every process is stopped"):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=True,
                )

    def test_create_refuses_a_missing_previously_migrated_plugin_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._seed_full_home(root)
            plugin_database_path(home, plugin_id=_PLUGIN_ID).unlink()

            with self.assertRaisesRegex(NodeSnapshotError, "every process is stopped"):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=True,
                )

    def test_verify_refuses_payload_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._seed_full_home(root)
            snapshot = root / "snapshot"
            create_node_snapshot(
                app_home=home,
                destination=snapshot,
                node_is_stopped=True,
            )
            payload_file = snapshot / "home" / "config" / "node.json"
            payload_file.write_text("tampered\n", encoding="utf-8")
            payload_file.chmod(0o600)

            with self.assertRaisesRegex(NodeSnapshotError, "file inventory"):
                verify_node_snapshot(snapshot)

    def test_verify_reenumerates_the_snapshot_root_after_payload_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            snapshot = root / "snapshot"
            create_node_snapshot(
                app_home=home,
                destination=snapshot,
                node_is_stopped=True,
            )
            real_scan_tree = snapshot_queries._scan_tree
            payload_scan_count = 0

            def scan_then_add_root_entry(*args: object, **kwargs: object) -> object:
                nonlocal payload_scan_count
                result = real_scan_tree(*args, **kwargs)  # type: ignore[arg-type]
                payload_scan_count += 1
                if payload_scan_count == 2:
                    (snapshot / "late-root-entry").write_bytes(b"not in the manifest")
                return result

            with (
                patch.object(
                    snapshot_queries,
                    "_scan_tree",
                    side_effect=scan_then_add_root_entry,
                ),
                self.assertRaisesRegex(NodeSnapshotError, "snapshot root changed"),
            ):
                verify_node_snapshot(snapshot)

            self.assertEqual(payload_scan_count, 2)

    def test_verify_rereads_manifest_after_the_final_payload_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            snapshot = root / "snapshot"
            create_node_snapshot(
                app_home=home,
                destination=snapshot,
                node_is_stopped=True,
            )
            manifest_path = snapshot / "manifest.json"
            real_scan_tree = snapshot_queries._scan_tree
            payload_scan_count = 0

            def scan_then_rewrite_manifest(*args: object, **kwargs: object) -> object:
                nonlocal payload_scan_count
                result = real_scan_tree(*args, **kwargs)  # type: ignore[arg-type]
                payload_scan_count += 1
                if payload_scan_count == 2:
                    manifest = json.loads(manifest_path.read_bytes())
                    manifest["release"]["core_version"] = "changed-during-final-scan"
                    self._write_canonical_manifest(manifest_path, manifest)
                return result

            with (
                patch.object(
                    snapshot_queries,
                    "_scan_tree",
                    side_effect=scan_then_rewrite_manifest,
                ),
                self.assertRaisesRegex(NodeSnapshotError, "manifest changed"),
            ):
                verify_node_snapshot(snapshot)

            self.assertEqual(payload_scan_count, 2)

    def test_compatibility_lock_open_failure_closes_its_parent_descriptor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            compatibility_lock = Path(tmpdir) / "compatibility-lock.json"
            compatibility_lock.write_text('{"release":"fixture"}\n', encoding="utf-8")
            parent_descriptor = 97

            with (
                patch.object(
                    snapshot_commands,
                    "_open_directory",
                    return_value=parent_descriptor,
                ),
                patch.object(
                    snapshot_commands.os,
                    "open",
                    side_effect=OSError(errno.EIO, "open failed"),
                ),
                patch.object(snapshot_commands.os, "close") as close_descriptor,
                self.assertRaisesRegex(NodeSnapshotError, "could not be read safely"),
            ):
                snapshot_commands._sha256_stable_external_file(compatibility_lock)

            close_descriptor.assert_called_once_with(parent_descriptor)

    def test_compatibility_lock_change_during_validation_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            compatibility_lock = Path(tmpdir) / "compatibility-lock.json"
            contents = minimal_compatibility_lock_bytes()
            compatibility_lock.write_bytes(contents)
            real_validate = snapshot_commands._validate_release_compatibility_lock_bytes

            def validate_then_rewrite(value: bytes) -> None:
                real_validate(value)
                compatibility_lock.write_bytes(value + b" ")

            with (
                patch.object(
                    snapshot_commands,
                    "_validate_release_compatibility_lock_bytes",
                    side_effect=validate_then_rewrite,
                ),
                self.assertRaisesRegex(NodeSnapshotError, "changed during validation"),
            ):
                snapshot_commands._sha256_stable_external_file(compatibility_lock)

    def test_verify_refuses_a_crafted_sqlite_sidecar(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            snapshot = root / "snapshot"
            create_node_snapshot(
                app_home=home,
                destination=snapshot,
                node_is_stopped=True,
            )
            content = b"not a valid stopped-node sidecar"
            sidecar = snapshot / "home" / "data" / "branespace.sqlite3-wal"
            sidecar.write_bytes(content)
            sidecar.chmod(0o600)
            manifest_path = snapshot / "manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            manifest["files"].append(
                {
                    "mode": "0600",
                    "path": "data/branespace.sqlite3-wal",
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "size_bytes": len(content),
                }
            )
            manifest["files"].sort(key=lambda entry: entry["path"])
            self._write_canonical_manifest(manifest_path, manifest)

            with self.assertRaisesRegex(NodeSnapshotError, "SQLite sidecar"):
                verify_node_snapshot(snapshot)

    def test_verify_refuses_a_noncanonical_or_open_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            snapshot = root / "snapshot"
            create_node_snapshot(
                app_home=home,
                destination=snapshot,
                node_is_stopped=True,
            )
            manifest = snapshot / "manifest.json"
            manifest.chmod(0o600)

            with self.assertRaisesRegex(NodeSnapshotError, "mode 0400"):
                verify_node_snapshot(snapshot)

            value = json.loads(manifest.read_bytes())
            manifest.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
            manifest.chmod(0o400)
            with self.assertRaisesRegex(NodeSnapshotError, "canonical JSON"):
                verify_node_snapshot(snapshot)

            value["release"]["core_version"] = "\ud800"
            manifest.chmod(0o600)
            manifest.write_bytes(
                (
                    json.dumps(
                        value,
                        ensure_ascii=True,
                        separators=(",", ":"),
                        sort_keys=True,
                    )
                    + "\n"
                ).encode("utf-8")
            )
            manifest.chmod(0o400)
            with self.assertRaisesRegex(NodeSnapshotError, "canonical JSON"):
                verify_node_snapshot(snapshot)

    def test_verify_refuses_an_unclassified_payload_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            snapshot = root / "snapshot"
            create_node_snapshot(
                app_home=home,
                destination=snapshot,
                node_is_stopped=True,
            )
            manifest_path = snapshot / "manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            manifest["directories"].append({"mode": "0700", "path": "unclassified"})
            manifest["directories"].sort(key=lambda entry: entry["path"])
            self._write_canonical_manifest(manifest_path, manifest)
            (snapshot / "home" / "unclassified").mkdir(mode=0o700)

            with self.assertRaisesRegex(NodeSnapshotError, "unclassified home root"):
                verify_node_snapshot(snapshot)

    def test_create_and_restore_refuse_existing_destinations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            snapshot = root / "snapshot"
            snapshot.mkdir()
            with self.assertRaisesRegex(NodeSnapshotError, "must be absent"):
                create_node_snapshot(
                    app_home=home,
                    destination=snapshot,
                    node_is_stopped=True,
                )
            snapshot.rmdir()
            create_node_snapshot(
                app_home=home,
                destination=snapshot,
                node_is_stopped=True,
            )
            target = root / "restored"
            target.mkdir()
            with self.assertRaisesRegex(NodeSnapshotError, "must be absent"):
                restore_node_snapshot(snapshot_path=snapshot, app_home=target)

    def test_create_refuses_an_inventory_change_during_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._seed_full_home(root)
            real_copy = snapshot_commands._copy_scanned_file
            changed = False

            def copy_then_change(**kwargs: object) -> None:
                nonlocal changed
                real_copy(**kwargs)  # type: ignore[arg-type]
                if not changed:
                    changed = True
                    config = home / "config" / "node.json"
                    config.write_text("changed while copying\n", encoding="utf-8")
                    config.chmod(0o600)

            with (
                patch.object(snapshot_commands, "_copy_scanned_file", side_effect=copy_then_change),
                self.assertRaisesRegex(NodeSnapshotError, "changed"),
            ):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=True,
                )
            self.assertFalse((root / "snapshot").exists())
            self.assertFalse(any(root.glob(".snapshot.snapshot-*")))

    def test_create_reenumerates_the_home_root_after_included_root_scans(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = self._initialize_home(root / "home")
            real_scan_tree = snapshot_queries._scan_tree
            changed = False
            included_scan_count = 0

            def scan_then_add_home_root(*args: object, **kwargs: object) -> object:
                nonlocal changed, included_scan_count
                result = real_scan_tree(*args, **kwargs)  # type: ignore[arg-type]
                included_scan_count += 1
                if included_scan_count == 4 and not changed:
                    (home / "late-unclassified-root").mkdir(mode=0o700)
                    changed = True
                return result

            with (
                patch.object(
                    snapshot_queries,
                    "_scan_tree",
                    side_effect=scan_then_add_home_root,
                ),
                self.assertRaisesRegex(NodeSnapshotError, "home root changed"),
            ):
                create_node_snapshot(
                    app_home=home,
                    destination=root / "snapshot",
                    node_is_stopped=True,
                )

            self.assertTrue(changed)
            self.assertFalse((root / "snapshot").exists())

    def _initialize_home(self, home: Path) -> Path:
        ensure_home(home)
        initialize_database(home)
        return home

    def _seed_full_home(self, root: Path) -> Path:
        home = self._initialize_home(root / "home")
        config = home / "config" / "node.json"
        config.write_text("durable config\n", encoding="utf-8")
        config.chmod(0o600)
        LocalObjectStore(root=home / "objects").put(b"durable object")

        runtime_root = home / "runtime_artifacts"
        runtime_root.mkdir(mode=0o700)
        stage = runtime_root / "fixture"
        stage.mkdir(mode=0o700)
        runtime_file = stage / "runtime.py"
        runtime_file.write_text("x = 1\n", encoding="utf-8")
        runtime_file.chmod(0o400)
        stage.chmod(0o500)

        for relative_path, content in (
            ("logs/node.log", "excluded log"),
            ("runs/ephemeral", "excluded run"),
            ("secrets/raw-value", "excluded secret"),
        ):
            path = home / relative_path
            path.write_text(content, encoding="utf-8")
            path.chmod(0o600)

        plugin_path = plugin_database_path(home, plugin_id=_PLUGIN_ID)
        with closing(connect_plugin_database(plugin_path)) as connection:
            run_plugin_migrations(
                connection,
                plugin_id=_PLUGIN_ID,
                plugin_version="1.0.0",
                manifest_digest=_PLUGIN_MANIFEST_DIGEST,
                migrations=(_PLUGIN_V1_MIGRATION,),
            )
        with closing(connect_database(database_path(home))) as connection:
            SQLiteEventStore(connection).append(
                event_type="kernel.plugin.migration.succeeded",
                actor_id=None,
                source="kernel.plugins",
                payload={
                    "plugin_id": _PLUGIN_ID,
                    "name": "Snapshot Memory",
                    "version": "1.0.0",
                    "manifest_path": "/external/plugin.json",
                    "manifest_digest": _PLUGIN_MANIFEST_DIGEST,
                    "applied_count": 1,
                },
            )
        return home

    def _plugin_rows(self, home: Path) -> tuple[tuple[int, str], ...]:
        path = plugin_database_path(home, plugin_id=_PLUGIN_ID)
        with closing(sqlite3.connect(path)) as connection:
            return tuple(connection.execute("SELECT id, value FROM snapshot_parents ORDER BY id"))

    def _plugin_migration_count(self, home: Path) -> int:
        path = plugin_database_path(home, plugin_id=_PLUGIN_ID)
        with closing(sqlite3.connect(path)) as connection:
            row = connection.execute("SELECT COUNT(*) FROM branespace_plugin_migrations").fetchone()
        assert row is not None
        return int(row[0])

    def _plugin_table_exists(self, home: Path, table_name: str) -> bool:
        path = plugin_database_path(home, plugin_id=_PLUGIN_ID)
        with closing(sqlite3.connect(path)) as connection:
            row = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
        return row is not None

    def _write_canonical_manifest(self, path: Path, manifest: object) -> None:
        path.chmod(0o600)
        path.write_bytes(
            (
                json.dumps(
                    manifest,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                )
                + "\n"
            ).encode("utf-8")
        )
        path.chmod(0o400)


if __name__ == "__main__":
    unittest.main()
