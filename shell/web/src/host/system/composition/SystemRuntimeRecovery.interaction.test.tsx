import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import { ManagedRuntimeGenerationUnchangedError, ManagedRuntimeHoldUnavailableError, ManagedRuntimeReconciliationPendingError } from "../../../bridge/governance/authority/stableShellAuthority";
import type { ManagedRuntimeReconciler, PluginLifecycleMutationResult, PluginLifecycleOperations } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginInventory, PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import { fetchPluginInventory } from "../../../bridge/plugins/pluginSystemClient";
import { SystemSurface } from "./SystemSurface";
import {
  COMPUTER_SELECTION_ID,
  DIGEST,
  FULL_RESTART_RECOVERY_MESSAGE,
  PLUGIN_ID,
  activeDisposers,
  buttonByLabel,
  clickButton,
  deferred,
  fetchMock,
  jsonResponse,
  lifecycleOperations,
  readProjection,
  renderSystem,
  setupSystemSurfaceFixtures,
  waitFor,
} from "./systemSurfaceFixtures";

describe("SystemSurface Core projection boundary", () => {
  setupSystemSurfaceFixtures();

  test.each([false, true])("reviews one exact batch across reconnects and defers setup until runtime recovery (%s)", async (needsRecovery) => {
    let generation = 1;
    const generationId = () => `10000000-0000-4000-8000-${String(generation).padStart(12, "0")}`;
    let entries: PluginLifecycleProjection[] = [true, false].map((active, index) => ({
      pluginId: `${PLUGIN_ID}.p${index}`, name: `Batch plugin ${index}`, version: "2.0.0",
      sourceDiscovered: true, sourceVersion: "2.0.0", sourceManifestDigest: DIGEST,
      installed: true, lifecycleVersion: "1.0.0", lifecycleState: active ? "enabled" : "disabled",
      enabled: active, activated: false, installedReleaseActivated: active, runtimeLoaded: false, runtimeReconciliationRequired: false,
      preflightState: "eligible", preflightBlockers: [], runtimeState: "skipped_not_activated", runtimeDetail: null,
    }));
    fetchMock.mockImplementation(async (input) => {
      const path = String(input);
      const base = readProjection(path);
      if (!base || typeof base !== "object") return jsonResponse(base);
      if (path === "/api/v1/plugins") return jsonResponse({ ...base, source_discovered_count: 2, lifecycle_record_count: 2,
        entries: entries.map((p) => ({ plugin_id: p.pluginId, name: p.name, version: p.sourceVersion, manifest_path: "/not-rendered/plugin.json",
          source_discovered: true, source_version: p.sourceVersion, source_manifest_digest: p.sourceManifestDigest,
          installed: true, lifecycle_version: p.lifecycleVersion, lifecycle_state: p.lifecycleState, enabled: p.enabled,
          activated: p.activated, installed_release_activated: p.installedReleaseActivated,
          runtime_loaded: p.runtimeLoaded, runtime_reconciliation_required: false })) });
      if (path === "/api/v1/plugins/preflight") return jsonResponse({ ...base, source_discovered_count: 2, lifecycle_record_count: 2,
        eligible_count: entries.filter((p) => p.enabled).length, blocked_count: 0, skipped_count: entries.filter((p) => !p.enabled).length,
        entries: entries.map((p) => ({ plugin_id: p.pluginId, name: p.name, lifecycle_state: p.lifecycleState,
          lifecycle_version: p.lifecycleVersion, preflight_state: p.enabled ? "eligible" : "skipped", manifest_version: p.enabled ? p.sourceVersion : null,
          manifest_path: p.enabled ? "/not-rendered/plugin.json" : null, blockers: [] })) });
      if (path === "/api/v1/plugins/runtime") return jsonResponse({ ...base, runtime_generation_id: generationId(),
        loaded_plugin_count: entries.filter((p) => p.activated).length,
        skipped_not_activated_count: entries.filter((p) => !p.activated).length,
        active_provider_count: 0, provider_handler_count: 0, active_providers: [],
        activated_plugin_count: entries.filter((p) => p.activated).length,
        activated_plugins: entries.filter((p) => p.activated).map((p) => ({ plugin_id: p.pluginId,
          manifest_digest: p.sourceManifestDigest, runtime_artifact_revision: COMPUTER_SELECTION_ID })),
        plugin_results: entries.map((p) => ({ plugin_id: p.pluginId, state: p.runtimeState, detail: "", provider_ids: [], provider_handler_ids: [] })) });
      return jsonResponse(base);
    });
    expect((await fetchPluginInventory()).entries).toHaveLength(2);
    const operations = lifecycleOperations({});
    const [available, setAvailable] = createSignal<PluginLifecycleOperations | undefined>(operations);
    const pending = deferred<void>();
    const onSettled = vi.fn(), onVerified = vi.fn();
    const onFinishSetup = vi.fn();
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind === "verification") {
        expect(await request.verify({ inspectPluginInventory: fetchPluginInventory }, generationId(), undefined)).toBe(true);
        setAvailable(operations);
        return { result: undefined, responseLost: true, resolution: "verified" };
      }
      const { operation, options: { plugin } } = request;
      setAvailable(undefined);
      if (reconcile.mock.calls.length === 1) await pending.promise;
      generation += 1;
      entries = entries.map((p) => p.pluginId !== plugin.pluginId ? p : { ...p,
        lifecycleVersion: "2.0.0", lifecycleState: operation === "install" ? "installed" : "enabled",
        enabled: operation !== "install", activated: operation === "activate", installedReleaseActivated: operation === "activate", runtimeLoaded: operation === "activate",
        runtimeState: operation === "activate" ? "loaded" : "skipped_not_activated" });
      const result: PluginLifecycleMutationResult = { operation, pluginId: plugin.pluginId, version: "2.0.0",
        state: operation === "install" ? "installed" : "enabled", activated: operation === "activate" ? true : null,
        alreadyApplied: false, manifestDigest: DIGEST, runtimeArtifactRevision: operation === "activate" ? COMPUTER_SELECTION_ID : null,
        runtimeReconciliation: "managed_reconnect", failureCode: null, failureDetail: null };
      if (needsRecovery && reconcile.mock.calls.length === 2) throw new ManagedRuntimeReconciliationPendingError("Replacement is not verified yet");
      expect(await request.verify({ inspectPluginInventory: fetchPluginInventory }, generationId(), result)).toBe(true);
      setAvailable(operations);
      return { result, responseLost: false, resolution: "verified" };
    });
    const host = document.createElement("div"); document.body.append(host);
    const dispose = render(() => <SystemSurface pluginLifecycle={available()} pluginSettings={undefined}
      reconcileManagedRuntime={reconcile} onPluginChangesSettled={onSettled} onPluginChangeVerified={onVerified}
      pendingUpdateSetup onResumeUpdateSetup={onFinishSetup} />, host);
    activeDisposers.push(() => { dispose(); host.remove(); });
    clickButton(host, "Plugins");
    await waitFor(() => host.textContent?.includes("Batch plugin 0"));
    clickButton(host, "Update all (2)");
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("v1.0.0 → v2.0.0");
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Restore active state");
    expect(reconcile).not.toHaveBeenCalled();
    clickButton(document, "Update 2 plugins");
    await waitFor(() => reconcile.mock.calls.length === 1);
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Installing reviewed release");
    expect(onSettled).not.toHaveBeenCalled();
    pending.resolve();
    if (needsRecovery) {
      await waitFor(() => document.querySelector('[role="dialog"]')?.textContent?.includes("The last operation could not be verified"));
      clickButton(document, "Done");
      expect(onSettled).not.toHaveBeenCalled();
      expect(onVerified).toHaveBeenCalledExactlyOnceWith(`${PLUGIN_ID}.p0`);
      expect(document.querySelector('[role="dialog"]')).toBeNull();
      clickButton(host, "Retry runtime verification");
      await waitFor(() => onSettled.mock.calls.length === 1);
      expect(reconcile.mock.calls.map(([request]) => request.kind === "mutation" ? request.operation : request.kind))
        .toEqual(["install", "install", "verification"]);
      expect(onSettled).toHaveBeenCalledExactlyOnceWith([`${PLUGIN_ID}.p0`, `${PLUGIN_ID}.p1`]);
      return;
    }
    await waitFor(() => document.querySelector('[role="dialog"]')?.textContent?.includes("All reviewed updates are verified"));
    expect(reconcile.mock.calls.map(([request]) => request.kind === "mutation" ? [request.options.plugin.pluginId, request.operation] : "unexpected")).toEqual([
      [`${PLUGIN_ID}.p0`, "install"], [`${PLUGIN_ID}.p1`, "install"], [`${PLUGIN_ID}.p0`, "enable"], [`${PLUGIN_ID}.p0`, "activate"],
    ]);
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Updated · disabled");
    expect(onSettled).not.toHaveBeenCalled();
    expect(new Set(onVerified.mock.calls.map(([id]) => id))).toEqual(new Set([`${PLUGIN_ID}.p0`, `${PLUGIN_ID}.p1`]));
    clickButton(document, "Done");
    expect(onSettled).toHaveBeenCalledExactlyOnceWith([`${PLUGIN_ID}.p0`, `${PLUGIN_ID}.p1`]);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    clickButton(host, "Resume update setup");
    expect(onFinishSetup).toHaveBeenCalledOnce();
  });

  test("preserves an owned lifecycle result across command-authority rollover", async () => {
    const installResult = {
      operation: "install" as const,
      pluginId: PLUGIN_ID,
      version: "1.0.0",
      state: "installed" as const,
      activated: null,
      alreadyApplied: false,
      manifestDigest: null,
      runtimeArtifactRevision: null,
      runtimeReconciliation: "not_required" as const,
      failureCode: null,
      failureDetail: null,
    };
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue(installResult);
    const operations = lifecycleOperations({ installPlugin });
    const [availableOperations, setAvailableOperations] =
      createSignal<PluginLifecycleOperations | undefined>(operations);
    const reconciliationPending = deferred<
      Awaited<ReturnType<ManagedRuntimeReconciler>>
    >();
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation") {
        throw new Error("unexpected verification retry");
      }
      await installPlugin(request.options);
      return reconciliationPending.promise;
    });
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <SystemSurface
          pluginLifecycle={availableOperations()}
          reconcileManagedRuntime={reconcile}
          pluginSettings={undefined}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Install");

    await waitFor(() => installPlugin.mock.calls.length === 1);
    expect(installPlugin).toHaveBeenCalledWith({
      plugin: expect.objectContaining({
        pluginId: PLUGIN_ID,
        sourceVersion: "1.0.0",
        sourceManifestDigest: DIGEST,
        lifecycleVersion: null,
        lifecycleState: null,
      }),
      signal: expect.any(AbortSignal),
    });
    setAvailableOperations(undefined);
    await Promise.resolve();
    setAvailableOperations(operations);
    reconciliationPending.resolve({
      result: installResult,
      responseLost: false,
      resolution: "verified",
    });
    await waitFor(() => host.textContent?.includes("Install completed"));
    expect(installPlugin).toHaveBeenCalledTimes(1);
    expect(reconcile).toHaveBeenCalledOnce();
  });

  test("offers an explicit replacement when the local source release differs", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue({
        operation: "install",
        pluginId: PLUGIN_ID,
        version: "1.0.0", state: "installed",
        activated: null,
        alreadyApplied: false, manifestDigest: null, runtimeArtifactRevision: null,
        runtimeReconciliation: "not_required",
        failureCode: null,
        failureDetail: null,
      });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() => installPlugin.mock.calls.length === 1);
    expect(installPlugin).toHaveBeenCalledWith({
      plugin: expect.objectContaining({
        sourceVersion: "1.1.0",
        lifecycleVersion: "1.0.0",
        lifecycleState: "enabled",
      }),
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("Replace release completed"));
    expect(host.textContent).not.toContain("Restart the Branespace development server to apply the runtime change");
  });

  test.each(["activation_runtime_artifact_drift", "activation_failed"])(
    "shows release repair guidance only for typed artifact drift (%s)", async (failureCode) => {
      fetchMock.mockImplementation(async (input) => {
        const path = String(input);
        const projection = readProjection(path, { restartPending: true });
        if (path === "/api/v1/plugins") {
          (projection as { entries: Array<{ activated: boolean }> }).entries[0]!.activated = false;
        }
        return jsonResponse(projection);
      });
      const failureDetail = "runtime artifact identity changed without a new plugin release identity.";
      const activatePlugin = vi.fn<PluginLifecycleOperations["activatePlugin"]>().mockResolvedValue({
        operation: "activate", pluginId: PLUGIN_ID, version: "1.0.0", state: null,
        activated: false, alreadyApplied: false, manifestDigest: DIGEST,
        runtimeArtifactRevision: null, runtimeReconciliation: "not_required",
        failureCode, failureDetail,
      });
      const operations = lifecycleOperations({ activatePlugin });
      const { host } = renderSystem(undefined, operations);
      await waitFor(() => host.textContent?.includes("Example plugin"));
      clickButton(host, "Plugins");
      clickButton(host, "Open details for Example plugin");
      await waitFor(() => document.querySelector(".plugin-detail-dialog") !== null);
      clickButton(document, "Activate");
      await waitFor(() => host.textContent?.includes("Confirm activation"));
      clickButton(document, "Confirm activation");
      await waitFor(() => activatePlugin.mock.calls.length === 1 && host.textContent?.includes(
        failureCode === "activation_runtime_artifact_drift" ? "Ask the plugin publisher" : failureDetail,
      ));
      if (failureCode === "activation_runtime_artifact_drift") {
        expect(host.textContent).toContain("Plugin source changed without a new release version");
        expect(host.textContent).toContain("Ask the plugin publisher for a new release version");
        expect(host.textContent).toContain("choose Replace release, then enable and activate it");
        expect(host.textContent).toContain("Retrying the unchanged release cannot activate the changed code");
      } else {
        expect(host.textContent).not.toContain("Ask the plugin publisher");
        expect(host.textContent).toContain(failureDetail);
      }
      expect(host.textContent).not.toContain("Activate completed");
      expect(activatePlugin).toHaveBeenCalledOnce();
      expect(operations.installPlugin).not.toHaveBeenCalled();
    },
  );

  test("clears an owned generation error after a full restart restores command authority", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue({
        operation: "install",
        pluginId: PLUGIN_ID,
        version: "1.0.0",
        state: "installed",
        activated: null,
        alreadyApplied: false,
        manifestDigest: null,
        runtimeArtifactRevision: null,
        runtimeReconciliation: "managed_reconnect",
        failureCode: null,
        failureDetail: null,
      });
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind === "mutation") await installPlugin(request.options);
      throw new ManagedRuntimeGenerationUnchangedError();
    });
    const operations = lifecycleOperations({ installPlugin });
    const [availableOperations, setAvailableOperations] =
      createSignal<PluginLifecycleOperations | undefined>(operations);
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <SystemSurface
          pluginLifecycle={availableOperations()}
          reconcileManagedRuntime={reconcile}
          pluginSettings={undefined}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() =>
      host.textContent?.includes("Branespace did not retry the command"),
    );
    expect(host.textContent).toContain("Restart Branespace before continuing");
    expect(host.textContent).not.toContain("Retry runtime verification");
    expect(reconcile).toHaveBeenCalledOnce();
    expect(installPlugin).toHaveBeenCalledOnce();

    const fetchCountBeforeRestartRecovery = fetchMock.mock.calls.length;
    setAvailableOperations(undefined);
    await Promise.resolve();
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input))),
    );
    setAvailableOperations(operations);

    await waitFor(
      () => fetchMock.mock.calls.length === fetchCountBeforeRestartRecovery + 5,
    );
    await waitFor(
      () => !buttonByLabel(host, "Refresh system settings").disabled,
    );
    expect(host.textContent).not.toContain("Branespace did not retry the command");
    expect(host.textContent).not.toContain("Restart Branespace before continuing");
  });

  test("does not offer verification retry when another page owns the durable hold", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi.fn<PluginLifecycleOperations["installPlugin"]>();
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async () => {
      throw new ManagedRuntimeHoldUnavailableError();
    });
    const operations = lifecycleOperations({ installPlugin });
    const [availableOperations, setAvailableOperations] =
      createSignal<PluginLifecycleOperations | undefined>(operations);
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <SystemSurface
          pluginLifecycle={availableOperations()}
          reconcileManagedRuntime={reconcile}
          pluginSettings={undefined}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() => host.textContent?.includes("No plugin command was sent"));
    expect(host.textContent).toContain("Another Branespace page");
    expect(host.textContent).not.toContain("Retry runtime verification");
    expect(reconcile).toHaveBeenCalledOnce();
    expect(installPlugin).not.toHaveBeenCalled();
    expect(buttonByLabel(host, "Refresh system settings").disabled).toBe(true);

    const fetchCountBeforeRecovery = fetchMock.mock.calls.length;
    setAvailableOperations(undefined);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input))),
    );
    setAvailableOperations(operations);

    await waitFor(() => fetchMock.mock.calls.length === fetchCountBeforeRecovery + 5);
    expect(fetchMock.mock.calls.length).toBe(fetchCountBeforeRecovery + 5);
    await waitFor(
      () => !buttonByLabel(host, "Refresh system settings").disabled,
    );
    expect(host.textContent).not.toContain("Wait a moment, then reload this page");
  });

  test("reports full-product recovery without claiming the prior command was verified", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue({
        operation: "install",
        pluginId: PLUGIN_ID,
        version: "1.1.0",
        state: "installed",
        activated: null,
        alreadyApplied: false,
        manifestDigest: null,
        runtimeArtifactRevision: null,
        runtimeReconciliation: "managed_reconnect",
        failureCode: null,
        failureDetail: null,
      });
    const acknowledge = vi.fn(async () => {});
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation") {
        throw new Error("unexpected verification retry");
      }
      await installPlugin(request.options);
      return {
        result: undefined,
        responseLost: true as const,
        resolution: "full_restart_recovered",
        recoveryNotice: {
          resolution: "full_restart_recovered",
          message: FULL_RESTART_RECOVERY_MESSAGE,
          acknowledge,
        },
      };
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() =>
      host.textContent?.includes(
        "The earlier plugin command outcome was not verified",
      ),
    );
    expect(host.textContent).toContain("Review the current plugin state");
    expect(host.textContent).not.toContain(
      "verified the requested runtime state",
    );
    expect(host.textContent).not.toContain("Retry runtime verification");
    expect(reconcile).toHaveBeenCalledOnce();
    expect(installPlugin).toHaveBeenCalledOnce();
    expect(host.textContent).not.toContain("Dismiss recovery notice");
    expect(acknowledge).not.toHaveBeenCalled();
  });

  test("retires explicit verification retry when the runtime generation stays unchanged", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue({
        operation: "install",
        pluginId: PLUGIN_ID,
        version: "1.0.0",
        state: "installed",
        activated: null,
        alreadyApplied: false,
        manifestDigest: null,
        runtimeArtifactRevision: null,
        runtimeReconciliation: "managed_reconnect",
        failureCode: null,
        failureDetail: null,
      });
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind === "mutation") {
        await installPlugin(request.options);
        throw new ManagedRuntimeReconciliationPendingError("not ready");
      }
      throw new ManagedRuntimeGenerationUnchangedError();
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() => host.textContent?.includes("Retry runtime verification"));
    clickButton(host, "Retry runtime verification");
    await waitFor(() =>
      host.textContent?.includes("Branespace did not retry the command"),
    );
    expect(host.textContent).toContain("Restart Branespace before continuing");
    expect(host.textContent).not.toContain("Retry runtime verification");
    expect(reconcile).toHaveBeenCalledTimes(2);
    expect(installPlugin).toHaveBeenCalledOnce();
  });

  test.each([
    {
      label: "response-lost state verification",
      outcome: {
        result: undefined,
        responseLost: true as const,
        resolution: "verified" as const,
      },
      expected: "verified the requested runtime state",
      forbidden: "Replace release completed",
    },
    {
      label: "full-product restart recovery",
      outcome: {
        result: undefined,
        responseLost: true as const,
        resolution: "full_restart_recovered" as const,
        recoveryNotice: {
          resolution: "full_restart_recovered" as const,
          message: FULL_RESTART_RECOVERY_MESSAGE,
          acknowledge: vi.fn(async () => {}),
        },
      },
      expected: "The earlier plugin command outcome was not verified",
      forbidden: "verified the requested runtime state",
    },
  ])(
    "reports $label neutrally after explicit verification retry",
    async ({ outcome, expected, forbidden }) => {
      fetchMock.mockImplementation(async (input) =>
        jsonResponse(readProjection(String(input), { updatePending: true })),
      );
      const installPlugin = vi
        .fn<PluginLifecycleOperations["installPlugin"]>()
        .mockResolvedValue({
          operation: "install",
          pluginId: PLUGIN_ID,
          version: "1.1.0",
          state: "installed",
          activated: null,
          alreadyApplied: false,
          manifestDigest: null,
          runtimeArtifactRevision: null,
          runtimeReconciliation: "managed_reconnect",
          failureCode: null,
          failureDetail: null,
        });
      const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
        if (request.kind === "mutation") {
          await installPlugin(request.options);
          throw new ManagedRuntimeReconciliationPendingError("not ready");
        }
        return outcome;
      });
      const { host } = renderSystem(
        undefined,
        lifecycleOperations({ installPlugin }),
        undefined,
        undefined,
        undefined,
        undefined,
        reconcile,
      );

      await waitFor(() => host.textContent?.includes("Example plugin"));
      clickButton(host, "Plugins");
      clickButton(host, "Actions and details for Example plugin");
      await Promise.resolve();
      clickButton(document, "Replace release");
      await waitFor(() =>
        host.textContent?.includes("Retry runtime verification"),
      );
      clickButton(host, "Retry runtime verification");

      await waitFor(() => host.textContent?.includes(expected));
      expect(host.textContent).not.toContain(forbidden);
      expect(host.textContent).not.toContain("Retry runtime verification");
      expect(reconcile).toHaveBeenCalledTimes(2);
      expect(installPlugin).toHaveBeenCalledOnce();
    },
  );

  test("keeps candidate inventory private until managed reconciliation accepts it", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const result = {
      operation: "install" as const,
      pluginId: PLUGIN_ID,
      version: "1.1.0",
      state: "installed",
      activated: null,
      alreadyApplied: false,
      manifestDigest: null,
      runtimeArtifactRevision: null,
      runtimeReconciliation: "managed_reconnect" as const,
      failureCode: null,
      failureDetail: null,
    };
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue(result);
    const candidateGeneration = "20000000-0000-4000-8000-000000000002";
    let candidateVerified = false;
    let candidateSignal: AbortSignal | undefined;
    let rejectedCandidateSignalAborted = false;
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation") {
        throw new Error("unexpected verification retry");
      }
      const submitted = request.options.plugin;
      await installPlugin(request.options);
      const candidate: PluginInventory = {
        runtimeGenerationId: candidateGeneration,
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
        activatedRuntimeIdentities: [],
        entries: [
          {
            ...submitted,
            name: "Unverified candidate",
            lifecycleVersion: result.version,
            lifecycleState: "installed",
            enabled: false,
            activated: false,
            runtimeLoaded: false,
            runtimeState: "skipped_not_activated",
            runtimeDetail: null,
          },
        ],
      };
      await expect(
        request.verify(
          {
            inspectPluginInventory: async (options) => {
              options?.signal?.addEventListener(
                "abort",
                () => {
                  rejectedCandidateSignalAborted = true;
                },
                { once: true },
              );
              throw new Error("one candidate read failed early");
            },
          },
          candidateGeneration,
          result,
        ),
      ).rejects.toThrow("one candidate read failed early");
      candidateVerified = await request.verify(
        {
          inspectPluginInventory: async (options) => {
            candidateSignal = options?.signal;
            return candidate;
          },
        },
        candidateGeneration,
        result,
      );
      throw new ManagedRuntimeReconciliationPendingError("not ready");
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() => host.textContent?.includes("Retry runtime verification"));
    expect(candidateVerified).toBe(true);
    expect(candidateSignal?.aborted).toBe(true);
    expect(rejectedCandidateSignalAborted).toBe(true);
    expect(host.textContent).toContain("Example plugin");
    expect(host.textContent).not.toContain("Unverified candidate");
    expect(buttonByLabel(host, "Refresh system settings").disabled).toBe(true);
    expect(installPlugin).toHaveBeenCalledOnce();
  });

  test("accepts an activated view-only artifact with no Python runtime entrypoint", async () => {
    fetchMock.mockImplementation(async (input) => {
      const path = String(input);
      const projection = readProjection(path, { restartPending: true });
      if (path === "/api/v1/plugins") {
        const plugin = (
          projection as { entries: Array<{ activated: boolean }> }
        ).entries[0];
        if (plugin !== undefined) plugin.activated = false;
      }
      return jsonResponse(projection);
    });
    const result = {
      operation: "activate" as const,
      pluginId: PLUGIN_ID,
      version: "1.0.0",
      state: null,
      activated: true,
      alreadyApplied: false,
      manifestDigest: DIGEST,
      runtimeArtifactRevision: COMPUTER_SELECTION_ID,
      runtimeReconciliation: "managed_reconnect" as const,
      failureCode: null,
      failureDetail: null,
    };
    const activatePlugin = vi
      .fn<PluginLifecycleOperations["activatePlugin"]>()
      .mockResolvedValue(result);
    const candidateGeneration = "20000000-0000-4000-8000-000000000002";
    let candidateVerified = false;
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation" || request.operation !== "activate") {
        throw new Error("unexpected reconciliation request");
      }
      const submitted = request.options.plugin;
      await activatePlugin(request.options);
      const candidate: PluginInventory = {
        runtimeGenerationId: candidateGeneration,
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
            pluginId: PLUGIN_ID,
            manifestDigest: DIGEST,
            runtimeArtifactRevision: COMPUTER_SELECTION_ID,
          },
        ],
        entries: [
          {
            ...submitted,
            activated: true,
            runtimeLoaded: false,
            runtimeState: "skipped_no_runtime_entrypoint",
            runtimeReconciliationRequired: false,
            runtimeDetail: "No Python runtime entrypoint is declared.",
          },
        ],
      };
      const knownResponseVerified = await request.verify(
        {
          inspectPluginInventory: async () => candidate,
        },
        candidateGeneration,
        result,
      );
      const lostResponseVerified = await request.verify(
        {
          inspectPluginInventory: async () => candidate,
        },
        candidateGeneration,
        undefined,
      );
      candidateVerified = knownResponseVerified && lostResponseVerified;
      if (!candidateVerified) {
        throw new ManagedRuntimeReconciliationPendingError("not ready");
      }
      return { result, responseLost: false, resolution: "verified" };
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ activatePlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Activate");
    await waitFor(() => host.textContent?.includes("Confirm activation"));
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Confirm activation");

    await waitFor(() => host.textContent?.includes("Activate completed"));
    expect(candidateVerified).toBe(true);
    expect(reconcile).toHaveBeenCalledOnce();
    expect(activatePlugin).toHaveBeenCalledOnce();
  });
});

const accepted: PluginLifecycleMutationResult = {
  operation: "activate", pluginId: PLUGIN_ID, version: "1.0.0", state: null,
  activated: null, preparationAccepted: true, alreadyApplied: false,
  manifestDigest: DIGEST, runtimeArtifactRevision: COMPUTER_SELECTION_ID,
  runtimeReconciliation: "managed_reconnect", failureCode: null, failureDetail: null,
};

describe("plugin database preparation handoff", () => {
  setupSystemSurfaceFixtures();

  test.each([false, true])("waits for exact activation proof and never repeats preparation (verification pending: %s)", async (retryVerification) => {
    useUnactivatedInventory();
    const initial = await fetchPluginInventory();
    const replacement = {
      ...initial, runtimeGenerationId: "20000000-0000-4000-8000-000000000002",
      activatedRuntimeIdentities: [...initial.activatedRuntimeIdentities, {
        pluginId: PLUGIN_ID, manifestDigest: DIGEST, runtimeArtifactRevision: COMPUTER_SELECTION_ID,
      }],
      entries: initial.entries.map((plugin) => ({ ...plugin,
        activated: true, runtimeLoaded: true, runtimeState: "loaded", runtimeReconciliationRequired: false,
      })),
    };
    const activatePlugin = vi.fn<PluginLifecycleOperations["activatePlugin"]>().mockResolvedValue(accepted);
    const gate = deferred<void>();
    const onVerified = vi.fn(), onSettled = vi.fn();
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind === "mutation") {
        await activatePlugin(request.options);
        expect(await request.verify({ inspectPluginInventory: async () => initial }, initial.runtimeGenerationId, accepted)).toBe(false);
        await gate.promise;
        if (retryVerification) throw new ManagedRuntimeReconciliationPendingError("Preparation or activation is unconfirmed.");
      }
      expect(await request.verify({ inspectPluginInventory: async () => replacement }, replacement.runtimeGenerationId, accepted)).toBe(true);
      return { result: accepted, responseLost: false, resolution: "verified" };
    });
    mount(lifecycleOperations({ activatePlugin }), reconcile, onVerified, onSettled);
    await confirmActivation();
    await waitFor(() => activatePlugin.mock.calls.length === 1);
    expect(document.body.textContent).toContain("Applying activate");
    expect(document.body.textContent).not.toContain("Activate completed");
    expect(onVerified).not.toHaveBeenCalled();
    expect(onSettled).not.toHaveBeenCalled();
    gate.resolve();
    if (retryVerification) {
      await waitFor(() => document.body.textContent?.includes("workspace remains locked"));
      expect(onVerified).not.toHaveBeenCalled();
      expect(onSettled).not.toHaveBeenCalled();
      expect(document.body.textContent).not.toContain("Activate completed");
      clickButton(document, "Retry runtime verification");
    }
    await waitFor(() => onSettled.mock.calls.length === 1);
    expect(document.body.textContent).toContain("Activate completed");
    expect(onVerified).toHaveBeenCalledExactlyOnceWith(PLUGIN_ID);
    expect(onSettled).toHaveBeenCalledExactlyOnceWith([PLUGIN_ID]);
    expect(activatePlugin).toHaveBeenCalledOnce();
    expect(reconcile.mock.calls.map(([request]) => request.kind)).toEqual(
      retryVerification ? ["mutation", "verification"] : ["mutation"],
    );
  });

  test("an accepted response without managed verification cannot claim completion or enable another action", async () => {
    useUnactivatedInventory();
    const activatePlugin = vi.fn<PluginLifecycleOperations["activatePlugin"]>().mockResolvedValue(accepted);
    const onVerified = vi.fn(), onSettled = vi.fn();
    mount(lifecycleOperations({ activatePlugin }), undefined, onVerified, onSettled);
    await confirmActivation();
    await waitFor(() => document.body.textContent?.includes("activation has not been verified"));
    expect(document.body.textContent).toContain("Restart Branespace and review this plugin");
    expect(document.body.textContent).not.toContain("Activate completed");
    expect(onVerified).not.toHaveBeenCalled();
    expect(onSettled).not.toHaveBeenCalled();
    expect(buttonByLabel(document, "Activate").disabled).toBe(true);
    expect(activatePlugin).toHaveBeenCalledOnce();
  });
});

function useUnactivatedInventory() {
  fetchMock.mockImplementation(async (input) => {
    const path = String(input);
    const projection = readProjection(path, { restartPending: true });
    if (path === "/api/v1/plugins") {
      (projection as { entries: Array<{ activated: boolean }> }).entries[0]!.activated = false;
    }
    return jsonResponse(projection);
  });
}

function mount(operations: PluginLifecycleOperations, reconcile: ManagedRuntimeReconciler | undefined,
  onVerified: (pluginId: string) => void, onSettled: (pluginIds: readonly string[]) => void) {
  const host = document.createElement("div"); document.body.append(host);
  const dispose = render(() => <SystemSurface pluginLifecycle={operations} pluginSettings={undefined}
    reconcileManagedRuntime={reconcile} onPluginChangeVerified={onVerified} onPluginChangesSettled={onSettled} />, host);
  activeDisposers.push(() => { dispose(); host.remove(); });
}

async function confirmActivation() {
  await waitFor(() => document.body.textContent?.includes("Example plugin"));
  clickButton(document, "Plugins");
  clickButton(document, "Open details for Example plugin");
  await waitFor(() => document.querySelector(".plugin-detail-dialog") !== null);
  clickButton(document, "Activate");
  await waitFor(() => document.body.textContent?.includes("Confirm activation"));
  expect(document.body.textContent).toContain("prepare the database and briefly reconnect");
  clickButton(document, "Confirm activation");
}
