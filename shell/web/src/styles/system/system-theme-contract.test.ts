// @vitest-environment node
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "vitest";

test("bundled math fonts remain compatible with the production Shell CSP", () => {
  const config = readFileSync(resolve(process.cwd(), "vite.config.ts"), "utf8");
  const server = readFileSync(resolve(process.cwd(), "serving/server.mjs"), "utf8");
  expect(config).toMatch(/build:\s*\{[\s\S]*assetsInlineLimit:\s*0/);
  expect(server).toContain("font-src 'self'");
  expect(server).not.toContain("font-src 'self' data:");
});
