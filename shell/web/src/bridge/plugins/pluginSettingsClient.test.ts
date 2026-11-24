import { fetchActivatedSettingsCatalog } from "./pluginSystemClient";
import { describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import {
  createPluginSettingsOperations,
  parsePluginSettingsList,
} from "./pluginSettingsClient";

const PLUGIN_ID = "ai.branespace.example";
const DIGEST = `sha256:${"b".repeat(64)}`;

describe("plugin settings HTTP adapter", () => {
  test("uses the exact list and whole-document CAS routes", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue({
      limit: 100,
      returned_count: 1,
      snapshots: [snapshot("revision-1", { mode: "safe" })],
    });
    const put = vi
      .fn<TrustedRouteClient["put"]>()
      .mockResolvedValue(snapshot("revision-2", { mode: "fast" }));
    const operations = createPluginSettingsOperations({
      get,
      put,
      post: vi.fn(),
      postBinary: vi.fn(),
      postWithoutBody: vi.fn(),
      delete: vi.fn(),
    });

    const listed = await operations.listPluginSettings();
    const replaced = await operations.replacePluginSettings({
      pluginId: PLUGIN_ID,
      expectedRevision: listed.snapshots[0]?.revision ?? null,
      settings: { mode: "fast" },
    });

    expect(get).toHaveBeenCalledWith("/api/v1/plugin-settings?limit=100", {
      signal: undefined,
    });
    expect(put).toHaveBeenCalledWith(`/api/v1/plugin-settings/${PLUGIN_ID}`, {
      signal: undefined,
      body: {
        expected_revision: "revision-1",
        settings: { mode: "fast" },
      },
    });
    expect(replaced.revision).toBe("revision-2");
  });

  test("rejects extra response fields and inconsistent list counts", () => {
    expect(() =>
      parsePluginSettingsList({
        limit: 100,
        returned_count: 0,
        snapshots: [],
        authority_token: "must-not-pass",
      }),
    ).toThrow("Plugin settings list response is invalid");
    expect(() =>
      parsePluginSettingsList({
        limit: 100,
        returned_count: 2,
        snapshots: [snapshot("revision-1", {})],
      }),
    ).toThrow("Plugin settings list response is invalid");
  });

  test("loads only the reviewed plugin and sends its exact release on renewal", async () => {
    const saved = snapshot("revision-1", { mode: "safe" });
    const get = vi.fn().mockResolvedValue(saved), put = vi.fn().mockResolvedValue(saved);
    const operations = createPluginSettingsOperations({ get, put, post: vi.fn(), postBinary: vi.fn(), postWithoutBody: vi.fn(), delete: vi.fn() });
    const reviewed = await operations.getPluginSettings!({ pluginId: PLUGIN_ID });
    expect(get).toHaveBeenCalledExactlyOnceWith(`/api/v1/plugin-settings/${PLUGIN_ID}`, { signal: undefined });
    const renewal = { pluginId: PLUGIN_ID, expectedRevision: reviewed.revision, settings: reviewed.settings, expectedManifestDigest: DIGEST };
    await expect(operations.replacePluginSettings({ ...renewal, expectedManifestDigest: "" })).rejects.toThrow();
    expect(put).not.toHaveBeenCalled();
    await operations.replacePluginSettings(renewal);
    expect(put).toHaveBeenCalledExactlyOnceWith(`/api/v1/plugin-settings/${PLUGIN_ID}`, { signal: undefined, body: {
      expected_revision: saved.revision, expected_manifest_digest: DIGEST, settings: saved.settings,
    } });
    get.mockResolvedValue({ ...saved, plugin_id: "other.plugin" });
    await expect(operations.getPluginSettings!({ pluginId: PLUGIN_ID })).rejects.toThrow();
  });
});

function snapshot(revision: string, settings: Record<string, unknown>) {
  return {
    plugin_id: PLUGIN_ID,
    plugin_version: "1.0.0",
    manifest_digest: DIGEST,
    revision,
    settings,
    created_at: "2026-08-19T00:00:00Z",
    updated_at: "2026-08-19T00:00:00Z",
  };
}

describe("Activated connection catalog bridge", () => {
  const DIGEST = `sha256:${"a".repeat(64)}`;
  test("parses provider-neutral connection declarations and sorts requirements", async () => {
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          activated_plugin_count: 1,
          settings_schema_count: 0,
          connection_type_count: 1,
          lifecycle_error: null,
          activation_error: null,
          settings_schemas: [],
          connection_types: [
            {
              plugin_id: "ai.branespace.example",
              connection_type_id:
                "ai.branespace.example.connection.account",
              display_name: "Example account",
              aliases: ["example"],
              settings_schema: {
                type: "object",
                additionalProperties: false,
                properties: {},
              },
              secret_requirements: {
                token: {
                  kind: "token",
                  required: false,
                  display_name: "Token",
                },
                api_key: {
                  kind: "api_key",
                  required: true,
                  display_name: "API key",
                },
              },
              advertised_roles: ["model.infer"],
              default_recommended: true,
              digest: DIGEST,
            },
          ],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(
      fetchActivatedSettingsCatalog({ fetchImpl }),
    ).resolves.toMatchObject({
      connectionTypeCount: 1,
      connectionTypes: [
        {
          pluginId: "ai.branespace.example",
          displayName: "Example account",
          secretRequirements: [
            { name: "api_key", required: true, displayName: "API key" },
            { name: "token", required: false, displayName: "Token" },
          ],
          advertisedRoles: ["model.infer"],
          defaultRecommended: true,
        },
      ],
    });
  });

  test("rejects inconsistent connection counts and unknown requirement fields", async () => {
    const response = {
      activated_plugin_count: 1,
      settings_schema_count: 0,
      connection_type_count: 2,
      lifecycle_error: null,
      activation_error: null,
      settings_schemas: [],
      connection_types: [
        {
          plugin_id: "ai.branespace.example",
          connection_type_id: "ai.branespace.example.connection.account",
          display_name: "Example account",
          aliases: [],
          settings_schema: {},
          secret_requirements: {
            api_key: {
              kind: "api_key",
              required: true,
              display_name: "API key",
              raw_value: "must-not-be-accepted",
            },
          },
          advertised_roles: [],
          default_recommended: false,
          digest: DIGEST,
        },
      ],
    };
    const fetchImpl = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify(response), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    await expect(
      fetchActivatedSettingsCatalog({ fetchImpl }),
    ).rejects.toThrow("Core projection shape is invalid");
  });
});
