// @vitest-environment node
import { test, expect } from "vitest";
import { createHash } from "node:crypto";
import { createServer, request, type IncomingHttpHeaders, type Server } from "node:http";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createServer as createViteServer, type ViteDevServer } from "vite";

test("Vite serves exact opaque app hosts with a shared hashed bootstrap and distinct worker policy", async () => {
  const cacheDir = await mkdtemp(join(tmpdir(), "branespace-fixed-host-test-"));
  let vite: ViteDevServer | undefined;
  let listener: Server | undefined;
  try {
    vite = await createViteServer({
      configFile: fileURLToPath(new URL("../vite.config.ts", import.meta.url)),
      optimizeDeps: { noDiscovery: true },
      cacheDir, logLevel: "silent", server: { middlewareMode: true, hmr: false },
    });
    listener = createServer(vite.middlewares);
    await new Promise<void>((resolve, reject) => {
      listener!.once("error", reject); listener!.listen(0, "127.0.0.1", resolve);
    });
    const port = (listener.address() as { port: number }).port;
    const send = (path: string, method = "GET") => new Promise<{
      status: number; headers: IncomingHttpHeaders; body: string;
    }>((resolve, reject) => {
      const call = request({ hostname: "127.0.0.1", port, path, method }, response => {
        let body = "";
        response.setEncoding("utf8"); response.on("data", chunk => { body += chunk; });
        response.on("end", () => resolve({ status: response.statusCode!, headers: response.headers, body }));
      });
      call.on("error", reject); call.end();
    });
    const bootstrap = await readFile(new URL("../public/plugin-app-bootstrap.js", import.meta.url));
    const digest = createHash("sha256").update(bootstrap).digest("base64");
    for (const name of ["plugin-app-host.html", "plugin-worker-app-host.html"]) {
      const response = await send(`/${name}`);
      expect(response.status).toBe(200);
      expect(response.body).toBe(await readFile(new URL(`../public/${name}`, import.meta.url), "utf8"));
      expect(response.headers["cache-control"]).toBe("no-store");
      expect(response.headers["x-frame-options"]).toBe("SAMEORIGIN");
      expect(response.headers["cross-origin-resource-policy"]).toBe("same-origin");
      expect(response.headers["access-control-allow-origin"]).toBeUndefined();
      const policy = response.headers["content-security-policy"]!;
      expect(policy).toContain(`script-src 'sha256-${digest}' 'unsafe-eval'`);
      expect(policy).toContain(name.includes("worker") ? "worker-src blob:" : "worker-src 'none'");
      expect(policy).toContain("connect-src 'none'");
      const head = await send(`/${name}`, "HEAD");
      expect(head.status).toBe(200); expect(head.body).toBe("");
      expect(head.headers["content-length"]).toBe(response.headers["content-length"]);
    }
    for (const name of ["plugin-view-host.html", "plugin-app-host.html", "plugin-worker-app-host.html", "plugin-app-bootstrap.js"]) {
      for (const path of [`/${name}?unexpected=1`, `/${name}?`, `/%70${name.slice(1)}`, `//${name}`, `/nested/../${name}`]) {
        expect((await send(path)).status, path).toBe(404);
      }
      expect((await send(`/${name}`, "POST")).status).toBe(405);
    }
    const script = await send("/plugin-app-bootstrap.js");
    expect(script.body).toBe(bootstrap.toString("utf8"));
    expect(script.headers["content-type"]).toBe("text/javascript; charset=utf-8");
    expect(script.headers["cache-control"]).toBe("no-store");
    expect(script.headers["access-control-allow-origin"]).toBe("*");
    expect(script.headers["cross-origin-resource-policy"]).toBe("cross-origin");
    const legacy = await send("/plugin-view-host.html");
    expect(legacy.headers["content-security-policy"]).toContain("worker-src 'none'");
    expect(legacy.headers["content-security-policy"]).toContain("script-src 'unsafe-inline' 'unsafe-eval'");
  } finally {
    await vite?.close();
    if (listener?.listening) await new Promise<void>((resolve, reject) => listener!.close(error => error ? reject(error) : resolve()));
    await rm(cacheDir, { recursive: true, force: true });
  }
});
