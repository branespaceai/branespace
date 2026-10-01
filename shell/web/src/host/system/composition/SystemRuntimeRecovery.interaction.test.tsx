import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import { ManagedRuntimeGenerationUnchangedError, ManagedRuntimeHoldUnavailableError, ManagedRuntimeReconciliationPendingError } from "../../../bridge/authority/stableShellAuthority";
import type { ManagedRuntimeReconciler, PluginLifecycleOperations } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginInventory } from "../../../contracts/plugins/pluginSystem";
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
