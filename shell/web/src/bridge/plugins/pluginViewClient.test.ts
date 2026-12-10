// @vitest-environment node
import { createHash } from "node:crypto";
import { Blob as NodeBlob } from "node:buffer";
import { describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createPluginViewOperations } from "./pluginViewClient";

const DIGEST_A = `sha256:${"a".repeat(64)}`;
const DIGEST_B = `sha256:${"b".repeat(64)}`;
const DIGEST_C = `sha256:${"c".repeat(64)}`;
const DIGEST_D = `sha256:${"d".repeat(64)}`;

describe("trusted plugin-view asset facade", () => {
  test("a v7 read checks the bound release, byte signature and digest before delivery", async () => {
    const mediaType = "application/x-scene";
    const descriptor = { ...catalog().view_types[0]!, bridge_version: 7, placement: "contextual",
      record_access: [], operation_access: [], subject_access: [{
        kind: "file_version", media_type: mediaType, extensions: [".scene"], magic: "SCENE", max_bytes: 1024,
      }] };
    const content = "SCENE-one";
    const digest = (value: string) => createHash("sha256").update(value).digest("hex");
    const item = { conversation_id: "conversation", turn_id: "turn", version_id: "version",
      name: "My.scene", media_type: mediaType, sha256: digest(content), size_bytes: content.length,
      captured_at: "2026-11-27T00:00:00Z", view: descriptor };
    const get = vi.fn().mockResolvedValue({ schema_version: 1, view_types: [descriptor] });
    const post = vi.fn().mockResolvedValue({ schema_version: 1, items: [item] });
    const postJsonBinary = vi.fn().mockResolvedValue(new NodeBlob([content]));
    const operations = createPluginViewOperations({ get, post, postJsonBinary } as unknown as TrustedRouteClient);
    await operations.listPluginViewTypes();
    const [offer] = await operations.listFilePreviews!({ conversationId: "conversation", turnIds: ["turn"] });
    const read = await operations.readFilePreview!({ offer: offer! });
    expect(read.blob.type).toBe(mediaType);
    expect(await read.blob.text()).toBe(content);
    postJsonBinary.mockResolvedValue(new NodeBlob(["SCENE-two"]));
    await expect(operations.readFilePreview!({ offer: offer! })).rejects.toThrow("content changed");
    postJsonBinary.mockResolvedValue(new NodeBlob(["OTHER-one"]));
    await expect(operations.readFilePreview!({ offer: { ...offer!, sha256: digest("OTHER-one") } })).rejects.toThrow("content changed");
    get.mockResolvedValue({ schema_version: 1, view_types: [] });
    await operations.listPluginViewTypes();
    await expect(operations.readFilePreview!({ offer: offer! })).rejects.toThrow("current activated catalog");
    expect(postJsonBinary).toHaveBeenCalledTimes(3);
  });

  test("v5 reads exact named resources and keeps human file eligibility in currentness", async () => {
    const get = vi.fn().mockResolvedValue(appCatalog());
    const post = vi.fn().mockResolvedValue({ ...assetResponse(), asset_role: "worker", resource_id: "geometry.worker", path: "web/geometry.js" });
    const operations = createPluginViewOperations({ get, post } as unknown as TrustedRouteClient);
    const view = (await operations.listPluginViewTypes()).viewTypes[0]!;
    expect(view).toMatchObject({ bridgeVersion: 5, workerAccess: true, fileAccess: ["open", "save", "export"] });
    const asset = view.assets[1]!;
    await expect(operations.readPluginViewAsset({ view, asset })).resolves.toMatchObject({ asset: { role: "worker", resourceId: "geometry.worker" }, bytesBase64: "YWJj" });
    expect(post).toHaveBeenCalledWith("/api/v1/plugin-view-assets/read", expect.objectContaining({ body: expect.objectContaining({ resource_id: "geometry.worker" }), maxResponseBytes: 16_388 }));
    await expect(operations.readPluginViewAsset({ view: { ...view, fileAccess: [] }, asset })).rejects.toThrow("current activated catalog");
    await expect(operations.readPluginViewAsset({ view: { ...view, workerAccess: false }, asset })).rejects.toThrow("current activated catalog");
    post.mockResolvedValueOnce({ ...assetResponse(), asset_role: "worker", resource_id: "foreign.worker", path: "web/geometry.js" });
    await expect(operations.readPluginViewAsset({ view, asset })).rejects.toThrow("coordinate");
  });

  test("v5 admits empty binary resources and package-sized scripts independently of record limits", async () => {
    const value = appCatalog();
    value.view_types[0]!.assets[0]!.size_bytes = 16 * 1024 * 1024;
    const operations = createPluginViewOperations({ get: vi.fn().mockResolvedValue(value), post: vi.fn().mockResolvedValue({
      ...assetResponse(), asset_role: "data", resource_id: "empty", path: "web/empty.bin", size_bytes: 0, bytes_base64: "",
    }) } as unknown as TrustedRouteClient);
    const view = (await operations.listPluginViewTypes()).viewTypes[0]!;
    await expect(operations.readPluginViewAsset({ view, asset: view.assets[2]! })).resolves.toMatchObject({ bytesBase64: "" });
  });

  test("large v5 script encoding uses bounded linear validation", async () => {
    const value = appCatalog();
    const size = 4 * 1024 * 1024 + 4;
    value.view_types[0]!.assets[0]!.size_bytes = size;
    const bytes = btoa("a".repeat(size));
    const operations = createPluginViewOperations({ get: vi.fn().mockResolvedValue(value),
      post: vi.fn().mockResolvedValue({ ...assetResponse(), size_bytes: size, bytes_base64: bytes }),
    } as unknown as TrustedRouteClient);
    const view = (await operations.listPluginViewTypes()).viewTypes[0]!;
    await expect(operations.readPluginViewAsset({ view, asset: view.assets[0]! })).resolves.toMatchObject({ bytesBase64: bytes });
  });

  test.each([
    ["worker without admission", { worker_access: false }],
    ["nonboolean worker admission", { worker_access: "yes" }],
    ["unknown file action", { file_access: ["delete"] }],
    ["repeated file action", { file_access: ["save", "save"] }],
    ["wrong placement", { placement: "system.module" }],
    ["legacy profile extension", { bridge_version: 2 }],
    ["missing file declaration", { file_access: undefined }],
    ["duplicate resource", { assets: [appCatalog().view_types[0]!.assets[0]!, ...Array(2).fill(appCatalog().view_types[0]!.assets[1]!)] }],
    ["duplicate resource path", { assets: [appCatalog().view_types[0]!.assets[0]!, { ...appCatalog().view_types[0]!.assets[1]!, path: "web/app.js" }] }],
    ["invalid resource identity", { assets: [appCatalog().view_types[0]!.assets[0]!, { ...appCatalog().view_types[0]!.assets[1]!, resource_id: "9-bad" }] }],
    ["resource count overflow", { assets: [appCatalog().view_types[0]!.assets[0]!, ...Array.from({ length: 33 }, (_, i) => ({ role: "data", resource_id: `asset_${i}`, path: `web/asset_${i}.bin`, size_bytes: 1, content_digest: DIGEST_D }))] }],
  ])("v5 rejects %s", async (_name, override) => {
    const value = appCatalog();
    Object.assign(value.view_types[0]!, override);
    const operations = createPluginViewOperations({ get: vi.fn().mockResolvedValue(value) } as unknown as TrustedRouteClient);
    await expect(operations.listPluginViewTypes()).rejects.toThrow();
  });

  test("admits Core-valid underscore segments in contextual view identities", async () => {
    const response = contextualCatalog();
    response.view_types[0]!.view_type_id = "example.stock_position.contextual.v1";
    const operations = createPluginViewOperations({ get: vi.fn().mockResolvedValue(response) } as unknown as TrustedRouteClient);
    await expect(operations.listPluginViewTypes()).resolves.toMatchObject({
      viewTypes: [{ viewTypeId: "example.stock_position.contextual.v1", bridgeVersion: 3 }],
    });
  });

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

  test("v2 invokes only a current declared operation through the fixed endpoint", async () => {
    const value = catalog();
    Object.assign(value.view_types[0]!, {bridge_version: 2, placement: "system.module", operation_access: [{
      operation_id: "move", provider_id: "ai.example.records.move", capability_name: "game.move",
      contract_reference: {steward_plugin_id: "ai.example.records", contract_id: "game.move.v1", contract_digest: DIGEST_D},
    }]});
    const post = vi.fn().mockResolvedValue({outcome: "completed", result: {square: 4}});
    const ops = createPluginViewOperations({get: vi.fn().mockResolvedValue(value), post} as unknown as TrustedRouteClient);
    const view = (await ops.listPluginViewTypes()).viewTypes[0]!;
    expect(await ops.invokePluginViewOperation!({view, operationId: "foreign", actionId: "host-id", payload: {}})).toEqual({outcome: "refused"});
    expect(post).not.toHaveBeenCalled();
    expect(await ops.invokePluginViewOperation!({view, operationId: "move", actionId: "host-id", payload: {square: 3}})).toEqual({outcome: "completed", result: {square: 4}});
    expect(post).toHaveBeenCalledWith("/api/v1/plugin-view-operations/invoke", expect.objectContaining({body: expect.objectContaining({
      declaring_plugin_id: view.declaringPluginId, operation_id: "move", action_id: "host-id", payload: {square: 3},
    })}));
    const maximal = { text: "x".repeat(1_048_576 - 11) };
    post.mockImplementationOnce(async (_path, options) => {
      const response = { outcome: "completed", result: maximal };
      if (new TextEncoder().encode(JSON.stringify(response)).byteLength > options.maxResponseBytes) throw new Error("Transport response limit");
      return response;
    });
    const maximalReply = await ops.invokePluginViewOperation!({ view, operationId: "move", actionId: "host-id", payload: {} });
    expect(maximalReply.outcome).toBe("completed");
    await expect(ops.invokePluginViewOperation!({view: {...view, operationAccess: []}, operationId: "move", actionId: "host-id", payload: {}})).rejects.toThrow();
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

  test("v3 closes subject metadata against declared reads and includes it in currentness", async () => {
    const value = contextualCatalog();
    const get = vi.fn().mockResolvedValue(value);
    const ops = createPluginViewOperations({ get, post: vi.fn() } as unknown as TrustedRouteClient);
    const view = (await ops.listPluginViewTypes()).viewTypes[0]!;
    expect(view).toMatchObject({ bridgeVersion: 3, placement: "contextual", subjectAccess: [
      { kind: "domain_record", recordTypeId: "example.record.v1", declarationDigest: DIGEST_A },
    ] });
    await expect(ops.readPluginViewAsset({ view: { ...view, subjectAccess: [] }, asset: view.assets[0]! })).rejects.toThrow("current activated catalog");
  });

  test.each([
    ["legacy subjects", { bridge_version: 2, placement: "workspace" }],
    ["wrong placement", { placement: "workspace" }],
    ["missing read", { record_access: [{ record_type_id: "example.record.v1", declaration_digest: DIGEST_A, operations: ["propose_update"] }] }],
    ["broad access", { record_access: [{ record_type_id: "example.record.v1", declaration_digest: DIGEST_A, operations: ["read", "query"] }] }],
    ["mismatched subject", { subject_access: [{ kind: "domain_record", record_type_id: "example.record.v1", declaration_digest: DIGEST_B }] }],
    ["unbound access", { subject_access: [] }],
    ["duplicate subjects", { subject_access: Array(2).fill({ kind: "domain_record", record_type_id: "example.record.v1", declaration_digest: DIGEST_A }) }],
  ])("v3 refuses %s", async (_name, override) => {
    const value = contextualCatalog();
    Object.assign(value.view_types[0]!, override);
    const ops = createPluginViewOperations({ get: vi.fn().mockResolvedValue(value) } as unknown as TrustedRouteClient);
    await expect(ops.listPluginViewTypes()).rejects.toThrow();
  });
});

function contextualCatalog() {
  const value = catalog();
  Object.assign(value.view_types[0]!, { bridge_version: 3, placement: "contextual", operation_access: [],
    subject_access: [{ kind: "domain_record", record_type_id: "example.record.v1", declaration_digest: DIGEST_A }],
    record_access: [{ record_type_id: "example.record.v1", declaration_digest: DIGEST_A, operations: ["read", "propose_update"] }],
  });
  return value;
}

function appCatalog() {
  const value = catalog();
  return { ...value, view_types: [{ ...value.view_types[0]!, bridge_version: 5, placement: "workspace",
    file_access: ["open", "save", "export"], worker_access: true, operation_access: [],
    assets: [...value.view_types[0]!.assets,
      { role: "worker", resource_id: "geometry.worker", path: "web/geometry.js", size_bytes: 3, content_digest: DIGEST_D },
      { role: "data", resource_id: "empty", path: "web/empty.bin", size_bytes: 0, content_digest: DIGEST_D }],
  }] };
}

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

describe("completed tool-result view facade", () => {
  const conversation = "00000000-0000-4000-8000-000000000001";
  const resultId = "00000000-0000-4000-8000-000000000002";
  const turnId = "00000000-0000-4000-8000-000000000003";
  function resultOffer() {
    return { focus_version_id: `${conversation}@messages:2`, result_id: resultId, conversation_id: conversation, turn_id: turnId, captured_at: "2026-09-28T12:00:00Z", source_binding_digest: DIGEST_D,
      view: { ...catalog().view_types[0], bridge_version: 4, placement: "contextual", record_access: [], operation_access: [],
        tool_result_access: { provider_id: "ai.example.records.query", capability_name: "example.query", response_field: "presentation_json",
          contract_reference: { steward_plugin_id: "ai.example.records", contract_id: "example.query.v1", contract_digest: DIGEST_D } } } };
  }
  test("parses the content-free offer and releases only its exact retained result", async () => {
    const value = resultOffer();
    const post = vi.fn().mockResolvedValue({ schema_version: 1, subject: { kind: "tool_result", result_id: resultId, conversation_id: conversation, turn_id: turnId, captured_at: value.captured_at }, data: { rows: [{ label: "actual result" }] } });
    const operations = createPluginViewOperations({ get: vi.fn().mockResolvedValue({ schema_version: 1, items: [value] }), post } as unknown as TrustedRouteClient);
    const [offer] = await operations.listPluginViewToolResults!({ conversationId: conversation });
    expect(post).not.toHaveBeenCalled();
    expect(offer?.focusVersionId).toBe(`${conversation}@messages:2`);
    await expect(operations.readPluginViewToolResult!({ offer: offer! })).resolves.toMatchObject({ data: { rows: [{ label: "actual result" }] } });
    expect(post).toHaveBeenCalledWith("/api/v1/plugin-view-results/read", expect.objectContaining({ body: expect.objectContaining({ source_binding_digest: DIGEST_D, conversation_id: conversation, result_id: resultId }) }));
    post.mockResolvedValue({ schema_version: 1, subject: { kind: "tool_result", result_id: turnId, conversation_id: conversation, turn_id: turnId, captured_at: value.captured_at }, data: {} });
    await expect(operations.readPluginViewToolResult!({ offer: offer! })).rejects.toThrow("subject changed");
  });
  test("historical names are opt-in and aligned with the mounted rows", async () => {
    const value = resultOffer();
    const response = { schema_version: 1, subject: { kind: "tool_result", result_id: resultId, conversation_id: conversation, turn_id: turnId, captured_at: value.captured_at }, data: { rows: [{}] } };
    const post = vi.fn().mockResolvedValue({ ...response, record_labels: ["Original name"] });
    const operations = createPluginViewOperations({ get: vi.fn().mockResolvedValue({ schema_version: 1, items: [value] }), post } as unknown as TrustedRouteClient);
    const [offer] = await operations.listPluginViewToolResults!({ conversationId: conversation });
    const named = { offer: offer!, includeRecordLabels: true } as const;
    await expect(operations.readPluginViewToolResult!(named)).resolves.toMatchObject({ record_labels: ["Original name"] });
    expect(post.mock.calls[0]?.[1].body.include_record_labels).toBe(true);
    await expect(operations.readPluginViewToolResult!({ offer: offer! })).rejects.toThrow();
    for (const labels of [[], ["Name", null], [""], [false], ["x".repeat(257)]]) {
      post.mockResolvedValue({ ...response, record_labels: labels });
      await expect(operations.readPluginViewToolResult!(named)).rejects.toThrow("Invalid historical record labels");
    }
  });
  test("rejects mixed record access, foreign conversations and undeclared offer fields", async () => {
    for (const changed of [
      { ...resultOffer(), conversation_id: turnId },
      { ...resultOffer(), focus_version_id: `${turnId}@messages:2` },
      { ...resultOffer(), data: { private: "payload" } },
      { ...resultOffer(), view: { ...resultOffer().view, record_access: catalog().view_types[0]!.record_access } },
    ]) {
      const operations = createPluginViewOperations({ get: vi.fn().mockResolvedValue({ schema_version: 1, items: [changed] }) } as unknown as TrustedRouteClient);
      await expect(operations.listPluginViewToolResults!({ conversationId: conversation })).rejects.toThrow();
    }
  });
});
