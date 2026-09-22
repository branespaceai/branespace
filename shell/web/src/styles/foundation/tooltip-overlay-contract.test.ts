import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

import { readCssSource as css } from "./cssSource.test.fixture";

const SOURCE = resolve(process.cwd(), "src");

describe("application tooltip overlay contract", () => {
  test("keeps all custom runtime tooltips on the shared portal primitive", () => {
    const offenders = runtimeSourceFiles(SOURCE).filter((file) => {
      const source = readFileSync(file, "utf8");
      return /\bdata-tooltip\b|content\s*:\s*attr\(\s*data-tooltip\s*\)/.test(
        source,
      );
    });

    expect(offenders).toEqual([]);
  });

  test("uses one Kobalte window owner instead of native dialog chrome", () => {
    const tooltip = ruleBody(css("foundation/ui-primitives.css"), ".ui-tooltip");
    expect(tooltip).toContain("position: fixed");
    expect(property(tooltip, "overflow-wrap")).toBe("anywhere");
    expect(Number(property(tooltip, "z-index"))).toBeGreaterThanOrEqual(10_000);
    const nativeWindows = runtimeSourceFiles(SOURCE).filter(file =>
      /<dialog\b|createElement\(["']dialog["']\)|\.showModal\(/.test(readFileSync(file, "utf8")),
    );
    expect(nativeWindows).toEqual([]);
  });
});

function runtimeSourceFiles(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = resolve(directory, entry.name);
    if (entry.isDirectory()) return runtimeSourceFiles(path);
    if (!/\.(?:css|ts|tsx)$/.test(entry.name) || /\.test\./.test(entry.name)) {
      return [];
    }
    return [path];
  });
}

function ruleBody(source: string, selector: string): string {
  const start = source.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`Missing CSS selector: ${selector}`);
  const bodyStart = source.indexOf("{", start) + 1;
  const bodyEnd = source.indexOf("}", bodyStart);
  return source.slice(bodyStart, bodyEnd);
}

function property(block: string, name: string): string {
  const match = block.match(new RegExp(`${escapeRegExp(name)}\\s*:\\s*([^;]+);`));
  return match?.[1]?.trim() ?? "";
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
