import { createHmac, webcrypto } from "node:crypto";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { canonicalJsonV1Bytes } from "../../../presenter/canonicalJson";
import { TOOL_KEY_PROTOCOL, TOOL_SESSION_SCHEMA } from "../../../presenter/functionToolProof";
import { parseFunctionToolOperation } from "./functionToolRunProjections";
import {
  APPROVAL, coordinates, descriptor as fixtureDescriptor, fixture, NOW, operationResponse, ROOT_BYTES, RUN,
} from "./functionToolRunClient.test.fixture";

const descriptor = { ...fixtureDescriptor, schema_id: TOOL_SESSION_SCHEMA, schema_version: 1 } as const;
const legacyMcpScopes = ["request", "request_connection", "conversation", "profile"] as const;
const mcpScopes = [...legacyMcpScopes, "conversation_connection"] as const;

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date(NOW));
  vi.stubGlobal("crypto", webcrypto);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function typedResponse(scopes: unknown = ["conversation"]) {
  const response = operationResponse();
  return { ...response, remember_scopes: scopes, approval: {
    ...response.approval,
    source_class: "typed_capability",
    authentication_class: "none",
    leaf_scope_schema_id: "agent.tool.execution.authority_scope.v1",
  } };
}

function mcpResponse(scopes: readonly string[], rendering = '"search" (read-only)\n"execute" (may make changes)') {
  const response = operationResponse(rendering);
  return { ...response, remember_scopes: scopes, approval: {
    ...response.approval, source_class: "remote_mcp", authentication_class: "oauth_bearer",
  } };
}

test("admits only the advertised conversation scope for an eligible typed approval", async () => {
  const parsed = await parseFunctionToolOperation(typedResponse(), descriptor, RUN);
  expect(parsed.observation.review?.rememberScopes).toEqual(["conversation"]);
  expect(parsed.material?.rememberScopes).toEqual(["conversation"]);
  expect(Object.isFrozen(parsed.material?.rememberScopes)).toBe(true);
});

test.each([
  ["Profile scope", { remember_scopes: ["profile"] }],
  ["MCP connection scope", { remember_scopes: ["request_connection"] }],
  ["MCP conversation connection scope", { remember_scopes: ["conversation_connection"] }],
  ["both scopes", { remember_scopes: ["conversation", "profile"] }],
  ["duplicate scope", { remember_scopes: ["conversation", "conversation"] }],
  ["unknown scope", { remember_scopes: ["global"] }],
  ["nonarray scopes", { remember_scopes: "conversation" }],
  ["null scopes", { remember_scopes: null }],
  ["connection authentication", { approval: { authentication_class: "oauth2" } }],
  ["missing authentication", { approval: { authentication_class: undefined } }],
  ["old read authority", { approval: { leaf_scope_schema_id: "agent.tool.read.authority_scope.v1" } }],
  ["missing execution authority", { approval: { leaf_scope_schema_id: undefined } }],
  ["native computer source", { approval: { source_class: "computer" } }],
] as const)("rejects typed remembered consent with %s", async (_label, change) => {
  const response = typedResponse();
  const candidate = "approval" in change
    ? { ...response, approval: { ...response.approval, ...change.approval } }
    : { ...response, ...change };
  await expect(parseFunctionToolOperation(candidate, descriptor, RUN)).rejects.toThrow();
});

test("preserves MCP conversation and Profile choices and one-time typed approval", async () => {
  const response = mcpResponse(["conversation", "profile"]);
  expect((await parseFunctionToolOperation(response, descriptor, RUN)).observation.review?.rememberScopes)
    .toEqual(["conversation", "profile"]);
  const once = typedResponse([]);
  once.approval.leaf_scope_schema_id = "agent.tool.read.authority_scope.v1";
  expect((await parseFunctionToolOperation(once, descriptor, RUN)).observation.review?.rememberScopes).toEqual([]);
});

test("accepts printable MCP reviews and rejects unprintable text even with a matching digest", async () => {
  const response = mcpResponse(mcpScopes);
  const parsed = await parseFunctionToolOperation(response, descriptor, RUN);
  expect(parsed.observation.review?.rendering).toBe(response.rendering);
  expect(parsed.observation.review?.rememberScopes).toEqual(mcpScopes);
  for (const separator of [" — ", "\u202e", "\x1b"]) {
    await expect(parseFunctionToolOperation(
      mcpResponse(mcpScopes, '"execute"' + separator + "may make changes"), descriptor, RUN,
    )).rejects.toThrow();
  }
});

test.each([
  ["typed_capability", "request"], ["remote_mcp", "request"], ["remote_mcp", "request_connection"],
  ["remote_mcp", "conversation_connection"],
  ["typed_capability", "conversation"], ["remote_mcp", "conversation"], ["remote_mcp", "profile"],
] as const)("signs one explicit %s %s choice over the existing v2 proof without replay", async (source, scope) => {
  const f = await fixture();
  try {
    await f.submit(); f.running(); await f.ops.observeInitial(coordinates);
    f.setOperation(source === "remote_mcp" ? mcpResponse(mcpScopes) : typedResponse(["request", "conversation"]));
    await f.ops.observeOperation(coordinates);
    const before = f.requests.length;
    expect(await f.ops.decideOperation({ ...coordinates, reviewId: APPROVAL,
      decision: "approve", rememberScope: scope })).toBe("approved");
    const command = f.requests.at(-1)!;
    expect(f.requests).toHaveLength(before + 1);
    const { mac, ...unsigned } = command.body.presenter_proof;
    expect(unsigned).toMatchObject({ schema_id: "agent.run.web_shell_tool_operation_presenter_proof.v2",
      schema_version: 1, decision: "approve", remember_scope: scope });
    const childKey = createHmac("sha256", ROOT_BYTES).update(TOOL_KEY_PROTOCOL + "\0")
      .update(canonicalJsonV1Bytes(descriptor)).update(Buffer.from([1])).digest();
    expect(mac).toBe("hmac-sha256:" + createHmac("sha256", childKey)
      .update(unsigned.schema_id + "\0").update(canonicalJsonV1Bytes(unsigned)).digest("hex"));
    await expect(f.ops.decideOperation({ ...coordinates, reviewId: APPROVAL,
      decision: "approve", rememberScope: scope })).rejects.toThrow("unavailable");
    expect(f.requests.at(-1)).toBe(command);
  } finally { f.session.invalidate(); }
});

test.each(["pending", "approved", "denied", "rejected", "outcome_unknown"] as const)(
  "a delayed pending review cannot reinterpret a %s decision receipt or enable replay", async state => {
    const f = await fixture();
    try {
      await f.submit(); f.running(); await f.ops.observeInitial(coordinates);
      f.setOperation(typedResponse());
      await f.ops.observeOperation(coordinates);
      f.setOperationDecisionResponse(async () => ({ state, approval_id: APPROVAL, approval_revision: 1 }));
      expect(await f.ops.decideOperation({ ...coordinates, reviewId: APPROVAL, decision: "approve", rememberScope: "conversation" })).toBe(state);
      expect(await f.ops.observeOperation(coordinates)).toMatchObject({
        state: state === "outcome_unknown" ? "outcome_unknown" : "pending", review: null,
      });
      const count = f.requests.length;
      await expect(f.ops.decideOperation({ ...coordinates, reviewId: APPROVAL, decision: "approve" })).rejects.toThrow();
      expect(f.requests).toHaveLength(count);
    } finally { f.session.invalidate(); }
  },
);

test.each([
  ["unadvertised request choice", typedResponse(), "approve", "request"],
  ["request-scoped denial", typedResponse(["request"]), "deny", "request"],
  ["unadvertised typed Profile choice", typedResponse(), "approve", "profile"],
  ["unadvertised conversation choice", typedResponse([]), "approve", "conversation"],
  ["remembered denial", typedResponse(), "deny", "conversation"],
  ["legacy MCP review", mcpResponse(legacyMcpScopes), "approve", "conversation_connection"],
  ["connection-wide denial", mcpResponse(mcpScopes), "deny", "conversation_connection"],
] as const)("rejects %s before signing or consuming the one-time review", async (_label, response, decision, rememberScope) => {
  const f = await fixture();
  try {
    await f.submit(); f.running(); await f.ops.observeInitial(coordinates);
    f.setOperation(response);
    expect((await f.ops.observeOperation(coordinates)).review?.rememberScopes).toEqual(response.remember_scopes);
    const before = f.requests.length;
    const sign = vi.spyOn(crypto.subtle, "sign");
    await expect(f.ops.decideOperation({ ...coordinates, reviewId: APPROVAL, decision, rememberScope }))
      .rejects.toThrow("unavailable");
    expect(sign).not.toHaveBeenCalled();
    expect(f.requests).toHaveLength(before);
    sign.mockRestore();
    expect(await f.ops.decideOperation({ ...coordinates, reviewId: APPROVAL, decision: "approve" })).toBe("approved");
    expect(f.requests.at(-1)!.body.presenter_proof).not.toHaveProperty("remember_scope");
  } finally { f.session.invalidate(); }
});
