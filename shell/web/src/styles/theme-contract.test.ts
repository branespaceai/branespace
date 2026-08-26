import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const TOKENS = css("tokens.css");
const PRODUCT_SHELL = css("product-shell.css");
const PRODUCT_SURFACE = css("product-surface.css");
const THEMES = css("themes.css");
const SYSTEM_CORE = css("system-core.css");
const ONBOARDING = css("onboarding.css");
const UI_PRIMITIVES = css("ui-primitives.css");
const WORKSPACE = css("workspace.css");
const AGENTIC = readFileSync(
  resolve(process.cwd(), "src/modules/agentic/agentic.css"),
  "utf8",
);

describe("Shell semantic theme contract", () => {
  test("defines complete foreground and surface pairs for every product theme", () => {
    const root = ruleBody(TOKENS, ":root");
    const dark = ruleBody(PRODUCT_SHELL, ".product-shell");
    const light = ruleBody(THEMES, '.product-shell[data-theme="light"]');
    const windows98 = ruleBody(
      THEMES,
      '.product-shell[data-theme="windows98"]',
    );

    for (const block of [root, dark, light, windows98]) {
      for (const token of [
        "--shell-bg",
        "--shell-text",
        "--shell-muted",
        "--shell-accent",
        "--shell-on-accent",
        "--shell-control-bg",
        "--shell-control-hover",
        "--shell-input-bg",
        "--shell-disabled-bg",
        "--shell-disabled-text",
        "--shell-disabled-border",
      ]) {
        expect(property(block, token), `missing ${token}`).toBeTruthy();
      }
    }

    for (const block of [root, dark, light]) {
      expect(pairContrast(block, "--shell-text", "--shell-bg")).toBeGreaterThanOrEqual(4.5);
      expect(pairContrast(block, "--shell-muted", "--shell-bg")).toBeGreaterThanOrEqual(4.5);
      expect(pairContrast(block, "--shell-on-accent", "--shell-accent")).toBeGreaterThanOrEqual(4.5);
      expect(pairContrast(block, "--shell-disabled-text", "--shell-disabled-bg")).toBeGreaterThanOrEqual(4.5);
    }

    expect(
      pairContrast(windows98, "--shell-text", "--shell-panel"),
    ).toBeGreaterThanOrEqual(4.5);
    expect(
      pairContrast(windows98, "--shell-muted", "--shell-panel"),
    ).toBeGreaterThanOrEqual(4.5);
    expect(
      pairContrast(windows98, "--shell-on-accent", "--shell-accent"),
    ).toBeGreaterThanOrEqual(4.5);
    expect(
      pairContrast(
        windows98,
        "--shell-disabled-text",
        "--shell-disabled-bg",
      ),
    ).toBeGreaterThanOrEqual(4.5);
  });

  test("keeps primary and disabled actions legible in inherited product surfaces", () => {
    const systemAction = ruleBody(SYSTEM_CORE, ".system-action");
    const primary = ruleBody(
      PRODUCT_SURFACE,
      ".product-shell .shell-button--primary",
    );
    const productDisabled = ruleBody(
      PRODUCT_SURFACE,
      ".product-shell :is(.shell-button, .system-action):disabled",
    );
    const lightPrimary = ruleBody(
      THEMES,
      '.product-shell[data-theme="light"] .shell-button--primary',
    );

    expect(systemAction).toContain(
      "var(--system-on-accent, var(--shell-on-accent))",
    );
    expect(systemAction).toContain(
      "var(--system-cyan, var(--shell-accent))",
    );
    expect(primary).toContain("color: var(--shell-on-accent)");
    expect(primary).toContain("background: var(--shell-accent)");
    expect(lightPrimary).toContain("color: var(--shell-on-accent)");
    expect(lightPrimary).toContain("background: var(--shell-accent)");
    expect(productDisabled).toContain("color: var(--shell-disabled-text)");
    expect(productDisabled).toContain("background: var(--shell-disabled-bg)");
    expect(productDisabled).toContain("opacity: 1");
    expect(THEMES).toContain(
      '.product-shell[data-theme="light"] .shell-button:not(.shell-button--primary)',
    );
  });

  test("themes the visible onboarding frame instead of compositing over a dark-only shell", () => {
    const visibleShell = ruleBody(ONBOARDING, ".onboarding__shell");
    const footer = ruleBody(ONBOARDING, ".onboarding__footer");
    const lightQuietAction = ruleBody(
      ONBOARDING,
      '.product-shell[data-theme="light"] .onboarding .shell-button:not(.shell-button--primary)',
    );

    expect(property(visibleShell, "background")).toContain(
      "var(--shell-panel)",
    );
    expect(property(visibleShell, "color")).toBe("var(--shell-text)");
    expect(property(visibleShell, "background")).toContain(
      "var(--shell-accent)",
    );
    expect(property(footer, "background")).toContain("var(--shell-panel)");
    expect(property(footer, "background")).toContain(
      "var(--shell-panel-subtle)",
    );
    expect(property(lightQuietAction, "background")).toBe(
      "var(--shell-control-bg)",
    );
    expect(visibleShell).not.toMatch(/rgba\(8,\s*(?:17|23),\s*(?:27|31)/);
    expect(footer).not.toContain("rgba(4, 13, 20");
  });

  test("maps component palettes and status primitives back to Shell semantics", () => {
    const lightWorkspace = ruleBody(
      THEMES,
      '.product-shell[data-theme="light"] .contribution-workspace',
    );
    const lightAgentic = ruleBody(
      AGENTIC,
      '.product-shell[data-theme="light"] .agentic-workspace',
    );
    const selectedStep = ruleBody(
      ONBOARDING,
      ".onboarding__step.is-current .onboarding__step-index",
    );
    const selectedProvider = ruleBody(
      ONBOARDING,
      ".onboarding__provider.is-selected .onboarding__provider-check",
    );
    const successAlert = ruleBody(UI_PRIMITIVES, ".ui-alert--success");

    for (const block of [lightWorkspace, lightAgentic]) {
      expect(block).toContain("var(--shell-text)");
      expect(block).toContain("var(--shell-muted)");
      expect(block).toContain("var(--shell-border)");
      expect(block).toContain("var(--shell-accent)");
    }
    expect(selectedStep).toContain("color: var(--shell-on-accent)");
    expect(selectedProvider).toContain("color: var(--shell-on-accent)");
    expect(successAlert).toContain("var(--shell-pass");
    expect(ruleBody(TOKENS, ":root")).toContain("--shell-font-sans");
    expect(ruleBody(TOKENS, ":root")).toContain("--shell-font-mono");
    expect(WORKSPACE).toContain("var(--workspace-accent)");
  });

  test("exposes theme choices only while the nested Themes disclosure is open", () => {
    expect(
      ruleBody(
        PRODUCT_SHELL,
        ".system-menu__submenu:not([open]) > .system-menu__theme-options",
      ),
    ).toContain("display: none");
    expect(
      ruleBody(
        PRODUCT_SHELL,
        ".system-menu__submenu[open] > .system-menu__theme-options",
      ),
    ).toContain("display: grid");
  });
});

function css(name: string): string {
  return readFileSync(resolve(process.cwd(), `src/styles/${name}`), "utf8");
}

function ruleBody(source: string, selector: string): string {
  const start = source.indexOf(`${selector} {`);
  if (start < 0) {
    throw new Error(`Missing CSS selector: ${selector}`);
  }
  const bodyStart = source.indexOf("{", start) + 1;
  const bodyEnd = source.indexOf("}", bodyStart);
  return source.slice(bodyStart, bodyEnd);
}

function property(block: string, name: string): string {
  const match = block.match(new RegExp(`${escapeRegExp(name)}\\s*:\\s*([^;]+);`));
  return match?.[1]?.trim() ?? "";
}

function pairContrast(block: string, foreground: string, background: string): number {
  return contrastRatio(property(block, foreground), property(block, background));
}

function contrastRatio(foreground: string, background: string): number {
  const a = luminance(hexRgb(foreground));
  const b = luminance(hexRgb(background));
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

function hexRgb(value: string): readonly [number, number, number] {
  const match = /^#([0-9a-f]{6})$/i.exec(value);
  if (!match) {
    throw new Error(`Expected a six-digit hex color, received: ${value}`);
  }
  const hex = match[1] ?? "";
  return [
    Number.parseInt(hex.slice(0, 2), 16),
    Number.parseInt(hex.slice(2, 4), 16),
    Number.parseInt(hex.slice(4, 6), 16),
  ];
}

function luminance(rgb: readonly [number, number, number]): number {
  const [r, g, b] = rgb.map((channel) => {
    const value = channel / 255;
    return value <= 0.04045
      ? value / 12.92
      : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
