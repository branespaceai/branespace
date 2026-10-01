import { expect, test } from "vitest";
import { parseRequest, SANDBOX_VIEW_PROTOCOL_V4 as protocol } from "./sandboxViewProtocol";
const request = { protocol, kind: "request", mount_nonce: "nonce", request_id: "one", method: "context.read" };
test("v4 admits selector-free context and appearance only", () => {
  expect(parseRequest(request, "nonce", protocol)).toEqual({ method: "context.read", requestId: "one" });
  expect(parseRequest({ ...request, method: "host.appearance.subscribe" }, "nonce", protocol).method).toBe("host.appearance.subscribe");
  for (const change of [{ result_id: "another" }, { conversation_id: "another" }, { method: "domain_records.query", record_type_id: "example.record", limit: 1 },
    { method: "plugin.operation", operation_id: "read", payload: {} }, { method: "domain_records.propose_update", expected_revision: 1, document: {} }, { mount_nonce: "other" }, { protocol: "branespace.sandbox_view.bridge.v3" }]) {
    expect(() => parseRequest({ ...request, ...change }, "nonce", protocol)).toThrow();
  }
});
