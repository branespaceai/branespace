import { createReadStream, existsSync, readFileSync, statSync } from "node:fs";
import { createHash } from "node:crypto";
import { access, realpath } from "node:fs/promises";
import { createServer, request as httpRequest } from "node:http";
import { dirname, extname, join, normalize, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { validPreparationHeader } from "./preparationHeader.mjs";

const SCRIPT_DIRECTORY = dirname(fileURLToPath(import.meta.url));
const DIST_DIRECTORY = resolve(process.env.BRANESPACE_SHELL_DIST || join(SCRIPT_DIRECTORY, "../dist"));
const HOST = process.env.BRANESPACE_SHELL_HOST || "127.0.0.1";
const PORT = exactPort(process.env.BRANESPACE_SHELL_PORT || "4173", "BRANESPACE_SHELL_PORT");
const CORE_ORIGIN = exactCoreOrigin(process.env.BRANESPACE_CORE_ORIGIN || "http://127.0.0.1:8765");
const INDEX = join(DIST_DIRECTORY, "index.html");
const PLUGIN_VIEW_HOST = join(DIST_DIRECTORY, "plugin-view-host.html");
const PLUGIN_VIEW_CHILD_CSP = "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; font-src 'none'; media-src 'none'; object-src 'none'; frame-src 'none'; worker-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'";
const PLUGIN_APP_BOOTSTRAP_NAME = "plugin-app-bootstrap.js";
const PLUGIN_APP_SCRIPT_HASH = createHash("sha256").update(readFileSync(join(DIST_DIRECTORY, PLUGIN_APP_BOOTSTRAP_NAME))).digest("base64");
const PLUGIN_APP_CSP = (workers) => `default-src 'none'; script-src 'sha256-${PLUGIN_APP_SCRIPT_HASH}' 'unsafe-eval'; style-src 'unsafe-inline'; img-src data: blob:; connect-src 'none'; font-src blob:; media-src blob:; object-src 'none'; frame-src 'none'; worker-src ${workers ? "blob:" : "'none'"}; form-action 'none'; base-uri 'none'; frame-ancestors 'self'`;

if (!isLoopback(HOST)) throw new Error("The production Web Shell may bind only to loopback.");
await access(INDEX);
await access(PLUGIN_VIEW_HOST);
const DIST_REAL = await realpath(DIST_DIRECTORY);
const INDEX_REAL = await realpath(INDEX);
const PLUGIN_VIEW_HOST_REAL = await realpath(PLUGIN_VIEW_HOST);
const FIXED_PLUGIN_FILES = new Map(await Promise.all([
  "plugin-view-host.html", "plugin-app-host.html", "plugin-worker-app-host.html", PLUGIN_APP_BOOTSTRAP_NAME,
].map(async name => [await realpath(join(DIST_DIRECTORY, name)), `/${name}`])));

const server = createServer((incoming, outgoing) => {
  void handle(incoming, outgoing).catch(() => {
    if (!outgoing.headersSent) sendText(outgoing, 500, "Web Shell request failed.");
    else outgoing.destroy();
  });
});

server.listen(PORT, HOST, () => {
  process.stdout.write(`Branespace Web Shell: http://${HOST}:${PORT}\n`);
  process.stdout.write(`Core proxy: ${CORE_ORIGIN.origin}\n`);
});

async function handle(incoming, outgoing) {
  const hostFields = incoming.rawHeaders.filter((_, index, values) => index % 2 === 0 && values[index].toLowerCase() === "host");
  if (hostFields.length !== 1 || !validHost(incoming.headers.host)) return sendText(outgoing, 421, "Misdirected request.");
  if (!validPreparationHeader(incoming)) return sendText(outgoing, 400, "Invalid plugin preparation request.");
  const url = new URL(incoming.url || "/", `http://${HOST}:${PORT}`);
  if (url.origin !== `http://${HOST}:${PORT}`) return sendText(outgoing, 404, "Not found.");
  if (url.pathname === "/api" || url.pathname.startsWith("/api/")) {
    proxyCore(incoming, outgoing, url);
    return;
  }
  if (incoming.method !== "GET" && incoming.method !== "HEAD") {
    outgoing.setHeader("Allow", "GET, HEAD");
    return sendText(outgoing, 405, "Method not allowed.");
  }
  const candidate = await staticCandidate(url.pathname);
  if (candidate === undefined) return sendText(outgoing, 404, "Not found.");
  const fixedPath = FIXED_PLUGIN_FILES.get(candidate);
  if (fixedPath !== undefined && incoming.url !== fixedPath) return sendText(outgoing, 404, "Not found.");
  const isIndex = candidate === INDEX_REAL;
  const isPluginViewHost = candidate === PLUGIN_VIEW_HOST_REAL;
  const isAppHost = fixedPath === "/plugin-app-host.html" || fixedPath === "/plugin-worker-app-host.html";
  const isAppBootstrap = fixedPath === `/${PLUGIN_APP_BOOTSTRAP_NAME}`;
  const stats = statSync(candidate);
  securityHeaders(outgoing, { pluginViewHost: isPluginViewHost, appHost: isAppHost,
    workers: fixedPath === "/plugin-worker-app-host.html", appBootstrap: isAppBootstrap });
  outgoing.statusCode = 200;
  outgoing.setHeader("Content-Type", contentType(candidate));
  outgoing.setHeader("Content-Length", String(stats.size));
  outgoing.setHeader(
    "Cache-Control",
    isIndex || fixedPath !== undefined ? "no-store" : "public, max-age=31536000, immutable",
  );
  if (incoming.method === "HEAD") return outgoing.end();
  createReadStream(candidate).pipe(outgoing);
}

async function staticCandidate(pathname) {
  let decoded;
  try { decoded = decodeURIComponent(pathname); } catch { return undefined; }
  if (decoded.includes("\0") || decoded.includes("\\")) return undefined;
  const relativePath = normalize(decoded).replace(/^[/]+/, "");
  let candidate = resolve(DIST_DIRECTORY, relativePath || "index.html");
  if (!insideDist(candidate, DIST_DIRECTORY) || !existsSync(candidate) || !statSync(candidate).isFile()) {
    if (extname(relativePath)) return undefined;
    candidate = INDEX;
  }
  const exact = await realpath(candidate);
  return insideDist(exact) ? exact : undefined;
}

function proxyCore(incoming, outgoing, url) {
  // This claim is authored only after exact external Host validation. The
  // allowlist below deliberately excludes any browser-supplied proxy claim.
  const headers = { "branespace-shell-host": incoming.headers.host };
  for (const name of ["accept", "authorization", "branespace-preparation-token", "branespace-presenter-session-id", "content-length", "content-type", "idempotency-key", "origin", "user-agent"]) {
    const value = incoming.headers[name];
    if (value !== undefined) headers[name] = value;
  }
  if (url.pathname === "/api/v1/update-setup/permissions/review" && incoming.headers.prefer === "include-setup-readiness") {
    headers.prefer = incoming.headers.prefer;
  }
  const upstream = httpRequest({
    protocol: CORE_ORIGIN.protocol,
    hostname: CORE_ORIGIN.hostname,
    port: CORE_ORIGIN.port,
    method: incoming.method,
    path: `${url.pathname}${url.search}`,
    headers,
  }, (response) => {
    outgoing.statusCode = response.statusCode || 502;
    for (const name of ["cache-control", "content-type", "content-length", "retry-after"]) {
      const value = response.headers[name];
      if (value !== undefined) outgoing.setHeader(name, value);
    }
    securityHeaders(outgoing);
    response.pipe(outgoing);
  });
  upstream.on("error", () => sendText(outgoing, 502, "Core is unavailable."));
  incoming.pipe(upstream);
}

function securityHeaders(response, options = {}) {
  const pluginViewHost = options.pluginViewHost === true;
  const appHost = options.appHost === true;
  response.setHeader("Content-Security-Policy", appHost ? PLUGIN_APP_CSP(options.workers === true) : pluginViewHost
    ? PLUGIN_VIEW_CHILD_CSP
    : "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; font-src 'self'; worker-src 'self'; frame-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
  response.setHeader("Cross-Origin-Opener-Policy", "same-origin");
  response.setHeader("Cross-Origin-Resource-Policy", options.appBootstrap ? "cross-origin" : "same-origin");
  if (options.appBootstrap) response.setHeader("Access-Control-Allow-Origin", "*");
  response.setHeader("Referrer-Policy", "no-referrer");
  response.setHeader("X-Content-Type-Options", "nosniff");
  response.setHeader("X-DNS-Prefetch-Control", "off");
  response.setHeader("X-Frame-Options", pluginViewHost || appHost ? "SAMEORIGIN" : "DENY");
}

function sendText(response, status, body) {
  if (response.headersSent) return response.destroy();
  securityHeaders(response);
  response.statusCode = status;
  response.setHeader("Cache-Control", "no-store");
  response.setHeader("Content-Type", "text/plain; charset=utf-8");
  response.end(body);
}

function validHost(value) {
  if (typeof value !== "string") return false;
  const normalizedHost = HOST.includes(":") ? `[${HOST}]` : HOST;
  return value.toLowerCase() === `${normalizedHost.toLowerCase()}:${PORT}`;
}
function insideDist(candidate, root = DIST_REAL) { const path = relative(root, candidate); return path === "" || (!path.startsWith("..") && !path.startsWith("/")); }
function isLoopback(host) { return host === "127.0.0.1" || host === "::1" || host === "localhost"; }
function exactPort(value, name) { if (!/^[0-9]+$/.test(value) || Number(value) < 1 || Number(value) > 65535) throw new Error(`${name} is invalid.`); return Number(value); }
function exactCoreOrigin(value) { const url = new URL(value); if (url.protocol !== "http:" || !isLoopback(url.hostname) || !url.port || url.pathname !== "/" || url.search || url.hash || url.username || url.password) throw new Error("BRANESPACE_CORE_ORIGIN must be an exact loopback HTTP origin with an explicit port."); return url; }
function contentType(path) { return ({ ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2" })[extname(path)] || "application/octet-stream"; }
