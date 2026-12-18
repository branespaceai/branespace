"""Onboarding requires exact host platforms and approved provider releases."""

import asyncio
import contextlib
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch, sentinel

from branespace.app.cli.main import main as cli_main
from branespace.app.runtime.computer.platforms import (
    LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS,
    resolve_local_computer_platform,
)
from branespace.app.runtime.plugins.manifest_io import load_plugin_manifest
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.extensions.management.lifecycle import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    OnboardingRuntimeExpansionError,
    _standard_foundation_contributions_are_exact,
    expand_mounted_onboarding_runtime,
    load_ephemeral_onboarding_runtime,
)
from branespace.app.services.onboarding import (
    OnboardingCommandError,
    OnboardingQueryError,
    apply_onboarding,
    compile_onboarding_plan,
    inspect_onboarding,
)
from branespace.app.services.onboarding.observation import OnboardingObservation
from branespace.app.services.onboarding.plugin_readiness import require_plugin_sources
from branespace.app.services.onboarding.provider_catalog import (
    LOCAL_COMPUTER_PLUGIN_ID,
    LOCAL_COMPUTER_PROVIDER_ID,
    OnboardingProviderPolicyError,
    _read_onboarding_provider_policy_bytes,
    onboarding_foundations,
    onboarding_provider_policy,
    parse_onboarding_provider_policy,
    verify_approved_onboarding_manifest,
)
from branespace.app.services.onboarding.queries import _onboarding_readiness
from branespace.app.services.onboarding.storage import OnboardingStorage
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.extensions.plugins import ManifestValidationPhase
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactFile,
    derive_runtime_artifact_revision,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.support.extensions.contract_sidecars import base_manifest_data
from tests.support.extensions.plugin_activation import valid_connection_type
from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls
from tests.unit.app.services.plugin_runtime.test_onboarding_expansion import (
    SCHEDULER_PLUGIN_ID,
    runtime_with_loaded_plugin,
)

PLATFORMS = "branespace.app.runtime.computer.platforms.sys"
EXPANSION = "branespace.app.services.extensions.runtime.mounted.onboarding_expansion"
COMMANDS = "branespace.app.services.onboarding.commands"
QUERIES = "branespace.app.services.onboarding.queries"
READINESS = "branespace.app.services.onboarding.plugin_readiness"
SELECTIONS = dict(
    inference_provider_key="ollama",
    inference_model_id="fixture-local-chat",
    inference_settings={},
    inference_secret_values={},
    embedding_provider_key="ollama",
    embedding_model_id="fixture-local-embedding",
    embedding_settings={},
    embedding_secret_values={},
)


def _inspect_empty():
    observation = OnboardingObservation(
        activation_facts=(),
        connections=(),
        connection_defaults=(),
        inference_default=None,
        inference_record=None,
        embedding_default=None,
        embedding_record=None,
        sequential_default=None,
        memory_settings=None,
        lifecycle_records=(),
    )
    with patch(f"{QUERIES}.acquire_onboarding_observation", return_value=observation):
        return inspect_onboarding(
            home=None,
            plugin_source_roots=(),
            executable_lookup=lambda _: None,
            storage_provider=sentinel.storage,
        )


def _provider(root, key, *, version="0.1.0", secret="api_key", marker=None):
    """Write one real provider and compute the release from its exact fixture bytes."""
    plugin_id = f"ai.branespace.provider.{key}"
    provider_id = f"{plugin_id}.default"
    connection_id = f"{plugin_id}.connection.account"
    directory = root / f"provider.{key}"
    directory.mkdir(parents=True)
    source = f"""
def register(ctx):
    ctx.provide_capability(provider_id={provider_id!r}, capability_name='model.infer',
                           risk_class='high', handler=lambda request, context: {{}})
    ctx.declare_model_inference_authority(provider_id={provider_id!r}, provider_class='cloud_api',
                                          data_egress_class='external_provider',
                                          connection_type_id={connection_id!r})
"""
    if marker:
        source = f"from pathlib import Path\nPath({str(marker)!r}).touch()\n" + source
    payload = source.encode()
    (directory / "runtime.py").write_bytes(payload)
    connection = valid_connection_type()
    requirement = connection["secret_requirements"]["api_key"]
    connection.update(
        id=connection_id, display_name=key, aliases=[], secret_requirements={secret: requirement}
    )
    doc = base_manifest_data(
        plugin_id=plugin_id,
        plugin_type="provider",
        entrypoints={"python": "runtime:register"},
        capabilities={"provides": [{"name": "model.infer", "risk_class": "high"}], "requires": []},
    )
    doc.update(version=version, runtime_artifacts=["runtime.py"], connection_types=[connection])
    path = directory / "plugin.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    manifest = load_plugin_manifest(path, phase=ManifestValidationPhase.SOURCE)
    artifact = RuntimeArtifactFile(
        "runtime.py", False, len(payload), "sha256:" + hashlib.sha256(payload).hexdigest()
    )
    return manifest, dict(
        provider_key=key,
        label=key,
        tier="optional",
        kind="cloud",
        plugin_id=plugin_id,
        version=version,
        manifest_contract_digest=manifest_contract_digest(manifest),
        runtime_artifact_revision=derive_runtime_artifact_revision(
            plugin_id=plugin_id, artifacts=(artifact,)
        ),
        connection_type_id=connection_id,
        model_provider_id=provider_id,
        embedding_provider_id=None,
        required_secret_names=["api_key"],
        suggested_model_ids=[f"{key}-chat-1"],
        suggested_embedding_model_ids=[],
        suggested_base_url=None,
    )


class OnboardingHostPlatformTests(TestCase):
    def test_plan_selects_exact_core_host_and_preserves_historical_macos_identity(self):
        for host, family, label in (
            ("darwin", "macos", "macOS"),
            ("win32", "windows", "Windows"),
            ("linux", "linux", "Linux"),
        ):
            with self.subTest(host=host), patch(PLATFORMS, SimpleNamespace(platform=host)):
                platform = resolve_local_computer_platform()
                plan = compile_onboarding_plan(**SELECTIONS)
                self.assertEqual(platform.platform_family, family)
                self.assertIn(label, platform.label)
                self.assertEqual(
                    set(plan.required_plugin_ids) & LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS,
                    {platform.plugin_id},
                )
                self.assertEqual(platform.provider_id, platform.plugin_id + ".current_user")
                self.assertEqual(
                    LOCAL_COMPUTER_PLUGIN_ID, "ai.branespace.provider.computer.local_macos"
                )
                self.assertEqual(
                    LOCAL_COMPUTER_PROVIDER_ID, LOCAL_COMPUTER_PLUGIN_ID + ".current_user"
                )

    def test_missing_exact_platform_source_rejects_apply_before_any_lifecycle_write(self):
        for host in ("win32", "linux"):
            with self.subTest(host=host), patch(PLATFORMS, SimpleNamespace(platform=host)):
                required = compile_onboarding_plan(**SELECTIONS).required_plugin_ids
                expected = resolve_local_computer_platform().plugin_id
                records = tuple(
                    SimpleNamespace(manifest=SimpleNamespace(id=item))
                    for item in (*required, LOCAL_COMPUTER_PLUGIN_ID)
                    if item != expected
                )
                discovery = SimpleNamespace(records=records)
                facts = ((), None), ({}, None)
                with (
                    patch(f"{READINESS}.discover_source_plugins", return_value=discovery),
                    patch(f"{READINESS}.configuration_facts_for_home", return_value=facts),
                    patch(f"{COMMANDS}.install_plugin") as install,
                    patch(f"{COMMANDS}.enable_plugin") as enable,
                    patch(f"{COMMANDS}.activate_plugin") as activate,
                    patch(f"{COMMANDS}.onboard_connection") as connect,
                    self.assertRaises(OnboardingCommandError) as caught,
                ):
                    apply_onboarding(
                        storage_context=OnboardingStorage(
                            sentinel.storage, _full_apply_allowed=True
                        ),
                        home=None,
                        plugin_source_roots=(),
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        **SELECTIONS,
                    )
                self.assertEqual(caught.exception.failure_code, "plugin_source_unavailable")
                self.assertEqual(caught.exception.repair_plugin_ids, (expected,))
                for effect in (install, enable, activate, connect):
                    effect.assert_not_called()

    def test_missing_platform_source_has_exact_readiness_blocker(self):
        for host in ("win32", "linux"):
            with self.subTest(host=host), patch(PLATFORMS, SimpleNamespace(platform=host)):
                state, blockers, restart = _onboarding_readiness(
                    configured=True,
                    plugin_entries={},
                    lifecycle_available=True,
                    activation_available=True,
                    default_inference=None,
                    default_embedding=None,
                    memory_settings_state="current",
                    has_default_sequential=False,
                    foundations=onboarding_foundations(),
                    platform_supported=True,
                )
                selected = resolve_local_computer_platform().plugin_id
                self.assertEqual(state, "repair_required")
                self.assertFalse(restart)
                self.assertTrue(
                    any(
                        b.plugin_id == selected and b.code == "source_not_discovered"
                        for b in blockers
                    )
                )
                self.assertFalse(any(b.plugin_id == LOCAL_COMPUTER_PLUGIN_ID for b in blockers))

    def test_unknown_host_inspection_is_explicit_and_apply_is_effect_free(self):
        with patch(PLATFORMS, SimpleNamespace(platform="unknown-host")):
            status = _inspect_empty()
            self.assertEqual(status.readiness_state, "repair_required")
            self.assertEqual(status.readiness_blockers[0].code, "host_platform_unsupported")
            self.assertFalse(
                any(f.plugin_id in LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS for f in status.foundations)
            )
            with (
                patch(f"{COMMANDS}._preflight_apply") as preflight,
                self.assertRaises(OnboardingCommandError) as caught,
            ):
                apply_onboarding(
                    storage_context=OnboardingStorage(sentinel.storage, _full_apply_allowed=True),
                    home=None,
                    plugin_source_roots=(),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    **SELECTIONS,
                )
            self.assertEqual(caught.exception.failure_code, "host_platform_unsupported")
            preflight.assert_not_called()

    def test_ephemeral_candidate_imports_only_selected_platform_computer(self):
        for host in ("darwin", "win32", "linux"):
            with self.subTest(host=host), patch(PLATFORMS, SimpleNamespace(platform=host)):
                with patch(
                    f"{EXPANSION}.load_plugin_runtime_providers",
                    return_value=runtime_with_loaded_plugin(SCHEDULER_PLUGIN_ID),
                ) as load:
                    load_ephemeral_onboarding_runtime(
                        storage_provider=sentinel.storage,
                        home=None,
                        plugin_source_roots=(),
                        required_plugin_ids=(SCHEDULER_PLUGIN_ID,),
                    )
                included = load.call_args.kwargs["included_plugin_ids"]
                self.assertEqual(
                    included & LOCAL_COMPUTER_PLATFORM_PLUGIN_IDS,
                    {resolve_local_computer_platform().plugin_id},
                )

    def test_wrong_platform_addition_is_rejected_before_runtime_import(self):
        with (
            patch(PLATFORMS, SimpleNamespace(platform="linux")),
            patch(f"{EXPANSION}.load_plugin_runtime_providers") as load,
        ):
            with self.assertRaises(OnboardingRuntimeExpansionError):
                load_ephemeral_onboarding_runtime(
                    storage_provider=sentinel.storage,
                    home=Path("unused"),
                    plugin_source_roots=(),
                    required_plugin_ids=(LOCAL_COMPUTER_PLUGIN_ID,),
                )
            load.assert_not_called()

    def test_selected_computer_facet_must_have_exact_provider_identity(self):
        with patch(PLATFORMS, SimpleNamespace(platform="linux")):
            computer = resolve_local_computer_platform()
            facet = SimpleNamespace(
                provider_plugin_id=computer.plugin_id, provider_id=computer.provider_id
            )
            runtime = SimpleNamespace(
                computer_provider_runtime_facets=(facet,), memory_active_generation_pin_resolvers=()
            )
            self.assertTrue(
                _standard_foundation_contributions_are_exact(
                    runtime, loaded_plugin_ids=frozenset((computer.plugin_id,))
                )
            )
            facet.provider_id = LOCAL_COMPUTER_PROVIDER_ID
            self.assertFalse(
                _standard_foundation_contributions_are_exact(
                    runtime, loaded_plugin_ids=frozenset((computer.plugin_id,))
                )
            )

    def _policy_source(self, **behavior):
        onboarding_provider_policy.cache_clear()
        self.addCleanup(onboarding_provider_policy.cache_clear)
        self.enterContext(
            patch(
                "branespace.app.services.onboarding.provider_catalog._read_onboarding_provider_policy_bytes",
                **behavior,
            )
        )

    def test_non_onboarding_cli_commands_succeed_when_provider_policy_is_unavailable(self):
        self._policy_source(side_effect=OnboardingProviderPolicyError("policy unavailable"))
        for argv in (["--version"], ["--help"], ["backup", "--help"]):
            with self.subTest(argv=argv):
                with (
                    contextlib.redirect_stdout(io.StringIO()),
                    self.assertRaises(SystemExit) as exit_,
                ):
                    cli_main(argv)
                self.assertEqual(exit_.exception.code, 0)
        with self.assertRaises(OnboardingCommandError):
            compile_onboarding_plan(**SELECTIONS)
        with self.assertRaises(OnboardingQueryError):
            _inspect_empty()

    def test_policy_parser_and_manifest_verifier_reject_tampering_and_secret_mismatch(self):
        raw = _read_onboarding_provider_policy_bytes()
        doc = json.loads(raw)
        bad_pref = dict(doc["initial_preferences"], embedding_provider_key="anthropic")
        for label, payload in (
            ("duplicate", b'{"schema_id":"dup",' + raw.split(b"{", 1)[1]),
            ("extra", json.dumps(dict(doc, extra_field=True)).encode()),
            ("wrong role", json.dumps(dict(doc, initial_preferences=bad_pref)).encode()),
        ):
            with self.subTest(label=label), self.assertRaises(OnboardingProviderPolicyError):
                parse_onboarding_provider_policy(payload)
        manifest, entry = _provider(
            Path(self.enterContext(TemporaryDirectory())), "fixture", secret="different_secret"
        )
        doc["providers"].append(entry)

        def approval():
            return parse_onboarding_provider_policy(json.dumps(doc).encode()).by_key["fixture"]

        expected = approval()
        revision = entry["runtime_artifact_revision"]
        with self.assertRaises(OnboardingProviderPolicyError):
            verify_approved_onboarding_manifest(
                manifest, runtime_artifact_revision=revision, approved=expected
            )
        entry["required_secret_names"] = ["different_secret"]
        verify_approved_onboarding_manifest(
            manifest, runtime_artifact_revision=revision, approved=approval()
        )

    def test_pre_import_refuses_unapproved_release_and_data_only_sixteenth_provider_expands(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        home = ensure_home(root / ".branespace")
        self.addCleanup(restore_fixture_runtime_artifact_acls, home)
        initialize_selected_core(home)
        plugins = root / "plugins"
        marker = root / "unapproved-imported.marker"
        unapproved, _ = _provider(plugins, "openai", version="9.9.9", marker=marker)
        allowed_marker = root / "approved-imported.marker"
        extra, entry = _provider(plugins, "sixteenth", marker=allowed_marker)
        selected = select_core_storage(home)
        self.addCleanup(selected.close)
        storage = dict(home=home, storage_provider=selected.conversation_storage())
        roots = (plugins,)
        runtime = dict(**storage, plugin_source_roots=roots)
        with self.assertRaises(OnboardingCommandError) as error:
            require_plugin_sources(**storage, roots=roots, plugin_ids=(unapproved.id,))
        self.assertEqual(error.exception.failure_code, "runtime_expansion_unavailable")
        self.assertEqual(error.exception.repair_plugin_ids, (unapproved.id,))
        for plugin_id in (unapproved.id, extra.id):
            args = dict(**runtime, plugin_id=plugin_id, command_origin=LOCAL_CLI_COMMAND_ORIGIN)
            install_plugin(**args)
            enable_plugin(**args)
            activation = activate_plugin(**args)
            self.assertTrue(activation.activated, activation.failure_code)
        initial = load_plugin_runtime_providers(**runtime, included_plugin_ids=())
        self.addCleanup(initial.close)
        mounted = mount_plugin_runtime(home=home, loading_result=initial, source_roots=roots)
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        expansion = dict(home=home, plugin_source_roots=roots, mounted_runtime=mounted)
        with self.assertRaises(OnboardingRuntimeExpansionError):
            expand_mounted_onboarding_runtime(**expansion, required_plugin_ids=(unapproved.id,))
        with self.assertRaises(OnboardingRuntimeExpansionError):
            load_ephemeral_onboarding_runtime(**runtime, required_plugin_ids=(unapproved.id,))
        with self.assertRaises(OnboardingRuntimeExpansionError):
            expand_mounted_onboarding_runtime(**expansion, required_plugin_ids=(extra.id,))
        self.assertFalse(marker.exists())
        self.assertFalse(allowed_marker.exists())

        # Supply only new host data. All consumers use the real generation cache.
        doc = json.loads(_read_onboarding_provider_policy_bytes())
        doc["providers"].append(entry)
        self._policy_source(return_value=json.dumps(doc).encode())
        plan = compile_onboarding_plan(
            **dict(
                SELECTIONS,
                inference_provider_key="sixteenth",
                inference_model_id="sixteenth-chat-1",
                inference_secret_values={"api_key": "fixture-sixteenth-secret"},
                embedding_model_id="fixture-local-embed",
            )
        )
        self.assertIn(extra.id, plan.required_plugin_ids)
        require_plugin_sources(**storage, roots=roots, plugin_ids=(extra.id,))
        result = expand_mounted_onboarding_runtime(**expansion, required_plugin_ids=(extra.id,))
        self.assertTrue(result.changed)
        self.assertEqual(result.expanded_plugin_ids, (extra.id,))
        self.assertTrue(allowed_marker.exists())
        self.assertFalse(marker.exists())
