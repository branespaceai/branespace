"""Actual Windows provider acquired from a disposable signed HTTP repository."""

from __future__ import annotations

from branespace.app.runtime.registry_acquisition.archive import package_bytes
from branespace.app.runtime.registry_acquisition.profile import digest
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.registry_acquisition.commands import (
    acquire_plugin,
    reconcile_install,
    trust_acquisition,
)
from branespace.app.services.extensions.registry_acquisition.sources import acquired_source_roots
from branespace.app.services.extensions.registry_sources import (
    create_plugin_registry_source,
    probe_plugin_registry_source,
)
from branespace.kernel.services.extensions.registry_acquisition.facts import read_state
from tests.integration.extensions.registry_sources.test_plugin_registry_source_services import (
    _discovery,
    _FakeTransport,
    _json_response,
)
from tests.integration.extensions.registry_sources.test_registry_acquisition import test_fetcher
from tests.unit.app.services.registry_acquisition.repository_fixture import (
    REGISTRY,
    SignedRepository,
    example_package,
)

from . import test_lifecycle as lifecycle


class NativeWindowsRegistryLifecycleTests(lifecycle.NativeWindowsPluginLifecycleTests):
    def _install(self, home, roots, manifest):
        source = roots[1] / "provider.computer.local_windows"
        contents = {name: (source / name).read_bytes() for name in manifest["runtime_artifacts"]}
        contents["plugin.json"] = (source / "plugin.json").read_bytes()
        contents["LICENSE"] = (roots[1].parent / "LICENSE").read_bytes()
        raw = package_bytes(contents)
        _, release, _ = example_package()
        release.update(
            pluginId=manifest["id"],
            version=manifest["version"],
            name=manifest["name"],
            manifestSha256=digest(contents["plugin.json"]),
            package={
                "target": f"packages/{digest(raw)}.bspkg",
                "sha256": digest(raw),
                "sizeBytes": len(raw),
            },
            files=[
                {"path": name, "sha256": digest(value), "sizeBytes": len(value)}
                for name, value in sorted(contents.items())
            ],
        )
        release["compatibility"].update(platforms=["win32"], architectures=["x86_64"])
        repository = SignedRepository(package=(raw, release, contents))
        provider = select_core_storage(home).plugin_configuration_storage()
        with repository.serve() as origin:
            discovery = _discovery(origin=origin, registry_id=REGISTRY)

            def transport():
                return _FakeTransport([_json_response(discovery)])

            probe = probe_plugin_registry_source(
                base_url=origin,
                allow_insecure_http=True,
                command_origin="local.cli",
                transport=transport(),
            )
            created = create_plugin_registry_source(
                home=home,
                kind="custom",
                base_url=origin,
                display_name="Disposable Windows provider registry",
                enabled=True,
                priority=0,
                allow_insecure_http=True,
                expected_registry_id=REGISTRY,
                expected_identity_digest=probe.identity_digest,
                command_origin="local.cli",
                transport=transport(),
            )

            def arguments():
                with provider.session(readonly=True) as session, session.read_snapshot():
                    current = session.registry_sources.get(created.source.source_id)
                return {
                    "home": home,
                    "source_id": current.source_id,
                    "expected_revision": current.revision,
                    "command_origin": "local.cli",
                    "storage_provider": provider,
                }

            trust_acquisition(
                **arguments(),
                expected_root_sha256=digest(repository.bootstrap),
                fetcher_factory=test_fetcher,
            )
            coordinate = {"plugin_id": manifest["id"], "version": manifest["version"]}
            installed = acquire_plugin(**arguments(), **coordinate, fetcher_factory=test_fetcher)
            self.assertEqual(installed["state"], "installed")
            self.assertFalse(installed["activation_changed"])
            with provider.session(readonly=True) as session, session.read_snapshot():
                record = session.lifecycle.get(manifest["id"])
                state = read_state(session, session.registry_sources.get(created.source.source_id))
            self.assertEqual(record.state.value, "installed")
            self.assertEqual(len(state.receipts), 1)
            receipt = state.receipts[(manifest["id"], manifest["version"])]
            self.assertEqual(record.source_root, receipt["source_root"])
            self.assertEqual(record.manifest_path, receipt["manifest_path"])
            self.assertEqual(
                state.receipts[(manifest["id"], manifest["version"])]["package_sha256"], digest(raw)
            )
            provider = select_core_storage(home).plugin_configuration_storage()
            repository.files.clear()
            requests = list(repository.requests)
            self.assertEqual(reconcile_install(**arguments(), **coordinate)["state"], "installed")
            self.assertEqual(repository.requests, requests)
            acquired = acquired_source_roots(home, (), storage_provider=provider)
            self.assertEqual(len(acquired), 1)
            self.assertNotIn(acquired[0], roots)
        # Subsequent activation, execution and remount see only the acquired
        # catalog and Core's inert contract catalog. The HTTP server is gone.
        return (roots[0], *acquired)
