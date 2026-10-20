from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.registry_sources import (
    PluginRegistrySourceCommandOutcomeUnknown,
)
from branespace.app.services.extensions.registry_sources.dtos import (
    PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON,
    PluginRegistryCatalogItemResult,
    PluginRegistryCatalogPageResult,
    PluginRegistryCompatibilityResult,
    PluginRegistryPublicKeyResult,
    PluginRegistryPublisherResult,
    PluginRegistrySourceListResult,
    PluginRegistrySourceMutationResult,
    PluginRegistrySourceRecommendationResult,
    PluginRegistrySourceResult,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.substrate.cli import LocalCliTestCase

OFFICIAL_URL = "https://registry.branespace.ai"
REGISTRY_ID = "ai.branespace.registry.official"
IDENTITY_DIGEST = "sha256:" + "a" * 64
SOURCE_ID = "registry_source_" + "1" * 32
REVISION = "rev_" + "b" * 32
FINGERPRINT = "sha256:" + "c" * 64
PUBLIC_KEY_SENTINEL = "PUBLIC-KEY-MATERIAL-MUST-NOT-APPEAR"


class PluginRegistryCliTests(LocalCliTestCase):
    def test_acquisition_commands_pass_the_sensitive_leaf_gate_with_exact_arguments(self):
        for leaf, operation, extra in (
            ("acquisition-probe", "probe_acquisition", []),
            ("trust", "trust_acquisition", ["--expected-root-sha256", "d" * 64]),
            ("install", "acquire_plugin", ["ai.branespace.skill.github", "--version", "0.1.0"]),
            (
                "reconcile-install",
                "reconcile_install",
                ["ai.branespace.skill.github", "--version", "0.1.0"],
            ),
        ):
            with (
                self.subTest(leaf=leaf),
                patch(
                    "branespace.app.services.extensions.registry_acquisition.commands." + operation,
                    return_value={"source_id": SOURCE_ID, "state": "installed"},
                ) as command,
            ):
                code, stdout, stderr = self.run_cli(
                    [
                        "plugin-registries",
                        leaf,
                        SOURCE_ID,
                        "--expected-revision",
                        REVISION,
                        "--home",
                        "/tmp/explicit-acquisition-cli-home",
                        *extra,
                    ]
                )
                self.assertEqual(code, 0, stderr)
                self.assertIn(SOURCE_ID, stdout)
                self.assertEqual(command.call_count, 1)
                self.assertEqual(command.call_args.kwargs["command_origin"], "local.cli")
                self.assertEqual(command.call_args.kwargs["expected_revision"], REVISION)
                self.assertEqual(
                    command.call_args.kwargs["home"], Path("/tmp/explicit-acquisition-cli-home")
                )

    def test_real_list_reads_initialized_local_state_without_network_egress(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(app_home)
            with patch(
                "branespace.app.services.extensions.registry_sources.queries."
                "UrllibRegistryReadTransport.get"
            ) as network_get:
                code, stdout, stderr = self.run_cli(
                    ["plugin-registries", "list", "--home", str(app_home)]
                )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        network_get.assert_not_called()
        self.assertIn(f'base_url: "{OFFICIAL_URL}"', stdout)
        self.assertIn("contacted: no", stdout)
        self.assertIn("sources: none", stdout)

    def test_list_is_local_and_marks_the_recommendation_uncontacted(self) -> None:
        with (
            patch(
                "branespace.app.cli.commands.common.plugin_registries.list_plugin_registry_sources",
                return_value=PluginRegistrySourceListResult(
                    recommended=recommendation(),
                    sources=(),
                    acquisition_available=False,
                    acquisition_unavailable_reason=(PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON),
                ),
            ) as list_sources,
            patch(
                "branespace.app.cli.commands.common.plugin_registries.probe_plugin_registry_source"
            ) as probe,
        ):
            code, stdout, stderr = self.run_cli(
                ["plugin-registries", "list", "--home", "/tmp/example-home"]
            )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        list_sources.assert_called_once()
        self.assertEqual(list_sources.call_args.kwargs["home"].as_posix(), "/tmp/example-home")
        probe.assert_not_called()
        self.assertIn(f'base_url: "{OFFICIAL_URL}"', stdout)
        self.assertIn("requires_explicit_confirmation: yes", stdout)
        self.assertIn("contacted: no", stdout)
        self.assertIn("No registry was contacted.", stdout)
        self.assertIn("Browsing only: plugin acquisition and installation", stdout)

    def test_inspect_is_local_and_renders_only_redacted_trust_material(self) -> None:
        redacted_source = source()
        with (
            patch(
                "branespace.app.cli.commands.common.plugin_registries.get_plugin_registry_source",
                return_value=redacted_source,
            ) as get_source,
            patch(
                "branespace.app.services.extensions.registry_sources.queries."
                "UrllibRegistryReadTransport.get"
            ) as network_get,
        ):
            code, stdout, stderr = self.run_cli(
                [
                    "plugin-registries",
                    "inspect",
                    SOURCE_ID,
                    "--home",
                    "/tmp/example-home",
                ]
            )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        self.assertEqual(get_source.call_args.kwargs["source_id"], SOURCE_ID)
        self.assertEqual(
            get_source.call_args.kwargs["home"].as_posix(),
            "/tmp/example-home",
        )
        network_get.assert_not_called()
        self.assertIn(f'source_id: "{SOURCE_ID}"', stdout)
        self.assertIn("trusted_key_fingerprints:", stdout)
        self.assertIn(f'fingerprint: "{FINGERPRINT}"', stdout)
        self.assertNotIn("public_key", stdout)

        self.assertIn("Browsing only: plugin acquisition and installation", stdout)

    def test_probe_passes_local_cli_origin_and_never_prints_public_key_material(self) -> None:
        key_with_remote_material = SimpleNamespace(
            key_id="official-2026",
            algorithm="Ed25519",
            fingerprint=FINGERPRINT,
            status="active",
            encoded_public_key=PUBLIC_KEY_SENTINEL,
        )
        result = SimpleNamespace(
            base_url=OFFICIAL_URL,
            registry_id=REGISTRY_ID,
            registry_name="Branespace Official Registry",
            protocol_version="1.0",
            identity_digest=IDENTITY_DIGEST,
            api_base_url=OFFICIAL_URL + "/api/registry/v1",
            catalog_snapshot_url=OFFICIAL_URL + "/api/registry/v1/catalog/snapshot",
            public_keys=(key_with_remote_material,),
            capabilities=("catalog.read",),
            anonymous_access=True,
            terms_url=None,
            privacy_url=None,
            generated_at="2026-08-20T10:00:00Z",
            acquisition_ready=False,
            acquisition_available=False,
            acquisition_unavailable_reason=PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON,
        )
        with patch(
            "branespace.app.cli.commands.common.plugin_registries.probe_plugin_registry_source",
            return_value=result,
        ) as probe:
            code, stdout, stderr = self.run_cli(
                ["plugin-registries", "probe", "--base-url", OFFICIAL_URL]
            )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        probe.assert_called_once_with(
            base_url=OFFICIAL_URL,
            allow_insecure_http=False,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertIn(f'registry_id: "{REGISTRY_ID}"', stdout)
        self.assertIn(f'identity_digest: "{IDENTITY_DIGEST}"', stdout)
        self.assertIn("presented_key_fingerprints:", stdout)
        self.assertNotIn("trusted_key_fingerprints:", stdout)
        self.assertIn(f'fingerprint: "{FINGERPRINT}"', stdout)
        self.assertNotIn(PUBLIC_KEY_SENTINEL, stdout)
        self.assertIn("Browsing only: plugin acquisition and installation", stdout)

    def test_add_supplies_exact_probe_confirmation_and_local_cli_origin(self) -> None:
        with patch(
            "branespace.app.cli.commands.common.plugin_registries.create_plugin_registry_source",
            return_value=PluginRegistrySourceMutationResult(source=source(), changed=True),
        ) as create_source:
            code, stdout, stderr = self.run_cli(
                [
                    "plugin-registries",
                    "add",
                    "--home",
                    "/tmp/example-home",
                    "--kind",
                    "official",
                    "--base-url",
                    OFFICIAL_URL,
                    "--display-name",
                    "Official",
                    "--priority",
                    "20",
                    "--expected-registry-id",
                    REGISTRY_ID,
                    "--expected-identity-digest",
                    IDENTITY_DIGEST,
                    "--disabled",
                ]
            )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        call = create_source.call_args.kwargs
        self.assertEqual(call["home"].as_posix(), "/tmp/example-home")
        self.assertEqual(call["kind"], "official")
        self.assertEqual(call["base_url"], OFFICIAL_URL)
        self.assertEqual(call["priority"], 20)
        self.assertEqual(call["expected_registry_id"], REGISTRY_ID)
        self.assertEqual(call["expected_identity_digest"], IDENTITY_DIGEST)
        self.assertFalse(call["enabled"])
        self.assertEqual(call["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertIn("changed: yes", stdout)

        reconciled_list = PluginRegistrySourceListResult(
            recommended=recommendation(),
            sources=(source(),),
            acquisition_available=False,
            acquisition_unavailable_reason=PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON,
        )
        with (
            patch(
                "branespace.app.cli.commands.common.plugin_registries.create_plugin_registry_source",
                side_effect=PluginRegistrySourceCommandOutcomeUnknown(
                    "transaction outcome is unknown; inspect authoritative state."
                ),
            ) as ambiguous_create,
            patch(
                "branespace.app.cli.commands.common.plugin_registries.list_plugin_registry_sources",
                return_value=reconciled_list,
            ) as list_sources,
        ):
            unknown_code, unknown_stdout, unknown_stderr = self.run_cli(
                [
                    "plugin-registries",
                    "add",
                    "--home",
                    "/tmp/example-home",
                    "--kind",
                    "official",
                    "--base-url",
                    OFFICIAL_URL,
                    "--display-name",
                    "Official",
                    "--priority",
                    "20",
                    "--expected-registry-id",
                    REGISTRY_ID,
                    "--expected-identity-digest",
                    IDENTITY_DIGEST,
                ]
            )

        self.assertEqual(unknown_code, 1)
        self.assertIn("outcome is unknown", unknown_stderr)
        self.assertIn("Authoritative Core state after the ambiguous command", unknown_stdout)
        ambiguous_create.assert_called_once()
        list_sources.assert_called_once()
        self.assertIn(f'fingerprint: "{FINGERPRINT}"', stdout)
        self.assertNotIn("public_key", stdout)

    def test_replace_requires_and_forwards_explicit_enablement(self) -> None:
        with patch(
            "branespace.app.cli.commands.common.plugin_registries.replace_plugin_registry_source",
            return_value=PluginRegistrySourceMutationResult(source=source(), changed=False),
        ) as replace_source:
            code, stdout, stderr = self.run_cli(
                [
                    "plugin-registries",
                    "replace",
                    SOURCE_ID,
                    "--home",
                    "/tmp/example-home",
                    "--expected-revision",
                    REVISION,
                    "--display-name",
                    "Official",
                    "--priority",
                    "10",
                    "--enabled",
                ]
            )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        self.assertTrue(replace_source.call_args.kwargs["enabled"])
        self.assertEqual(
            replace_source.call_args.kwargs["command_origin"],
            LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.assertIn("changed: no", stdout)

        with (
            patch(
                "branespace.app.cli.commands.common.plugin_registries.replace_plugin_registry_source",
                side_effect=PluginRegistrySourceCommandOutcomeUnknown(
                    "transaction outcome is unknown; inspect authoritative state."
                ),
            ),
            patch(
                "branespace.app.cli.commands.common.plugin_registries.get_plugin_registry_source",
                return_value=source(),
            ) as inspect_source,
        ):
            unknown_code, unknown_stdout, unknown_stderr = self.run_cli(
                [
                    "plugin-registries",
                    "replace",
                    SOURCE_ID,
                    "--home",
                    "/tmp/example-home",
                    "--expected-revision",
                    REVISION,
                    "--display-name",
                    "Official",
                    "--priority",
                    "10",
                    "--enabled",
                ]
            )

        self.assertEqual(unknown_code, 1)
        self.assertIn("outcome is unknown", unknown_stderr)
        self.assertIn("Authoritative Core state after the ambiguous command", unknown_stdout)
        self.assertIn(f'source_id: "{SOURCE_ID}"', unknown_stdout)
        inspect_source.assert_called_once()

    def test_delete_supplies_revision_and_local_cli_origin(self) -> None:
        with patch(
            "branespace.app.cli.commands.common.plugin_registries.delete_plugin_registry_source",
            return_value=PluginRegistrySourceMutationResult(source=source(), changed=True),
        ) as delete_source:
            code, stdout, stderr = self.run_cli(
                [
                    "plugin-registries",
                    "delete",
                    SOURCE_ID,
                    "--home",
                    "/tmp/example-home",
                    "--expected-revision",
                    REVISION,
                ]
            )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        call = delete_source.call_args.kwargs
        self.assertEqual(call["source_id"], SOURCE_ID)
        self.assertEqual(call["expected_revision"], REVISION)
        self.assertEqual(call["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertIn("changed: yes", stdout)

        with (
            patch(
                "branespace.app.cli.commands.common.plugin_registries.delete_plugin_registry_source",
                side_effect=PluginRegistrySourceCommandOutcomeUnknown(
                    "transaction outcome is unknown; inspect authoritative state."
                ),
            ) as ambiguous_delete,
            patch(
                "branespace.app.cli.commands.common.plugin_registries.get_plugin_registry_source",
                return_value=source(),
            ) as inspect_source,
        ):
            unknown_code, unknown_stdout, unknown_stderr = self.run_cli(
                [
                    "plugin-registries",
                    "delete",
                    SOURCE_ID,
                    "--home",
                    "/tmp/example-home",
                    "--expected-revision",
                    REVISION,
                ]
            )

        self.assertEqual(unknown_code, 1)
        self.assertIn("outcome is unknown", unknown_stderr)
        self.assertIn("Authoritative Core state after the ambiguous command", unknown_stdout)
        ambiguous_delete.assert_called_once()
        inspect_source.assert_called_once()

    def test_catalog_is_explicit_browsing_and_enforces_the_page_size_bound(self) -> None:
        with patch(
            "branespace.app.cli.commands.common.plugin_registries.list_plugin_registry_catalog",
            return_value=catalog_page(),
        ) as catalog:
            code, stdout, stderr = self.run_cli(
                [
                    "plugin-registries",
                    "catalog",
                    SOURCE_ID,
                    "--home",
                    "/tmp/example-home",
                    "--query",
                    "memory",
                    "--page",
                    "2",
                    "--page-size",
                    "25",
                ]
            )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        call = catalog.call_args.kwargs
        self.assertEqual(call["source_id"], SOURCE_ID)
        self.assertEqual(call["q"], "memory")
        self.assertEqual(call["page"], 2)
        self.assertEqual(call["page_size"], 25)
        self.assertEqual(call["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertIn('plugin_id: "ai.branespace.plugin.memory"', stdout)
        self.assertIn('publisher_name: "Branespace"', stdout)
        self.assertIn("Browsing only: plugin acquisition and installation", stdout)

        with patch(
            "branespace.app.cli.commands.common.plugin_registries.list_plugin_registry_catalog"
        ) as bounded_catalog:
            bound_code, bound_stdout, bound_stderr = self.run_cli(
                [
                    "plugin-registries",
                    "catalog",
                    SOURCE_ID,
                    "--page-size",
                    "51",
                ]
            )
        self.assertEqual(bound_code, 1)
        self.assertEqual(bound_stdout, "")
        self.assertIn("page-size must not exceed 50", bound_stderr)
        bounded_catalog.assert_not_called()

    def test_unknown_arguments_and_unadmitted_publication_leaf_are_redacted(self) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "plugin-registries",
                "probe",
                "--base-url",
                OFFICIAL_URL,
                "--public-key",
                PUBLIC_KEY_SENTINEL,
            ]
        )
        install_code, install_stdout, install_stderr = self.run_cli(
            ["plugin-registries", "publish"]
        )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertNotIn(PUBLIC_KEY_SENTINEL, stderr)
        self.assertIn("unrecognized arguments for sensitive command", stderr)
        self.assertEqual(install_code, 2)
        self.assertEqual(install_stdout, "")
        self.assertIn("unrecognized arguments for sensitive command", install_stderr)


def recommendation() -> PluginRegistrySourceRecommendationResult:
    return PluginRegistrySourceRecommendationResult(
        kind="official",
        display_name="Branespace Official Registry",
        base_url=OFFICIAL_URL,
        protocol_version="1.0",
        requires_explicit_confirmation=True,
        allow_insecure_http=False,
    )


def source() -> PluginRegistrySourceResult:
    return PluginRegistrySourceResult(
        source_id=SOURCE_ID,
        kind="official",
        display_name="Official",
        base_url=OFFICIAL_URL,
        registry_id=REGISTRY_ID,
        protocol_version="1.0",
        identity_digest=IDENTITY_DIGEST,
        api_base_url=OFFICIAL_URL + "/api/registry/v1",
        catalog_snapshot_url=OFFICIAL_URL + "/api/registry/v1/catalog/snapshot",
        public_keys=(
            PluginRegistryPublicKeyResult(
                key_id="official-2026",
                algorithm="ed25519",
                fingerprint=FINGERPRINT,
                status="active",
            ),
        ),
        anonymous_access=True,
        allow_insecure_http=False,
        enabled=False,
        priority=20,
        revision=REVISION,
        status="active",
        created_at="2026-08-20T10:00:00Z",
        updated_at="2026-08-20T10:00:00Z",
        deleted_at=None,
        acquisition_ready=False,
        acquisition_available=False,
        acquisition_unavailable_reason=PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON,
    )


def catalog_page() -> PluginRegistryCatalogPageResult:
    publisher = PluginRegistryPublisherResult(
        publisher_id="ai.branespace.publisher.official",
        slug="branespace",
        display_name="Branespace",
        description="Official publisher",
        claimed_verification="verified",
        website_url="https://branespace.ai",
        source_profile_url=None,
    )
    item = PluginRegistryCatalogItemResult(
        plugin_id="ai.branespace.plugin.memory",
        slug="memory",
        display_name="Memory",
        summary="Local semantic memory.",
        publisher=publisher,
        current_version="1.0.0",
        claimed_release_channel="stable",
        claimed_trust_mode="sandboxed",
        claimed_verification="verified",
        categories=("memory",),
        tags=("local-first",),
        icon_url=OFFICIAL_URL + "/icons/memory.svg",
        license_spdx="Apache-2.0",
        source_repository_url=None,
        documentation_url=None,
        compatibility=PluginRegistryCompatibilityResult(
            kernel=">=0.1.0",
            frontend_sdk=None,
            backend_sdk=None,
            platforms=("darwin",),
        ),
        updated_at="2026-08-20T10:00:00Z",
        featured=True,
        claims_official=True,
        acquisition_available=False,
        acquisition_unavailable_reason=PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON,
    )
    return PluginRegistryCatalogPageResult(
        source_id=SOURCE_ID,
        source_revision=REVISION,
        registry_id=REGISTRY_ID,
        identity_digest=IDENTITY_DIGEST,
        page=2,
        page_size=25,
        total=26,
        total_pages=2,
        items=(item,),
        acquisition_available=False,
        acquisition_unavailable_reason=PLUGIN_REGISTRY_ACQUISITION_UNAVAILABLE_REASON,
    )
