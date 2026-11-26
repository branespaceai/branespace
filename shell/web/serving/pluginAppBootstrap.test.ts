import { Blob } from "node:buffer";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";
import { afterEach, describe, expect, test, vi } from "vitest";
import { LiveAppDocument, type AppToolCall } from "../src/host/workspace/appAgent/liveAppDocument";
import type { PluginViewTypeDescriptor } from "../src/contracts/plugins/pluginViews";

const HOST = "branespace.sandbox_view.host.v1";
const BRIDGE = "branespace.sandbox_view.bridge.v5";
const NONCE = "n".repeat(32);
const CHALLENGE = "c".repeat(32);
const source = readFileSync("public/plugin-app-bootstrap.js", "utf8");
const cleanups: (() => void)[] = [];
afterEach(() => cleanups.splice(0).forEach(cleanup => cleanup()));

class Port {
  onmessage: ((event: { data: any; ports: Port[] }) => void) | null = null;
  onmessageerror: (() => void) | null = null;
  onPost?: (value: any) => void;
  sent: any[] = [];
  close = vi.fn();
  start = vi.fn();
  postMessage(value: any) { this.sent.push(value); this.onPost?.(value); }
  receive(data: any, ports: Port[] = []) { this.onmessage?.({ data, ports }); }
}

function fixture(options: { workers?: boolean; files?: string[]; script?: string; install?: boolean; agent?: boolean } = {}) {
  const workerPage = options.workers === true;
  const dom = new JSDOM("<div id='branespace-plugin-root'></div>", {
    url: `http://127.0.0.1:5173/${workerPage ? "plugin-worker-app-host.html" : "plugin-app-host.html"}`,
    runScripts: "outside-only",
  });
  cleanups.push(() => dom.window.close());
  const window = dom.window;
  const activation = { isActive: false };
  class BrowserActivation { get isActive() { return activation.isActive; } }
  Object.defineProperty(window.navigator, "userActivation", { value: new BrowserActivation() });
  const workers: WorkerStub[] = [];
  class WorkerStub {
    terminated = false;
    constructor(readonly url: string) { workers.push(this); }
    terminate() { this.terminated = true; }
  }
  Object.defineProperty(window, "Blob", { value: Blob });
  Object.defineProperty(window, "TextDecoder", { value: TextDecoder });
  Object.defineProperty(window, "TextEncoder", { value: TextEncoder });
  Object.defineProperty(window, "Worker", { value: WorkerStub });
  const createObjectURL = vi.fn(() => "blob:fixture-worker");
  const revokeObjectURL = vi.fn();
  window.URL.createObjectURL = createObjectURL;
  window.URL.revokeObjectURL = revokeObjectURL;
  window.eval(source);
  const control = new Port();
  const application = new Port();
  const config = {
    protocol: HOST, kind: "install", challenge: CHALLENGE, mount_nonce: NONCE,
    view_type_id: "fixture.editor.v1", application_protocol: options.agent ? "branespace.sandbox_view.bridge.v6" : BRIDGE,
    script_bytes_base64: Buffer.from(options.script ?? "window.apiWasPresent = !!window.braneView;").toString("base64"),
    file_access: options.files ?? [], worker_access: workerPage,
  };
  window.dispatchEvent(new window.MessageEvent("message", {
    data: { protocol: HOST, kind: "challenge", challenge: CHALLENGE },
    source: window as unknown as Window, origin: window.location.origin,
    ports: [control as unknown as MessagePort],
  }));
  if (options.install !== false) control.receive(config, [application]);
  const api = () => (window as unknown as { braneView: any }).braneView;
  function respond(request: any, result: unknown) {
    application.receive({ protocol: BRIDGE, kind: "response", mount_nonce: NONCE,
      request_id: request.request_id, method: request.method, outcome: "completed", result });
  }
  return { window, control, application, config, api, respond, workers, createObjectURL, revokeObjectURL, activation };
}

describe("live document SDK and private Shell transport", () => {
  function transport(app: ReturnType<typeof fixture>, label: string) {
    const view = { bridgeVersion: 6, agentAccess: { describe: "board.inspect.v1", propose: "board.preview.v1" } } as PluginViewTypeDescriptor;
    const port = { postMessage: (message: unknown, ports: MessagePort[] = []) =>
      app.application.receive(message, ports as unknown as Port[]) } as MessagePort;
    const revalidate = vi.fn(async () => {});
    const document = new LiveAppDocument(view, label, 1, crypto.randomUUID(), NONCE, port, revalidate);
    const authority = new AbortController();
    function call(operation: AppToolCall["operation"], payload: unknown, base: string | null = null, replaces: string | null = null) {
      const id = crypto.randomUUID();
      return { id, reply: document.deliver({ id, operation, payload: JSON.stringify(payload), revision: base, replaces }, authority.signal) };
    }
    return { document, authority, revalidate, call };
  }

  function board() {
    const fixtureApp = fixture({ agent: true });
    const cards = ["Write release notes"];
    let revision = 1;
    const previews = new Map<string, string>();
    let pending: (() => void) | undefined;
    const handlers = {
      label: "Work board", revision: () => String(revision),
      describe: vi.fn(() => ({ cards: [...cards] })),
      propose: vi.fn(async (change: { title?: string }, call: { previewId: string }) => {
        if (!change.title?.trim()) return { status: "invalid", reason: "Give the card a title." };
        if (change.title === "Wait") await new Promise<void>(resolve => { pending = resolve; });
        previews.set(call.previewId, change.title);
        return { status: "previewed" };
      }),
      discardPreview: (id: string) => previews.delete(id),
    };
    const handle = fixtureApp.api().agent.openDocument(handlers);
    return { ...fixtureApp, ...transport(fixtureApp, handlers.label), handlers, handle, previews, cards,
      edit: () => { revision++; }, complete: () => pending?.() };
  }

  test("only a user action for the current live document requests its conversation", async () => {
    const b = board();
    const agent = b.api().agent;
    const requests = () => b.application.sent.filter(message => message.kind === "agent_conversation");
    agent.openConversation();
    b.activation.isActive = true;
    await Promise.resolve();
    expect(requests()).toHaveLength(0);
    agent.openConversation();
    await Promise.resolve();
    expect(requests()).toEqual([{ protocol: "branespace.sandbox_view.bridge.v6", kind: "agent_conversation", mount_nonce: NONCE, epoch: 1 }]);
    agent.openConversation();
    b.handle.close();
    agent.openConversation();
    await Promise.resolve();
    expect(requests()).toHaveLength(1);
  });

  test("the published board example can discard, apply and undo a proposed card", async () => {
    const app = fixture({ agent: true });
    app.window.eval(readFileSync("../../tests/fixtures/workspace_apps/board/board.js", "utf8"));
    const { call } = transport(app, "Work board");
    const { document } = app.window;
    const [apply, discard, undo] = document.querySelectorAll("button");
    const cards = () => [...document.querySelectorAll("li")].map(item => item.textContent);
    const read = () => call("describe", { page: "selection" }).reply;

    await call("propose", { change: "Ask the editors" }, "1").reply;
    discard.click();
    expect(await read()).toMatchObject({ status: "described", revision: "1", preview_id: null });
    const first = call("propose", { change: "Review" }, "1");
    await first.reply;
    expect(await call("propose", { change: "Write release notes" }, "1", first.id).reply).toMatchObject({ status: "invalid" });
    expect(document.querySelector("p")?.textContent).toBe("Review");
    await call("propose", { change: "Review SDK" }, "1", first.id).reply;
    expect(cards()).toEqual(["Write release notes"]);
    apply.click();
    expect(cards()).toEqual(["Write release notes", "Review SDK"]);
    expect(await read()).toMatchObject({ status: "described", revision: "2", preview_id: null });
    undo.click();
    expect(cards()).toEqual(["Write release notes"]);
    expect(await read()).toMatchObject({ status: "described", revision: "3" });
  });

  test("a board describes, corrects and refines a preview without changing the board", async () => {
    expect(fixture().api().agent).toBeUndefined();
    const b = board();
    await Promise.resolve();
    expect(b.application.sent.at(-1)).toEqual({
      kind: "agent_document", protocol: "branespace.sandbox_view.bridge.v6", mount_nonce: NONCE, epoch: 1, label: "Work board",
    });
    expect(b.handlers.describe).not.toHaveBeenCalled();
    expect(await b.call("describe", {}).reply).toMatchObject({ status: "described", revision: "1", payload: JSON.stringify({ cards: b.cards }) });
    expect(await b.call("propose", {}, "1").reply).toEqual({ status: "invalid", reason: "Give the card a title." });
    const first = b.call("propose", { title: "Review" }, "1");
    expect(await first.reply).toEqual({ status: "previewed", revision: "1", preview_id: first.id });
    expect(await b.call("propose", {}, "1", first.id).reply).toMatchObject({ status: "invalid" });
    expect(b.previews.get(first.id)).toBe("Review");
    expect(await b.call("propose", { title: "Overwrite" }, "1").reply).toEqual({ status: "stale" });
    const next = b.call("propose", { title: "Review copy" }, "1", first.id);
    expect(await next.reply).toMatchObject({ status: "previewed", preview_id: next.id });
    expect([...b.previews.values()]).toEqual(["Review copy"]);
    expect(b.cards).toEqual(["Write release notes"]);
    b.edit();
    expect(await b.call("propose", { title: "Old" }, "1", next.id).reply).toEqual({ status: "stale" });
    b.document.detach();
    expect(b.previews.size).toBe(0);
  });

  test("losing a dispatched preview reports uncertainty and cannot deliver a late response", async () => {
    const b = board();
    const pending = b.call("propose", { title: "Wait" }, "1");
    await vi.waitFor(() => expect(b.handlers.propose).toHaveBeenCalledOnce());
    b.handle.close();
    b.document.close();
    expect(await pending.reply).toEqual({ status: "outcome_unknown" });
    b.complete();
    await vi.waitFor(() => expect(b.previews.size).toBe(0));
    expect(await b.call("describe", {}).reply).toEqual({ status: "unavailable" });
    expect(b.handlers.describe).not.toHaveBeenCalled();
  });

  test("refuses unauthorized or oversize calls and withholds replies after release drift", async () => {
    const b = board();
    expect(await b.call("describe", { q: "é".repeat(33_000) }).reply).toEqual({ status: "unavailable" });
    b.revalidate.mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error("release changed"));
    expect(await b.call("describe", {}).reply).toEqual({ status: "unavailable" });
    b.authority.abort();
    expect(await b.call("describe", {}).reply).toEqual({ status: "unavailable" });
    expect(b.handlers.describe).toHaveBeenCalledOnce();
  });

  test("a release change after staging retires the preview and reports an unknown outcome", async () => {
    const b = board();
    b.revalidate.mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error("release changed"));
    expect(await b.call("propose", { title: "Review" }, "1").reply).toEqual({ status: "outcome_unknown" });
    expect(b.previews.size).toBe(0);
    expect(b.cards).toEqual(["Write release notes"]);
  });

  test("closing the trusted document discards a staged preview and retires its transport", async () => {
    const b = board();
    expect(await b.call("propose", { title: "Draft" }, "1").reply).toMatchObject({ status: "previewed" });
    b.document.close();
    expect(b.previews.size).toBe(0);
    expect(await b.call("describe", {}).reply).toEqual({ status: "unavailable" });
  });
});

describe("installed v5 application bootstrap", () => {
  test("exposes the SDK before plugin evaluation and readies the application only afterward", async () => {
    const current = fixture({ script: "window.apiWasPresent = !!window.braneView; window.braneView.ready.then(() => window.readyObserved = true);" });
    expect(current.control.sent.map(value => value.kind)).toEqual(["ready", "installed"]);
    expect((current.window as any).apiWasPresent).toBe(true);
    expect(current.application.sent).toEqual([{ protocol: BRIDGE, kind: "ready", mount_nonce: NONCE }]);
    await current.api().ready;
    expect((current.window as any).readyObserved).toBe(true);
    expect(Object.isFrozen(current.api())).toBe(true);
    expect(current.control.close).toHaveBeenCalledOnce();
    expect(current.window.document.querySelector('meta[http-equiv="Content-Security-Policy"]')?.getAttribute("content"))
      .toBe("script-src 'unsafe-eval'; worker-src 'none'");
  });

  test("accepts a bundled application larger than the legacy four MiB limit", async () => {
    const current = fixture({ script: "/*" + "x".repeat(4 * 1024 * 1024) + "*/window.largeApplicationLoaded = true;" });
    await current.api().ready;
    expect((current.window as any).largeApplicationLoaded).toBe(true);
  });

  test("does not install worker authority into the non-worker host document", () => {
    const current = fixture({ install: false });
    current.control.receive({ ...current.config, worker_access: true }, [current.application]);
    expect(current.api()).toBeUndefined();
    expect(current.application.sent).toEqual([]);
    expect(current.control.sent.map(value => value.kind)).toEqual(["ready"]);
  });

  test("a plugin initialization failure never announces application readiness", async () => {
    const current = fixture({ script: "throw new Error('plugin details must remain private');" });
    await expect(current.api().ready).rejects.toMatchObject({ code: "view_closed" });
    expect(current.application.sent).toEqual([]);
    expect(current.application.close).toHaveBeenCalledOnce();
    expect(current.control.sent.at(-1)).toMatchObject({ kind: "failed", message: "Installed application execution failed." });
    expect(JSON.stringify(current.control.sent)).not.toContain("private");
  });

  test.each(["protocol", "kind", "mount_nonce", "request_id", "method"])("rejects a caller override of %s without consuming a sequence", async key => {
    const current = fixture();
    await expect(current.api().request("assets.read", { [key]: "injected" })).rejects.toThrow("cannot replace");
    current.application.onPost = value => { if (value.kind === "request") current.respond(value, "verified"); };
    await expect(current.api().request("assets.read", { resource_id: "image" })).resolves.toBe("verified");
    expect(current.application.sent.at(-1)).toMatchObject({ protocol: BRIDGE, kind: "request", mount_nonce: NONCE, request_id: "1", method: "assets.read" });
  });

  test("continues beyond 1024 requests with one increasing sequence and matches out-of-order replies", async () => {
    const current = fixture();
    current.application.onPost = value => { if (value.kind === "request") current.respond(value, value.request_id); };
    for (let index = 1; index <= 1100; index += 1) {
      await expect(current.api().request("assets.read", { resource_id: "image" })).resolves.toBe(String(index));
    }
    current.application.onPost = undefined;
    const first = current.api().request("assets.read", { resource_id: "first" });
    const second = current.api().request("assets.read", { resource_id: "second" });
    await Promise.resolve();
    const requests = current.application.sent.slice(-2);
    current.respond(requests[1], "second");
    current.respond(requests[0], "first");
    await expect(first).resolves.toBe("first");
    await expect(second).resolves.toBe("second");
    expect(requests.map(value => value.request_id)).toEqual(["1101", "1102"]);
  });

  test("maps file proposals onto the host bridge and preserves download versus saved outcomes", async () => {
    const current = fixture({ files: ["open", "save", "export"] });
    const blob = new Blob(["scene"], { type: "application/json" });
    current.application.onPost = value => {
      if (value.kind === "request") current.respond(value, value.method === "files.release" ? { outcome: "released" } : value.method === "files.open"
        ? { outcome: "opened", name: "scene.json", mediaType: "application/json", blob, target: "selected-file" }
        : { outcome: "download_started", name: value.name });
    };
    await expect(current.api().files.open()).resolves.toMatchObject({ outcome: "opened", blob, target: "selected-file" });
    await expect(current.api().files.save({ name: "scene.json", blob, target: "selected-file" })).resolves.toEqual({ outcome: "download_started", name: "scene.json" });
    expect(current.application.sent.at(-1)).toMatchObject({ method: "files.save", media_type: "application/json", target: "selected-file", blob });
    await current.api().files.export({ name: "scene.json", blob, target: "ignored" });
    expect(current.application.sent.at(-1)).not.toHaveProperty("target");
    await expect(current.api().files.release("selected-file")).resolves.toEqual({ outcome: "released" });
    expect(current.application.sent.at(-1)).toMatchObject({ method: "files.release", target: "selected-file" });
  });

  test("undeclared files and workers do not send requests", async () => {
    const current = fixture();
    await expect(current.api().files.open()).rejects.toMatchObject({ code: "not_authorized" });
    await expect(current.api().files.release("selected-file")).rejects.toMatchObject({ code: "not_authorized" });
    await expect(current.api().createWorker("mesh")).rejects.toMatchObject({ code: "not_authorized" });
    expect(current.application.sent).toHaveLength(1);
  });

  test("creates only a declared worker through the helper and terminates it on dispose", async () => {
    const current = fixture({ workers: true });
    const blob = new Blob(["onmessage = event => postMessage(event.data);"]);
    current.application.onPost = value => { if (value.kind === "request") current.respond(value, { resourceId: value.resource_id, kind: value.resource_id === "mesh" ? "worker" : "data", blob }); };
    await expect(current.api().createWorker("texture")).rejects.toThrow("not a declared worker");
    const worker = await current.api().createWorker("mesh");
    expect(current.window.document.querySelector('meta[http-equiv="Content-Security-Policy"]')?.getAttribute("content"))
      .toBe("script-src 'unsafe-eval'; worker-src blob:");
    expect(current.workers).toEqual([worker]);
    expect(current.createObjectURL).toHaveBeenCalledOnce();
    expect(current.revokeObjectURL).toHaveBeenCalledExactlyOnceWith("blob:fixture-worker");
    current.api().dispose();
    expect(worker.terminated).toBe(true);
    expect(current.application.sent.at(-1)).toEqual({ protocol: BRIDGE, kind: "terminate", mount_nonce: NONCE });
    expect(current.application.close).toHaveBeenCalledOnce();
  });

  test("retirement rejects pending operations as unconfirmed and never retries them", async () => {
    const current = fixture({ files: ["save"] });
    const pending = current.api().files.save({ name: "scene.json", blob: new Blob(["scene"]) });
    await Promise.resolve();
    current.api().dispose();
    await expect(pending).rejects.toMatchObject({ code: "view_closed", message: expect.stringContaining("not confirmed") });
    expect(current.application.sent.filter(value => value.kind === "request")).toHaveLength(1);
  });

  test("a local posting failure retires the connection without retrying the effect", async () => {
    const current = fixture({ files: ["save"] });
    current.application.onPost = value => { if (value.kind === "request") throw new DOMException("not cloneable", "DataCloneError"); };
    await expect(current.api().files.save({ name: "scene.json", blob: new Blob(["scene"]) })).rejects.toMatchObject({ code: "transport_unavailable" });
    expect(current.application.sent.filter(value => value.kind === "request")).toHaveLength(1);
    expect(current.application.sent.at(-1)).toMatchObject({ kind: "terminate" });
    expect(current.application.close).toHaveBeenCalledOnce();
    await expect(current.api().files.save({ name: "scene.json", blob: new Blob(["scene"]) })).rejects.toMatchObject({ code: "view_closed" });
    expect(current.application.sent.filter(value => value.kind === "request")).toHaveLength(1);
  });

  test("both fixed documents pin exactly the same bootstrap while only one admits workers", () => {
    const digest = createHash("sha256").update(source).digest("base64");
    for (const [name, workers] of [["plugin-app-host.html", "'none'"], ["plugin-worker-app-host.html", "blob:"]]) {
      const html = readFileSync(`public/${name}`, "utf8");
      expect(html).toContain(`script-src 'sha256-${digest}' 'unsafe-eval'`);
      expect(html).toContain(`integrity="sha256-${digest}" crossorigin="anonymous"`);
      expect(html).toContain(`worker-src ${workers}`);
      expect(html).toContain("connect-src 'none'");
      expect(html).toContain("frame-src 'none'");
      expect(html).not.toContain("script-src 'self'");
    }
  });
});
