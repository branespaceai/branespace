import { Blob } from "node:buffer";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";
import { afterEach, describe, expect, test, vi } from "vitest";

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

function fixture(options: { workers?: boolean; files?: string[]; script?: string; install?: boolean } = {}) {
  const workerPage = options.workers === true;
  const dom = new JSDOM("<div id='branespace-plugin-root'></div>", {
    url: `http://127.0.0.1:5173/${workerPage ? "plugin-worker-app-host.html" : "plugin-app-host.html"}`,
    runScripts: "outside-only",
  });
  cleanups.push(() => dom.window.close());
  const window = dom.window;
  const workers: WorkerStub[] = [];
  class WorkerStub {
    terminated = false;
    constructor(readonly url: string) { workers.push(this); }
    terminate() { this.terminated = true; }
  }
  Object.defineProperty(window, "Blob", { value: Blob });
  Object.defineProperty(window, "TextDecoder", { value: TextDecoder });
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
    view_type_id: "fixture.editor.v1", application_protocol: BRIDGE,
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
  return { window, control, application, config, api, respond, workers, createObjectURL, revokeObjectURL };
}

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
