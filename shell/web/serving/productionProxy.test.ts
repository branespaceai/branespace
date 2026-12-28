// @vitest-environment node
import { test, expect } from "vitest";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { once } from "node:events";
import { createServer, request } from "node:http";
import { mkdir, mkdtemp, writeFile, rm, symlink } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

test("production proxy supplies its validated Host, rejects spoofing and serves actual assets", async () => {
  const dist = await mkdtemp(join(tmpdir(), "branespace-proxy-"));
  const outside = await mkdtemp(join(tmpdir(), "branespace-other-"));
  const asset = "globalThis.shellLoaded = true;\n";
  await mkdir(join(dist, "assets"));
  await writeFile(join(dist, "assets", "entry.js"), asset);
  await writeFile(join(outside, "entry.js"), asset);
  await symlink(outside, join(dist, "linked-assets"), "junction");
  await writeFile(join(dist, "index.html"), "<!doctype html><title>Production test</title>");
  await writeFile(join(dist, "plugin-view-host.html"), "<!doctype html>");
  const bootstrap = "globalThis.fixtureHost = true;\n";
  const bootstrapHash = createHash("sha256").update(bootstrap).digest("base64");
  await writeFile(join(dist, "plugin-app-bootstrap.js"), bootstrap);
  for (const name of ["plugin-app-host.html", "plugin-worker-app-host.html"]) {
    await writeFile(join(dist, name), `<!doctype html><title>${name}</title>`);
  }
  let received = 0;
  const backend = createServer((req, res) => {
    received += 1;
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify({ host: req.headers["branespace-shell-host"], origin: req.headers.origin,
      preparation: req.headers["branespace-preparation-token"] === "z".repeat(43) ? "received" : undefined,
      presenter: req.headers["branespace-presenter-session-id"], other: req.headers["branespace-untrusted"], preference: req.headers.prefer }));
  });
  backend.listen(0, "127.0.0.1");
  await once(backend, "listening");
  const reservation = createServer();
  reservation.listen(0, "127.0.0.1");
  await once(reservation, "listening");
  const port = (reservation.address() as { port: number }).port;
  await new Promise<void>((resolve) => reservation.close(() => resolve()));
  const child = spawn(process.execPath, [fileURLToPath(new URL("./server.mjs", import.meta.url))], {
    env: { ...process.env, BRANESPACE_SHELL_DIST: dist, BRANESPACE_SHELL_PORT: String(port),
      BRANESPACE_CORE_ORIGIN: `http://127.0.0.1:${(backend.address() as { port: number }).port}` },
    stdio: ["ignore", "pipe", "pipe"],
  });
  try {
    await Promise.race([once(child.stdout!, "data"), once(child, "exit").then(() => { throw new Error("Proxy exited before listening"); })]);
    const send = (host: string, pathname = "/api/v2/shell/browser-bindings/renewal-challenges", method = "GET", headers = {}) =>
      new Promise<{ status: number; body: string; headers: import("node:http").IncomingHttpHeaders }>((resolve, reject) => {
        const call = request({ hostname: "127.0.0.1", port, path: pathname, method,
          headers: { Host: host, Origin: `http://127.0.0.1:${port}`, "Branespace-Shell-Host": "forged.invalid:1", ...headers } }, (reply) => {
          let body = "";
          reply.setEncoding("utf8"); reply.on("data", (chunk) => { body += chunk; });
          reply.on("end", () => resolve({ status: reply.statusCode!, body, headers: reply.headers }));
        });
        call.on("error", reject); call.end();
      });
    const accepted = await send(`127.0.0.1:${port}`);
    expect(accepted.status).toBe(200);
    expect(JSON.parse(accepted.body)).toEqual({ host: `127.0.0.1:${port}`, origin: `http://127.0.0.1:${port}` });
    expect((await send("forged.invalid:1")).status).toBe(421);
    expect(received).toBe(1);
    const reviewPath = "/api/v1/update-setup/permissions/review";
    const preference = { Prefer: "include-setup-readiness" };
    expect(JSON.parse((await send(`127.0.0.1:${port}`, reviewPath, "POST", preference)).body).preference).toBe(preference.Prefer);
    expect(JSON.parse((await send(`127.0.0.1:${port}`, "/api/v1/status", "GET", preference)).body).preference).toBeUndefined();
    const options = `/api/v1/agent-tool-remote-sources/fixture.mcp/remote-client-options?connection_id=conn_${"a".repeat(32)}`;
    const renewal = { Prefer: "include-gateway-renewal" };
    const forwarded = async (path: string, method: string, headers = renewal) =>
      JSON.parse((await send(`127.0.0.1:${port}`, path, method, headers)).body).preference;
    expect(await forwarded(options, "GET")).toBe(renewal.Prefer);
    expect(await forwarded(options, "POST")).toBeUndefined();
    expect(await forwarded(options, "GET", preference)).toBeUndefined();
    expect(await forwarded(reviewPath, "POST")).toBeUndefined();
    const activation = "/api/v1/plugins/ai.branespace.cutroom/activate";
    const seed = "z".repeat(43);
    const monitor = (path: string, method: string, value: string | string[] = seed) =>
      send(`127.0.0.1:${port}`, path, method, { "Branespace-Preparation-Token": value });
    expect(JSON.parse((await monitor(activation, "POST")).body).preparation).toBe("received");
    const acceptedRequests = received;
    for (const [path, method, value] of [
      [activation, "GET", seed], [activation + "?", "POST", seed],
      ["/api/v1/plugins/alias/../ai.branespace.cutroom/activate", "POST", seed],
      ["/api/v1/plugins/ai.branespace.cutroom/enable", "POST", seed],
      [activation, "POST", [seed, seed]], [activation, "POST", "invalid"],
    ] as const) {
      expect((await monitor(path, method, typeof value === "string" ? value : [...value])).status).toBe(400);
    }
    expect(received).toBe(acceptedRequests);
    const profile = "/api/v1/agent-run-sequential-function-tool-composition-presets/example";
    for (const [suffix, method] of [["access-status", "GET"], ["grant-requirements/authorize-all", "POST"]] as const) {
      const reply = await send(`127.0.0.1:${port}`, `${profile}/${suffix}`, method,
        { "Branespace-Presenter-Session-Id": "fixture-presenter", "Branespace-Untrusted": "drop" });
      expect(JSON.parse(reply.body)).toEqual({ host: `127.0.0.1:${port}`, origin: `http://127.0.0.1:${port}`, presenter: "fixture-presenter" });
    }
    const document = await send(`127.0.0.1:${port}`, "/");
    expect(document.status).toBe(200);
    expect(document.body).toContain("Production test");
    const assetHost = `127.0.0.1:${port}`;
    const entry = await send(assetHost, "/assets/entry.js");
    expect(entry.status).toBe(200);
    expect(entry.body).toBe(asset);
    expect(entry.headers["content-type"]).toBe("text/javascript; charset=utf-8");
    expect((await send(assetHost, "/assets/missing.js")).status).toBe(404);
    expect((await send(assetHost, "/linked-assets/entry.js")).status).toBe(404);
    expect((await send(assetHost, "/sessions/example")).body).toBe(document.body);
    const parentPolicy = document.headers["content-security-policy"]!;
    expect(parentPolicy.split(/;\s*/)).toContain("img-src 'self' data: blob:");
    expect(parentPolicy).toContain("script-src 'self'");
    expect(parentPolicy).not.toContain("unsafe-eval");
    for (const name of ["plugin-app-host.html", "plugin-worker-app-host.html"]) {
      const host = `127.0.0.1:${port}`;
      const response = await send(host, `/${name}`);
      expect(response.status).toBe(200);
      expect(response.headers["cache-control"]).toBe("no-store");
      expect(response.headers["x-frame-options"]).toBe("SAMEORIGIN");
      expect(response.headers["access-control-allow-origin"]).toBeUndefined();
      expect(response.headers["content-security-policy"]).toContain(`script-src 'sha256-${bootstrapHash}' 'unsafe-eval'`);
      expect(response.headers["content-security-policy"]).toContain(name.includes("worker") ? "worker-src blob:" : "worker-src 'none'");
      expect(response.headers["content-security-policy"]).toContain("connect-src 'none'");
      const head = await send(host, `/${name}`, "HEAD");
      expect(head.status).toBe(200); expect(head.body).toBe("");
      expect(head.headers["content-length"]).toBe(response.headers["content-length"]);
      for (const suffix of ["?unexpected=1", "?"]) expect((await send(host, `/${name}${suffix}`)).status).toBe(404);
      expect((await send(host, `/%70${name.slice(1)}`)).status).toBe(404);
      expect((await send(host, `/${name}`, "POST")).status).toBe(405);
    }
    const script = await send(`127.0.0.1:${port}`, "/plugin-app-bootstrap.js");
    expect(script.body).toBe(bootstrap);
    expect(script.headers["content-type"]).toBe("text/javascript; charset=utf-8");
    expect(script.headers["cache-control"]).toBe("no-store");
    expect(script.headers["access-control-allow-origin"]).toBe("*");
    expect(script.headers["cross-origin-resource-policy"]).toBe("cross-origin");
    expect((await send(`127.0.0.1:${port}`, "/plugin-app-bootstrap.js?unexpected=1")).status).toBe(404);
    await rm(join(dist, "plugin-app-host.html"));
    expect((await send(`127.0.0.1:${port}`, "/plugin-app-host.html")).status).toBe(404);
  } finally {
    child.kill(); await once(child, "exit");
    await new Promise<void>((resolve) => backend.close(() => resolve()));
    await rm(dist, { recursive: true, force: true });
    await rm(outside, { recursive: true, force: true });
  }
});
