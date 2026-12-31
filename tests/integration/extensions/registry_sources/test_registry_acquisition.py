"""Disposable selected-database rehearsal with real signed HTTP downloads."""

import json
import os
import shutil
import tempfile
import unittest
from functools import partial
from itertools import count
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.manifest_io import load_plugin_manifest, source_path_for_io
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.runtime.registry_acquisition.profile import (
    COMMUNITY_PROFILE,
    PROFILE,
    AcquisitionRejected,
    RegistryInstallSourceConflict,
    digest,
    encode,
)
from branespace.app.runtime.registry_acquisition.transport import RegistryFetcher
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
    uninstall_plugin,
)
from branespace.app.services.extensions.registry_acquisition import sources
from branespace.app.services.extensions.registry_acquisition.commands import (
    acquire_plugin,
    probe_acquisition,
    reconcile_install,
    trust_acquisition,
)
from branespace.app.services.extensions.registry_sources import (
    create_plugin_registry_source,
    delete_plugin_registry_source,
    probe_plugin_registry_source,
    replace_plugin_registry_source,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.services.commands import CommandPolicyDenied
from branespace.kernel.services.extensions.registry_acquisition.facts import (
    AcquisitionAuthorityError,
    read_state,
)
from tests.support.substrate.home import initialized_home
from tests.unit.app.services.registry_acquisition.repository_fixture import (
    PLUGIN,
    REGISTRY,
    VERSION,
    SignedRepository,
    example_package,
    fixture_package,
)

from .test_plugin_registry_source_services import _discovery, _FakeTransport, _json_response


def test_fetcher(origin):
    return RegistryFetcher(origin, allow_test_loopback=True)


class RegistryAcquisitionTests(unittest.TestCase):
    def setUp(self):
        root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="brane-acquisition-"))
        ).resolve()
        if os.name == "nt":
            self.addCleanup(shutil.rmtree, source_path_for_io(root))
        self.home = initialized_home(root)
        selected = self.enterContext(select_core_storage(self.home))
        self.provider = selected.plugin_configuration_storage()
        self.repository = SignedRepository()
        self.origin = self.enterContext(self.repository.serve())
        self.select_source(_discovery(origin=self.origin, registry_id=REGISTRY), kind="custom")

    def select_source(self, discovery, *, kind):
        origin = discovery["origin"]
        probe = probe_plugin_registry_source(
            base_url=origin,
            allow_insecure_http=origin.startswith("http://"),
            command_origin="local.cli",
            transport=_FakeTransport([_json_response(discovery)]),
        )
        created = create_plugin_registry_source(
            home=self.home,
            storage_provider=self.provider,
            kind=kind,
            base_url=origin,
            display_name="Disposable registry",
            enabled=True,
            priority=0,
            allow_insecure_http=origin.startswith("http://"),
            expected_registry_id=discovery["id"],
            expected_identity_digest=probe.identity_digest,
            command_origin="local.cli",
            transport=_FakeTransport([_json_response(discovery)]),
        )
        self.source_id = created.source.source_id

    def source(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.registry_sources.get(self.source_id)

    def arguments(self):
        return {
            "home": self.home,
            "source_id": self.source_id,
            "expected_revision": self.source().revision,
            "command_origin": "local.cli",
            "storage_provider": self.provider,
        }

    def trust(self, fetcher_factory=test_fetcher):
        return trust_acquisition(
            **self.arguments(),
            expected_root_sha256=digest(self.repository.bootstrap),
            fetcher_factory=fetcher_factory,
        )

    def acquire(self, fetcher_factory=test_fetcher):
        return acquire_plugin(
            **self.arguments(), plugin_id=PLUGIN, version=VERSION, fetcher_factory=fetcher_factory
        )

    def test_real_download_install_restart_and_no_implicit_activation(self):
        probe = probe_acquisition(**self.arguments(), fetcher_factory=test_fetcher)
        self.assertEqual(probe["root_sha256"], digest(self.repository.bootstrap))
        self.trust()
        with patch(
            "branespace.app.services.onboarding.provider_catalog.onboarding_provider_policy",
            side_effect=AssertionError("Ordinary acquisition must not depend on onboarding."),
        ):
            result = self.acquire()
        self.assertEqual(result["state"], "installed")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            lifecycle = session.lifecycle.get(PLUGIN)
            state = read_state(session, session.registry_sources.get(self.source_id))
        self.assertEqual(lifecycle.state.value, "installed")
        self.assertEqual(len(state.receipts), 1)
        self.assertEqual(load_plugin_manifest(lifecycle.manifest_path).id, PLUGIN)
        from branespace.app.services.extensions.registry_acquisition.sources import (
            acquired_source_roots,
        )

        self.assertEqual(
            acquired_source_roots(self.home, (), storage_provider=self.provider),
            (Path(lifecycle.source_root),),
        )

        # New composition reconstructs canonical receipt state. Local reconciliation
        # performs no network operation, even when the remote repository is absent.
        selected = self.enterContext(select_core_storage(self.home))
        self.provider = selected.plugin_configuration_storage()
        self.repository.files.clear()
        before = list(self.repository.requests)
        repeated = reconcile_install(**self.arguments(), plugin_id=PLUGIN, version=VERSION)
        self.assertEqual(repeated["state"], "installed")
        self.assertEqual(self.repository.requests, before)

    def test_same_release_can_be_reacquired_after_metadata_renewal(self):
        self.trust()
        first = self.acquire()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            original = read_state(session, session.registry_sources.get(self.source_id))
        self.repository.publish(version=2)

        repeated = self.acquire()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            renewed = read_state(session, session.registry_sources.get(self.source_id))
            lifecycle = session.lifecycle.get(PLUGIN)
        self.assertEqual(repeated["package_sha256"], first["package_sha256"])
        self.assertEqual(repeated["state"], "installed")
        self.assertFalse(repeated["activation_changed"])
        self.assertEqual(lifecycle.state.value, "installed")
        self.assertEqual(len(renewed.receipts), 1)
        before, after = original.receipts[(PLUGIN, VERSION)], renewed.receipts[(PLUGIN, VERSION)]
        for name in ("source_root", "package_sha256", "manifest_sha256", "release_sha256"):
            self.assertEqual(after[name], before[name])
        self.assertEqual(after["metadata"], renewed.high_water)
        self.assertEqual(after["metadata"]["targets"]["version"], 2)

    def install_local_release(self, version, *, local_root=None):
        local_root = local_root or self.home / "starter"
        local_plugin = local_root / PLUGIN
        for name, data in self.repository.contents.items():
            target = local_plugin / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(data)
        manifest_path = local_plugin / "plugin.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["version"] = version
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        args = dict(
            home=self.home,
            plugin_id=PLUGIN,
            plugin_source_roots=(local_root,),
            storage_provider=provider,
            command_origin="local.cli",
        )
        install_plugin(**args)
        enable_plugin(**args)
        self.assertTrue(activate_plugin(**args).activated)
        with self.provider.session(readonly=True) as db:
            return db.lifecycle.get(PLUGIN)

    def test_registry_install_preserves_an_enabled_local_source_before_download(self):
        self.trust()
        requests = list(self.repository.requests)
        for local_version in ("0.0.9", VERSION):
            with self.subTest(local_version=local_version):
                before = self.install_local_release(local_version)
                with self.assertRaises(RegistryInstallSourceConflict):
                    self.acquire()
                self.assertEqual(self.repository.requests, requests)
                with self.provider.session(readonly=True) as db:
                    self.assertEqual(db.lifecycle.get(PLUGIN), before)
                    state = read_state(db, db.registry_sources.get(self.source_id))
                    self.assertEqual(state.receipts, {})

    def test_source_under_registry_storage_without_a_receipt_remains_a_local_install(self):
        from branespace.app.runtime.registry_acquisition.custody import PackageCustody

        self.trust()
        unowned = PackageCustody(self.home).source_root("e" * 64)
        before = self.install_local_release(VERSION, local_root=unowned)
        requests = list(self.repository.requests)
        with self.assertRaises(RegistryInstallSourceConflict):
            self.acquire()
        self.assertEqual(self.repository.requests, requests)
        with self.provider.session(readonly=True) as db:
            self.assertEqual(db.lifecycle.get(PLUGIN), before)

    def test_local_install_after_acquisition_prevents_replacement_and_reconciliation(self):
        from branespace.app.services.extensions.management.lifecycle.admission import (
            PluginLifecycleAdmission,
        )

        self.trust()
        admission = PluginLifecycleAdmission()
        original = admission.change_plugin
        local = None

        def competing_install(operation, *args):
            nonlocal local
            local = self.install_local_release(VERSION)
            return original(operation, *args)

        with (
            patch.object(admission, "change_plugin", side_effect=competing_install),
            self.assertRaises(RegistryInstallSourceConflict),
        ):
            acquire_plugin(
                **self.arguments(),
                plugin_id=PLUGIN,
                version=VERSION,
                fetcher_factory=test_fetcher,
                lifecycle_admission=admission,
            )
        requests = list(self.repository.requests)
        with self.assertRaises(RegistryInstallSourceConflict):
            reconcile_install(**self.arguments(), plugin_id=PLUGIN, version=VERSION)
        self.assertEqual(self.repository.requests, requests)
        with self.provider.session(readonly=True) as db:
            self.assertIsNotNone(local)
            self.assertEqual(db.lifecycle.get(PLUGIN), local)
            state = read_state(db, db.registry_sources.get(self.source_id))
            self.assertIn((PLUGIN, VERSION), state.receipts)

    def test_cli_and_http_report_the_existing_local_source(self):
        from contextlib import redirect_stderr
        from io import StringIO

        from fastapi.testclient import TestClient

        from branespace.app.cli.main import main
        from branespace.app.server.features.extensions.plugin_registry_sources.composition import (
            AppPluginRegistrySourceEndpoint,
        )
        from branespace.app.services.extensions.management.lifecycle.admission import (
            PluginLifecycleAdmission,
        )
        from tests.integration.extensions.registry.test_http_plugin_registry_sources import (
            AUTHORIZATION,
            PATH,
            route_app,
        )

        self.trust()
        original = self.install_local_release(VERSION)
        revision = self.source().revision
        error = StringIO()
        with redirect_stderr(error):
            code = main(
                [
                    "plugin-registries",
                    "install",
                    self.source_id,
                    PLUGIN,
                    "--version",
                    VERSION,
                    "--expected-revision",
                    revision,
                    "--home",
                    str(self.home),
                ]
            )
        self.assertNotEqual(code, 0)
        self.assertIn(str(RegistryInstallSourceConflict()), error.getvalue())
        endpoint = AppPluginRegistrySourceEndpoint(
            app_home=self.home,
            storage_provider=self.provider,
            lifecycle_admission=PluginLifecycleAdmission(),
        )
        with TestClient(route_app(endpoint)) as client:
            response = client.post(
                f"{PATH}/{self.source_id}/acquisition/install",
                headers=AUTHORIZATION,
                json={"plugin_id": PLUGIN, "version": VERSION, "expected_revision": revision},
            )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn(str(RegistryInstallSourceConflict()), response.text)
        with self.provider.session(readonly=True) as db:
            self.assertEqual(db.lifecycle.get(PLUGIN), original)

    def test_a_registry_owned_install_can_take_an_explicit_new_package(self):
        self.trust()
        self.acquire()
        self.repository.package, self.repository.release, self.repository.contents = (
            example_package("0.1.1")
        )
        self.repository.publish(version=2)
        result = acquire_plugin(
            **self.arguments(), plugin_id=PLUGIN, version="0.1.1", fetcher_factory=test_fetcher
        )
        self.assertEqual(result["state"], "installed")
        self.assertEqual(result["version"], "0.1.1")
        with self.provider.session(readonly=True) as db:
            self.assertEqual(db.lifecycle.get(PLUGIN).version, "0.1.1")

    def test_acquisition_requires_separate_trust(self):
        with self.assertRaises(AcquisitionAuthorityError):
            self.acquire()
        self.assertEqual(self.repository.requests, [])

    def fail_storage_close(self):
        selected = select_core_storage(self.home)
        close = type(selected).close

        def failed_close(owner):
            close(owner)
            raise CoreStorageUnavailable("synthetic cleanup failure")

        self.enterContext(
            patch(
                "branespace.app.runtime.storage.selection.select_core_storage",
                return_value=selected,
            )
        )
        self.enterContext(patch.object(type(selected), "close", failed_close))
        return selected.plugin_configuration_storage().connection_owner

    def test_owned_trust_preserves_acknowledged_result_when_cleanup_fails(self):
        owner = self.fail_storage_close()
        with self.assertLogs("branespace.app.runtime.storage.selection", level="WARNING") as logs:
            result = trust_acquisition(
                **(self.arguments() | {"storage_provider": None}),
                expected_root_sha256=digest(self.repository.bootstrap),
                fetcher_factory=test_fetcher,
            )
        self.assertTrue(result["changed"])
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn("synthetic", logs.output[0])
        self.assertTrue(owner.state().closed)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            state = read_state(session, session.registry_sources.get(self.source_id))
        self.assertIsNotNone(state.binding_id)

    def test_owned_trust_keeps_original_body_failure_when_cleanup_also_fails(self):
        owner = self.fail_storage_close()
        with self.assertRaises(AcquisitionRejected) as rejected:
            trust_acquisition(
                **(self.arguments() | {"storage_provider": None}),
                expected_root_sha256="0" * 64,
                fetcher_factory=test_fetcher,
            )
        self.assertIn(
            "Selected storage cleanup could not be confirmed.", rejected.exception.__notes__
        )
        self.assertTrue(owner.state().closed)

    def test_untrusted_origin_denied_before_storage_or_network(self):
        with patch(
            "branespace.app.services.extensions.registry_acquisition.commands.plugin_configuration_storage_scope"
        ) as storage:
            with self.assertRaises(CommandPolicyDenied):
                acquire_plugin(
                    home=self.home,
                    source_id=self.source_id,
                    expected_revision=self.source().revision,
                    plugin_id=PLUGIN,
                    version=VERSION,
                    command_origin="remote.http",
                )
            storage.assert_not_called()

    def disable_source(self):
        current = self.source()
        replace_plugin_registry_source(
            home=self.home,
            source_id=self.source_id,
            expected_revision=current.revision,
            display_name=current.document.display_name,
            enabled=False,
            priority=0,
            command_origin="local.cli",
        )

    def test_source_revision_and_disablement_fence_download(self):
        self.trust()
        stale = self.arguments()
        self.disable_source()
        before = list(self.repository.requests)
        with self.assertRaises(AcquisitionAuthorityError):
            acquire_plugin(**stale, plugin_id=PLUGIN, version=VERSION, fetcher_factory=test_fetcher)
        self.assertEqual(before, self.repository.requests)

    def test_modified_custody_is_rejected_after_restart(self):
        self.trust()
        self.acquire()
        with self.provider.session(readonly=True) as session:
            record = session.lifecycle.get(PLUGIN)
        Path(record.manifest_path).write_text("{}")
        with self.assertRaises(AcquisitionRejected):
            reconcile_install(**self.arguments(), plugin_id=PLUGIN, version=VERSION)

    def test_missing_metadata_fails_closed_before_network(self):
        self.trust()
        root_cache = (
            self.home / "data/registry-acquisition/metadata" / digest(self.repository.bootstrap)
        )
        root_cache.unlink()
        before = list(self.repository.requests)
        with self.assertRaises(AcquisitionRejected):
            self.acquire()
        self.assertEqual(before, self.repository.requests)

    def test_source_changed_during_root_fetch_cannot_commit_trust(self):
        def changed_source(origin):
            self.disable_source()
            return test_fetcher(origin)

        with self.assertRaises(AcquisitionAuthorityError):
            trust_acquisition(
                **self.arguments(),
                expected_root_sha256=digest(self.repository.bootstrap),
                fetcher_factory=changed_source,
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                read_state(session, session.registry_sources.get(self.source_id)).binding_id
            )

    def test_http_authority_precedes_body_and_real_install_uses_lifecycle_admission(self):
        from fastapi.testclient import TestClient

        from branespace.app.server.features.extensions.plugin_registry_sources.composition import (
            AppPluginRegistrySourceEndpoint,
        )
        from branespace.app.services.extensions.management.lifecycle.admission import (
            PluginLifecycleAdmission,
        )
        from tests.integration.extensions.registry.test_http_plugin_registry_sources import (
            AUTHORIZATION,
            PATH,
            route_app,
        )

        admission = PluginLifecycleAdmission()
        endpoint = AppPluginRegistrySourceEndpoint(
            app_home=self.home,
            storage_provider=self.provider,
            lifecycle_admission=admission,
        )
        route = f"{PATH}/{self.source_id}/acquisition/"
        denied = TestClient(route_app(endpoint, allowed=False))
        self.addCleanup(denied.close)
        response = denied.post(route + "install", content="not-json-private-sentinel")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.repository.requests, [])
        self.trust()
        client = TestClient(route_app(endpoint))
        self.addCleanup(client.close)

        def body():
            return {
                "expected_revision": self.source().revision,
                "plugin_id": PLUGIN,
                "version": VERSION,
            }

        with patch(
            "branespace.app.services.extensions.registry_acquisition.commands.acquire_plugin",
            partial(acquire_plugin, fetcher_factory=test_fetcher),
        ):
            with admission.agent_activity():
                blocked = client.post(route + "install", headers=AUTHORIZATION, json=body())
            self.assertEqual(blocked.status_code, 503)
            with self.provider.session(readonly=True) as session:
                self.assertIsNone(session.lifecycle.get(PLUGIN))
            # The immutable receipt was retained; local reconciliation needs no second download.
            requests = list(self.repository.requests)
            response = client.post(route + "reconcile", headers=AUTHORIZATION, json=body())
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["state"], "installed")
            self.assertEqual(
                response.json()["runtime_reconciliation"], "manual_development_restart"
            )
            self.assertFalse(response.json()["activation_changed"])
            self.assertEqual(self.repository.requests, requests)

    def test_history_rebinding_is_rejected_before_egress(self):
        self.trust()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            state = read_state(session, session.registry_sources.get(self.source_id))
        from uuid import uuid4

        with self.assertRaises(AcquisitionAuthorityError):
            state.require_history(str(uuid4()))

    def trust_official(self):
        official = _discovery()
        self.select_source(official, kind="official")

        def loopback(origin):
            self.assertEqual(origin, official["origin"])
            return test_fetcher(self.origin)

        self.trust(loopback)
        self.repository.release["registryId"] = official["id"]
        return loopback

    def publish_provider(self, revision, *, reviewed=True, secret="api_key", version=None):
        from tests.unit.app.services.onboarding.test_host_platform import _provider

        repo = self.repository
        root = self.home / str(revision)
        version = version or f"9.0.{revision}"
        manifest, entry = _provider(root, "anthropic", version=version, secret=secret)
        files = {f.name: f.read_bytes() for f in (root / "provider.anthropic").iterdir()}
        source = dict(repo.release["source"])
        if reviewed:
            source["onboarding"] = entry["manifest_contract_digest"]
        files.update({"LICENSE": b"test", "SOURCE.json": encode(source)})
        repo.package, repo.release, repo.contents = fixture_package(files)
        repo.release["registryId"] = self.source().document.registry_id
        repo.publish(version=revision)
        return manifest

    def install_starter(self, *, reviewed=True):
        from branespace.app.runtime.desktop import catalog
        from branespace.app.services.onboarding import provider_catalog
        from tests.unit.app.services.onboarding import test_host_platform as host

        fetch = self.trust_official()
        policy = json.loads(provider_catalog._read_onboarding_provider_policy_bytes())
        baseline = next(p for p in policy["providers"] if p["provider_key"] == "anthropic")
        self.bundle = self.home / "starter"
        runtimes = self.bundle / "runtimes"
        for key in ("anthropic", "sibling"):
            manifest, entry = host._provider(runtimes, key, version=baseline["version"])
            (runtimes / f"provider.{key}").rename(runtimes / manifest.id)
            if key == "anthropic":
                baseline.update(entry, tier="starter")
        host.OnboardingHostPlatformTests._policy_source(self, return_value=encode(policy))
        root = digest(self.repository.bootstrap)
        self.enterContext(patch.object(sources, "OFFICIAL_ROOT_SHA256", root))
        for name, value in (
            ("packaged_catalog_path", self.bundle),
            ("verified_starter_catalog", self.bundle),
            ("verified_starter_directories", frozenset(runtimes.iterdir())),
        ):
            self.enterContext(patch.object(catalog, name, return_value=value))
        self.local = dict(
            home=self.home,
            plugin_id=baseline["plugin_id"],
            storage_provider=self.provider,
            command_origin="local.cli",
        )
        installed = install_plugin(**self.local, plugin_source_roots=(self.bundle,))
        self.consent = dict(
            expected_source_version=baseline["version"],
            expected_source_manifest_digest=baseline["manifest_contract_digest"],
            expected_lifecycle_version=installed.version,
            expected_lifecycle_state=installed.state,
        )
        update = self.publish_provider(2, reviewed=reviewed)
        self.target = dict(plugin_id=update.id, version=update.version)
        return fetch

    def replace_starter(self, fetch):
        return acquire_plugin(
            **self.arguments(), **self.target, fetcher_factory=fetch, replace_starter=self.consent
        )

    def test_only_the_reviewed_starter_is_replaced_on_restart(self):
        from branespace.app.server.features.extensions.plugin_management.composition import (
            AppPluginListReader,
        )
        from branespace.surfaces.http.features.extensions.plugin_management.catalog_schemas import (
            PluginListResponse,
        )

        def starters(roots):
            inventory = AppPluginListReader(
                app_home=self.home, plugin_source_roots=roots, storage_provider=self.provider
            ).list_plugins()
            rows = PluginListResponse.model_validate(inventory, from_attributes=True).model_dump()[
                "entries"
            ]
            return [row["plugin_id"] for row in rows if row.get("bundled_starter")]

        fetch = self.install_starter()
        before = discover_source_plugins((self.bundle,))
        plugin_id = self.target["plugin_id"]
        self.assertEqual(starters((self.bundle,)), [plugin_id])
        result = self.replace_starter(fetch)
        self.assertEqual(result["state"], "installed")
        self.assertFalse(result["activation_changed"])
        with self.provider.session(readonly=True) as db:
            installed = db.lifecycle.get(plugin_id)
            state = read_state(db, db.registry_sources.get(self.source_id))
            receipt = state.receipts[plugin_id, self.target["version"]]
        self.assertEqual(installed.state.value, "installed")
        self.assertEqual(installed.manifest_path, receipt["manifest_path"])

        def roots(*extra):
            return sources.acquired_source_roots(
                self.home, (self.bundle, *extra), storage_provider=self.provider
            )

        selected = roots()
        self.assertEqual(starters(selected), [])
        after = discover_source_plugins(selected)
        self.assertFalse(after.errors or after.conflicts)
        (sibling,) = (r for r in before.records if r.manifest.id != plugin_id)
        (replacement,) = (r for r in after.records if r.manifest.id == plugin_id)
        self.assertCountEqual(after.records, (sibling, replacement))
        self.assertEqual(replacement.manifest_path, installed.manifest_path)
        self.assertEqual(replacement.manifest.version, self.target["version"])
        other = self.home / "other"
        shutil.copytree(self.bundle / "runtimes" / plugin_id, other / plugin_id)
        (conflict,) = discover_source_plugins(roots(other)).conflicts
        self.assertEqual(conflict.canonical_id, plugin_id)
        duplicate = str(other / plugin_id / "plugin.json")
        self.assertCountEqual(conflict.manifest_paths, (installed.manifest_path, duplicate))

        # Registry ownership does not waive setup review for later updates.
        followup = dict(self.target, version=self.publish_provider(3, reviewed=False).version)
        with self.assertRaisesRegex(AcquisitionRejected, "setup approval"):
            acquire_plugin(**self.arguments(), **followup, fetcher_factory=fetch)
        # The same store can be opened by a standalone CLI outside the desktop runtime.
        from branespace.app.runtime.desktop import catalog, selection
        from branespace.bootstrap.home.installed_runtime import INSTALLED_RUNTIME_FILENAME

        metadata = self.home / "config" / INSTALLED_RUNTIME_FILENAME
        metadata.parent.mkdir(exist_ok=True)
        metadata.touch()
        with (
            patch.object(catalog, "verified_starter_directories", return_value=frozenset()),
            patch.object(selection, "paths_for") as paths,
        ):
            paths.return_value.selection = metadata
            with self.assertRaisesRegex(AcquisitionRejected, "setup approval"):
                reconcile_install(**self.arguments(), **followup)
        self.assertEqual(discover_source_plugins(roots()), after)
        followup["version"] = self.publish_provider(4).version
        acquire_plugin(**self.arguments(), **followup, fetcher_factory=fetch)
        updated = discover_source_plugins(roots())
        (active,) = (r for r in updated.records if r.manifest.id == plugin_id)
        self.assertEqual(active.manifest.version, followup["version"])

        delete_plugin_registry_source(**self.arguments())
        (conflict,) = discover_source_plugins(roots()).conflicts
        self.assertEqual(conflict.canonical_id, plugin_id)
        source_path_for_io(Path(active.manifest_path)).write_text("{}")
        with self.assertRaises(AcquisitionRejected):
            roots()
        uninstall_plugin(**dict(self.local, command_origin="local.http"))
        self.assertEqual(discover_source_plugins(roots()), before)

    def test_desktop_catches_up_to_an_installed_official_starter(self):
        from branespace.app.services.onboarding import provider_catalog
        from tests.unit.app.services.onboarding.test_host_platform import _provider

        self.replace_starter(self.install_starter())
        plugin_id = self.target["plugin_id"]
        with self.provider.session(readonly=True) as db:
            installed = db.lifecycle.get(plugin_id)

        # The next desktop ships the exact release the user already selected.
        bundle = self.bundle / "runtimes" / plugin_id
        root = self.home / "upgrade"
        _, entry = _provider(root, "anthropic", version=installed.version)
        shutil.copytree(root / "provider.anthropic", bundle, dirs_exist_ok=True)
        policy = json.loads(provider_catalog._read_onboarding_provider_policy_bytes())
        baseline = next(p for p in policy["providers"] if p["plugin_id"] == plugin_id)
        baseline.update(entry, tier="starter")

        def discover():
            current = provider_catalog.parse_onboarding_provider_policy(encode(policy))
            with patch.object(provider_catalog, "onboarding_provider_policy", return_value=current):
                roots = sources.acquired_source_roots(
                    self.home, (self.bundle,), storage_provider=self.provider
                )
            return discover_source_plugins(roots)

        after = discover()
        self.assertFalse(after.errors or after.conflicts)
        (matched,) = (r for r in after.records if r.manifest.id == plugin_id)
        self.assertEqual(matched.manifest_path, installed.manifest_path)
        with self.provider.session(readonly=True) as db:
            self.assertEqual(db.lifecycle.get(plugin_id), installed)
        for key in ("manifest_contract_digest", "runtime_artifact_revision"):
            with self.subTest(key=key), patch.dict(baseline, {key: "sha256:" + "0" * 64}):
                (conflict,) = discover().conflicts
                self.assertEqual(conflict.canonical_id, plugin_id)

    def test_starter_consent_is_checked_before_fetch_and_again_at_install(self):
        fetch = self.install_starter()
        args = self.arguments() | self.target
        for change in (
            None,
            {"expected_source_version": "0.0.1"},
            {"expected_source_manifest_digest": "sha256:" + "0" * 64},
            {"expected_lifecycle_version": "0.0.1"},
            {"expected_lifecycle_state": "enabled"},
        ):
            option = {} if change is None else {"replace_starter": self.consent | change}
            with self.subTest(change=change), self.assertRaises(RegistryInstallSourceConflict):
                acquire_plugin(**args, fetcher_factory=self.fail, **option)

        def changed_state(origin):
            enable_plugin(**self.local)
            return fetch(origin)

        with self.assertRaises(RegistryInstallSourceConflict):
            self.replace_starter(changed_state)
        requests = self.repository.requests.copy()
        with self.provider.session(readonly=True) as db:
            current = db.lifecycle.get(self.target["plugin_id"])
        self.assertEqual((current.source_root, current.state.value), (str(self.bundle), "enabled"))
        for option in ({}, {"replace_starter": self.consent}):
            with self.assertRaises(RegistryInstallSourceConflict):
                reconcile_install(**self.arguments(), **self.target, **option)
        fresh = self.consent | {"expected_lifecycle_state": "enabled"}
        result = reconcile_install(**self.arguments(), **self.target, replace_starter=fresh)
        self.assertEqual(result["state"], "installed")
        self.assertEqual(self.repository.requests, requests)

    def test_starter_consent_requires_an_exact_bundle_and_approved_newer_release(self):
        fetch = self.install_starter(reviewed=False)
        plugin_id = self.target["plugin_id"]
        with self.assertRaises(AcquisitionRejected):
            self.replace_starter(fetch)
        self.target["version"] = self.consent["expected_source_version"]
        self.publish_provider(3, version=self.target["version"])
        with self.assertRaises(AcquisitionRejected):
            self.replace_starter(fetch)
        with self.provider.session(readonly=True) as db:
            self.assertEqual(db.lifecycle.get(plugin_id).source_root, str(self.bundle))
        self.target["version"] = self.publish_provider(4).version
        local = self.home / "local"
        shutil.copytree(self.bundle, local)
        runtime = self.bundle / "runtimes" / plugin_id / "runtime.py"
        original = runtime.read_bytes()
        runtime.write_bytes(original + b"\n")
        with self.assertRaises(RegistryInstallSourceConflict):
            self.replace_starter(self.fail)
        runtime.write_bytes(original)
        install_plugin(**self.local, plugin_source_roots=(local,))
        with self.assertRaises(RegistryInstallSourceConflict):
            self.replace_starter(self.fail)
        with self.provider.session(readonly=True) as db:
            self.assertEqual(db.lifecycle.get(plugin_id).source_root, str(local))

    def test_onboarding_requires_an_explicit_review_and_the_official_bootstrap(self):
        from branespace.app.services.onboarding.plugin_readiness import (
            OnboardingCommandError,
            require_plugin_sources,
        )
        from branespace.app.services.onboarding.queries import inspect_onboarding

        fetch = self.trust_official()
        for revision, secret in enumerate(("api_key", "different", "api_key"), 2):
            manifest = self.publish_provider(revision, reviewed=revision > 2, secret=secret)
            acquire_plugin(
                **self.arguments(),
                plugin_id=manifest.id,
                version=manifest.version,
                fetcher_factory=fetch,
            )
            roots = sources.acquired_source_roots(self.home, (), storage_provider=self.provider)
            ready = partial(
                require_plugin_sources,
                home=self.home,
                storage_provider=self.provider,
                roots=roots,
                plugin_ids=(manifest.id,),
            )
            with self.assertRaisesRegex(OnboardingCommandError, "not approved"):
                ready()
            with patch.object(sources, "OFFICIAL_ROOT_SHA256", digest(self.repository.bootstrap)):
                status = inspect_onboarding(home=self.home, plugin_source_roots=roots)
                item = next(p for p in status.providers if p.plugin_id == manifest.id)
                self.assertEqual(bool(item.connection_secret_requirements), revision == 4)
                if revision == 4:
                    ready()
                    self.disable_source()
                with self.assertRaisesRegex(OnboardingCommandError, "not approved"):
                    ready()

    @patch.object(sources, "__version__", "0.1.1")
    def test_only_official_first_party_packages_use_the_supported_profiles(self):
        revisions = count(2)

        def publish(profile, label):
            self.repository.release["profile"] = profile
            self.repository.release["compatibility"]["coreVersion"] = label
            self.repository.publish(version=next(revisions))

        self.trust()
        for label in ("0.1.0", "0.1.0-hf5"):
            publish(PROFILE, label)
            with (
                self.subTest(custom=label),
                self.assertRaisesRegex(AcquisitionRejected, "compatibility"),
            ):
                self.acquire()

        fetch = self.trust_official()
        for profile, label in (
            (COMMUNITY_PROFILE, "0.1.0"),
            (COMMUNITY_PROFILE, "0.1.0-hf5"),
            (PROFILE, "0.1.0-hf6"),
            (PROFILE, "0.1.1"),
        ):
            publish(profile, label)
            with (
                self.subTest(profile=profile, label=label),
                self.assertRaisesRegex(AcquisitionRejected, "compatibility"),
            ):
                self.acquire(fetch)
        self.assertFalse(any("/packages/" in path for path in self.repository.requests))
        publish(COMMUNITY_PROFILE, "0.1.1")
        self.assertEqual(self.acquire(fetch)["state"], "installed")

    def check_official_profile(self, label, field):
        fetch = self.trust_official()
        self.repository.release["compatibility"]["coreVersion"] = label
        self.repository.publish(version=2)
        self.assertEqual(self.acquire(fetch)["state"], "installed")
        requests = self.repository.requests.copy()
        with (
            patch.object(sources, field, "other"),
            self.assertRaisesRegex(AcquisitionRejected, "compatibility"),
        ):
            reconcile_install(**self.arguments(), plugin_id=PLUGIN, version=VERSION)
        self.assertEqual(self.repository.requests, requests)

    @patch.object(sources, "__version__", "0.1.1")
    def test_official_package_survives_a_distribution_patch(self):
        self.check_official_profile("0.1.0", "REGISTRY_CORE_BASELINE")

    def test_official_marker_must_still_match_at_reconciliation(self):
        self.check_official_profile("0.1.0-hf5", "REGISTRY_CORE_COMPATIBILITY")

    def test_signed_package_requires_the_declared_platform_and_architecture(self):
        self.trust()
        compatibility = self.repository.release["compatibility"]
        compatibility["platforms"] = ["linux"]
        for revision, (system, arch, machines) in enumerate(
            (
                ("darwin", "arm64", ("ARM64",)),
                ("linux", "x86_64", ("ARM64",)),
                ("linux", "arm64", ("AMD64", "x86_64", "unknown")),
            ),
            2,
        ):
            compatibility["architectures"] = [arch]
            self.repository.publish(version=revision)
            for machine in machines:
                with (
                    self.subTest(system=system, machine=machine),
                    patch("sys.platform", system),
                    patch("platform.machine", return_value=machine),
                    self.assertRaises(AcquisitionRejected),
                ):
                    self.acquire()
        self.assertFalse(any("/packages/" in path for path in self.repository.requests))
        with self.provider.session(readonly=True) as session:
            self.assertIsNone(session.lifecycle.get(PLUGIN))

        with patch("sys.platform", "linux"), patch("platform.machine", return_value="ARM64"):
            installed = self.acquire()
        self.assertEqual(installed["state"], "installed")
        self.assertFalse(installed["activation_changed"])
