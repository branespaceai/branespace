from __future__ import annotations

import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from textwrap import dedent

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadState,
)
from tests.integration.extensions.runtime_core.runtime_fixtures import (
    handlerless_provider_source,
    plugin_tree,
    write_chat_manifest,
)
from tests.support.extensions.runtime_loading import (
    activate_plugins,
    assert_no_plugin_origin_modules,
    load_runtime,
    write_runtime_module,
    write_runtime_package,
)
from tests.support.substrate.home import initialized_home


def _write_external_module(
    root: Path, module: Path, marker: str, *, registration: str = ""
) -> tuple[Path, Path]:
    imported = root / f"{marker}-imported"
    called = root / f"{marker}-called"
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_text(
        "from pathlib import Path\n"
        f"Path({str(imported)!r}).write_text('imported', encoding='utf-8')\n\n"
        "def register(context):\n"
        f"    Path({str(called)!r}).write_text('called', encoding='utf-8')\n" + registration,
        encoding="utf-8",
    )
    return imported, called


class PluginRuntimeLoadingTests(unittest.TestCase):
    def test_runtime_loading_isolates_dotted_module_cache_per_plugin_directory(self) -> None:
        with plugin_tree() as (root, plugin_root, cleanup):
            one_dir = plugin_root / "one"
            two_dir = plugin_root / "two"
            write_runtime_package(
                one_dir,
                "shared_runtime",
                "entry",
                handlerless_provider_source("fixture.one.chat"),
            )
            write_runtime_package(
                two_dir,
                "shared_runtime",
                "entry",
                handlerless_provider_source("fixture.two.chat"),
            )
            one_path = write_chat_manifest(
                one_dir, "ai.branespace.fixture.one", "shared_runtime.entry:register"
            )
            two_path = write_chat_manifest(
                two_dir, "ai.branespace.fixture.two", "shared_runtime.entry:register"
            )
            app_home = initialized_home(root)
            activate_plugins(app_home, one_path, two_path)

            result = load_runtime(app_home, plugin_root, cleanup)

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.one.chat", "fixture.two.chat"),
        )
        self.assertEqual(
            {
                descriptor.provider_id: descriptor.provider_plugin_id
                for descriptor in result.active_capabilities.descriptors_for("model.chat.infer")
            },
            {
                "fixture.one.chat": "ai.branespace.fixture.one",
                "fixture.two.chat": "ai.branespace.fixture.two",
            },
        )
        self.assertEqual(
            {item.plugin_id: (item.state, item.provider_ids) for item in result.plugin_results},
            {
                "ai.branespace.fixture.one": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.one.chat",),
                ),
                "ai.branespace.fixture.two": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.two.chat",),
                ),
            },
        )

    def test_package_runtime_entrypoint_supports_plugin_local_lazy_import(
        self,
    ) -> None:
        with plugin_tree() as (root, plugin_root, cleanup):
            plugin_dir = plugin_root / "lazy"
            write_runtime_package(
                plugin_dir,
                "runtime_pkg",
                "entry",
                "\n".join(
                    [
                        "def register(context):",
                        "    from .helper import provider_id",
                        "    context.provide_capability(",
                        "        provider_id=provider_id,",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            (plugin_dir / "runtime_pkg" / "helper.py").write_text(
                "provider_id = 'fixture.lazy.chat'\n",
                encoding="utf-8",
            )
            manifest_path = write_chat_manifest(
                plugin_dir, "ai.branespace.fixture.lazy", "runtime_pkg.entry:register"
            )
            app_home = initialized_home(root)
            activate_plugins(app_home, manifest_path)

            result = load_runtime(app_home, plugin_root, cleanup)

            self.assertNotIn(str(plugin_dir), sys.path)
            assert_no_plugin_origin_modules(
                ("runtime_pkg", "runtime_pkg.entry", "runtime_pkg.helper"),
                (plugin_dir,),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.lazy.chat",),
        )
        self.assertEqual(len(result.plugin_results), 1)
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(result.plugin_results[0].provider_ids, ("fixture.lazy.chat",))

    def test_runtime_loading_restores_sys_path_after_runtime_mutation(self) -> None:
        with plugin_tree() as (root, plugin_root, cleanup):
            plugin_dir = plugin_root / "path-mutating"
            (plugin_dir / "helpers").mkdir(parents=True, exist_ok=True)
            write_runtime_module(
                plugin_dir,
                "path_mutating_runtime",
                "\n".join(
                    [
                        "import sys",
                        "from pathlib import Path",
                        "",
                        "def register(context):",
                        "    plugin_dir = Path(__file__).parent",
                        "    sys.path.insert(0, str(plugin_dir))",
                        "    sys.path.insert(0, str(plugin_dir / 'helpers'))",
                        "    context.provide_capability(",
                        "        provider_id='fixture.path_mutating.chat',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_chat_manifest(
                plugin_dir, "ai.branespace.fixture.path_mutating", "path_mutating_runtime:register"
            )
            app_home = initialized_home(root)
            activate_plugins(app_home, manifest_path)

            original_sys_path = tuple(sys.path)
            try:
                result = load_runtime(app_home, plugin_root, cleanup)

                self.assertEqual(tuple(sys.path), original_sys_path)
            finally:
                sys.path[:] = original_sys_path

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.path_mutating.chat",),
        )
        self.assertEqual(len(result.plugin_results), 1)
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(
            result.plugin_results[0].provider_ids,
            ("fixture.path_mutating.chat",),
        )

    def test_runtime_loading_isolates_lazy_helper_imports_per_plugin_directory(
        self,
    ) -> None:
        with plugin_tree() as (root, plugin_root, cleanup):
            one_dir = plugin_root / "one"
            two_dir = plugin_root / "two"
            for plugin_dir, provider_id in (
                (one_dir, "fixture.lazy_one.chat"),
                (two_dir, "fixture.lazy_two.chat"),
            ):
                write_runtime_package(
                    plugin_dir,
                    "runtime_pkg",
                    "entry",
                    "\n".join(
                        [
                            "def handle(_request):",
                            "    from .helper import provider_id",
                            "    return provider_id",
                            "",
                            "def register(context):",
                            "    from .helper import provider_id",
                            "    context.provide_capability(",
                            "        provider_id=provider_id,",
                            "        capability_name='model.chat.infer',",
                            "        risk_class='low',",
                            "        handler=handle,",
                            "    )",
                            "",
                        ]
                    ),
                )
                (plugin_dir / "runtime_pkg" / "helper.py").write_text(
                    f"provider_id = '{provider_id}'\n",
                    encoding="utf-8",
                )
            one_path = write_chat_manifest(
                one_dir, "ai.branespace.fixture.lazy_one", "runtime_pkg.entry:register"
            )
            two_path = write_chat_manifest(
                two_dir, "ai.branespace.fixture.lazy_two", "runtime_pkg.entry:register"
            )
            app_home = initialized_home(root)
            activate_plugins(app_home, one_path, two_path)

            result = load_runtime(app_home, plugin_root, cleanup)

            self.assertNotIn(str(one_dir), sys.path)
            self.assertNotIn(str(two_dir), sys.path)
            assert_no_plugin_origin_modules(
                ("runtime_pkg", "runtime_pkg.entry", "runtime_pkg.helper"),
                (one_dir, two_dir),
            )
            handler_results = {
                handler.provider_id: handler.handler(object())
                for handler in result.provider_handlers
            }
            assert_no_plugin_origin_modules(
                ("runtime_pkg", "runtime_pkg.entry", "runtime_pkg.helper"),
                (one_dir, two_dir),
            )

        self.assertEqual(
            result.active_capabilities.providers_for("model.chat.infer"),
            ("fixture.lazy_one.chat", "fixture.lazy_two.chat"),
        )
        self.assertEqual(
            {
                descriptor.provider_id: descriptor.provider_plugin_id
                for descriptor in result.active_capabilities.descriptors_for("model.chat.infer")
            },
            {
                "fixture.lazy_one.chat": "ai.branespace.fixture.lazy_one",
                "fixture.lazy_two.chat": "ai.branespace.fixture.lazy_two",
            },
        )
        self.assertEqual(
            handler_results,
            {
                "fixture.lazy_one.chat": "fixture.lazy_one.chat",
                "fixture.lazy_two.chat": "fixture.lazy_two.chat",
            },
        )
        self.assertEqual(
            {item.plugin_id: (item.state, item.provider_ids) for item in result.plugin_results},
            {
                "ai.branespace.fixture.lazy_one": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.lazy_one.chat",),
                ),
                "ai.branespace.fixture.lazy_two": (
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.lazy_two.chat",),
                ),
            },
        )

    def _assert_provider_conflict(
        self,
        *plugins: tuple[str, str, str],
        survivor: tuple[str, str],
        rejected: tuple[str, ...],
        conflict_id: str,
        reason: str = "provider is already registered",
    ) -> None:
        with plugin_tree() as (root, plugin_root, cleanup):
            manifests = []
            for directory, plugin_id, source in plugins:
                plugin_dir = plugin_root / directory
                write_runtime_module(plugin_dir, "runtime", source)
                manifests.append(write_chat_manifest(plugin_dir, plugin_id, "runtime:register"))
            app_home = initialized_home(root)
            activate_plugins(app_home, *manifests)
            result = load_runtime(app_home, plugin_root, cleanup)

        valid_plugin, valid_provider = survivor
        registry = result.active_capabilities
        self.assertEqual(registry.providers_for("model.chat.infer"), (valid_provider,))
        self.assertEqual(
            {
                item.provider_id: item.provider_plugin_id
                for item in registry.descriptors_for("model.chat.infer")
            },
            {valid_provider: valid_plugin},
        )
        results = {item.plugin_id: item for item in result.plugin_results}
        self.assertEqual(results[valid_plugin].state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(results[valid_plugin].provider_ids, (valid_provider,))
        for plugin_id in rejected:
            item = results[plugin_id]
            self.assertEqual(item.state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION)
            self.assertEqual(item.provider_ids, ())
            self.assertIn(reason, item.detail)
            self.assertIn(conflict_id, item.detail)

    def test_runtime_loading_duplicate_provider_ids_fail_only_involved_plugins(
        self,
    ) -> None:
        valid = handlerless_provider_source("fixture.valid.chat")
        duplicate = handlerless_provider_source("fixture.duplicate.chat")
        self._assert_provider_conflict(
            ("valid", "ai.branespace.fixture.valid", valid),
            ("duplicate-a", "ai.branespace.fixture.duplicate_a", duplicate),
            ("duplicate-b", "ai.branespace.fixture.duplicate_b", duplicate),
            survivor=("ai.branespace.fixture.valid", "fixture.valid.chat"),
            rejected=("ai.branespace.fixture.duplicate_a", "ai.branespace.fixture.duplicate_b"),
            conflict_id="fixture.duplicate.chat",
        )

    def test_runtime_loading_same_plugin_duplicate_provider_ids_fail_that_plugin_only(
        self,
    ) -> None:
        valid = handlerless_provider_source("fixture.valid.chat")
        duplicate = dedent(
            """\
            def register(context):
                for _ in range(2):
                    context.provide_capability(
                        provider_id='fixture.same_duplicate.chat',
                        capability_name='model.chat.infer',
                        risk_class='low',
                    )
            """
        )
        self._assert_provider_conflict(
            ("valid", "ai.branespace.fixture.valid", valid),
            ("same-duplicate", "ai.branespace.fixture.same_duplicate", duplicate),
            survivor=("ai.branespace.fixture.valid", "fixture.valid.chat"),
            rejected=("ai.branespace.fixture.same_duplicate",),
            conflict_id="fixture.same_duplicate.chat",
        )

    def test_runtime_loading_provider_id_collision_fails_only_descriptor_owner(
        self,
    ) -> None:
        valid = handlerless_provider_source("fixture.valid_collision.chat")
        collision = handlerless_provider_source("ai.branespace.fixture.valid_collision")
        self._assert_provider_conflict(
            ("valid-collision", "ai.branespace.fixture.valid_collision", valid),
            ("bad-collision", "ai.branespace.fixture.bad_collision", collision),
            survivor=("ai.branespace.fixture.valid_collision", "fixture.valid_collision.chat"),
            rejected=("ai.branespace.fixture.bad_collision",),
            conflict_id="ai.branespace.fixture.valid_collision",
            reason="provider id conflicts with active plugin",
        )

    def _assert_failed_import(self, result: PluginRuntimeLoadingResult, plugin_id: str) -> str:
        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(len(result.plugin_results), 1)
        item = result.plugin_results[0]
        self.assertEqual(item.plugin_id, plugin_id)
        self.assertIs(item.state, PluginRuntimeLoadState.FAILED_IMPORT)
        self.assertEqual(item.provider_ids, ())
        return item.detail

    def _load_with_external_path(
        self, root: Path, plugin_root: Path, cleanup: ExitStack, manifest: Path
    ) -> PluginRuntimeLoadingResult:
        app_home = initialized_home(root)
        activate_plugins(app_home, manifest)
        original_sys_path = tuple(sys.path)
        sys.path.insert(0, str(root / "external"))
        try:
            return load_runtime(app_home, plugin_root, cleanup)
        finally:
            sys.path[:] = original_sys_path

    def test_runtime_loading_rejects_non_plugin_local_entrypoint_without_importing(
        self,
    ) -> None:
        with plugin_tree() as (root, plugin_root, cleanup):
            imported, called = _write_external_module(
                root, root / "external" / "external_runtime.py", "external"
            )
            manifest = write_chat_manifest(
                plugin_root / "activated",
                "ai.branespace.fixture.external_entrypoint",
                "external_runtime:register",
            )
            result = self._load_with_external_path(root, plugin_root, cleanup, manifest)
            self.assertFalse(imported.exists())
            self.assertFalse(called.exists())

        detail = self._assert_failed_import(result, "ai.branespace.fixture.external_entrypoint")
        self.assertEqual(
            detail, "runtime entrypoint module is absent from the activated plugin runtime."
        )

    def test_runtime_loading_rejects_namespace_package_entrypoint_escape(
        self,
    ) -> None:
        with plugin_tree() as (root, plugin_root, cleanup):
            plugin_dir = plugin_root / "activated"
            write_runtime_module(
                plugin_dir / "runtime_pkg",
                "entry",
                handlerless_provider_source("fixture.plugin_local_namespace.chat"),
            )
            external = root / "external" / "runtime_pkg"
            external.mkdir(parents=True)
            (external / "__init__.py").write_text("", encoding="utf-8")
            imported, called = _write_external_module(
                root,
                external / "entry.py",
                "external-namespace",
                registration=(
                    "    context.provide_capability(\n"
                    "        provider_id='fixture.external_namespace.chat',\n"
                    "        capability_name='model.chat.infer',\n"
                    "        risk_class='low',\n"
                    "    )\n"
                ),
            )
            manifest = write_chat_manifest(
                plugin_dir, "ai.branespace.fixture.namespace_escape", "runtime_pkg.entry:register"
            )
            result = self._load_with_external_path(root, plugin_root, cleanup, manifest)
            self.assertFalse(imported.exists())
            self.assertFalse(called.exists())

        detail = self._assert_failed_import(result, "ai.branespace.fixture.namespace_escape")
        self.assertIn("runtime entrypoint module", detail)
        self.assertIn("expected plugin-local file", detail)

    def test_runtime_loading_rejects_symlinked_parent_package_init_escape(
        self,
    ) -> None:
        with plugin_tree() as (root, plugin_root, cleanup):
            plugin_dir = plugin_root / "activated"
            plugin_runtime_dir = plugin_dir / "runtime_pkg"
            plugin_runtime_dir.mkdir(parents=True)
            (plugin_runtime_dir / "entry.py").write_text(
                handlerless_provider_source("fixture.symlink_parent.chat"),
                encoding="utf-8",
            )
            external_init_marker = root / "external-init-imported"
            external_init = root / "external_init.py"
            external_init.write_text(
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"Path({str(external_init_marker)!r}).write_text(",
                        "    'imported',",
                        "    encoding='utf-8',",
                        ")",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            try:
                (plugin_runtime_dir / "__init__.py").symlink_to(external_init)
            except (NotImplementedError, OSError) as exc:
                self.skipTest(f"symlink creation is unavailable: {exc}")

            manifest_path = write_chat_manifest(
                plugin_dir,
                "ai.branespace.fixture.symlink_parent_escape",
                "runtime_pkg.entry:register",
            )
            app_home = initialized_home(root)
            activate_plugins(app_home, manifest_path)

            result = load_runtime(app_home, plugin_root, cleanup)

            self.assertFalse(external_init_marker.exists())

        detail = self._assert_failed_import(result, "ai.branespace.fixture.symlink_parent_escape")
        self.assertIn("parent package", detail)
        self.assertIn("plugin-local package", detail)

    def test_runtime_loading_reports_import_failure_without_active_provider(self) -> None:
        with plugin_tree() as (root, plugin_root, cleanup):
            plugin_dir = plugin_root / "broken"
            manifest_path = write_chat_manifest(
                plugin_dir, "ai.branespace.fixture.broken", "missing_runtime:register"
            )
            app_home = initialized_home(root)
            activate_plugins(app_home, manifest_path)

            result = load_runtime(app_home, plugin_root, cleanup)

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_IMPORT)
