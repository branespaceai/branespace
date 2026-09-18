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
