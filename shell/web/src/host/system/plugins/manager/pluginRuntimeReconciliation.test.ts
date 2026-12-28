import { describe, expect, test } from "vitest";

import type { PluginLifecycleMutationResult } from "../../../../contracts/plugins/pluginLifecycle";
import type {
  PluginInventory,
  PluginLifecycleProjection,
} from "../../../../contracts/plugins/pluginSystem";
import {
  pluginRuntimeInventoryMatchesCandidate,
  pluginRuntimeReconciliationVerified,
} from "./pluginRuntimeReconciliation";
import { pluginLifecycleSummary } from "./pluginLifecyclePresentation";

const MANIFEST_DIGEST = `sha256:${"a".repeat(64)}`;
const ARTIFACT_DIGEST = `sha256:${"b".repeat(64)}`;
const REPLACEMENT_MANIFEST_DIGEST = `sha256:${"c".repeat(64)}`;

describe("plugin lifecycle summaries", () => {
  test("a loaded old runtime cannot hide install or enable state", () => {
    const installed = projection({ enabled: false, activated: false, lifecycleState: "installed" });
    const enabled = projection({ activated: false, preflightState: "eligible" });
    expect(pluginLifecycleSummary(installed, runtimeInventory(installed))).toBe("Installed but disabled.");
    expect(pluginLifecycleSummary(enabled, runtimeInventory(enabled))).toContain("eligible for activation");
  });

  test("an activated replacement stays pending until its exact runtime is observed", () => {
    const plugin = projection({ sourceManifestDigest: REPLACEMENT_MANIFEST_DIGEST });
    expect(pluginLifecycleSummary(plugin, runtimeInventory(plugin))).toContain("a different release is still loaded");
    expect(pluginLifecycleSummary(plugin, runtimeInventory(plugin, {
      activatedRuntimeIdentities: [{ pluginId: plugin.pluginId, manifestDigest: REPLACEMENT_MANIFEST_DIGEST, runtimeArtifactRevision: ARTIFACT_DIGEST }],
    }))).toBe("Installed, activated, and loaded in this Core process.");
    expect(pluginLifecycleSummary(plugin, runtimeInventory(plugin, { activatedRuntimeIdentities: [] })))
      .toContain("has not been confirmed");
  });

  test("inert activated plugins do not request an impossible runtime restart", () => {
    const plugin = projection({ runtimeLoaded: false, runtimeState: "skipped_no_runtime_entrypoint" });
    expect(pluginLifecycleSummary(plugin, runtimeInventory(plugin, {
      activatedRuntimeIdentities: [{ pluginId: plugin.pluginId, manifestDigest: MANIFEST_DIGEST, runtimeArtifactRevision: null }],
    }))).toBe("Activated; this plugin does not require an executable runtime.");
  });
});

describe("plugin runtime reconciliation proof", () => {
  test("uninstall needs a complete inventory with no installation or mounted identity", () => {
    const submitted = projection();
    const available = projection({ installed: false, lifecycleVersion: null, lifecycleState: null, enabled: false,
      activated: false, runtimeLoaded: false, runtimeState: "skipped_not_activated" });
    const observed = runtimeInventory(available, { activatedRuntimeIdentities: [], lifecycleRecordCount: 0 });
    const verified = (patch: Partial<PluginInventory>) =>
      pluginRuntimeReconciliationVerified({ ...observed, ...patch }, submitted, "uninstall", undefined);
    expect(verified({})).toBe(true);
    for (const patch of [
      { entries: [submitted] }, { entries: [] }, { lifecycleError: "unavailable" },
      { lifecycleRecordCount: 1 }, { activatedRuntimeIdentityOmittedCount: 1 },
      { activatedRuntimeIdentities: runtimeInventory(submitted).activatedRuntimeIdentities },
      { entries: [{ ...available, sourceVersion: "2.0.0" }] },
      { entries: [{ ...available, runtimeState: "failed_import" }] },
    ]) expect(verified(patch)).toBe(false);
    const missingSource = { ...submitted, sourceDiscovered: false, sourceVersion: null, sourceManifestDigest: null };
    expect(pluginRuntimeReconciliationVerified({ ...observed, entries: [], sourceDiscoveredCount: 0 },
      missingSource, "uninstall", undefined)).toBe(true);
  });

  test("accepted preparation requires exact eventual activation and mounted artifact proof", () => {
    const submitted = projection({ activated: false, runtimeLoaded: false, runtimeState: "skipped_not_activated" });
    const result = mutationResult({ preparationAccepted: true, activated: null });
    const ready = projection();
    const verified = (inventory: PluginInventory) => pluginRuntimeReconciliationVerified(inventory, submitted, "activate", result);
    expect(verified(runtimeInventory(submitted))).toBe(false);
    expect(verified(runtimeInventory(ready))).toBe(true);
    for (const changes of [
      { activated: false }, { runtimeLoaded: false }, { runtimeReconciliationRequired: true },
      { runtimeReconciliationRequired: null }, { sourceVersion: "2.0.0" },
      { sourceManifestDigest: REPLACEMENT_MANIFEST_DIGEST }, { runtimeState: "failed_import" },
    ]) expect(verified(runtimeInventory({ ...ready, ...changes }))).toBe(false);
    expect(verified(runtimeInventory(ready, { activatedRuntimeIdentities: [{
      pluginId: ready.pluginId, manifestDigest: MANIFEST_DIGEST,
      runtimeArtifactRevision: REPLACEMENT_MANIFEST_DIGEST,
    }] }))).toBe(false);
    expect(verified(runtimeInventory(ready, { activationError: "preparation outcome unknown" }))).toBe(false);
  });

  test.each([null, undefined])("unknown Core correspondence %s cannot release an activated runtime hold", (runtimeReconciliationRequired) => {
    const plugin = projection({ runtimeReconciliationRequired });
    const inventory = runtimeInventory(plugin);
    for (const operation of ["activate", "enable"] as const) {
      expect(pluginRuntimeReconciliationVerified(inventory, plugin, operation, undefined)).toBe(false);
      expect(pluginRuntimeReconciliationVerified(inventory, plugin, operation, mutationResult({ operation }))).toBe(false);
    }
  });

  test("unactivated enablement still proves lifecycle state without an activation comparison", () => {
    const plugin = projection({ activated: false, runtimeLoaded: false,
      runtimeState: "skipped_not_activated", runtimeReconciliationRequired: null });
    const inventory = runtimeInventory(plugin, { activatedRuntimeIdentities: [] });
    expect(pluginRuntimeReconciliationVerified(inventory, plugin, "enable", undefined)).toBe(true);
  });

  test("Core reconciliation evidence overrides matching manifest and mounted artifact observations", () => {
    const plugin = projection({ runtimeReconciliationRequired: true });
    const inventory = runtimeInventory(plugin);
    expect(pluginRuntimeReconciliationVerified(inventory, plugin, "activate", undefined)).toBe(false);
    expect(pluginRuntimeReconciliationVerified(inventory, plugin, "enable", undefined)).toBe(false);
    expect(pluginLifecycleSummary(plugin, inventory)).toContain("Choose Reload activated release");
    const current = { ...plugin, runtimeReconciliationRequired: false };
    expect(pluginRuntimeReconciliationVerified(runtimeInventory(current), current, "activate", undefined)).toBe(true);
  });

  test("binds activation to the returned identity and exact loaded state", () => {
    const plugin = projection();
    const verified = (inventory: PluginInventory) =>
      pluginRuntimeReconciliationVerified(inventory, plugin, "activate", mutationResult());

    expect(verified(runtimeInventory(plugin))).toBe(true);
    expect(verified(withIdentity(plugin, `sha256:${"c".repeat(64)}`))).toBe(false);
    expect(verified(runtimeInventory({ ...plugin, enabled: false }))).toBe(false);
    expect(verified(runtimeInventory({ ...plugin, sourceVersion: "2.0.0" }))).toBe(false);
  });

  test("requires inventory observation from the exact candidate generation", () => {
    const plugin = projection();
    const inventory = runtimeInventory(plugin);
    const matches = (observed: PluginInventory, generation = inventory.runtimeGenerationId) =>
      pluginRuntimeInventoryMatchesCandidate(observed, generation, plugin, "activate", mutationResult());

    expect(matches(inventory)).toBe(true);
    expect(matches(inventory, "22222222-2222-4222-8222-222222222222")).toBe(false);
    expect(matches(runtimeInventory({ ...plugin, installed: false }))).toBe(false);
    expect(matches(runtimeInventory(plugin, { activationError: "activation unavailable" }))).toBe(false);
    expect(matches(runtimeInventory(plugin, { lifecycleError: "lifecycle unavailable" }))).toBe(false);
  });

  test.each([
    { label: "list source errors", overrides: { sourceErrorCount: 1 } },
    { label: "list source conflicts", overrides: { sourceConflictCount: 1 } },
    {
      label: "runtime source errors",
      overrides: { runtimeSourceErrorCount: 1 },
    },
    {
      label: "runtime source conflicts",
      overrides: { runtimeSourceConflictCount: 1 },
    },
    {
      label: "runtime lifecycle errors",
      overrides: { runtimeLifecycleError: "lifecycle unavailable" },
    },
    {
      label: "runtime activation errors",
      overrides: { runtimeActivationError: "activation unavailable" },
    },
  ])("rejects $label as reconciliation proof", ({ overrides }) => {
    const plugin = projection();

    expect(
      pluginRuntimeReconciliationVerified(
        runtimeInventory(plugin, overrides),
        plugin,
        "activate",
        mutationResult(),
      ),
    ).toBe(false);
  });

  test("accepts an exact no-entrypoint activation but no failed runtime state", () => {
    const plugin = projection({ runtimeLoaded: false, runtimeState: "skipped_no_runtime_entrypoint" });
    const inventory = withIdentity(plugin, null);
    const result = mutationResult({ runtimeArtifactRevision: null });
    const verified = (observed: PluginInventory, receipt: PluginLifecycleMutationResult | undefined) =>
      pluginRuntimeReconciliationVerified(observed, plugin, "activate", receipt);

    expect(verified(inventory, result)).toBe(true);
    expect(verified(inventory, undefined)).toBe(true);
    expect(verified(inventory, mutationResult({ runtimeArtifactRevision: ARTIFACT_DIGEST }))).toBe(false);
    expect(verified(withIdentity({ ...plugin, runtimeState: "failed_import" }, null), result)).toBe(false);
    const loaded = { ...plugin, runtimeLoaded: true, runtimeState: "loaded" };
    expect(verified(withIdentity(loaded, ARTIFACT_DIGEST), result)).toBe(false);
    expect(verified(withIdentity(loaded, null), result)).toBe(false);
  });

  test("accepts no-entrypoint activation with its exact non-null artifact identity", () => {
    const plugin = projection({ runtimeLoaded: false, runtimeState: "skipped_no_runtime_entrypoint" });
    const inventory = withIdentity(plugin, ARTIFACT_DIGEST);
    const result = mutationResult({ runtimeArtifactRevision: ARTIFACT_DIGEST });
    const verified = (observed: PluginInventory, receipt: PluginLifecycleMutationResult | undefined) =>
      pluginRuntimeReconciliationVerified(observed, plugin, "activate", receipt);

    expect(verified(inventory, result)).toBe(true);
    expect(verified(inventory, undefined)).toBe(true);
    expect(verified(inventory, mutationResult({ runtimeArtifactRevision: null }))).toBe(false);
    const wrongArtifact = mutationResult({ runtimeArtifactRevision: `sha256:${"d".repeat(64)}` });
    expect(verified(inventory, wrongArtifact)).toBe(false);
    expect(verified(withIdentity(plugin, ARTIFACT_DIGEST, REPLACEMENT_MANIFEST_DIGEST), result)).toBe(false);
  });

  test("allows positive identity proof with unrelated omissions", () => {
    const plugin = projection();
    expect(
      pluginRuntimeReconciliationVerified(
        runtimeInventory(plugin, { activatedRuntimeIdentityOmittedCount: 2 }),
        plugin,
        "activate",
        mutationResult(),
      ),
    ).toBe(true);
  });

  test("requires omission-complete absence for disable and unactivated enable", () => {
    const disabled = projection({
      lifecycleState: "disabled",
      enabled: false,
      activated: false,
      runtimeLoaded: false,
      runtimeState: "skipped_not_activated",
    });
    const disabledResult = mutationResult({
      operation: "disable",
      state: "disabled",
      activated: null,
      manifestDigest: null,
      runtimeArtifactRevision: null,
    });
    const disableVerified = (observed: PluginLifecycleProjection, omitted = 0) =>
      pluginRuntimeReconciliationVerified(
        runtimeInventory(observed, { activatedRuntimeIdentities: [], activatedRuntimeIdentityOmittedCount: omitted }),
        disabled,
        "disable",
        disabledResult,
      );
    expect(disableVerified(disabled)).toBe(true);
    expect(disableVerified(disabled, 1)).toBe(false);
    expect(disableVerified({ ...disabled, sourceManifestDigest: REPLACEMENT_MANIFEST_DIGEST })).toBe(false);

    const enabled = projection({
      activated: false,
      runtimeLoaded: false,
      runtimeState: "skipped_not_activated",
    });
    const enableVerified = (observed: PluginLifecycleProjection, result: PluginLifecycleMutationResult) =>
      pluginRuntimeReconciliationVerified(
        runtimeInventory(observed, { activatedRuntimeIdentities: [] }), enabled, "enable", result,
      );
    const enabledResult = mutationResult({ operation: "enable", state: "enabled" });
    expect(enableVerified(enabled, {
      ...enabledResult, activated: null, manifestDigest: null, runtimeArtifactRevision: null,
    })).toBe(true);
    expect(enableVerified({ ...enabled, runtimeLoaded: true, runtimeState: "loaded" }, enabledResult)).toBe(false);
    expect(enableVerified({ ...enabled, sourceVersion: "2.0.0" }, enabledResult)).toBe(false);
  });

  test.each([
    {
      operation: "disable" as const,
      requestedState: "enabled",
      requestedEnabled: true,
      refreshedState: "disabled",
      refreshedEnabled: false,
    },
    {
      operation: "enable" as const,
      requestedState: "disabled",
      requestedEnabled: false,
      refreshedState: "enabled",
      refreshedEnabled: true,
    },
  ])(
    "proves $operation for an installed plugin with an exact absent-source identity",
    ({ operation, requestedState, requestedEnabled, refreshedState, refreshedEnabled }) => {
      const requested = projection({
        sourceDiscovered: false,
        sourceVersion: null,
        sourceManifestDigest: null,
        lifecycleState: requestedState,
        enabled: requestedEnabled,
        activated: false,
        runtimeLoaded: false,
        runtimeState: null,
      });
      const refreshed = { ...requested, lifecycleState: refreshedState, enabled: refreshedEnabled };
      const knownResult = mutationResult({
        operation,
        state: refreshedState,
        activated: null,
        manifestDigest: null,
        runtimeArtifactRevision: null,
      });
      const absent = (observed: PluginLifecycleProjection) =>
        runtimeInventory(observed, { sourceDiscoveredCount: 0, activatedRuntimeIdentities: [] });
      const exactInventory = absent(refreshed);
      const verified = (inventory: PluginInventory, submitted = requested) =>
        pluginRuntimeReconciliationVerified(inventory, submitted, operation, knownResult);

      expect(verified(exactInventory)).toBe(true);
      expect(pluginRuntimeReconciliationVerified(exactInventory, requested, operation, undefined)).toBe(true);
      const reappeared = runtimeInventory({
        ...refreshed,
        sourceDiscovered: true,
        sourceVersion: "1.0.0",
        sourceManifestDigest: MANIFEST_DIGEST,
        runtimeState: "skipped_not_activated",
      }, { activatedRuntimeIdentities: [] });
      expect(verified(reappeared)).toBe(false);
      expect(verified(exactInventory, { ...requested, sourceVersion: "1.0.0" })).toBe(false);
      expect(verified({ ...exactInventory, activatedRuntimeIdentityOmittedCount: 1 })).toBe(false);
      expect(verified(absent({ ...refreshed, lifecycleVersion: "2.0.0" }))).toBe(false);
      expect(verified(absent({ ...refreshed, runtimeLoaded: true, runtimeState: "loaded" }))).toBe(false);
    },
  );

  test.each(["install", "activate"] as const)(
    "rejects an absent-source %s verification subject",
    (operation) => {
      const requested = projection({
        sourceDiscovered: false,
        sourceVersion: null,
        sourceManifestDigest: null,
        activated: false,
        runtimeLoaded: false,
        runtimeState: null,
      });
      expect(
        pluginRuntimeReconciliationVerified(
          runtimeInventory(requested, {
            sourceDiscoveredCount: 0,
            activatedRuntimeIdentities: [],
          }),
          requested,
          operation,
          undefined,
        ),
      ).toBe(false);
    },
  );

  test("proves replacement install source and absence of stale runtime", () => {
    const requested = projection({
      sourceVersion: "2.0.0",
      sourceManifestDigest: REPLACEMENT_MANIFEST_DIGEST,
    });
    const installed = projection({
      sourceVersion: "2.0.0",
      sourceManifestDigest: REPLACEMENT_MANIFEST_DIGEST,
      lifecycleVersion: "2.0.0",
      lifecycleState: "installed",
      enabled: false,
      activated: false,
      runtimeLoaded: false,
      runtimeState: "skipped_not_activated",
    });
    const result = mutationResult({
      operation: "install",
      version: "2.0.0",
      state: "installed",
      activated: null,
      manifestDigest: null,
      runtimeArtifactRevision: null,
    });

    const verified = (inventory: PluginInventory) =>
      pluginRuntimeReconciliationVerified(inventory, requested, "install", result);
    const unmounted = (observed: PluginLifecycleProjection) =>
      runtimeInventory(observed, { activatedRuntimeIdentities: [] });

    expect(verified(unmounted(installed))).toBe(true);
    expect(verified(unmounted({ ...installed, lifecycleVersion: "1.0.0" }))).toBe(false);
    expect(verified(unmounted({ ...installed, sourceManifestDigest: MANIFEST_DIGEST }))).toBe(false);
    expect(verified(runtimeInventory(installed))).toBe(false);
  });

  test("uses the submitted source identity when the command response was lost", () => {
    const plugin = projection();
    expect(
      pluginRuntimeReconciliationVerified(
        runtimeInventory(plugin),
        plugin,
        "activate",
        undefined,
      ),
    ).toBe(true);
    expect(
      pluginRuntimeReconciliationVerified(
        runtimeInventory(plugin),
        projection({
          sourceManifestDigest: REPLACEMENT_MANIFEST_DIGEST,
        }),
        "activate",
        undefined,
      ),
    ).toBe(false);
  });

  test("uses the installed lifecycle version for lost enable responses", () => {
    const requested = projection({
      sourceVersion: "2.0.0",
      lifecycleVersion: "1.0.0",
      lifecycleState: "disabled",
      enabled: false,
      activated: false,
      runtimeLoaded: false,
      runtimeState: "skipped_not_activated",
    });
    const refreshed = projection({
      sourceVersion: "2.0.0",
      lifecycleVersion: "1.0.0",
      activated: false,
      runtimeLoaded: false,
      runtimeState: "skipped_not_activated",
    });
    expect(
      pluginRuntimeReconciliationVerified(
        runtimeInventory(refreshed, { activatedRuntimeIdentities: [] }),
        requested,
        "enable",
        undefined,
      ),
    ).toBe(true);
  });

  test.each([
    {
      label: "known response",
      result: mutationResult({
        operation: "enable",
        state: "enabled",
        activated: null,
        manifestDigest: null,
        runtimeArtifactRevision: null,
      }),
    },
    { label: "lost response", result: undefined },
  ])(
    "uses the fresh activated runtime after enable following disable with a $label",
    ({ result }) => {
      const requested = projection({
        lifecycleState: "disabled",
        enabled: false,
        activated: false,
        runtimeLoaded: false,
        runtimeState: "skipped_not_activated",
      });
      const refreshed = projection();

      const verified = (observed: PluginInventory) =>
        pluginRuntimeReconciliationVerified(observed, requested, "enable", result);
      expect(verified(runtimeInventory(refreshed))).toBe(true);
      expect(verified(withIdentity(refreshed, ARTIFACT_DIGEST, REPLACEMENT_MANIFEST_DIGEST))).toBe(false);
    },
  );

});

function projection(
  overrides: Partial<PluginLifecycleProjection> = {},
): PluginLifecycleProjection {
  return {
    pluginId: "ai.branespace.example",
    name: "Example",
    version: "1.0.0",
    sourceDiscovered: true,
    sourceVersion: "1.0.0",
    sourceManifestDigest: MANIFEST_DIGEST,
    installed: true,
    lifecycleVersion: "1.0.0",
    lifecycleState: "enabled",
    enabled: true,
    activated: true,
    runtimeLoaded: true,
    runtimeReconciliationRequired: false,
    preflightState: "ready",
    preflightBlockers: [],
    runtimeState: "loaded",
    runtimeDetail: "runtime loaded",
    ...overrides,
  };
}

function withIdentity(
  plugin: PluginLifecycleProjection,
  runtimeArtifactRevision: string | null,
  manifestDigest = MANIFEST_DIGEST,
): PluginInventory {
  return runtimeInventory(plugin, {
    activatedRuntimeIdentities: [{ pluginId: plugin.pluginId, manifestDigest, runtimeArtifactRevision }],
  });
}

function runtimeInventory(
  plugin: PluginLifecycleProjection,
  overrides: Partial<PluginInventory> = {},
): PluginInventory {
  return {
    runtimeGenerationId: "11111111-1111-4111-8111-111111111111",
    sourceDiscoveredCount: 1,
    sourceErrorCount: 0,
    sourceConflictCount: 0,
    lifecycleRecordCount: 1,
    lifecycleError: null,
    activationError: null,
    runtimeSourceErrorCount: 0,
    runtimeSourceConflictCount: 0,
    runtimeLifecycleError: null,
    runtimeActivationError: null,
    runtimeStarted: true,
    activatedRuntimeIdentityOmittedCount: 0,
    activatedRuntimeIdentities: [
      {
        pluginId: plugin.pluginId,
        manifestDigest: MANIFEST_DIGEST,
        runtimeArtifactRevision: ARTIFACT_DIGEST,
      },
    ],
    entries: [plugin],
    ...overrides,
  };
}

function mutationResult(
  overrides: Partial<PluginLifecycleMutationResult> = {},
): PluginLifecycleMutationResult {
  return {
    operation: "activate",
    pluginId: "ai.branespace.example",
    version: "1.0.0",
    state: null,
    activated: true,
    alreadyApplied: false,
    manifestDigest: MANIFEST_DIGEST,
    runtimeArtifactRevision: ARTIFACT_DIGEST,
    runtimeReconciliation: "managed_reconnect",
    failureCode: null,
    failureDetail: null,
    ...overrides,
  };
}
