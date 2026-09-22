// @vitest-environment node
import { test, expect } from "vitest";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createServer, request } from "node:http";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

test("production proxy supplies its validated Host, rejects spoofing and serves actual assets", async () => {
  const dist = await mkdtemp(join(tmpdir(), "branespace-proxy-"));
  await writeFile(join(dist, "index.html"), "<!doctype html><title>Production test</title>");
  await writeFile(join(dist, "plugin-view-host.html"), "<!doctype html>");
  let received = 0;
  const backend = createServer((req, res) => {
    received += 1;
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify({ host: req.headers["branespace-shell-host"], origin: req.headers.origin }));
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
    const send = (host: string, pathname = "/api/v2/shell/browser-bindings/renewal-challenges") =>
      new Promise<{ status: number; body: string }>((resolve, reject) => {
        const call = request({ hostname: "127.0.0.1", port, path: pathname,
          headers: { Host: host, Origin: `http://127.0.0.1:${port}`, "Branespace-Shell-Host": "forged.invalid:1" } }, (reply) => {
          let body = "";
          reply.setEncoding("utf8"); reply.on("data", (chunk) => { body += chunk; });
          reply.on("end", () => resolve({ status: reply.statusCode!, body }));
        });
        call.on("error", reject); call.end();
      });
    const accepted = await send(`127.0.0.1:${port}`);
    expect(accepted.status).toBe(200);
    expect(JSON.parse(accepted.body)).toEqual({ host: `127.0.0.1:${port}`, origin: `http://127.0.0.1:${port}` });
    expect((await send("forged.invalid:1")).status).toBe(421);
    expect(received).toBe(1);
    const document = await send(`127.0.0.1:${port}`, "/");
    expect(document.status).toBe(200);
    expect(document.body).toContain("Production test");
  } finally {
    child.kill(); await once(child, "exit");
    await new Promise<void>((resolve) => backend.close(() => resolve()));
    await rm(dist, { recursive: true, force: true });
  }
});
