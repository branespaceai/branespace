import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";

import { defineConfig, loadEnv, type ViteDevServer } from "vite";
import solid from "vite-plugin-solid";
import { validateDevelopmentShellProxy } from "./serving/devShellProxy";

const PLUGIN_VIEW_HOST_PATH = "/plugin-view-host.html";
const BRANESPACE_VERSION = readFileSync(
  new URL("../../branespace/release_identity/__init__.py", import.meta.url), "utf8",
).match(/^__version__\s*=\s*"([^"\r\n]+)"$/m)?.[1];
if (BRANESPACE_VERSION === undefined) {
  throw new Error("Could not read Branespace's canonical release version.");
}
const PLUGIN_VIEW_HOST_BYTES = readFileSync(
  new URL("./public/plugin-view-host.html", import.meta.url),
);
const PLUGIN_VIEW_CHILD_CSP = "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; font-src 'none'; media-src 'none'; object-src 'none'; frame-src 'none'; worker-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'";
const PLUGIN_APP_BOOTSTRAP_PATH = "/plugin-app-bootstrap.js";
const PLUGIN_APP_BOOTSTRAP_BYTES = readFileSync(new URL(`./public${PLUGIN_APP_BOOTSTRAP_PATH}`, import.meta.url));
const PLUGIN_APP_SCRIPT_HASH = createHash("sha256").update(PLUGIN_APP_BOOTSTRAP_BYTES).digest("base64");
const PLUGIN_APP_CSP = (workers: boolean) => `default-src 'none'; script-src 'sha256-${PLUGIN_APP_SCRIPT_HASH}' 'unsafe-eval'; style-src 'unsafe-inline'; img-src data: blob:; connect-src 'none'; font-src blob:; media-src blob:; object-src 'none'; frame-src 'none'; worker-src ${workers ? "blob:" : "'none'"}; form-action 'none'; base-uri 'none'; frame-ancestors 'self'`;
const FIXED_PLUGIN_HOSTS = new Map([
  [PLUGIN_VIEW_HOST_PATH, { bytes: PLUGIN_VIEW_HOST_BYTES, policy: PLUGIN_VIEW_CHILD_CSP }],
  ...["/plugin-app-host.html", "/plugin-worker-app-host.html"].map(path => [path, {
    bytes: readFileSync(new URL(`./public${path}`, import.meta.url)), policy: PLUGIN_APP_CSP(path === "/plugin-worker-app-host.html"),
  }] as const),
  [PLUGIN_APP_BOOTSTRAP_PATH, { bytes: PLUGIN_APP_BOOTSTRAP_BYTES, policy: "default-src 'none'" }],
]);

function fixedPluginViewHost() {
  return {
    name: "branespace-fixed-plugin-view-host",
    configureServer(server: { middlewares: { use: (handler: (request: import("node:http").IncomingMessage, response: import("node:http").ServerResponse, next: () => void) => void) => void } }) {
      server.middlewares.use((request, response, next) => {
        const target = new URL(request.url ?? "/", "http://127.0.0.1");
        if (target.origin !== "http://127.0.0.1") {
          response.statusCode = 404; response.end("Not found."); return;
        }
        let decodedPath;
        try { decodedPath = decodeURIComponent(target.pathname).replace(/^\/+/, "/"); } catch { next(); return; }
        const fixed = FIXED_PLUGIN_HOSTS.get(decodedPath);
        if (fixed === undefined) {
          next();
          return;
        }
        if (request.url !== decodedPath) {
          response.statusCode = 404;
          response.end("Not found.");
          return;
        }
        if (request.method !== "GET" && request.method !== "HEAD") {
          response.statusCode = 405;
          response.setHeader("Allow", "GET, HEAD");
          response.end("Method not allowed.");
          return;
        }
        response.statusCode = 200;
        const bootstrap = decodedPath === PLUGIN_APP_BOOTSTRAP_PATH;
        response.setHeader("Content-Type", bootstrap ? "text/javascript; charset=utf-8" : "text/html; charset=utf-8");
        response.setHeader("Content-Length", String(fixed.bytes.byteLength));
        response.setHeader("Cache-Control", "no-store");
        response.setHeader("Content-Security-Policy", fixed.policy);
        response.setHeader("Cross-Origin-Opener-Policy", "same-origin");
        response.setHeader("Cross-Origin-Resource-Policy", bootstrap ? "cross-origin" : "same-origin");
        if (bootstrap) response.setHeader("Access-Control-Allow-Origin", "*");
        response.setHeader("Permissions-Policy", "camera=(), microphone=(), geolocation=()");
        response.setHeader("Referrer-Policy", "no-referrer");
        response.setHeader("X-Content-Type-Options", "nosniff");
        response.setHeader("X-DNS-Prefetch-Control", "off");
        response.setHeader("X-Frame-Options", "SAMEORIGIN");
        response.end(request.method === "HEAD" ? undefined : fixed.bytes);
      });
    },
  };
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const apiTarget = env.BRANESPACE_API_TARGET || "http://127.0.0.1:8774";

  return {
    define: {
      "import.meta.env.BRANESPACE_VERSION": JSON.stringify(BRANESPACE_VERSION),
    },
    plugins: [
      {
        name: "branespace-trusted-development-proxy",
        configureServer(server: ViteDevServer) {
          server.middlewares.use(validateDevelopmentShellProxy);
        },
      },
      fixedPluginViewHost(),
      solid(),
    ],
    resolve: {
      dedupe: ["solid-js"],
      alias: [
        { find: /^@brane-uikit$/, replacement: fileURLToPath(new URL("./src/brane_uikit/entry/index.ts", import.meta.url)) },
        { find: /^@brane-uikit\/styles\.css$/, replacement: fileURLToPath(new URL("./src/brane_uikit/entry/styles.css", import.meta.url)) },
      ],
    },
    build: {
      // Production CSP admits local font files, not data-URL font payloads.
      assetsInlineLimit: 0,
    },
    server: {
      host: "127.0.0.1",
      port: 5173,
      strictPort: true,
      proxy: {
        "/api": {
          target: apiTarget,
          // Match the installed proxy: transport Host names Core; the validated
          // public Shell Host remains in Branespace-Shell-Host.
          changeOrigin: true,
          configure(proxy) {
            proxy.on("error", (_error, _request, response) => {
              if (!("setHeader" in response) || response.writableEnded) return;
              if (response.headersSent) {
                response.destroy();
                return;
              }
              // Match the installed Shell's transport-outage response. Real
              // Core responses (including authority failures) pass unchanged.
              response.statusCode = 502;
              response.setHeader("Cache-Control", "no-store");
              response.setHeader("Content-Type", "text/plain; charset=utf-8");
              response.end("Core is unavailable.");
            });
          },
        },
      },
    },
  };
});
