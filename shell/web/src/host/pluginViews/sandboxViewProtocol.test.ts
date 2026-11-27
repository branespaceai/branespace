import { expect, test, vi } from "vitest";
import {
  acceptV5RequestSequence, messageWithinBound, parseRequest, toolResultReplyWithinBound,
  SANDBOX_VIEW_PROTOCOL_V4 as protocol, SANDBOX_VIEW_PROTOCOL_V5, SANDBOX_VIEW_PROTOCOL_V7,
} from "./sandboxViewProtocol";
const request = { protocol, kind: "request", mount_nonce: "nonce", request_id: "one", method: "context.read" };

test("v4 result data carries finite coordinates while its envelope and commands stay strict", () => {
  const reply = { ...request, kind: "response", outcome: "completed",
    result: { schema_version: 1, data: { position: [1.6, -0.125, 0], label: "Š" } } };
  const bytes = new TextEncoder().encode(JSON.stringify(reply)).length;
  expect(toolResultReplyWithinBound(reply, bytes)).toBe(true);
  expect(toolResultReplyWithinBound(reply, bytes - 1)).toBe(false);
  expect(messageWithinBound(reply)).toBe(false);
  expect(toolResultReplyWithinBound({ ...reply, result: { ...reply.result, schema_version: 1.5 } })).toBe(false);
  for (const value of [NaN, Infinity, 2n, Number.MAX_SAFE_INTEGER + 1, "\ud800", Array(2)]) {
    expect(toolResultReplyWithinBound({ ...reply, result: { data: { value } } })).toBe(false);
  }
  const getter = vi.fn(() => 1);
  const positions = Object.defineProperty([0], "0", { get: getter, enumerable: true });
  expect(toolResultReplyWithinBound({ ...reply, result: { data: { positions } } })).toBe(false);
  expect(getter).not.toHaveBeenCalled();
});

test("v7 accepts one bound file Blob and argument-free context and appearance requests", () => {
  const preview = { ...request, protocol: SANDBOX_VIEW_PROTOCOL_V7 };
  const result = { name: "Table.shumbark", capturedAt: "2026-11-27T10:00:00Z", sizeBytes: 8,
    sha256: "a".repeat(64), mediaType: "application/x-scene",
    blob: new Blob(["SHUMBARK"], { type: "application/x-scene" }) };
  const response = { ...preview, kind: "response", outcome: "completed", result };
  for (const method of ["context.read", "host.appearance.subscribe"]) {
    expect(parseRequest({ ...preview, method }, "nonce", preview.protocol).method).toBe(method);
  }
  for (const hostMethod of ["listFilePreviews", "readFilePreview"]) {
    expect(() => parseRequest({ ...preview, method: hostMethod }, "nonce", preview.protocol)).toThrow();
  }
  for (const change of [{ method: "files.open" }, { method: "assets.read" }, { method: "plugin.operation" },
    { method: "domain_records.query" }, { method: "agent.propose" }, { version_id: "different" }, { include_record_labels: true }]) {
    expect(() => parseRequest({ ...preview, ...change }, "nonce", preview.protocol)).toThrow();
  }
  expect(messageWithinBound(response)).toBe(true);
  for (const change of [{ protocol }, { kind: "request" }, { method: "files.open" },
    { result: { ...result, sizeBytes: 9 } }, { result: { ...result, path: "file" } },
    { result: { ...result, blob: new File(["SHUMBARK"], "other", { type: result.mediaType }) } }]) {
    expect(messageWithinBound({ ...response, ...change })).toBe(false);
  }
});
test("only v4 can request names for the mounted result's own rows", () => {
  const named = { ...request, include_record_labels: true };
  expect(parseRequest(named, "nonce", protocol)).toEqual({ method: "context.read", requestId: "one", includeRecordLabels: true });
  for (const extra of [{ record_id: "another" }, { revision: 3 }, { field: "notes" }, { include_record_labels: "true" }, { include_record_labels: false }]) {
    expect(() => parseRequest({ ...named, ...extra }, "nonce", protocol)).toThrow();
  }
  const v3 = "branespace.sandbox_view.bridge.v3";
  expect(() => parseRequest({ ...named, protocol: v3 }, "nonce", v3)).toThrow();
});
test("v4 admits selector-free context and appearance only", () => {
  expect(parseRequest(request, "nonce", protocol)).toEqual({ method: "context.read", requestId: "one" });
  expect(parseRequest({ ...request, method: "host.appearance.subscribe" }, "nonce", protocol).method).toBe("host.appearance.subscribe");
  for (const change of [{ result_id: "another" }, { conversation_id: "another" }, { method: "domain_records.query", record_type_id: "example.record", limit: 1 },
    { method: "plugin.operation", operation_id: "read", payload: {} }, { method: "domain_records.propose_update", expected_revision: 1, document: {} }, { mount_nonce: "other" }, { protocol: "branespace.sandbox_view.bridge.v3" }]) {
    expect(() => parseRequest({ ...request, ...change }, "nonce", protocol)).toThrow();
  }
});

function v5Request(method: string, fields: Record<string, unknown> = {}) {
  return { protocol: SANDBOX_VIEW_PROTOCOL_V5, kind: "request", mount_nonce: "nonce", request_id: "1", method, ...fields };
}

test("v5 sequences continue past 1024 with one high-water mark and reject consumed identities", () => {
  let previous = 0;
  for (let sequence = 1; sequence <= 4096; sequence += 1) previous = acceptV5RequestSequence(String(sequence), previous);
  expect(previous).toBe(4096);
  expect(() => acceptV5RequestSequence("4096", previous)).toThrow();
  expect(() => acceptV5RequestSequence("1", previous)).toThrow();
  expect(acceptV5RequestSequence("5000", previous)).toBe(5000);
  expect(acceptV5RequestSequence(String(Number.MAX_SAFE_INTEGER), previous)).toBe(Number.MAX_SAFE_INTEGER);
});

test("v5 sequence grammar rejects ambiguous, unsafe and wrapped counters", () => {
  for (const id of [0, 1, null, "", "0", "-1", "+1", "01", "1.0", "1e3", " 1", "1 ", "1\n", "١", "９", "9007199254740992", "1".repeat(128)]) {
    expect(() => acceptV5RequestSequence(id, 0), String(id)).toThrow();
  }
  for (const previous of [-1, NaN, Infinity, 1.5, Number.MAX_SAFE_INTEGER]) {
    expect(() => acceptV5RequestSequence("1", previous)).toThrow();
  }
});

test("v5 keeps record and finite operation grammar while earlier profiles keep opaque identities", () => {
  const query = v5Request("domain_records.query", { record_type_id: "example.record", limit: 1 });
  expect(parseRequest(query, "nonce", SANDBOX_VIEW_PROTOCOL_V5)).toEqual({ method: "domain_records.query", requestId: "1", recordTypeId: "example.record", limit: 1 });
  expect(parseRequest(v5Request("plugin.operation", { operation_id: "example.save", payload: { value: 1 } }), "nonce", SANDBOX_VIEW_PROTOCOL_V5))
    .toEqual({ method: "plugin.operation", requestId: "1", operationId: "example.save", payload: { value: 1 } });
  for (const version of [1, 2, 3, 4]) {
    const legacy = `branespace.sandbox_view.bridge.v${version}`;
    expect(parseRequest({ protocol: legacy, kind: "request", mount_nonce: "nonce", request_id: "arbitrary-id", method: "host.appearance.subscribe" }, "nonce", legacy).requestId).toBe("arbitrary-id");
  }
  for (const bad of [v5Request("context.read"), { ...query, request_id: "legacy-id" }, { ...query, mount_nonce: "other" }, { ...query, unknown: true }]) {
    expect(() => parseRequest(bad, "nonce", SANDBOX_VIEW_PROTOCOL_V5)).toThrow();
  }
});

test("v5 files and resources have closed requests and typed parsed fields", () => {
  const blob = new Blob(["scene"], { type: "application/json" });
  expect(parseRequest(v5Request("files.open"), "nonce", SANDBOX_VIEW_PROTOCOL_V5)).toEqual({ method: "files.open", requestId: "1" });
  expect(parseRequest(v5Request("files.release", { target: "opaque-target" }), "nonce", SANDBOX_VIEW_PROTOCOL_V5))
    .toEqual({ method: "files.release", requestId: "1", target: "opaque-target" });
  expect(parseRequest(v5Request("assets.read", { resource_id: "example.palette" }), "nonce", SANDBOX_VIEW_PROTOCOL_V5))
    .toEqual({ method: "assets.read", requestId: "1", resourceId: "example.palette" });
  for (const method of ["files.save", "files.export"]) {
    const parsed = parseRequest(v5Request(method, { name: "scene.json", media_type: "application/json", blob }), "nonce", SANDBOX_VIEW_PROTOCOL_V5);
    expect(parsed).toEqual({ method, requestId: "1", name: "scene.json", mediaType: "application/json", blob });
    if (method === "files.save") {
      expect(parseRequest(v5Request(method, { name: "scene.json", media_type: "application/json", blob, target: "opaque-target" }), "nonce", SANDBOX_VIEW_PROTOCOL_V5))
        .toMatchObject({ target: "opaque-target" });
    }
  }
});

test("v5 refuses path selectors, undeclared file fields and invalid metadata", () => {
  const write = v5Request("files.save", { name: "scene.json", media_type: "application/json", blob: new Blob() });
  for (const invalid of [
    v5Request("files.open", { path: "/private/scene" }),
    v5Request("files.release"),
    v5Request("files.release", { target: "" }),
    v5Request("files.release", { target: " opaque " }),
    v5Request("files.release", { target: "opaque", name: "scene" }),
    v5Request("assets.read", { resource_id: "../scene" }),
    v5Request("assets.read", { resource_id: "example.asset", path: "web/asset.bin" }),
    { ...write, method: "files.export", target: "opaque-target" },
    ...["", ".", "..", "../scene", "folder/scene", "folder\\scene", "scene\n", "x".repeat(256)].map(name => ({ ...write, name })),
    ...["", "text", "text/plain\r\nother", "text/plain\n", "text/plain; charset=\tutf-8", "text/plain; charset=", 'text/plain; charset="unterminated', "text/plain; bad=(value)", "x".repeat(256)].map(media_type => ({ ...write, media_type })),
    ...["", " padded ", "x".repeat(129)].map(target => ({ ...write, target })),
    { ...write, path: "/private/scene" },
  ]) expect(() => parseRequest(invalid, "nonce", SANDBOX_VIEW_PROTOCOL_V5)).toThrow();
});

test("v5 file MIME hints preserve token and quoted parameters", () => {
  for (const mediaType of ["text/plain;charset=utf-8", 'text/plain; charset="utf-8"', 'application/example; profile="a;b"; version=1', 'text/plain; label="a\\"b"']) {
    const value = v5Request("files.export", { name: "scene.txt", media_type: mediaType, blob: new Blob(["scene"]) });
    expect(parseRequest(value, "nonce", SANDBOX_VIEW_PROTOCOL_V5)).toMatchObject({ mediaType });
  }
});

test("v5 genuine Blob bytes exceed the JSON bound without materialization", () => {
  const blob = new Blob([new Uint8Array(2 * 1024 * 1024)]);
  const read = vi.fn(() => { throw new Error("Blob content must not be read for validation"); });
  Object.defineProperty(blob, "arrayBuffer", { value: read });
  Object.defineProperty(blob, "text", { value: read });
  const value = v5Request("files.save", { name: "scene.bin", media_type: "application/octet-stream", blob });
  expect(messageWithinBound(value)).toBe(true);
  expect(parseRequest(value, "nonce", SANDBOX_VIEW_PROTOCOL_V5)).toMatchObject({ blob });
  expect(read).not.toHaveBeenCalled();
  expect(messageWithinBound({ ...value, extra: "x".repeat(1_048_576) })).toBe(false);
});

test("only genuine Blob values and exact v5 byte slots bypass JSON encoding", () => {
  const blob = new Blob(["bytes"]);
  const value = v5Request("files.save", { name: "scene.bin", media_type: "application/octet-stream", blob });
  for (const fake of [{ size: 5, type: "application/octet-stream" }, Object.create(Blob.prototype), new Uint8Array(5), new ArrayBuffer(5)]) {
    expect(messageWithinBound({ ...value, blob: fake })).toBe(false);
    expect(() => parseRequest({ ...value, blob: fake }, "nonce", SANDBOX_VIEW_PROTOCOL_V5)).toThrow();
  }
  for (const version of [1, 2, 3, 4]) {
    const legacy = `branespace.sandbox_view.bridge.v${version}`;
    expect(messageWithinBound({ ...value, protocol: legacy })).toBe(false);
    expect(() => parseRequest({ ...value, protocol: legacy }, "nonce", legacy)).toThrow();
    expect(() => parseRequest({ ...v5Request("files.release", { target: "opaque" }), protocol: legacy }, "nonce", legacy)).toThrow();
  }
  for (const invalid of [v5Request("files.open", { blob }), v5Request("plugin.operation", { operation_id: "example.save", payload: { blob } }), { ...value, nested: { blob } }]) {
    expect(messageWithinBound(invalid)).toBe(false);
  }
  const hidden = { ...value };
  Object.defineProperty(hidden, "hidden", { value: true });
  expect(messageWithinBound(hidden)).toBe(false);
});

test("native Blob and File metadata remains inside the metadata byte budget", () => {
  const value = v5Request("files.save", { name: "scene.bin", media_type: "application/octet-stream" });
  expect(messageWithinBound({ ...value, blob: new Blob([], { type: "x".repeat(1_048_576) }) })).toBe(false);
  expect(messageWithinBound({ ...value, blob: new File([], "x".repeat(1_048_576)) })).toBe(false);
  expect(messageWithinBound({ ...value, blob: new File(["scene"], "scene.bin", { type: "application/octet-stream" }) })).toBe(true);
});

test("v5 file and asset replies allow one result Blob and still bound all metadata", () => {
  const blob = new Blob([new Uint8Array(2 * 1024 * 1024)]);
  const response = { protocol: SANDBOX_VIEW_PROTOCOL_V5, kind: "response", mount_nonce: "nonce", request_id: "1", method: "files.open", result: { outcome: "opened", name: "scene.bin", mediaType: "application/octet-stream", blob } };
  expect(messageWithinBound(response)).toBe(true);
  expect(messageWithinBound({ ...response, method: "assets.read", result: { resourceId: "scene", kind: "data", blob } })).toBe(true);
  expect(messageWithinBound({ ...response, result: { outcome: "cancelled" } })).toBe(true);
  for (const invalid of [
    { ...response, protocol },
    { ...response, method: "plugin.operation" },
    { ...response, result: { ...response.result, nested: { blob } } },
    { ...response, result: { ...response.result, name: "x".repeat(1_048_576) } },
    { ...response, blob },
  ]) expect(messageWithinBound(invalid)).toBe(false);
});
