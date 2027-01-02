// @vitest-environment node
import { describe, expect, test, vi } from "vitest";

import type { PluginLifecycleProjection } from "../../contracts/plugins/pluginSystem";
import {
  createPluginLifecycleOperations,
  PLUGIN_AGENT_ACTIVITY_CODE,
  PLUGIN_AGENT_ACTIVITY_MESSAGE,
} from "./pluginLifecycleClient";
import { postJson } from "../transport/apiClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const DIGEST = `sha256:${"a".repeat(64)}`;

describe("plugin lifecycle trusted route client", () => {
  test("sends the private recovery seed only on the fixed activation route and checks the echo", async () => {
    const monitorToken = "Q".repeat(43);
    const requestId = "10000000-0000-4000-8000-000000000009";
    const fetchImpl = vi.fn<typeof fetch>().mockImplementation(async () => new Response(JSON.stringify(preparationResponse({
      request_id: requestId, monitor_token: monitorToken,
    })), { status: 202, headers: { "Content-Type": "application/json" } }));
    const operations = createPluginLifecycleOperations(routeClient((path, options) => postJson(path, { ...options, fetchImpl })));
    await expect(operations.activatePlugin({ plugin: projection(), preparationToken: monitorToken })).resolves.toMatchObject({
      preparationReceipt: { requestId, monitorToken },
    });
    const [url, request] = fetchImpl.mock.calls[0]!;
    expect(String(url)).toMatch(/\/api\/v1\/plugins\/ai\.branespace\.example\/activate$/);
    expect(request?.redirect).toBe("error");
    expect(new Headers(request?.headers).get("Branespace-Preparation-Token")).toBe(monitorToken);
    expect(String(request?.body)).not.toContain(monitorToken);
    await expect(operations.enablePlugin({ plugin: projection(), preparationToken: monitorToken })).rejects.toThrow();
    expect(fetchImpl).toHaveBeenCalledOnce();
    await expect(operations.activatePlugin({ plugin: projection(), preparationToken: "b".repeat(43) })).rejects.toThrow("match this activation");
  });
  test.each([null, `sha256:${"b".repeat(64)}`])("keeps HTTP202 preparation acceptance separate from activation success (%s)", async (artifact) => {
    const fetchImpl = vi.fn(async () => new Response(JSON.stringify(preparationResponse({
      runtime_artifact_revision: artifact,
    })), { status: 202, headers: { "Content-Type": "application/json" } }));
    const post: TrustedRouteClient["post"] = (path, options) => postJson(path, { ...options, fetchImpl });
    const result = await createPluginLifecycleOperations(routeClient(post)).activatePlugin({ plugin: projection() });
    expect(result).toEqual({
      operation: "activate", pluginId: "ai.branespace.example", version: "1.0.0",
      state: null, activated: null, preparationAccepted: true, alreadyApplied: false,
      manifestDigest: DIGEST, runtimeArtifactRevision: artifact,
      runtimeReconciliation: "managed_reconnect", failureCode: null, failureDetail: null,
    });
    expect(fetchImpl).toHaveBeenCalledOnce();
  });

  test.each([
    { plugin_id: "ai.branespace.other" },
    { version: "2.0.0" },
    { manifest_digest: null },
    { manifest_digest: `sha256:${"c".repeat(64)}` },
    { runtime_artifact_revision: "unverified" },
    { preparation_accepted: false },
    { preparation_accepted: "true" },
    { runtime_reconciliation: "not_required" },
    { runtime_reconciliation: "manual_development_restart" },
    { activated: true },
    { event_appended: true },
    { failure_code: null },
  ])("rejects inconsistent or mixed preparation response %j without retry", async (overrides) => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(preparationResponse(overrides));
    await expect(createPluginLifecycleOperations(routeClient(post)).activatePlugin({ plugin: projection() }))
      .rejects.toBeInstanceOf(TypeError);
    expect(post).toHaveBeenCalledOnce();
  });

  test("does not accept preparation on another lifecycle operation or with missing pins", async () => {
    const missingPin = preparationResponse();
    delete missingPin.runtime_artifact_revision;
    const post = vi.fn<TrustedRouteClient["post"]>()
      .mockResolvedValueOnce(preparationResponse()).mockResolvedValueOnce(missingPin);
    const operations = createPluginLifecycleOperations(routeClient(post));
    await expect(operations.enablePlugin({ plugin: projection() })).rejects.toBeInstanceOf(TypeError);
    await expect(operations.activatePlugin({ plugin: projection() })).rejects.toBeInstanceOf(TypeError);
    expect(post).toHaveBeenCalledTimes(2);
  });

  test("preserves a real HTTP busy refusal as a bounded definite rejection", async () => {
    const post: TrustedRouteClient["post"] = (path, options) => postJson(path, {
      ...options,
      fetchImpl: async () => new Response(
        JSON.stringify({ detail: PLUGIN_AGENT_ACTIVITY_CODE }),
        { status: 422, headers: { "Content-Type": "application/json" } },
      ),
    });
    const operations = createPluginLifecycleOperations(routeClient(post));
    for (const operation of [
      operations.installPlugin,
      operations.enablePlugin,
      operations.disablePlugin,
      operations.uninstallPlugin,
      operations.activatePlugin,
    ]) {
      await expect(operation({ plugin: projection() })).rejects.toMatchObject({
        name: "ApiClientError",
        kind: "http",
        status: 422,
        detailCode: PLUGIN_AGENT_ACTIVITY_CODE,
        message: PLUGIN_AGENT_ACTIVITY_MESSAGE,
      });
    }
  });

  test("accepts managed instruction-only transitions tied to the reviewed manifest", async () => {
    const plugin = projection({ pluginId: "local.skills.s11111111111111111111111111111111", lifecycleState: "enabled", enabled: true });
    const post = vi.fn<TrustedRouteClient["post"]>();
    const operations = createPluginLifecycleOperations(routeClient(post));
    const proof = { plugin_id: plugin.pluginId, runtime_reconciliation: "not_required", managed_skill_manifest_digest: DIGEST };
    const disabled = { ...enableResponse(true, "not_required"), ...proof, state: "disabled", enabled: false };
    post.mockResolvedValueOnce(disabled);
    await expect(operations.disablePlugin({ plugin })).resolves.toMatchObject({ state: "disabled", runtimeReconciliation: "not_required" });
    post.mockResolvedValueOnce({ ...enableResponse(true, "not_required"), ...proof });
    await expect(operations.enablePlugin({ plugin: { ...plugin, lifecycleState: "disabled", enabled: false } }))
      .resolves.toMatchObject({ state: "enabled", runtimeReconciliation: "not_required" });
    post.mockResolvedValueOnce({ ...activationResponse(), ...proof });
    await expect(operations.activatePlugin({ plugin })).resolves.toMatchObject({ activated: true, runtimeReconciliation: "not_required" });
    post.mockResolvedValueOnce({ ...disabled, state: null });
    await expect(operations.uninstallPlugin({ plugin })).resolves.toMatchObject({ state: null, runtimeReconciliation: "not_required" });
    expect(post).toHaveBeenCalledTimes(4);
  });

  test("keeps missing, contradictory, stale and lost skill replies uncertain without replay", async () => {
    const plugin = projection({ pluginId: "local.skills.s11111111111111111111111111111111", lifecycleState: "enabled", enabled: true });
    const post = vi.fn<TrustedRouteClient["post"]>();
    const operations = createPluginLifecycleOperations(routeClient(post));
    const disabled = { ...enableResponse(true, "not_required"), plugin_id: plugin.pluginId, state: "disabled", enabled: false };
    const verified = { ...disabled, managed_skill_manifest_digest: DIGEST };
    for (const receipt of [disabled, { ...verified, managed_skill_manifest_digest: null },
      { ...verified, managed_skill_manifest_digest: `sha256:${"f".repeat(64)}` },
      { ...verified, runtime_reconciliation: "managed_reconnect" }, { ...verified, changed: false }]) {
      post.mockResolvedValueOnce(receipt);
      await expect(operations.disablePlugin({ plugin })).rejects.toBeInstanceOf(TypeError);
    }
    for (const mismatch of [{ pluginId: "example.plugin" }, { runtimeLoaded: true }, { sourceDiscovered: false },
      { sourceManifestDigest: null }, { sourceVersion: "1.1.0" }]) {
      const current = { ...plugin, ...mismatch };
      post.mockResolvedValueOnce({ ...verified, plugin_id: current.pluginId });
      await expect(operations.disablePlugin({ plugin: current })).rejects.toBeInstanceOf(TypeError);
    }
    post.mockResolvedValueOnce({ ...disabled, state: null });
    await expect(operations.uninstallPlugin({ plugin })).rejects.toBeInstanceOf(TypeError);
    post.mockResolvedValueOnce({ ...activationResponse(), plugin_id: plugin.pluginId, runtime_reconciliation: "not_required",
      managed_skill_manifest_digest: DIGEST, runtime_artifact_revision: null });
    await expect(operations.activatePlugin({ plugin })).rejects.toBeInstanceOf(TypeError);
    post.mockRejectedValueOnce(new Error("reply lost"));
    await expect(operations.disablePlugin({ plugin })).rejects.toThrow("reply lost");
    expect(post).toHaveBeenCalledTimes(13);
  });

  test("uninstalls the reviewed lifecycle identity and rejects contradictory removal receipts", async () => {
    const plugin = projection();
    const receipt = { plugin_id: plugin.pluginId, name: plugin.name, version: plugin.lifecycleVersion,
      state: null, changed: true, enabled: false, runtime_reconciliation: "not_required" };
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(receipt);
    const remove = createPluginLifecycleOperations(routeClient(post)).uninstallPlugin;
    await expect(remove({ plugin })).resolves.toMatchObject({ operation: "uninstall", state: null });
    expect(post).toHaveBeenCalledWith(`/api/v1/plugins/${plugin.pluginId}/uninstall`, expect.objectContaining({
      body: { expected_source_version: plugin.sourceVersion, expected_source_manifest_digest: plugin.sourceManifestDigest,
        expected_lifecycle_version: plugin.lifecycleVersion, expected_lifecycle_state: plugin.lifecycleState },
    }));
    for (const wrong of [{ state: "disabled" }, { changed: false }, { enabled: true }, { version: "2.0.0" }]) {
      post.mockResolvedValueOnce({ ...receipt, ...wrong });
      await expect(remove({ plugin })).rejects.toBeInstanceOf(TypeError);
    }
    expect(post).toHaveBeenCalledTimes(5);
  });

  test("echoes the exact catalog identity to the dedicated operation route", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>()
      .mockResolvedValue(enableResponse(true, "managed_reconnect"));
    const operations = createPluginLifecycleOperations(routeClient(post));

    const result = await operations.enablePlugin({ plugin: projection() });

    expect(post).toHaveBeenCalledWith(
      "/api/v1/plugins/ai.branespace.example/enable",
      {
        body: {
          expected_source_version: "1.0.0",
          expected_source_manifest_digest: DIGEST,
          expected_lifecycle_version: "1.0.0",
          expected_lifecycle_state: "installed",
        },
        signal: undefined,
        maxResponseBytes: 16_384,
        errorDetails: { 422: [PLUGIN_AGENT_ACTIVITY_CODE] },
      },
    );
    expect(result).toMatchObject({
      operation: "enable",
      pluginId: "ai.branespace.example",
      version: "1.0.0",
      state: "enabled",
      runtimeReconciliation: "managed_reconnect",
      manifestDigest: null,
      runtimeArtifactRevision: null,
    });
  });

  test("rejects an inconsistent response identity", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      plugin_id: "ai.branespace.other",
    });
    const operations = createPluginLifecycleOperations(routeClient(post));

    await expect(
      operations.installPlugin({ plugin: projection() }),
    ).rejects.toThrow("identity is inconsistent");
  });

  test("retains and binds the exact activation identity", async () => {
    const artifactDigest = `sha256:${"b".repeat(64)}`;
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(activationResponse());
    const operations = createPluginLifecycleOperations(routeClient(post));

    await expect(
      operations.activatePlugin({ plugin: projection() }),
    ).resolves.toMatchObject({
      operation: "activate",
      version: "1.0.0",
      manifestDigest: DIGEST,
      runtimeArtifactRevision: artifactDigest,
      runtimeReconciliation: "managed_reconnect",
    });

    for (const [mismatch, error] of [
      [{ version: "2.0.0" }, "source version is inconsistent"],
      [{ manifest_digest: `sha256:${"c".repeat(64)}` }, "source identity is inconsistent"],
    ] as const) {
      post.mockResolvedValueOnce({ ...activationResponse(), ...mismatch });
      await expect(operations.activatePlugin({ plugin: projection() })).rejects.toThrow(error);
    }
  });

  test("accepts the exact already-activated and failed activation variants", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValueOnce({
        ...activationResponse(),
        already_activated: true,
        event_appended: false,
        runtime_reconciliation: "not_required",
      })
      .mockResolvedValueOnce({
        ...activationResponse(),
        activated: false,
        event_appended: true,
        manifest_path: null,
        manifest_digest: null,
        runtime_artifact_revision: null,
        failure_code: "activation_manifest_missing",
        failure_detail: "Activation manifest is unavailable.",
        runtime_reconciliation: "not_required",
      });
    const operations = createPluginLifecycleOperations(routeClient(post));

    await expect(
      operations.activatePlugin({
        plugin: projection({ activated: true }),
      }),
    ).resolves.toMatchObject({
      activated: true,
      alreadyApplied: true,
      failureCode: null,
      runtimeReconciliation: "not_required",
    });
    await expect(
      operations.activatePlugin({ plugin: projection() }),
    ).resolves.toMatchObject({
      activated: false,
      alreadyApplied: false,
      failureCode: "activation_manifest_missing",
      runtimeReconciliation: "not_required",
    });
  });

  test.each([
    {
      label: "successful activation with a failure",
      changes: { failure_code: "activation_failed", failure_detail: "Activation failed." },
    },
    {
      label: "failed activation without a failure",
      changes: {
        activated: false,
        runtime_artifact_revision: null,
        runtime_reconciliation: "not_required",
      },
    },
    {
      label: "new activation without its durable event",
      changes: { event_appended: false },
    },
    {
      label: "already-active result with a new event",
      changes: { already_activated: true, runtime_reconciliation: "not_required" },
    },
    {
      label: "failed activation with a staged runtime revision",
      changes: {
        activated: false,
        failure_code: "activation_failed",
        failure_detail: "Activation failed.",
        runtime_reconciliation: "not_required",
      },
    },
  ])("rejects $label", async ({ changes }) => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      ...activationResponse(), ...changes,
    });
    const operations = createPluginLifecycleOperations(routeClient(post));

    await expect(
      operations.activatePlugin({ plugin: projection() }),
    ).rejects.toThrow("activation outcome is inconsistent");
  });

  test("rejects a newly activated result that contradicts an already-active submission", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValue(activationResponse());
    const operations = createPluginLifecycleOperations(routeClient(post));

    await expect(
      operations.activatePlugin({
        plugin: projection({ activated: true }),
      }),
    ).rejects.toThrow("activation response contradicts submitted state");
  });

  test("accepts managed replacement install and rejects reconciliation for a plain install", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      ...firstInstallResponse(),
      release_replaced: true,
      runtime_reconciliation: "managed_reconnect",
    });
    const operations = createPluginLifecycleOperations(routeClient(post));

    await expect(
      operations.installPlugin({ plugin: projection() }),
    ).resolves.toMatchObject({
      operation: "install",
      version: "1.0.0",
      alreadyApplied: false,
      runtimeReconciliation: "managed_reconnect",
    });

    post.mockResolvedValueOnce({
      ...firstInstallResponse(),
      runtime_reconciliation: "managed_reconnect",
    });
    await expect(
      operations.installPlugin({
        plugin: uninstalledProjection(),
      }),
    ).rejects.toThrow("reconciliation response is inconsistent");
  });

  test("rejects an install response that is enabled or not in installed state", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>();
    const operations = createPluginLifecycleOperations(routeClient(post));

    for (const invalid of [{ state: "enabled" }, { enabled: true }]) {
      post.mockResolvedValueOnce({ ...firstInstallResponse(), ...invalid });
      await expect(operations.installPlugin({ plugin: projection() }))
        .rejects.toThrow("install response state is invalid");
    }
    expect(post).toHaveBeenCalledTimes(2);
  });

  test("binds install disposition to the submitted installed state", async () => {
    const firstInstall = firstInstallResponse();
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValueOnce(firstInstall)
      .mockResolvedValueOnce({
        ...firstInstall,
        release_replaced: true,
        runtime_reconciliation: "managed_reconnect",
      })
      .mockResolvedValueOnce(firstInstall);
    const operations = createPluginLifecycleOperations(routeClient(post));
    const uninstalled = uninstalledProjection();

    await expect(
      operations.installPlugin({ plugin: uninstalled }),
    ).resolves.toMatchObject({ alreadyApplied: false });
    await expect(
      operations.installPlugin({ plugin: uninstalled }),
    ).rejects.toThrow("install response contradicts submitted state");
    await expect(
      operations.installPlugin({ plugin: projection() }),
    ).rejects.toThrow("install response contradicts submitted state");
  });

  test("rejects a no-op transition that claims managed reconciliation", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>()
      .mockResolvedValue(enableResponse(false, "managed_reconnect"));
    const operations = createPluginLifecycleOperations(routeClient(post));

    await expect(
      operations.enablePlugin({
        plugin: projection({ lifecycleState: "enabled", enabled: true }),
      }),
    ).rejects.toThrow("reconciliation response is inconsistent");
  });

  test("binds the changed claim to the submitted lifecycle state", async () => {
    const post = vi
      .fn<TrustedRouteClient["post"]>()
      .mockResolvedValueOnce(enableResponse(false, "not_required"))
      .mockResolvedValueOnce(enableResponse(false, "not_required"));
    const operations = createPluginLifecycleOperations(routeClient(post));

    await expect(
      operations.enablePlugin({ plugin: projection() }),
    ).rejects.toThrow("change claim is inconsistent");
    await expect(
      operations.enablePlugin({
        plugin: projection({ lifecycleState: "enabled", enabled: true }),
      }),
    ).resolves.toMatchObject({ alreadyApplied: true });
  });
});

function enableResponse(changed: boolean, reconciliation: "managed_reconnect" | "not_required") {
  return {
    plugin_id: "ai.branespace.example",
    name: "Example",
    version: "1.0.0",
    state: "enabled",
    enabled: true,
    changed,
    runtime_reconciliation: reconciliation,
  };
}

function firstInstallResponse() {
  return {
    plugin_id: "ai.branespace.example",
    name: "Example",
    version: "1.0.0",
    state: "installed",
    enabled: false,
    already_installed: false,
    release_replaced: false,
    runtime_loaded: false,
    runtime_reconciliation: "not_required",
  };
}

function uninstalledProjection() {
  return projection({ installed: false, lifecycleVersion: null, lifecycleState: null });
}

function preparationResponse(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    plugin_id: "ai.branespace.example", name: "Example", version: "1.0.0",
    manifest_digest: DIGEST, runtime_artifact_revision: `sha256:${"b".repeat(64)}`,
    preparation_accepted: true, runtime_reconciliation: "managed_reconnect", ...overrides,
  };
}

function activationResponse() {
  return {
    plugin_id: "ai.branespace.example",
    name: "Example",
    version: "1.0.0",
    activated: true,
    already_activated: false,
    event_appended: true,
    manifest_path: "/plugins/example/plugin.json",
    manifest_digest: DIGEST,
    runtime_artifact_revision: `sha256:${"b".repeat(64)}`,
    failure_code: null,
    failure_detail: null,
    runtime_reconciliation: "managed_reconnect",
  };
}

function projection(
  overrides: Partial<PluginLifecycleProjection> = {},
): PluginLifecycleProjection {
  return {
    pluginId: "ai.branespace.example",
    name: "Example",
    version: "1.0.0",
    sourceDiscovered: true,
    sourceVersion: "1.0.0",
    sourceManifestDigest: DIGEST,
    installed: true,
    lifecycleVersion: "1.0.0",
    lifecycleState: "installed",
    enabled: false,
    activated: false,
    runtimeLoaded: false,
    preflightState: "blocked",
    preflightBlockers: [],
    runtimeState: null,
    runtimeDetail: null,
    ...overrides,
  };
}

function routeClient(post: TrustedRouteClient["post"]): TrustedRouteClient {
  return {
    get: vi.fn(),
    post,
    postBinary: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
    postWithoutBody: vi.fn(),
  };
}
