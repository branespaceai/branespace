// @vitest-environment node
import { describe, expect, test, vi } from "vitest";
import { mkdtemp, rm } from "node:fs/promises";
import type { IncomingMessage, Server, ServerResponse } from "node:http";
import { createServer as createHttpServer, request as httpRequest } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createServer as createViteServer, type ViteDevServer } from "vite";
import { validateDevelopmentShellProxy } from "./devShellProxy";

function request(host: string, rawHeaders = ["Host", host]) {
  return {
    url: "/api/v2/shell/browser-bindings/registration-challenges",
    headers: { host, "branespace-shell-host": "forged.example:9999" },
    rawHeaders,
    socket: { localPort: 5173 },
  } as unknown as IncomingMessage;
}

function response() {
  return {
    statusCode: 200,
    setHeader: vi.fn(),
    end: vi.fn(),
  } as unknown as ServerResponse;
}

describe("Vite browser-binding proxy boundary", () => {
  test.each([
    "/api/v1/storage-setup/authority-handoff",
    "/api/v2/shell/browser-bindings/registration-challenges",
  ])("the real Vite proxy forwards the exact authority tuple and preserves responses for %s", async (apiPath) => {
    // A second Vite server can replace the live server's dependency cache.
    // Isolate generated files as well as listeners, including failed setup.
    const cacheDir = await mkdtemp(join(tmpdir(), "branespace-proxy-test-"));
    let received = 0;
    let authorityUnavailable = false;
    const authorityError = {
      schema: "shell.browser_binding.error.v2", version: 2,
      code: "coordinator_unavailable", message: "Browser-binding authority is unavailable.", retryable: false,
    };
    const backend = createHttpServer((incoming, outgoing) => {
      received += 1;
      outgoing.setHeader("Content-Type", "application/json");
      outgoing.setHeader("Cache-Control", "no-store");
      if (authorityUnavailable) {
        outgoing.statusCode = 503;
        outgoing.end(JSON.stringify(authorityError));
        return;
      }
      outgoing.end(JSON.stringify({
        transportHost: incoming.headers.host,
        host: incoming.headers["branespace-shell-host"],
        origin: incoming.headers.origin,
        preference: incoming.headers.prefer,
      }));
    });
    let vite: ViteDevServer | undefined;
    let frontend: Server | undefined;
    try {
      await new Promise<void>((resolve, reject) => {
        backend.once("error", reject);
        backend.listen(0, "127.0.0.1", resolve);
      });
      const backendPort = (backend.address() as { port: number }).port;
      vite = await createViteServer({
        configFile: fileURLToPath(new URL("../vite.config.ts", import.meta.url)),
        optimizeDeps: { noDiscovery: true },
        cacheDir,
        logLevel: "silent",
        server: {
          middlewareMode: true,
          hmr: false,
          proxy: {
            "/api": { target: `http://127.0.0.1:${backendPort}` },
          },
        },
      });
      const listener = createHttpServer(vite.middlewares);
      frontend = listener;
      await new Promise<void>((resolve, reject) => {
        listener.once("error", reject);
        listener.listen(0, "127.0.0.1", resolve);
      });
      const port = (frontend.address() as { port: number }).port;
      const send = (host: string, path = apiPath, method = "POST") => new Promise<{ status: number; body: string; headers: IncomingMessage["headers"] }>((resolve, reject) => {
        const call = httpRequest({
          hostname: "127.0.0.1",
          port,
          path, method,
          headers: {
            Host: host,
            Origin: `http://127.0.0.1:${port}`,
            Prefer: "include-gateway-renewal",
            "Branespace-Shell-Host": "forged.example:9999",
          },
        }, (reply) => {
          let body = "";
          reply.setEncoding("utf8");
          reply.on("data", (chunk) => { body += chunk; });
          reply.on("end", () => resolve({ status: reply.statusCode!, body, headers: reply.headers }));
        });
        call.on("error", reject);
        call.end();
      });
      const accepted = await send(`127.0.0.1:${port}`);
      expect(accepted.status).toBe(200);
      expect(JSON.parse(accepted.body)).toEqual({
        transportHost: `127.0.0.1:${backendPort}`,
        host: `127.0.0.1:${port}`,
        origin: `http://127.0.0.1:${port}`,
      });
      expect((await send(`127.0.0.1:${port + 1}`)).status).toBe(403);
      expect(received).toBe(1);
      const options = `/api/v1/agent-tool-remote-sources/fixture.mcp/remote-client-options?connection_id=conn_${"a".repeat(32)}`;
      const renewal = await send(`127.0.0.1:${port}`, options, "GET");
      expect(JSON.parse(renewal.body).preference).toBe("include-gateway-renewal");

      authorityUnavailable = true;
      const denied = await send(`127.0.0.1:${port}`);
      expect(denied.status).toBe(503);
      expect(JSON.parse(denied.body)).toEqual(authorityError);
      expect(denied.headers["content-type"]).toBe("application/json");
      expect(denied.headers["cache-control"]).toBe("no-store");

      await new Promise<void>((resolve) => backend.close(() => resolve()));
      const unavailable = await send(`127.0.0.1:${port}`);
      expect(unavailable.status).toBe(502);
      expect(unavailable.body).toBe("Core is unavailable.");
      expect(unavailable.headers["content-type"]).toBe("text/plain; charset=utf-8");
      expect(unavailable.headers["cache-control"]).toBe("no-store");

      authorityUnavailable = false;
      await new Promise<void>((resolve) => backend.listen(backendPort, "127.0.0.1", resolve));
      expect((await send(`127.0.0.1:${port}`)).status).toBe(200);
    } finally {
      const closed = await Promise.allSettled([
        new Promise<void>((resolve) => frontend ? frontend.close(() => resolve()) : resolve()),
        vite?.close(),
        new Promise<void>((resolve) => backend.close(() => resolve())),
      ]);
      await rm(cacheDir, { recursive: true, force: true });
      for (const result of closed) {
        if (result.status === "rejected") throw result.reason;
      }
    }
  });

  test("replaces caller proxy authority with the exact listener Host", () => {
    const incoming = request("127.0.0.1:5173");
    const next = vi.fn();
    validateDevelopmentShellProxy(incoming, response(), next);
    expect(incoming.headers["branespace-shell-host"]).toBe("127.0.0.1:5173");
    expect(next).toHaveBeenCalledOnce();
  });

  test("Vite passes one preparation credential only on exact plugin activation", () => {
    const activation = "/api/v1/plugins/ai.branespace.cutroom/activate";
    const header = "branespace-preparation-token";
    const seed = "p".repeat(42) + "A";
    for (const [url, method, values, allowed] of [
      [activation, "POST", [seed], true], [activation, "GET", [seed], false],
      [activation + "?", "POST", [seed], false], ["/plugin-app-host.html", "GET", [seed], false],
      [activation, "POST", [seed, seed], false], [activation, "POST", ["short"], false],
    ] as const) {
      const incoming = request("127.0.0.1:5173");
      Object.assign(incoming, { url, method, headersDistinct: { [header]: values } });
      incoming.headers[header] = values.join(", ");
      const outgoing = response(), next = vi.fn();
      validateDevelopmentShellProxy(incoming, outgoing, next);
      expect(next).toHaveBeenCalledTimes(allowed ? 1 : 0);
      expect(outgoing.statusCode).toBe(allowed ? 200 : 400);
    }
  });

  test.each(["localhost:5173", "127.0.0.1:5174", "example.com:5173"])(
    "rejects %s before forwarding or trusting the caller's proxy claim", (host) => {
      const incoming = request(host);
      const outgoing = response();
      const next = vi.fn();
      validateDevelopmentShellProxy(incoming, outgoing, next);
      expect(outgoing.statusCode).toBe(403);
      expect(outgoing.setHeader).toHaveBeenCalledWith("Cache-Control", "no-store");
      expect(next).not.toHaveBeenCalled();
      expect(incoming.headers["branespace-shell-host"]).toBeUndefined();
    },
  );

  test("rejects duplicate Host fields even when their values agree", () => {
    const incoming = request("127.0.0.1:5173", [
      "Host", "127.0.0.1:5173", "host", "127.0.0.1:5173",
    ]);
    const outgoing = response();
    const next = vi.fn();
    validateDevelopmentShellProxy(incoming, outgoing, next);
    expect(outgoing.statusCode).toBe(403);
    expect(next).not.toHaveBeenCalled();
  });
});
