// @vitest-environment node
import { describe, expect, test, vi } from "vitest";

import type {
  PluginRegistryCatalogItem,
  PluginRegistryOperations,
  PluginRegistrySource,
} from "../../../../contracts/plugins/pluginRegistry";
import type { PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
import {
  checkInstalledPluginRegistryReleases,
  compareRegistryRelease,
} from "./pluginUpdateCheck";

describe("explicit plugin registry update checks", () => {
  test("compares only exact numeric triplets and supports large components", () => {
    expect(compareRegistryRelease("1.2.3", "1.2.3")).toBe("current");
    expect(compareRegistryRelease("1.2.3", "1.2.4")).toBe("higher");
    expect(compareRegistryRelease("2.0.0", "1.99.99")).toBe("lower");
    expect(compareRegistryRelease("1.02.3", "1.2.3")).toBe("different");
    expect(
      compareRegistryRelease(
        "999999999999999999999999.0.0",
        "1000000000000000000000000.0.0",
      ),
    ).toBe("higher");
    expect(compareRegistryRelease("1.0.0", "release-next")).toBe(
      "different",
    );
  });

  test("keeps completed registry claims source-attributed and discards a failed source atomically", async () => {
    const completed = registrySource("completed", 20);
    const failed = registrySource("failed", 10);
    const catalog = vi.fn<
      PluginRegistryOperations["listPluginRegistryCatalog"]
    >(async (input) => {
      if (input.sourceId === failed.sourceId) {
        throw new Error("Registry unavailable");
      }
      return catalogPage(
        completed,
        input.query ?? "",
        input.query === "ai.branespace.alpha" ? "1.1.0" : "opaque-next",
      );
    });
    const operations = registryOperations({
      listPluginRegistries: vi.fn().mockResolvedValue({
        recommended: {
          kind: "official",
          displayName: "Official Branespace Registry",
          baseUrl: "https://registry.branespace.ai",
          allowInsecureHttp: false,
        },
        acquisitionAvailable: false,
        acquisitionUnavailableReason: "Remote acquisition is unavailable.",
        sources: [completed, failed],
      }),
      listPluginRegistryCatalog: catalog,
    });

    const result = await checkInstalledPluginRegistryReleases({
      operations,
      plugins: [plugin("beta"), plugin("alpha")],
    });

    expect(result).toMatchObject({
      enabledSourceCount: 2,
      checkedSourceCount: 1,
      installedPluginCount: 2,
      checkedPluginCount: 2,
      uncheckedPluginCount: 0,
      acquisitionUnavailableReason: "Remote acquisition is unavailable.",
    });
    expect(result.sourceFailures).toEqual([
      {
        sourceId: failed.sourceId,
        registryId: failed.registryId,
        sourceDisplayName: failed.displayName,
      },
    ]);
    expect(result.claims).toEqual([
      expect.objectContaining({
        pluginId: "ai.branespace.alpha",
        installedVersion: "1.0.0",
        advertisedVersion: "1.1.0",
        relation: "higher",
        source: completed,
      }),
      expect.objectContaining({
        pluginId: "ai.branespace.beta",
        installedVersion: "1.0.0",
        advertisedVersion: "opaque-next",
        relation: "different",
        source: completed,
      }),
    ]);
    expect(catalog.mock.calls.map(([input]) => input.sourceId)).toEqual([
      failed.sourceId,
      completed.sourceId,
      completed.sourceId,
    ]);
  });

  test("bounds installed-plugin disclosure to each enabled registry", async () => {
    const source = registrySource("bounded", 1);
    const catalog = vi.fn<
      PluginRegistryOperations["listPluginRegistryCatalog"]
    >(async (input) => catalogPage(source, input.query ?? "", "1.0.0"));
    const operations = registryOperations({
      listPluginRegistries: vi.fn().mockResolvedValue({
        recommended: {
          kind: "official",
          displayName: "Official Branespace Registry",
          baseUrl: "https://registry.branespace.ai",
          allowInsecureHttp: false,
        },
        acquisitionAvailable: false,
        acquisitionUnavailableReason: "Remote acquisition is unavailable.",
        sources: [source],
      }),
      listPluginRegistryCatalog: catalog,
    });

    const result = await checkInstalledPluginRegistryReleases({
      operations,
      plugins: Array.from({ length: 130 }, (_, index) => plugin(String(index))),
    });

    expect(result.checkedPluginCount).toBe(128);
    expect(result.uncheckedPluginCount).toBe(2);
    expect(catalog).toHaveBeenCalledTimes(128);
  });

  test("bounds the total catalog-query fanout without selecting a registry winner", async () => {
    const sources = Array.from({ length: 100 }, (_, index) =>
      registrySource(`source${index}`, index),
    );
    const catalog = vi.fn<
      PluginRegistryOperations["listPluginRegistryCatalog"]
    >(async (input) => {
      const source = sources.find((candidate) => candidate.sourceId === input.sourceId);
      if (source === undefined) throw new Error("Unexpected source.");
      return catalogPage(source, input.query ?? "", "1.0.0");
    });
    const operations = registryOperations({
      listPluginRegistries: vi.fn().mockResolvedValue({
        recommended: {
          kind: "official",
          displayName: "Official Branespace Registry",
          baseUrl: "https://registry.branespace.ai",
          allowInsecureHttp: false,
        },
        acquisitionAvailable: false,
        acquisitionUnavailableReason: "Remote acquisition is unavailable.",
        sources,
      }),
      listPluginRegistryCatalog: catalog,
    });

    const result = await checkInstalledPluginRegistryReleases({
      operations,
      plugins: Array.from({ length: 130 }, (_, index) => plugin(String(index))),
    });

    expect(result.enabledSourceCount).toBe(100);
    expect(result.checkedSourceCount).toBe(100);
    expect(result.checkedPluginCount).toBe(2);
    expect(result.uncheckedPluginCount).toBe(128);
    expect(catalog).toHaveBeenCalledTimes(200);
    expect(new Set(catalog.mock.calls.map(([input]) => input.sourceId))).toEqual(
      new Set(sources.map((source) => source.sourceId)),
    );
  });
});

function plugin(suffix: string): PluginLifecycleProjection {
  return {
    pluginId: `ai.branespace.${suffix}`,
    name: `Plugin ${suffix}`,
    version: "1.0.0",
    sourceDiscovered: true,
    sourceVersion: "1.0.0",
    sourceManifestDigest: `sha256:${"a".repeat(64)}`,
    installed: true,
    lifecycleVersion: "1.0.0",
    lifecycleState: "enabled",
    enabled: true,
    activated: true,
    runtimeLoaded: true,
    preflightState: "eligible",
    preflightBlockers: [],
    runtimeState: "loaded",
    runtimeDetail: "Loaded.",
  };
}

function registrySource(suffix: string, priority: number): PluginRegistrySource {
  return {
    sourceId: `source-${suffix}`,
    kind: "custom",
    registryId: `ai.branespace.registry.${suffix}`,
    displayName: `Registry ${suffix}`,
    baseUrl: `https://${suffix}.example.test`,
    apiBaseUrl: `https://${suffix}.example.test/api/registry/v1`,
    protocolVersion: "1.0",
    anonymousAccess: true,
    enabled: true,
    priority,
    allowInsecureHttp: false,
    identityDigest: `sha256:${"b".repeat(64)}`,
    revision: `revision-${suffix}`,
    status: "active",
    createdAt: "2026-01-01T00:00:00Z",
    updatedAt: "2026-01-01T00:00:00Z",
    deletedAt: null,
    acquisitionReady: false,
    acquisitionAvailable: false,
    acquisitionUnavailableReason: "Remote acquisition is unavailable.",
    trustedKeys: [],
  };
}

function catalogPage(
  source: PluginRegistrySource,
  pluginId: string,
  version: string,
) {
  return {
    sourceId: source.sourceId,
    registryId: source.registryId,
    page: 1,
    pageSize: 50,
    total: 1,
    totalPages: 1,
    acquisitionAvailable: false as const,
    items: [catalogItem(pluginId, version)],
  };
}

function catalogItem(
  pluginId: string,
  version: string,
): PluginRegistryCatalogItem {
  return {
    pluginId,
    displayName: pluginId,
    summary: "Catalog metadata.",
    currentVersion: version,
    releaseChannel: "stable",
    publisherId: "ai.branespace.publisher",
    publisherName: "Branespace",
    publisherVerification: "official",
    trustMode: "sandbox-only",
    verification: "official",
    categories: [],
  };
}

function registryOperations(
  overrides: Partial<PluginRegistryOperations>,
): PluginRegistryOperations {
  const unexpected = async (): Promise<never> => {
    throw new Error("Unexpected registry operation.");
  };
  return {
    listPluginRegistries: overrides.listPluginRegistries ?? unexpected,
    inspectPluginRegistry: overrides.inspectPluginRegistry ?? unexpected,
    probePluginRegistry: overrides.probePluginRegistry ?? unexpected,
    addPluginRegistry: overrides.addPluginRegistry ?? unexpected,
    updatePluginRegistry: overrides.updatePluginRegistry ?? unexpected,
    deletePluginRegistry: overrides.deletePluginRegistry ?? unexpected,
    listPluginRegistryCatalog:
      overrides.listPluginRegistryCatalog ?? unexpected,
  };
}
