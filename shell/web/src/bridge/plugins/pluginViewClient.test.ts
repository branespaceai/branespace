import { describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createPluginViewOperations } from "./pluginViewClient";

const DIGEST_A = `sha256:${"a".repeat(64)}`;
const DIGEST_B = `sha256:${"b".repeat(64)}`;
const DIGEST_C = `sha256:${"c".repeat(64)}`;
const DIGEST_D = `sha256:${"d".repeat(64)}`;

describe("trusted plugin-view asset facade", () => {
  test("parses a sealed catalog and reads only its exact asset coordinate", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog());
    const post = vi.fn<TrustedRouteClient["post"]>().mockResolvedValue(assetResponse());
    const operations = createPluginViewOperations(
      { get, post } as unknown as TrustedRouteClient,
    );
    const listed = await operations.listPluginViewTypes();
    const view = listed.viewTypes[0]!;
    const asset = view.assets[0]!;

    await expect(operations.readPluginViewAsset({ view, asset })).resolves.toMatchObject({
      view: { viewTypeId: "example.records.view.v1" },
      asset: { role: "script", sizeBytes: 3 },
      bytesBase64: "YWJj",
    });
    expect(post).toHaveBeenCalledWith("/api/v1/plugin-view-assets/read", {
      body: {
        declaring_plugin_id: "ai.example.records",
        plugin_version: "1.2.3",
        view_type_id: "example.records.view.v1",
        declaration_digest: DIGEST_A,
        manifest_digest: DIGEST_B,
        activation_lifecycle_revision: 7,
        runtime_artifact_revision: DIGEST_C,
        asset_role: "script",
        path: "web/app.js",
        size_bytes: 3,
        content_digest: DIGEST_D,
      },
      signal: undefined,
      maxResponseBytes: 8 * 1_024 * 1_024,
    });
  });

  test("rejects drift and executable catalog extension members", async () => {
    const get = vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog());
    const post = vi.fn<TrustedRouteClient["post"]>();
    const operations = createPluginViewOperations(
      { get, post } as unknown as TrustedRouteClient,
    );
    const listed = await operations.listPluginViewTypes();
    const view = listed.viewTypes[0]!;
    await expect(
      operations.readPluginViewAsset({
        view: { ...view, manifestDigest: `sha256:${"e".repeat(64)}` },
        asset: view.assets[0]!,
      }),
    ).rejects.toThrow("current activated catalog");
    expect(post).not.toHaveBeenCalled();

    const extended = catalog();
    Object.assign(extended.view_types[0], { url: "https://example.invalid" });
    const extendedOperations = createPluginViewOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(extended),
    } as unknown as TrustedRouteClient);
    await expect(extendedOperations.listPluginViewTypes()).rejects.toThrow(
      "response shape",
    );
  });

  test("rejects asset response bytes that do not match the sealed length", async () => {
    const operations = createPluginViewOperations({
      get: vi.fn<TrustedRouteClient["get"]>().mockResolvedValue(catalog()),
      post: vi.fn<TrustedRouteClient["post"]>().mockResolvedValue({
        ...assetResponse(),
        bytes_base64: "YQ==",
      }),
    } as unknown as TrustedRouteClient);
    const listed = await operations.listPluginViewTypes();
    await expect(operations.readPluginViewAsset({
      view: listed.viewTypes[0]!,
      asset: listed.viewTypes[0]!.assets[0]!,
    })).rejects.toThrow("byte length");
  });
});

function catalog() {
  return {
    schema_version: 1,
    view_types: [{
      declaring_plugin_id: "ai.example.records",
      plugin_name: "Example records",
      plugin_version: "1.2.3",
      view_type_id: "example.records.view.v1",
      title: "Example records",
      description: "Browse example records.",
      declaration_digest: DIGEST_A,
      manifest_digest: DIGEST_B,
      activation_lifecycle_revision: 7,
      runtime_artifact_revision: DIGEST_C,
      assets: [{
        role: "script",
        path: "web/app.js",
        size_bytes: 3,
        content_digest: DIGEST_D,
      }],
      record_access: [{
        record_type_id: "example.record.v1",
        declaration_digest: DIGEST_A,
        operations: ["query", "read", "present_create", "present_update", "present_delete"],
      }],
    }],
  };
}

function assetResponse() {
  return {
    schema_version: 1,
    declaring_plugin_id: "ai.example.records",
    plugin_version: "1.2.3",
    view_type_id: "example.records.view.v1",
    declaration_digest: DIGEST_A,
    manifest_digest: DIGEST_B,
    activation_lifecycle_revision: 7,
    runtime_artifact_revision: DIGEST_C,
    asset_role: "script",
    path: "web/app.js",
    size_bytes: 3,
    content_digest: DIGEST_D,
    encoding: "base64",
    bytes_base64: "YWJj",
  };
}
