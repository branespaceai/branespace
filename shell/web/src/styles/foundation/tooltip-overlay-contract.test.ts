import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const STYLES = resolve(process.cwd(), "src/styles");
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

  test("keeps native dialog overlay owners unclipped and delegates framing inward", () => {
    const modal = css("system/system-modal.css");
    const onboarding = css("setup/onboarding.css");
    const plugins = css("system/system-plugins.css");
    const registry = css("setup/registry.css");
    const primitives = css("foundation/ui-primitives.css");

    const tooltip = ruleBody(primitives, ".ui-tooltip");
    expect(tooltip).toContain("position: fixed");
    expect(property(tooltip, "box-sizing")).toBe("border-box");
    expect(property(tooltip, "overflow-wrap")).toBe("anywhere");
    expect(Number(property(tooltip, "z-index"))).toBeGreaterThanOrEqual(10_000);

    for (const [source, selector] of [
      [modal, ".system-modal"],
      [onboarding, ".product-shell .onboarding"],
      [plugins, ".plugin-detail-dialog"],
      [registry, ".registry-subdialog-layer"],
    ] as const) {
      const owner = ruleBody(source, selector);
      expect(property(owner, "overflow"), selector).toBe("visible");
      expect(owner, selector).not.toMatch(/(?:backdrop-)?filter\s*:/);
    }

    expect(property(ruleBody(modal, ".system-modal .system-panel"), "overflow"))
      .toBe("auto");
    expect(property(ruleBody(onboarding, ".onboarding__shell"), "overflow"))
      .toBe("hidden");
    expect(
      property(ruleBody(plugins, ".plugin-detail-dialog__shell"), "overflow"),
    ).toBe("hidden");
    expect(property(ruleBody(registry, ".registry-subdialog"), "overflow"))
      .toBe("auto");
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

function css(name: string): string {
  return readFileSync(resolve(STYLES, name), "utf8");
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
