import { describe, expect, test, vi } from "vitest";

import type { PluginLifecycleProjection } from "../contracts/pluginSystem";
import { createPluginLifecycleOperations } from "./pluginLifecycleClient";
import type { TrustedRouteClient } from "./trustedRouteClient";

const DIGEST = `sha256:${"a".repeat(64)}`;

describe("plugin lifecycle trusted route client", () => {
  test("echoes the exact catalog identity to the dedicated operation route", async () => {
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
      plugin_id: "ai.branespace.example",
      name: "Example",
      version: "1.0.0",
      state: "enabled",
      enabled: true,
      changed: true,
      runtime_restart_required: true,
    });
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
      },
    );
    expect(result).toMatchObject({
      operation: "enable",
      pluginId: "ai.branespace.example",
      state: "enabled",
      runtimeRestartRequired: true,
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
});

function projection(): PluginLifecycleProjection {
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
