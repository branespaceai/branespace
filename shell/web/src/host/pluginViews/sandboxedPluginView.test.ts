import { createHash, webcrypto } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { DomainRecord, DomainRecordOperations, DomainRecordType } from "../../contracts/records/domainRecords";
import type { PluginViewOperations, PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import {
  SANDBOX_VIEW_PROTOCOL,
  SANDBOX_VIEW_PROTOCOL_V3,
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

describe("ADR-153 sandboxed installed-plugin view", () => {
  beforeEach(() => {
    document.body.replaceChildren();
    vi.stubGlobal("crypto", webcrypto);
    vi.stubGlobal("MessageChannel", FakeMessageChannel);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.body.replaceChildren();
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
});

async function mountedController(
  presentationOverrides: Record<string, unknown> = {},
  operation?: (id: string, payload: never, signal: AbortSignal) => Promise<never>,
  contextual?: SandboxedPluginContextualGateway,
  viewOverrides: Partial<PluginViewTypeDescriptor> = {},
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
          protocol: contextual ? SANDBOX_VIEW_PROTOCOL_V3 : operation ? "branespace.sandbox_view.bridge.v2" : SANDBOX_VIEW_PROTOCOL,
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
  };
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
