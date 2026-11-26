import { createHash, webcrypto } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { DomainRecord, DomainRecordOperations, DomainRecordType } from "../../contracts/records/domainRecords";
import type { PluginViewAssetDescriptor, PluginViewOperations, PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import {
  SANDBOX_VIEW_PROTOCOL,
  SANDBOX_VIEW_PROTOCOL_V3,
  SANDBOX_VIEW_PROTOCOL_V5,
  SANDBOX_VIEW_PROTOCOL_V6,
  SANDBOX_VIEW_HOST_PATH,
  SANDBOX_VIEW_HOST_PROTOCOL,
  SandboxedPluginViewController,
  exactPluginViewHostUrl,
  type SandboxedPluginContextualGateway,
} from "./sandboxedPluginView";

const DECLARATION_DIGEST = `sha256:${"a".repeat(64)}`;
const MANIFEST_DIGEST = `sha256:${"b".repeat(64)}`;
const RUNTIME_REVISION = `sha256:${"c".repeat(64)}`;
const RECORD_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const fileGateway = vi.hoisted(() => ({ invoke: vi.fn(), dispose: vi.fn() }));
vi.mock("./pluginFileHost", () => ({
  PluginFileHost: class {
    invoke = fileGateway.invoke;
    dispose = fileGateway.dispose;
  },
}));

describe("ADR-153 sandboxed installed-plugin view", () => {
  beforeEach(() => {
    document.body.replaceChildren();
    vi.stubGlobal("crypto", webcrypto);
    vi.stubGlobal("MessageChannel", FakeMessageChannel);
    fileGateway.invoke.mockReset().mockResolvedValue({ outcome: "cancelled" });
    fileGateway.dispose.mockReset();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("shows a conversation only for the focused app, its live document and a user action", async () => {
    const h = await mountedController({}, undefined, undefined, {
      bridgeVersion: 6, agentAccess: { describe: "test.describe", propose: "test.propose" },
    });
    const activation = { isActive: false };
    vi.stubGlobal("navigator", Object.create(navigator, { userActivation: { value: activation } }));
    const send = async (kind: string, epoch: number, fields = {}) => {
      h.pluginPort.postMessage({ protocol: SANDBOX_VIEW_PROTOCOL_V6, mount_nonce: h.mountNonce, kind, epoch, ...fields });
      await Promise.resolve();
    };
    await send("agent_conversation", 0);
    await send("agent_document", 1, { label: "Scene" });
    const frame = h.container.querySelector("iframe")!;
    frame.focus();
    await send("agent_conversation", 1);
    activation.isActive = true;
    frame.blur();
    await send("agent_conversation", 1);
    frame.focus();
    await send("agent_conversation", 0);
    expect(h.onAgentConversation).not.toHaveBeenCalled();
    await send("agent_conversation", 1);
    expect(h.onAgentConversation).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ label: "Scene", epoch: 1 }));
    await send("agent_document", 2, { label: null });
    await send("agent_conversation", 2);
    expect(h.onAgentConversation).toHaveBeenCalledTimes(1);
    expect(h.terminated).not.toHaveBeenCalled();
    h.controller.dispose();
  });

  test.each([
    { epoch: 1 }, { epoch: -1 }, { epoch: 0, extra: true }, { epoch: 0, mount_nonce: "different" },
  ])("rejects malformed or future conversation messages %o", async fields => {
    const h = await mountedController({}, undefined, undefined, {
      bridgeVersion: 6, agentAccess: { describe: "test.describe", propose: "test.propose" },
    });
    h.pluginPort.postMessage({ protocol: SANDBOX_VIEW_PROTOCOL_V6, kind: "agent_conversation", mount_nonce: h.mountNonce, ...fields });
    await Promise.resolve();
    expect(h.terminated).toHaveBeenCalledOnce();
    expect(h.onAgentConversation).not.toHaveBeenCalled();
  });

  test.each([5, 6] as const)("an undeclared conversation request on bridge %s closes the port", async bridgeVersion => {
    const h = await mountedController({}, undefined, undefined, { bridgeVersion, agentAccess: undefined });
    h.pluginPort.postMessage({ protocol: h.initialization.application_protocol, kind: "agent_conversation", mount_nonce: h.mountNonce, epoch: 0 });
    await Promise.resolve();
    expect(h.terminated).toHaveBeenCalledOnce();
    expect(h.onAgentConversation).not.toHaveBeenCalled();
  });

  test("ignored conversation requests count toward the existing mount rate limit", async () => {
    const h = await mountedController({}, undefined, undefined, {
      bridgeVersion: 6, agentAccess: { describe: "test.describe", propose: "test.propose" },
    });
    for (let i = 0; i < 65; i++) h.pluginPort.postMessage({
      protocol: SANDBOX_VIEW_PROTOCOL_V6, kind: "agent_conversation", mount_nonce: h.mountNonce, epoch: 0,
    });
    await Promise.resolve();
    expect(h.terminated).toHaveBeenCalledOnce();
    expect(h.onAgentConversation).not.toHaveBeenCalled();
  });

  test("mounts only after ready and projects closed query/read/presentation envelopes", async () => {
    const harness = await mountedController();
    const responses: unknown[] = [];
    harness.pluginPort.onmessage = (event) => responses.push(event.data);

    harness.pluginPort.postMessage(request(harness.mountNonce, "r1", "domain_records.query", {
      limit: 50,
    }));
    await waitFor(() => responses.length === 1);
    expect(responses[0]).toMatchObject({
      protocol: SANDBOX_VIEW_PROTOCOL,
      kind: "response",
      request_id: "r1",
      method: "domain_records.query",
      outcome: "completed",
      result: {
        schema_version: 1,
        record_type_id: "example.record.v1",
        records: [{ record_id: RECORD_ID, lifecycle_state: "active" }],
      },
    });

    harness.pluginPort.postMessage(request(
      harness.mountNonce,
      "r2",
      "domain_records.present_create",
    ));
    await waitFor(() => responses.length === 2);
    expect(responses[1]).toEqual({
      protocol: SANDBOX_VIEW_PROTOCOL,
      kind: "response",
      mount_nonce: harness.mountNonce,
      request_id: "r2",
      method: "domain_records.present_create",
      outcome: "completed",
    });
    expect(harness.presentations.presentCreate).toHaveBeenCalledWith(
      {
        declaringPluginId: "ai.example.records",
        recordTypeId: "example.record.v1",
        declarationDigest: DECLARATION_DIGEST,
      },
      expect.any(AbortSignal),
    );
    harness.controller.dispose();
    expect(harness.pluginPort.closed).toBe(true);
  });

  test.each([1, 2, 3] as const)("v%s opts into live appearance without changing frame or data authority", async (version) => {
    const root = document.documentElement;
    const original = new Map(["data-skin", "data-density", "data-motion", "data-glass", "style"]
      .map((attribute) => [attribute, root.getAttribute(attribute)]));
    const h = await mountedController({}, version === 2 ? vi.fn() : undefined,
      version === 3 ? contextualGateway() : undefined);
    const protocol = `branespace.sandbox_view.bridge.v${version}`;
    const replies: any[] = [];
    h.pluginPort.onmessage = (event) => replies.push(event.data);
    const frame = document.querySelector(".sandbox-plugin-view-frame");
    const message = { protocol, kind: "request", mount_nonce: h.mountNonce,
      request_id: "appearance", method: "host.appearance.subscribe" };
    try {
      root.dataset.skin = "pearl";
      root.dataset.density = "comfortable";
      root.dataset.motion = "reduced";
      root.dataset.glass = "true";
      root.style.setProperty("--br-roundness", "0.8");
      await new Promise((resolve) => window.setTimeout(resolve, 110));
      expect(replies).toHaveLength(0);
      h.pluginPort.postMessage({ ...message, payload: { skin: "eclipse" } });
      await waitFor(() => replies.length === 1);
      expect(replies[0]).toMatchObject({ kind: "error", code: "invalid_request" });
      h.pluginPort.postMessage(message);
      await waitFor(() => replies.length === 2);
      expect(replies[1]).toEqual({ protocol, kind: "response", mount_nonce: h.mountNonce,
        request_id: "appearance", method: "host.appearance.subscribe", outcome: "completed",
        result: { schema_version: 1, skin: "pearl", density: "comfortable", motion: "reduced", glass: true, roundness: 80 },
      });
      const catalogReads = h.pluginViews.listPluginViewTypes.mock.calls.length;
      vi.useFakeTimers();
      root.dataset.skin = "eclipse";
      root.style.setProperty("--br-roundness", "1.2");
      await Promise.resolve();
      await vi.advanceTimersByTimeAsync(100);
      expect(replies[2]).toEqual({ protocol, kind: "host_appearance_changed", mount_nonce: h.mountNonce,
        appearance: { schema_version: 1, skin: "eclipse", density: "comfortable", motion: "reduced", glass: true, roundness: 120 },
      });
      expect(document.querySelector(".sandbox-plugin-view-frame")).toBe(frame);
      expect(h.pluginViews.readPluginViewAsset).toHaveBeenCalledOnce();
      expect(h.pluginViews.listPluginViewTypes).toHaveBeenCalledTimes(catalogReads);
      expect(h.domainRecords.readDomainRecord).not.toHaveBeenCalled();
      expect(h.domainRecords.replaceDomainRecord).not.toHaveBeenCalled();
      expect(h.presentations.presentUpdate).not.toHaveBeenCalled();
      root.dataset.skin = "lunar";
      await Promise.resolve();
      h.controller.dispose();
      await vi.advanceTimersByTimeAsync(100);
      expect(replies).toHaveLength(3);
    } finally {
      h.controller.dispose();
      for (const [attribute, value] of original) {
        if (value === null) root.removeAttribute(attribute);
        else root.setAttribute(attribute, value);
      }
    }
  });

  test("allows human review time and returns deadline_exceeded at the bounded presentation deadline", async () => {
    const harness = await mountedController({
      presentCreate: vi.fn((_reference, signal?: AbortSignal) =>
        new Promise((resolve) => {
          signal?.addEventListener("abort", () => resolve("unavailable"), { once: true });
        })),
    });
    vi.useFakeTimers();
    const responses: unknown[] = [];
    harness.pluginPort.onmessage = (event) => responses.push(event.data);
    harness.pluginPort.postMessage(request(
      harness.mountNonce,
      "delayed",
      "domain_records.present_create",
    ));
    await vi.advanceTimersByTimeAsync(29 * 60_000);
    expect(responses).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(60_001);
    await waitFor(() => responses.length === 1);
    expect(responses[0]).toMatchObject({
      kind: "error",
      request_id: "delayed",
      code: "deadline_exceeded",
    });
    harness.controller.dispose();
  });

  test("projects recovery uncertainty without trusted correlation custody", async () => {
    const harness = await mountedController({
      presentCreate: vi.fn().mockResolvedValue("outcome_unknown"),
    });
    const responses: unknown[] = [];
    harness.pluginPort.onmessage = (event) => responses.push(event.data);

    harness.pluginPort.postMessage(request(
      harness.mountNonce,
      "uncertain",
      "domain_records.present_create",
    ));
    await waitFor(() => responses.length === 1);

    expect(responses[0]).toEqual({
      protocol: SANDBOX_VIEW_PROTOCOL,
      kind: "response",
      mount_nonce: harness.mountNonce,
      request_id: "uncertain",
      method: "domain_records.present_create",
      outcome: "outcome_unknown",
    });
    expect(JSON.stringify(responses[0])).not.toContain("request_digest");
    expect(JSON.stringify(responses[0])).not.toContain("authority_scope_digest");
    harness.controller.dispose();
  });

  test("tears down on non-JSON and oversized application messages", async () => {
    const first = await mountedController();
    first.pluginPort.postMessage(new Map([["kind", "request"]]));
    await waitFor(() => first.terminated.mock.calls.length === 1);
    expect(first.pluginPort.closed).toBe(true);

    const second = await mountedController();
    second.pluginPort.postMessage({
      ...request(second.mountNonce, "large", "domain_records.query", { limit: 1 }),
      payload: "x".repeat(1_048_577),
    });
    await waitFor(() => second.terminated.mock.calls.length === 1);
    expect(second.pluginPort.closed).toBe(true);
  });

  test("v2 operations use a closed request and preserve uncertainty after dispatch", async () => {
    const invoke = vi.fn().mockResolvedValue({outcome: "completed", result: {value: 4}});
    const h = await mountedController({}, invoke);
    const replies: any[] = [];
    h.pluginPort.onmessage = (event) => replies.push(event.data);
    const message = (id: string) => ({protocol: "branespace.sandbox_view.bridge.v2", kind: "request", mount_nonce: h.mountNonce,
      request_id: id, method: "plugin.operation", operation_id: "move", payload: {value: 3}});
    h.pluginPort.postMessage({...message("invalid"), provider_id: "foreign"});
    await waitFor(() => replies.length === 1);
    expect(replies[0].code).toBe("invalid_request");
    expect(invoke).not.toHaveBeenCalled();
    h.pluginPort.postMessage(message("valid"));
    await waitFor(() => replies.length === 2);
    expect(replies[1]).toMatchObject({outcome: "completed", result: {value: 4}});
    expect(invoke).toHaveBeenCalledWith("move", {value: 3}, expect.any(AbortSignal));
    invoke.mockImplementationOnce(async () => {
      h.pluginViews.listPluginViewTypes.mockResolvedValue({schemaVersion: 1, viewTypes: []});
      return {outcome: "completed", result: {value: 5}};
    });
    h.pluginPort.postMessage(message("stale-after-effect"));
    await waitFor(() => replies.length === 3);
    expect(replies[2]).toMatchObject({outcome: "outcome_unknown"});
    expect(replies[2]).not.toHaveProperty("result");
    await waitFor(() => h.terminated.mock.calls.length === 1);
  });

  test("v2 preserves a maximal result and bounds it separately from its envelope", async () => {
    const result = { text: "x".repeat(1_048_576 - 11) };
    const invoke = vi.fn().mockResolvedValue({ outcome: "completed", result });
    const h = await mountedController({}, invoke);
    const replies: any[] = [];
    h.pluginPort.onmessage = (event) => replies.push(event.data);
    const message = (id: string) => ({ protocol: "branespace.sandbox_view.bridge.v2", kind: "request", mount_nonce: h.mountNonce,
      request_id: id, method: "plugin.operation", operation_id: "move", payload: {} });
    h.pluginPort.postMessage(message("\u0000".repeat(128)));
    await waitFor(() => replies.length === 1);
    expect(replies[0].outcome).toBe("completed");
    expect(replies[0].result.text === result.text).toBe(true);
    invoke.mockResolvedValueOnce({ outcome: "completed", result: { text: result.text + "x" } });
    h.pluginPort.postMessage(message("too-large"));
    await waitFor(() => replies.length === 2);
    expect(replies[1]).toMatchObject({ outcome: "outcome_unknown" });
    expect(replies[1]).not.toHaveProperty("result");
  });

  test("uses the fixed child host with no nonce, hash, or external script source", () => {
    const host = readFileSync(
      resolve(process.cwd(), "public/plugin-view-host.html"),
      "utf8",
    );
    expect(host).toContain(SANDBOX_VIEW_HOST_PROTOCOL);
    expect(host).toContain(SANDBOX_VIEW_PROTOCOL_V3);
    const identityPattern = host.match(/var VIEW_TYPE_ID = (\/[^;]+\/);/)?.[1];
    expect(identityPattern).toBeDefined();
    const identity = new RegExp(identityPattern!.slice(1, -1));
    expect(identity.test("example.stock_position.contextual.v1")).toBe(true);
    expect(identity.test("https://example.invalid/view.js")).toBe(false);
    expect(host).toContain("window.location.href !== initialLocation");
    expect(host).toContain("var indirectEvaluate = (0, eval)");
    expect(host).toContain("connect-src 'none'");
    expect(host).toContain("worker-src 'none'");
    const scriptPolicy = host.match(/script-src ([^;]+)/)?.[1];
    expect(scriptPolicy).toBe("'unsafe-inline' 'unsafe-eval'");
    expect(scriptPolicy).not.toContain("nonce-");
    expect(scriptPolicy).not.toContain("sha256-");
    expect(scriptPolicy).not.toContain("'self'");
    expect(scriptPolicy).not.toContain("blob:");
    expect(scriptPolicy).not.toContain("data:");
    expect(host).not.toContain("srcdoc");
    expect(exactPluginViewHostUrl()).toBe(
      new URL(SANDBOX_VIEW_HOST_PATH, window.location.href).href,
    );
  });

  test("v3 reads the host-bound subject and submits a document for host review", async () => {
    const contextual = contextualGateway();
    const h = await mountedController({}, undefined, contextual);
    const replies: any[] = [];
    h.pluginPort.onmessage = (event) => replies.push(event.data);
    h.pluginPort.postMessage(contextRequest(h.mountNonce, "context", "context.read"));
    await waitFor(() => replies.length === 1);
    expect(replies[0]).toMatchObject({ outcome: "completed", result: {
      subject: { kind: "domain_record", record_id: RECORD_ID, observed_revision: 2 },
      record: { record: { record_id: RECORD_ID, revision: 2 }, document: { label: "Example" } },
      host: { theme: "dark", display_mode: "inline" },
    } });
    h.pluginPort.postMessage(contextRequest(h.mountNonce, "save", "domain_records.propose_update", {
      expected_revision: 2, document: { label: "Changed" },
    }));
    await waitFor(() => replies.length === 2);
    expect(replies[1]).toMatchObject({ outcome: "completed", method: "domain_records.propose_update" });
    expect(contextual.proposeUpdate).toHaveBeenCalledWith({ expectedRevision: 2, document: { label: "Changed" } }, expect.any(AbortSignal));
    expect(h.domainRecords.replaceDomainRecord).not.toHaveBeenCalled();
    expect(h.presentations.presentUpdate).not.toHaveBeenCalled();
    h.controller.dispose();
  });

  test("v3 can read a newer canonical revision without replacing its bound ranking subject", async () => {
    const contextual = contextualGateway();
    const initial = await contextual.read(new AbortController().signal);
    contextual.read.mockResolvedValue({ ...initial, record: { ...initial.record, revision: 3, document: { label: "Saved" } } });
    const invoke = vi.fn().mockResolvedValue({ outcome: "completed", result: { value: 4 } });
    const h = await mountedController({}, invoke, contextual);
    const replies: any[] = [];
    h.pluginPort.onmessage = (event) => replies.push(event.data);
    h.pluginPort.postMessage(contextRequest(h.mountNonce, "latest", "context.read"));
    await waitFor(() => replies.length === 1);
    expect(replies[0]).toMatchObject({ result: { subject: { observed_revision: 2 }, record: { record: { revision: 3 }, document: { label: "Saved" } } } });
    h.pluginPort.postMessage(contextRequest(h.mountNonce, "custom", "plugin.operation", { operation_id: "move", payload: { value: 3 } }));
    await waitFor(() => replies.length === 2);
    expect(invoke).toHaveBeenCalledWith("move", { value: 3 }, expect.any(AbortSignal));
    expect(replies[1]).toMatchObject({ outcome: "completed", result: { value: 4 } });
    h.controller.dispose();
  });

  test("v1 does not acquire contextual proposal authority", async () => {
    const h = await mountedController();
    const replies: any[] = [];
    h.pluginPort.onmessage = (event) => replies.push(event.data);
    h.pluginPort.postMessage({ ...contextRequest(h.mountNonce, "legacy", "domain_records.propose_update", {
      expected_revision: 2, document: { label: "Changed" },
    }), protocol: SANDBOX_VIEW_PROTOCOL });
    await waitFor(() => replies.length === 1);
    expect(replies[0]).toMatchObject({ code: "invalid_request" });
    expect(h.domainRecords.replaceDomainRecord).not.toHaveBeenCalled();
    h.controller.dispose();
  });

  test("v3 rejects target substitution, broad reads, malformed revisions and excessive documents before review", async () => {
    const contextual = contextualGateway();
    const h = await mountedController({}, undefined, contextual);
    const replies: any[] = [];
    h.pluginPort.onmessage = (event) => replies.push(event.data);
    const invalid = [
      contextRequest(h.mountNonce, "subject", "context.read", { record_id: RECORD_ID }),
      contextRequest(h.mountNonce, "broad", "domain_records.read", { record_type_id: "example.record.v1", record_id: RECORD_ID }),
      ...[{ record_id: RECORD_ID }, { authority_id: "foreign" }, { action_id: "frame-chosen" },
        { expected_revision: 0 }, { expected_revision: "2" }, { document: { text: "x".repeat(65_536) } }]
        .map((fields, index) => contextRequest(h.mountNonce, `bad-${index}`, "domain_records.propose_update", {
          expected_revision: 2, document: { label: "Changed" }, ...fields,
        })),
    ];
    for (const message of invalid) h.pluginPort.postMessage(message);
    await waitFor(() => replies.length === invalid.length);
    expect(replies.every((reply) => reply.code === "invalid_request")).toBe(true);
    expect(contextual.read).not.toHaveBeenCalled();
    expect(contextual.proposeUpdate).not.toHaveBeenCalled();
    expect(h.domainRecords.readDomainRecord).not.toHaveBeenCalled();
    h.controller.dispose();
  });

  test("a contextual subject outside the declaring plugin is rejected before asset disclosure", async () => {
    const contextual = contextualGateway();
    const view: PluginViewTypeDescriptor = { ...viewDescriptor(3, DECLARATION_DIGEST), bridgeVersion: 3, placement: "contextual",
      subjectAccess: [{ kind: "domain_record", recordTypeId: "example.record.v1", declarationDigest: DECLARATION_DIGEST }],
      recordAccess: [{ recordTypeId: "example.record.v1", declarationDigest: DECLARATION_DIGEST, operations: ["read"] }],
    };
    const readPluginViewAsset = vi.fn();
    const controller = new SandboxedPluginViewController({ view,
      pluginViews: { listPluginViewTypes: vi.fn().mockResolvedValue({ schemaVersion: 1, viewTypes: [view] }), readPluginViewAsset },
      domainRecords: domainOperations(),
      contextual: { ...contextual, subject: { ...contextual.subject, declaringPluginId: "foreign.plugin" } },
      presentations: { presentCreate: vi.fn(), presentUpdate: vi.fn(), presentDelete: vi.fn() },
    });
    await expect(controller.mount(document.createElement("div"))).rejects.toThrow();
    expect(readPluginViewAsset).not.toHaveBeenCalled();
    controller.dispose();
  });

  test("a read-only contextual grant cannot open proposed record review", async () => {
    const contextual = contextualGateway();
    const h = await mountedController({}, undefined, contextual, { recordAccess: [{
      recordTypeId: "example.record.v1", declarationDigest: DECLARATION_DIGEST, operations: ["read"],
    }] });
    const replies: any[] = [];
    h.pluginPort.onmessage = (event) => replies.push(event.data);
    h.pluginPort.postMessage(contextRequest(h.mountNonce, "save", "domain_records.propose_update", { expected_revision: 2, document: { label: "Changed" } }));
    await waitFor(() => replies.length === 1);
    expect(replies[0]).toMatchObject({ code: "not_current" });
    expect(contextual.proposeUpdate).not.toHaveBeenCalled();
    h.controller.dispose();
  });

  test.each(["conflict", "outcome_unknown", "cancelled"] as const)("v3 preserves the host's %s outcome", async (outcome) => {
    const contextual = contextualGateway();
    contextual.proposeUpdate.mockResolvedValueOnce(outcome);
    const h = await mountedController({}, undefined, contextual);
    const replies: any[] = [];
    h.pluginPort.onmessage = (event) => replies.push(event.data);
    h.pluginPort.postMessage(contextRequest(h.mountNonce, "save", "domain_records.propose_update", { expected_revision: 2, document: { label: "Changed" } }));
    await waitFor(() => replies.length === 1);
    expect(replies[0]).toMatchObject({ outcome });
    expect(contextual.proposeUpdate).toHaveBeenCalledOnce();
    h.controller.dispose();
  });

  test("v3 refuses mismatched subject data and fences release drift after an effect", async () => {
    const contextual = contextualGateway();
    const result = await contextual.read(new AbortController().signal);
    contextual.read.mockResolvedValueOnce({ ...result, record: { ...result.record, recordId: "cccccccc-cccc-4ccc-8ccc-cccccccccccc" } });
    const h = await mountedController({}, undefined, contextual);
    const replies: any[] = [];
    h.pluginPort.onmessage = (event) => replies.push(event.data);
    h.pluginPort.postMessage(contextRequest(h.mountNonce, "read", "context.read"));
    await waitFor(() => replies.length === 1);
    expect(replies[0]).toMatchObject({ code: "not_current" });
    expect(replies[0]).not.toHaveProperty("result");
    await waitFor(() => h.terminated.mock.calls.length === 1);

    const next = contextualGateway();
    const active = await mountedController({}, undefined, next);
    const responses: any[] = [];
    active.pluginPort.onmessage = (event) => responses.push(event.data);
    next.proposeUpdate.mockImplementationOnce(async () => {
      active.pluginViews.listPluginViewTypes.mockResolvedValue({ schemaVersion: 1, viewTypes: [] });
      return "completed";
    });
    active.pluginPort.postMessage(contextRequest(active.mountNonce, "save", "domain_records.propose_update", { expected_revision: 2, document: { label: "Changed" } }));
    await waitFor(() => responses.length === 1);
    expect(responses[0]).toMatchObject({ outcome: "outcome_unknown" });
    await waitFor(() => active.terminated.mock.calls.length === 1);
  });

  test("v5 remains mounted after more than 1024 completed requests", async () => {
    const h = await mountedController({}, undefined, undefined, { bridgeVersion: 5 });
    const replies: any[] = [];
    h.pluginPort.onmessage = event => replies.push(event.data);
    let now = Date.now();
    vi.spyOn(Date, "now").mockImplementation(() => now);
    for (let sequence = 1; sequence <= 1100; sequence += 1) {
      now += 10_001;
      h.pluginPort.postMessage(v5Request(h.mountNonce, sequence, "domain_records.query", { record_type_id: "example.record.v1", limit: 1 }));
      await waitFor(() => replies.length === sequence);
    }
    expect(replies.every(reply => reply.outcome === "completed")).toBe(true);
    expect(h.domainRecords.queryDomainRecords).toHaveBeenCalledTimes(1100);
    expect(h.terminated).not.toHaveBeenCalled();
    expect(h.pluginPort.closed).toBe(false);
    h.controller.dispose();
  });

  test("v5 consumes identity before parsing and never settles an in-flight duplicate twice", async () => {
    let finish!: (value: never) => void;
    const invoke = vi.fn().mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
      .mockResolvedValue({ outcome: "completed", result: {} });
    const h = await mountedController({}, invoke, undefined, { bridgeVersion: 5 });
    const replies: any[] = [];
    h.pluginPort.onmessage = event => replies.push(event.data);
    const message = v5Request(h.mountNonce, 1, "plugin.operation", { operation_id: "move", payload: {} });
    h.pluginPort.postMessage(message);
    await waitFor(() => invoke.mock.calls.length === 1);
    h.pluginPort.postMessage(message);
    h.pluginPort.postMessage({ ...message, method: "invalid", unexpected: new Blob(["duplicate"]) });
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(replies).toEqual([]);
    expect(invoke).toHaveBeenCalledOnce();
    expect(h.terminated).not.toHaveBeenCalled();
    h.pluginPort.postMessage({ ...message, request_id: "2" });
    await waitFor(() => replies.length === 1);
    expect(replies[0]).toMatchObject({ request_id: "2", outcome: "completed" });
    h.pluginPort.postMessage({ ...message, request_id: "3", unexpected: true });
    await waitFor(() => replies.length === 2);
    expect(replies[1]).toMatchObject({ request_id: "3", code: "invalid_request" });
    finish({ outcome: "completed", result: {} } as never);
    await waitFor(() => replies.length === 3);
    expect(replies[2]).toMatchObject({ request_id: "1", outcome: "completed" });
    h.pluginPort.postMessage({ ...message, request_id: "3" });
    h.pluginPort.postMessage(message);
    h.pluginPort.postMessage({ ...message, request_id: "5" });
    await waitFor(() => replies.length === 4);
    expect(replies[3]).toMatchObject({ request_id: "5", outcome: "completed" });
    expect(invoke).toHaveBeenCalledTimes(3);
    h.controller.dispose();
  });

  test("v5 rate refusal consumes its identity without blocking fresh requests", async () => {
    const h = await mountedController({}, undefined, undefined, { bridgeVersion: 5 });
    const replies: any[] = [];
    h.pluginPort.onmessage = event => replies.push(event.data);
    let now = Date.now();
    vi.spyOn(Date, "now").mockImplementation(() => now);
    const message = (sequence: number) => v5Request(h.mountNonce, sequence, "domain_records.query", { record_type_id: "example.record.v1", limit: 1 });
    for (let sequence = 1; sequence <= 65; sequence += 1) {
      h.pluginPort.postMessage(message(sequence));
      await waitFor(() => replies.length === sequence);
    }
    expect(replies[64]).toMatchObject({ request_id: "65", code: "rate_limited" });
    now += 10_001;
    h.pluginPort.postMessage(message(65));
    h.pluginPort.postMessage(message(66));
    await waitFor(() => replies.length === 66);
    expect(replies[65]).toMatchObject({ request_id: "66", outcome: "completed" });
    expect(h.domainRecords.queryDomainRecords).toHaveBeenCalledTimes(65);
    h.controller.dispose();
  });

  test.each([false, true])("v5 selects a fixed worker-permission host and exact installation metadata (%s)", async workerAccess => {
    const h = await mountedController({}, undefined, undefined, { bridgeVersion: 5, workerAccess, fileAccess: ["open", "save"] });
    const frame = h.container.querySelector("iframe")!;
    expect(new URL(frame.src).pathname).toBe(workerAccess ? "/plugin-worker-app-host.html" : "/plugin-app-host.html");
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
    expect(h.initialization).toMatchObject({ application_protocol: SANDBOX_VIEW_PROTOCOL_V5, worker_access: workerAccess, file_access: ["open", "save"] });
    expect(h.initialization).not.toHaveProperty("worker_bytes_base64");
    h.controller.dispose();
  });

  test("v5 lazily verifies binary assets before releasing one Blob on the mounted port", async () => {
    const bytes = new Uint8Array([0, 255, 128, 3]);
    const asset: PluginViewAssetDescriptor = { role: "data", resourceId: "palette", path: "web/palette.bin", sizeBytes: bytes.byteLength, contentDigest: sha256(bytes) };
    const h = await mountedController({}, undefined, undefined, { bridgeVersion: 5 }, [asset]);
    expect(h.pluginViews.readPluginViewAsset).toHaveBeenCalledTimes(1);
    expect(h.pluginViews.readPluginViewAsset.mock.calls[0][0].asset.role).toBe("script");
    h.pluginViews.readPluginViewAsset.mockResolvedValueOnce({ view: h.view, asset, bytesBase64: btoa(String.fromCharCode(...bytes)) });
    const replies: any[] = [];
    h.pluginPort.onmessage = event => replies.push(event.data);
    h.pluginPort.postMessage(v5Request(h.mountNonce, 1, "assets.read", { resource_id: "palette" }));
    await waitFor(() => replies.length === 1);
    expect(h.pluginViews.readPluginViewAsset).toHaveBeenLastCalledWith({ view: h.view, asset, signal: expect.any(AbortSignal) });
    expect(replies[0]).toMatchObject({ outcome: "completed", result: { resourceId: "palette", kind: "data", blob: expect.any(Blob) } });
    expect(replies[0].result.blob.size).toBe(4);
    expect(replies[0].result.blob.type).toBe("application/octet-stream");
    h.controller.dispose();
  });

  test("v5 refuses unknown assets, undeclared workers and bytes with the wrong digest", async () => {
    const asset: PluginViewAssetDescriptor = { role: "data", resourceId: "palette", path: "web/palette.bin", sizeBytes: 3, contentDigest: sha256(new Uint8Array([1, 2, 3])) };
    const worker = { ...asset, role: "worker" as const, resourceId: "worker", path: "web/worker.js" };
    const h = await mountedController({}, undefined, undefined, { bridgeVersion: 5, workerAccess: false }, [asset, worker]);
    const replies: any[] = [];
    h.pluginPort.onmessage = event => replies.push(event.data);
    for (const [sequence, resourceId] of [[1, "unknown"], [2, "worker"]] as const) {
      h.pluginPort.postMessage(v5Request(h.mountNonce, sequence, "assets.read", { resource_id: resourceId }));
      await waitFor(() => replies.length === sequence);
      expect(replies[sequence - 1]).toMatchObject({ code: "not_found" });
    }
    expect(h.pluginViews.readPluginViewAsset).toHaveBeenCalledTimes(1);
    h.pluginViews.readPluginViewAsset.mockResolvedValueOnce({ view: h.view, asset, bytesBase64: btoa("bad") });
    h.pluginPort.postMessage(v5Request(h.mountNonce, 3, "assets.read", { resource_id: "palette" }));
    await waitFor(() => replies.length === 3);
    expect(replies[2]).toMatchObject({ kind: "error" });
    expect(replies.every(reply => !("result" in reply))).toBe(true);
    h.controller.dispose();
  });

  test.each(["before", "after"])("v5 fences binary asset disclosure when authority changes %s fetching", async moment => {
    const asset: PluginViewAssetDescriptor = { role: "data", resourceId: "palette", path: "web/palette.bin", sizeBytes: 3, contentDigest: sha256(new TextEncoder().encode("yes")) };
    const h = await mountedController({}, undefined, undefined, { bridgeVersion: 5 }, [asset]);
    const replies: any[] = [];
    h.pluginPort.onmessage = event => replies.push(event.data);
    h.pluginViews.readPluginViewAsset.mockImplementationOnce(async () => {
      h.pluginViews.listPluginViewTypes.mockResolvedValue({ schemaVersion: 1, viewTypes: [] });
      return { view: h.view, asset, bytesBase64: btoa("yes") };
    });
    if (moment === "before") h.pluginViews.listPluginViewTypes.mockResolvedValue({ schemaVersion: 1, viewTypes: [] });
    h.pluginPort.postMessage(v5Request(h.mountNonce, 1, "assets.read", { resource_id: "palette" }));
    await waitFor(() => replies.length === 1 && h.terminated.mock.calls.length === 1);
    expect(replies[0]).toMatchObject({ code: "not_current" });
    expect(replies[0]).not.toHaveProperty("result");
    expect(h.pluginViews.readPluginViewAsset).toHaveBeenCalledTimes(moment === "before" ? 1 : 2);
  });

  test("v5 file calls require their exact declaration and current authority before the host gateway", async () => {
    const h = await mountedController({}, undefined, undefined, { bridgeVersion: 5, fileAccess: ["open"] });
    const replies: any[] = [];
    h.pluginPort.onmessage = event => replies.push(event.data);
    h.pluginPort.postMessage(v5Request(h.mountNonce, 1, "files.save", { name: "scene.bin", media_type: "application/octet-stream", blob: new Blob(["scene"]) }));
    await waitFor(() => replies.length === 1);
    expect(replies[0]).toMatchObject({ code: "not_found" });
    expect(fileGateway.invoke).not.toHaveBeenCalled();
    h.pluginPort.postMessage(v5Request(h.mountNonce, 2, "files.release", { target: "opaque" }));
    await waitFor(() => replies.length === 2);
    expect(replies[1]).toMatchObject({ code: "not_found" });
    expect(fileGateway.invoke).not.toHaveBeenCalled();
    const blob = new Blob([new Uint8Array(2 * 1024 * 1024)]);
    fileGateway.invoke.mockResolvedValueOnce({ outcome: "opened", name: "scene.bin", mediaType: "application/octet-stream", blob, target: "opaque" });
    h.pluginPort.postMessage(v5Request(h.mountNonce, 3, "files.open"));
    await waitFor(() => replies.length === 3);
    expect(fileGateway.invoke).toHaveBeenCalledWith({ method: "files.open", requestId: "3" }, expect.any(AbortSignal));
    expect(replies[2]).toMatchObject({ outcome: "completed", result: { outcome: "opened", blob } });
    h.pluginViews.listPluginViewTypes.mockResolvedValue({ schemaVersion: 1, viewTypes: [] });
    h.pluginPort.postMessage(v5Request(h.mountNonce, 4, "files.open"));
    await waitFor(() => replies.length === 4 && h.terminated.mock.calls.length === 1);
    expect(fileGateway.invoke).toHaveBeenCalledOnce();
    expect(fileGateway.dispose).toHaveBeenCalledOnce();
  });

  test("v5 releases a saved target through the host without accepting file bytes", async () => {
    const h = await mountedController({}, undefined, undefined, { bridgeVersion: 5, fileAccess: ["save"] });
    const replies: any[] = [];
    h.pluginPort.onmessage = event => replies.push(event.data);
    fileGateway.invoke.mockResolvedValueOnce({ outcome: "released" });
    h.pluginPort.postMessage(v5Request(h.mountNonce, 1, "files.release", { target: "opaque" }));
    await waitFor(() => replies.length === 1);
    expect(fileGateway.invoke).toHaveBeenCalledWith({ method: "files.release", requestId: "1", target: "opaque" }, expect.any(AbortSignal));
    expect(replies[0]).toMatchObject({ outcome: "completed", result: { outcome: "released" } });
    h.controller.dispose();
  });

  test("v5 accepts file snapshots with MIME parameters through the actual bridge", async () => {
    const h = await mountedController({}, undefined, undefined, { bridgeVersion: 5, fileAccess: ["save", "export"] });
    const replies: any[] = [];
    h.pluginPort.onmessage = event => replies.push(event.data);
    const blob = new Blob(["scene text"], { type: "text/plain;charset=utf-8" });
    fileGateway.invoke.mockResolvedValue({ outcome: "download_started" });
    for (const [index, method] of ["files.save", "files.export"].entries()) {
      h.pluginPort.postMessage(v5Request(h.mountNonce, index + 1, method, { name: "scene.txt", media_type: blob.type, blob }));
      await waitFor(() => replies.length === index + 1);
      expect(replies[index]).toMatchObject({ outcome: "completed", result: { outcome: "download_started" } });
      expect(fileGateway.invoke).toHaveBeenLastCalledWith(expect.objectContaining({ method, mediaType: blob.type, blob }), expect.any(AbortSignal));
    }
    h.controller.dispose();
  });

  test.each(["opened", "saved"])("v5 preserves late file %s uncertainty without disclosing stale bytes", async outcome => {
    const h = await mountedController({}, undefined, undefined, { bridgeVersion: 5, fileAccess: ["open", "save"] });
    const replies: any[] = [];
    h.pluginPort.onmessage = event => replies.push(event.data);
    fileGateway.invoke.mockImplementationOnce(async () => {
      h.pluginViews.listPluginViewTypes.mockResolvedValue({ schemaVersion: 1, viewTypes: [] });
      return outcome === "opened" ? { outcome, name: "scene.bin", mediaType: "application/octet-stream", blob: new Blob(["scene"]) } : { outcome, name: "scene.bin" };
    });
    h.pluginPort.postMessage(v5Request(h.mountNonce, 1, outcome === "opened" ? "files.open" : "files.save", outcome === "opened" ? {} : { name: "scene.bin", media_type: "application/octet-stream", blob: new Blob(["scene"]) }));
    await waitFor(() => replies.length === 1 && h.terminated.mock.calls.length === 1);
    expect(replies[0]).toMatchObject({ result: { outcome: outcome === "opened" ? "refused" : "outcome_unknown" } });
    expect(replies[0].result).not.toHaveProperty("blob");
  });
});

async function mountedController(
  presentationOverrides: Record<string, unknown> = {},
  operation?: (id: string, payload: never, signal: AbortSignal) => Promise<never>,
  contextual?: SandboxedPluginContextualGateway,
  viewOverrides: Partial<PluginViewTypeDescriptor> = {},
  additionalAssets: readonly PluginViewAssetDescriptor[] = [],
) {
  const source = 'window.addEventListener("message",function(){});';
  const sourceBytes = new TextEncoder().encode(source);
  const sourceBase64 = btoa(source);
  const view = { ...viewDescriptor(sourceBytes.byteLength, sha256(sourceBytes)),
    ...(operation ? { bridgeVersion: 2 as const, placement: "system.module" as const, recordAccess: [] } : {}),
    ...(contextual ? {
      bridgeVersion: 3 as const, placement: "contextual" as const,
      subjectAccess: [{ kind: "domain_record" as const, recordTypeId: contextual.subject.recordTypeId, declarationDigest: contextual.subject.declarationDigest }],
      recordAccess: [{ recordTypeId: contextual.subject.recordTypeId, declarationDigest: contextual.subject.declarationDigest, operations: ["read" as const, "propose_update" as const] }],
    } : {}),
    ...viewOverrides,
  };
  view.assets = [...view.assets, ...additionalAssets];
  const pluginViews = {
    listPluginViewTypes: vi.fn().mockResolvedValue({ schemaVersion: 1, viewTypes: [view] }),
    readPluginViewAsset: vi.fn().mockResolvedValue({
      view,
      asset: view.assets[0],
      bytesBase64: sourceBase64,
    }),
  } satisfies PluginViewOperations;
  const domainRecords = domainOperations();
  const presentations = {
    presentCreate: vi.fn().mockResolvedValue("completed"),
    presentUpdate: vi.fn().mockResolvedValue("completed"),
    presentDelete: vi.fn().mockResolvedValue("completed"),
    ...presentationOverrides,
  };
  const terminated = vi.fn();
  const onAgentConversation = vi.fn();
  let initialization: Record<string, unknown> | undefined;
  let pluginPort: FakePort | undefined;
  const controller = new SandboxedPluginViewController({
    view,
    pluginViews,
    domainRecords,
    presentations: presentations as never,
    contextual,
    ...(operation ? { operations: { invoke: operation as never } } : {}),
    onTerminated: terminated,
    onAgentConversation,
    postHostChallenge: (_target, message, port) => {
      const challenge = message.challenge as string;
      const hostControlPort = port as unknown as FakePort;
      hostControlPort.onmessage = (event) => {
        const install = event.data as Record<string, unknown>;
        initialization = install;
        pluginPort = event.ports[0] as unknown as FakePort;
        hostControlPort.postMessage({
          protocol: SANDBOX_VIEW_HOST_PROTOCOL,
          kind: "installed",
          challenge,
        });
        pluginPort.postMessage({
          protocol: install.application_protocol ?? SANDBOX_VIEW_PROTOCOL,
          kind: "ready",
          mount_nonce: install.mount_nonce,
        });
      };
      hostControlPort.start();
      hostControlPort.postMessage({
        protocol: SANDBOX_VIEW_HOST_PROTOCOL,
        kind: "ready",
        challenge,
      });
    },
  });
  const container = document.createElement("div");
  document.body.append(container);
  const mounted = controller.mount(container);
  await waitFor(() => container.querySelector("iframe") !== null);
  container.querySelector("iframe")!.dispatchEvent(new Event("load"));
  await waitFor(() => pluginPort !== undefined && initialization !== undefined);
  const exactPort = pluginPort!;
  const mountNonce = initialization!.mount_nonce as string;
  await mounted;
  return {
    controller,
    pluginViews,
    pluginPort: exactPort,
    mountNonce,
    presentations,
    domainRecords,
    terminated,
    onAgentConversation,
    view,
    initialization: initialization!,
    container,
  };
}

function v5Request(mountNonce: string, sequence: number, method: string, fields: Record<string, unknown> = {}) {
  return { protocol: SANDBOX_VIEW_PROTOCOL_V5, kind: "request", mount_nonce: mountNonce, request_id: String(sequence), method, ...fields };
}

function contextualGateway() {
  const subject = { kind: "domain_record" as const, declaringPluginId: "ai.example.records", recordTypeId: "example.record.v1",
    declarationDigest: DECLARATION_DIGEST, recordId: RECORD_ID, observedRevision: 2 };
  const record: DomainRecord = { ...subject, versionBraneId: "cccccccc-cccc-4ccc-8ccc-cccccccccccc", revision: 2,
    lifecycleState: "active", label: "Example", summary: "Current record", createdEventSequence: 1,
    createdAt: "2026-08-29T10:00:00Z", changedEventSequence: 2, changedAt: "2026-08-29T11:00:00Z",
    corpusRevision: 4, document: { label: "Example" } };
  return { subject,
    read: vi.fn<SandboxedPluginContextualGateway["read"]>().mockResolvedValue({ subject, record, host: { theme: "dark", displayMode: "inline" } }),
    proposeUpdate: vi.fn<SandboxedPluginContextualGateway["proposeUpdate"]>().mockResolvedValue("completed"),
  } satisfies SandboxedPluginContextualGateway;
}

function contextRequest(mountNonce: string, requestId: string, method: string, fields: Record<string, unknown> = {}) {
  return { protocol: SANDBOX_VIEW_PROTOCOL_V3, kind: "request", mount_nonce: mountNonce, request_id: requestId, method, ...fields };
}

function viewDescriptor(sizeBytes: number, digest: string): PluginViewTypeDescriptor {
  return {
    declaringPluginId: "ai.example.records",
    pluginName: "Example records",
    pluginVersion: "1.0.0",
    viewTypeId: "example.records.view.v1",
    title: "Example records",
    description: "Browse example records.",
    declarationDigest: `sha256:${"d".repeat(64)}`,
    manifestDigest: MANIFEST_DIGEST,
    activationLifecycleRevision: 3,
    runtimeArtifactRevision: RUNTIME_REVISION,
    assets: [{ role: "script", path: "web/app.js", sizeBytes, contentDigest: digest }],
    recordAccess: [{
      recordTypeId: "example.record.v1",
      declarationDigest: DECLARATION_DIGEST,
      operations: ["query", "read", "present_create", "present_update", "present_delete"],
    }],
  };
}

function domainOperations(): DomainRecordOperations {
  const type = recordType();
  return {
    listDomainRecordTypes: vi.fn().mockResolvedValue({ schemaVersion: 1, recordTypes: [type] }),
    queryDomainRecords: vi.fn().mockResolvedValue({
      schemaVersion: 1,
      declaringPluginId: type.declaringPluginId,
      recordTypeId: type.recordTypeId,
      declarationDigest: type.declarationDigest,
      corpusRevision: 4,
      records: [{
        recordId: RECORD_ID,
        revision: 2,
        lifecycleState: "active",
        label: "Example",
        summary: "Current record",
        createdEventSequence: 1,
        createdAt: "2026-08-29T10:00:00Z",
        changedEventSequence: 2,
        changedAt: "2026-08-29T11:00:00Z",
      }],
    }),
    readDomainRecord: vi.fn(),
    createDomainRecord: vi.fn(),
    replaceDomainRecord: vi.fn(),
    tombstoneDomainRecord: vi.fn(),
  };
}

function recordType(): DomainRecordType {
  return {
    declaringPluginId: "ai.example.records",
    recordTypeId: "example.record.v1",
    declarationDigest: DECLARATION_DIGEST,
    stableBraneType: "example.record",
    versionBraneType: "example.record.version",
    hasVersionRelationType: "example.record.has_version",
    recordSchemaId: "example.record.schema.v1",
    references: [],
    fields: [{
      fieldId: "label",
      valueKind: "text",
      required: true,
      minLength: 1,
      maxLength: 160,
    }],
    presentations: [],
  };
}

function request(
  mountNonce: string,
  requestId: string,
  method: string,
  fields: Record<string, unknown> = {},
) {
  return {
    protocol: SANDBOX_VIEW_PROTOCOL,
    kind: "request",
    mount_nonce: mountNonce,
    request_id: requestId,
    method,
    record_type_id: "example.record.v1",
    ...fields,
  };
}

function sha256(bytes: Uint8Array): string {
  return `sha256:${createHash("sha256").update(bytes).digest("hex")}`;
}

class FakePort {
  onmessage: ((event: MessageEvent) => void) | null = null;
  onmessageerror: (() => void) | null = null;
  peer: FakePort | undefined;
  closed = false;

  postMessage(data: unknown, transfer: readonly Transferable[] = []): void {
    if (this.closed) return;
    queueMicrotask(() => this.peer?.onmessage?.({
      data,
      ports: transfer,
    } as unknown as MessageEvent));
  }

  start(): void {}

  close(): void {
    this.closed = true;
    if (this.peer !== undefined) this.peer.closed = true;
  }
}

class FakeMessageChannel {
  readonly port1 = new FakePort();
  readonly port2 = new FakePort();

  constructor() {
    this.port1.peer = this.port2;
    this.port2.peer = this.port1;
  }
}

async function waitFor(predicate: () => boolean): Promise<void> {
  for (let index = 0; index < 80; index += 1) {
    if (predicate()) return;
    await new Promise((resolve) => window.setTimeout(resolve, 1));
  }
  throw new Error("Timed out waiting for sandbox view state.");
}
