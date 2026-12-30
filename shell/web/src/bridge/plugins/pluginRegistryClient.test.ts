// @vitest-environment node
import { describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import {
  createPluginRegistryOperations,
  parsePluginRegistryList,
} from "./pluginRegistryClient";

const IDENTITY = `sha256:${"a".repeat(64)}`;
const FINGERPRINT = `sha256:${"b".repeat(64)}`;
const SOURCE_ID = "registry_source_00000000000000000000000000000001";
const REVISION = "rev_00000000000000000000000000000001";

describe("plugin registry trusted HTTP adapter", () => {
  test("binds package confirmation and installation to exact source and release identities", async () => {
    const root = "c".repeat(64);
    const pluginId = "ai.branespace.skill.github";
    const post = vi.fn<TrustedRouteClient["post"]>();
    const operations = createPluginRegistryOperations({ post, get: vi.fn(), put: vi.fn(),
      delete: vi.fn(), postBinary: vi.fn(), postWithoutBody: vi.fn() });
    post.mockResolvedValueOnce({ source_id: SOURCE_ID, source_revision: REVISION,
      registry_id: "ai.branespace.registry.staging", root_sha256: root, requires_explicit_confirmation: true });
    expect(await operations.probeRegistryAcquisition!({ sourceId: SOURCE_ID, expectedRevision: REVISION }))
      .toEqual({ sourceId: SOURCE_ID, sourceRevision: REVISION, rootSha256: root });
    post.mockResolvedValueOnce({ source_id: SOURCE_ID, source_revision: REVISION, root_sha256: root, changed: true });
    await operations.trustRegistryAcquisition!({ sourceId: SOURCE_ID, expectedRevision: REVISION, expectedRootSha256: root });
    expect(post).toHaveBeenLastCalledWith(`/api/v1/plugin-registries/${SOURCE_ID}/acquisition/trust`, {
      body: { expected_revision: REVISION, expected_root_sha256: root }, maxResponseBytes: 8192,
    });
    const installedRevision = "rev_00000000000000000000000000000002";
    const result = { source_id: SOURCE_ID, source_revision: installedRevision, plugin_id: pluginId,
      version: "0.1.0", package_sha256: "d".repeat(64), state: "installed", acquired: true,
      activation_changed: false, runtime_reconciliation: "manual_development_restart" };
    const input = { sourceId: SOURCE_ID, expectedRevision: REVISION, pluginId, version: "0.1.0" };
    post.mockResolvedValueOnce(result);
    expect(await operations.acquireRegistryPlugin!(input)).toEqual({ pluginId, version: "0.1.0",
      sourceRevision: installedRevision, runtimeReconciliation: "manual_development_restart" });
    expect(post).toHaveBeenLastCalledWith(`/api/v1/plugin-registries/${SOURCE_ID}/acquisition/install`, {
      body: { expected_revision: REVISION, plugin_id: pluginId, version: "0.1.0" }, maxResponseBytes: 8192,
    });
    const replaceStarter = {
      expectedSourceVersion: "0.0.9", expectedSourceManifestDigest: IDENTITY,
      expectedLifecycleVersion: "0.0.9", expectedLifecycleState: "enabled",
    } as const;
    post.mockResolvedValueOnce(result);
    await operations.acquireRegistryPlugin!({ ...input, replaceStarter });
    expect(post).toHaveBeenLastCalledWith(`/api/v1/plugin-registries/${SOURCE_ID}/acquisition/install`, {
      body: { expected_revision: REVISION, plugin_id: pluginId, version: "0.1.0", replace_starter: {
        expected_source_version: "0.0.9", expected_source_manifest_digest: IDENTITY,
        expected_lifecycle_version: "0.0.9", expected_lifecycle_state: "enabled",
      } }, maxResponseBytes: 8192,
    });
    post.mockResolvedValueOnce(result);
    await operations.acquireRegistryPlugin!(Object.assign(Object.create({ replaceStarter }), input));
    expect(post).toHaveBeenLastCalledWith(`/api/v1/plugin-registries/${SOURCE_ID}/acquisition/install`, {
      body: { expected_revision: REVISION, plugin_id: pluginId, version: "0.1.0" }, maxResponseBytes: 8192,
    });
    post.mockClear();
    for (const invalid of [null, {}, { ...replaceStarter, confirmed: true },
      { ...replaceStarter, expectedSourceVersion: null }, { ...replaceStarter, expectedSourceVersion: "0.1" },
      { ...replaceStarter, expectedSourceManifestDigest: "a".repeat(64) },
      { ...replaceStarter, expectedLifecycleVersion: null }, { ...replaceStarter, expectedLifecycleState: "active" }]) {
      await expect(operations.acquireRegistryPlugin!({ ...input, replaceStarter: invalid as typeof replaceStarter })).rejects.toThrow();
    }
    expect(post).not.toHaveBeenCalled();
    for (const changed of [{ source_id: "registry_source_00000000000000000000000000000002" },
      { source_revision: "invalid" }, { plugin_id: "ai.branespace.other" }, { version: "0.2.0" },
      { state: ["installed"] }, { runtime_reconciliation: ["managed_reconnect"] },
      { activation_changed: true }, { package_sha256: "invalid" }, { unexpected: true }]) {
      post.mockResolvedValueOnce({ ...result, ...changed });
      await expect(operations.acquireRegistryPlugin!(input)).rejects.toThrow();
    }
  });

  test("uses only fixed registry routes with exact probe and CAS payloads", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>(async (path) => {
      if (path === "/api/v1/plugin-registries") return listing();
      if (path.endsWith("/catalog?page=1&page_size=24&q=memory")) return catalog();
      return { schema_version: 1, source: source() };
    });
    const post = vi.fn<TrustedRouteClient["post"]>(async (path) =>
      path.endsWith("/probe")
        ? { schema_version: 1, probe: probe() }
        : { source: source(), changed: true },
    );
    const put = vi
      .fn<TrustedRouteClient["put"]>()
      .mockResolvedValue({ source: { ...source(), enabled: false }, changed: true });
    const remove = vi
      .fn<TrustedRouteClient["delete"]>()
      .mockResolvedValue({
        source: {
          ...source(),
          status: "deleted",
          deleted_at: "2026-08-20T00:00:00.000Z",
        },
        changed: true,
      });
    const operations = createPluginRegistryOperations({
      get,
      post,
      postBinary: vi.fn(),
      put,
      delete: remove,
      postWithoutBody: vi.fn(),
    });

    const available = await operations.listPluginRegistries();
    const inspected = await operations.inspectPluginRegistry({
      sourceId: SOURCE_ID,
    });
    const checked = await operations.probePluginRegistry({
      baseUrl: "https://registry.branespace.ai",
      allowInsecureHttp: false,
    });
    await operations.addPluginRegistry({
      kind: "official",
      baseUrl: "https://registry.branespace.ai",
      allowInsecureHttp: false,
      displayName: checked.registryName,
      enabled: true,
      priority: 0,
      expectedRegistryId: checked.registryId,
      expectedIdentityDigest: checked.identityDigest,
    });
    await operations.updatePluginRegistry({
      sourceId: available.sources[0]!.sourceId,
      expectedRevision: available.sources[0]!.revision,
      displayName: available.sources[0]!.displayName,
      enabled: false,
      priority: 0,
    });
    await operations.deletePluginRegistry({
      sourceId: SOURCE_ID,
      expectedRevision: REVISION,
    });
    const page = await operations.listPluginRegistryCatalog({
      sourceId: SOURCE_ID,
      page: 1,
      pageSize: 24,
      query: "memory",
    });

    expect(post).toHaveBeenNthCalledWith(1, "/api/v1/plugin-registries/probe", {
      signal: undefined,
      body: {
        base_url: "https://registry.branespace.ai",
        allow_insecure_http: false,
      },
      maxResponseBytes: 1_048_576,
    });
    expect(inspected.sourceId).toBe(SOURCE_ID);
    expect(get).toHaveBeenCalledWith(`/api/v1/plugin-registries/${SOURCE_ID}`, {
      signal: undefined,
      maxResponseBytes: 1_048_576,
    });
    expect(post).toHaveBeenNthCalledWith(2, "/api/v1/plugin-registries", {
      signal: undefined,
      body: {
        kind: "official",
        base_url: "https://registry.branespace.ai",
        allow_insecure_http: false,
        display_name: "Official Branespace Registry",
        enabled: true,
        priority: 0,
        expected_registry_id: "ai.branespace.registry.official",
        expected_identity_digest: IDENTITY,
      },
      maxResponseBytes: 1_048_576,
    });
    expect(put).toHaveBeenCalledWith(
      `/api/v1/plugin-registries/${SOURCE_ID}`,
      {
        signal: undefined,
        body: {
          expected_revision: REVISION,
          display_name: "Official Branespace Registry",
          enabled: false,
          priority: 0,
        },
        maxResponseBytes: 1_048_576,
      },
    );
    expect(remove).toHaveBeenCalledWith(
      `/api/v1/plugin-registries/${SOURCE_ID}`,
      {
        signal: undefined,
        body: { expected_revision: REVISION },
        maxResponseBytes: 1_048_576,
      },
    );
    expect(get).toHaveBeenLastCalledWith(
      `/api/v1/plugin-registries/${SOURCE_ID}/catalog?page=1&page_size=24&q=memory`,
      { signal: undefined, maxResponseBytes: 1_048_576 },
    );
    expect(page.items[0]?.trustMode).toBe("sandbox-only");
  });

  test("rejects extra authority fields and unknown catalog trust enums", async () => {
    expect(() =>
      parsePluginRegistryList({ ...listing(), authority_token: "must-not-pass" }),
    ).toThrow("Plugin registry list response is invalid");

    const get = vi.fn().mockResolvedValue({
      ...catalog(),
      page_size: 12,
      items: [{ ...catalog().items[0], trust_mode: "native" }],
    });
    const operations = createPluginRegistryOperations({
      get,
      post: vi.fn(),
      postBinary: vi.fn(),
      put: vi.fn(),
      delete: vi.fn(),
      postWithoutBody: vi.fn(),
    });
    await expect(
      operations.listPluginRegistryCatalog({ sourceId: SOURCE_ID }),
    ).rejects.toThrow("Plugin registry response enum is unsupported");
    expect(get).toHaveBeenCalledWith(
      `/api/v1/plugin-registries/${SOURCE_ID}/catalog?page=1&page_size=12`,
      { signal: undefined, maxResponseBytes: 1_048_576 },
    );

    const reversedKeys = parsePluginRegistryList({
      ...listing(),
      sources: [
        {
          ...source(),
          trusted_keys: [
            { ...trustedKey(), key_id: "z-key" },
            { ...trustedKey(), key_id: "A-key" },
          ],
        },
      ],
    });
    expect(reversedKeys.sources[0]?.trustedKeys.map((key) => key.keyId)).toEqual([
      "A-key",
      "z-key",
    ]);
    expect(() =>
      parsePluginRegistryList({
        ...listing(),
        sources: [
          {
            ...source(),
            trusted_keys: [trustedKey(), trustedKey()],
          },
        ],
      }),
    ).toThrow("trusted key identities are ambiguous");

    const zeroPageOperations = createPluginRegistryOperations({
      get: vi.fn().mockResolvedValue({ ...catalog(), total_pages: 0 }),
      post: vi.fn(),
      postBinary: vi.fn(),
      put: vi.fn(),
      delete: vi.fn(),
      postWithoutBody: vi.fn(),
    });
    await expect(
      zeroPageOperations.listPluginRegistryCatalog({
        sourceId: SOURCE_ID,
        pageSize: 24,
      }),
    ).rejects.toThrow("Plugin registry integer is invalid");
  });

  test("admits at most 100 non-deleted source projections", () => {
    const sources = Array.from({ length: 100 }, (_, index) => ({
      ...source(),
      source_id: `registry_source_${index.toString(16).padStart(32, "0")}`,
    }));
    expect(
      parsePluginRegistryList({ ...listing(), sources }).sources,
    ).toHaveLength(100);
    expect(() =>
      parsePluginRegistryList({
        ...listing(),
        sources: [
          ...sources,
          {
            ...source(),
            source_id: `registry_source_${(100).toString(16).padStart(32, "0")}`,
          },
        ],
      }),
    ).toThrow("Plugin registry response array is invalid");
  });

  test("rejects impossible local source identities, timestamps, and endpoints", () => {
    const invalidSources = [
      { ...source(), registry_id: "1.invalid.registry" },
      { ...source(), created_at: "2026-08-20T00:00:00Z" },
      {
        ...source(),
        api_base_url: "https://other.example/api/registry/v1",
      },
      { ...source(), api_base_url: "https://registry.branespace.ai/api/v2" },
      {
        ...source(),
        status: "deleted",
        deleted_at: "2026-08-20T00:00:00.000Z",
      },
    ];
    for (const invalid of invalidSources) {
      expect(() =>
        parsePluginRegistryList({ ...listing(), sources: [invalid] }),
      ).toThrow();
    }
  });

  test("requires explicit opt-in before sending an insecure registry URL", async () => {
    const operations = createPluginRegistryOperations({
      get: vi.fn(),
      post: vi.fn(),
      postBinary: vi.fn(),
      put: vi.fn(),
      delete: vi.fn(),
      postWithoutBody: vi.fn(),
    });
    await expect(
      operations.probePluginRegistry({
        baseUrl: "http://registry.company.lan",
        allowInsecureHttp: false,
      }),
    ).rejects.toThrow("Plugin registry URL is invalid");
  });
});

function listing() {
  return {
    schema_version: 1,
    recommended: {
      kind: "official",
      display_name: "Official Branespace Registry",
      base_url: "https://registry.branespace.ai",
      allow_insecure_http: false,
    },
    acquisition_available: false,
    acquisition_unavailable_reason: "Browsing only.",
    sources: [source()],
  };
}

function source() {
  return {
    source_id: SOURCE_ID,
    kind: "official",
    registry_id: "ai.branespace.registry.official",
    display_name: "Official Branespace Registry",
    base_url: "https://registry.branespace.ai",
    api_base_url: "https://registry.branespace.ai/api/registry/v1",
    protocol_version: "1.0",
    anonymous_access: true,
    enabled: true,
    priority: 0,
    allow_insecure_http: false,
    identity_digest: IDENTITY,
    revision: REVISION,
    status: "active",
    created_at: "2026-08-20T00:00:00.000Z",
    updated_at: "2026-08-20T00:00:00.000Z",
    deleted_at: null,
    acquisition_ready: false,
    acquisition_available: false,
    acquisition_unavailable_reason: "Browsing only.",
    trusted_keys: [trustedKey()],
  };
}

function probe() {
  return {
    registry_id: "ai.branespace.registry.official",
    registry_name: "Official Branespace Registry",
    base_url: "https://registry.branespace.ai",
    api_base_url: "https://registry.branespace.ai/api/registry/v1",
    protocol_version: "1.0",
    anonymous_access: true,
    identity_digest: IDENTITY,
    acquisition_ready: false,
    acquisition_available: false,
    acquisition_unavailable_reason: "Browsing only.",
    trusted_keys: [trustedKey()],
  };
}

function trustedKey() {
  return {
    key_id: "official-2026",
    algorithm: "ed25519",
    fingerprint: FINGERPRINT,
    status: "active",
  };
}

function catalog() {
  return {
    schema_version: 1,
    source_id: SOURCE_ID,
    registry_id: "ai.branespace.registry.official",
    page: 1,
    page_size: 24,
    total: 1,
    total_pages: 1,
    acquisition_available: false,
    items: [
      {
        plugin_id: "ai.branespace.memory.example",
        display_name: "Example memory",
        summary: "A bounded catalog fixture.",
        current_version: "1.0.0",
        release_channel: "stable",
        publisher_id: "ai.branespace",
        publisher_name: "Branespace",
        publisher_verification: "official",
        trust_mode: "sandbox-only",
        verification: "verified",
        categories: ["memory"],
      },
    ],
  };
}
