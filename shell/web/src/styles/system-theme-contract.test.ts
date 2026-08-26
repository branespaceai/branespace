import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const CORE = css("system-core.css");
const PLUGINS = css("system-plugins.css");
const PROFILES = css("system-profiles.css");
const THEMES = css("themes.css");
const UI_PRIMITIVES = css("ui-primitives.css");

describe("System settings semantic theme contract", () => {
  test("keeps the shared portaled tooltip readable above every theme", () => {
    const tooltip = ruleBody(UI_PRIMITIVES, ".ui-tooltip");
    const lightTooltip = ruleBody(
      UI_PRIMITIVES,
      '.ui-tooltip[data-theme="light"]',
    );

    expect(tooltip).toContain("position: fixed");
    expect(Number(property(tooltip, "z-index"))).toBeGreaterThanOrEqual(10_000);
    expect(tooltip).toContain("color: #edf7fa");
    expect(tooltip).toContain("background: rgba(26, 37, 43, 0.98)");
    expect(lightTooltip).toContain("color: #f6fbfc");
    expect(lightTooltip).toContain("background: rgba(34, 43, 48, 0.96)");
    expect(contrastRatio("#edf7fa", "#1a252b")).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio("#f6fbfc", "#222b30")).toBeGreaterThanOrEqual(4.5);
  });

  test("gives every light-theme plugin kind a visible semantic foreground", () => {
    const light = ruleBody(
      THEMES,
      '.product-shell[data-theme="light"] .system-surface',
    );

    for (const token of [
      "--system-plugin-kind-default",
      "--system-plugin-kind-provider",
      "--system-plugin-kind-core",
      "--system-plugin-kind-system",
    ]) {
      expect(contrastRatio(property(light, token), "#ffffff")).toBeGreaterThanOrEqual(
        3,
      );
    }

    expect(ruleBody(PLUGINS, ".plugin-icon")).toContain(
      "color: var(--system-plugin-kind-default)",
    );
    expect(ruleBody(PLUGINS, '.plugin-icon[data-kind="provider"]')).toContain(
      "color: var(--system-plugin-kind-provider)",
    );
    expect(ruleBody(PLUGINS, '.plugin-icon[data-kind="core"]')).toContain(
      "color: var(--system-plugin-kind-core)",
    );
    expect(ruleBody(PLUGINS, '.plugin-icon[data-kind="system"]')).toContain(
      "color: var(--system-plugin-kind-system)",
    );
  });

  test("uses Shell status pairs for System success, warning, failure, and danger states", () => {
    expect(ruleBody(CORE, ".system-note--attention")).toContain("var(--shell-warn)");
    expect(ruleBody(CORE, ".system-note--attention")).toContain("var(--shell-warn-bg)");
    expect(ruleBody(CORE, ".system-error")).toContain("var(--shell-fail)");
    expect(ruleBody(CORE, ".system-error")).toContain("var(--shell-fail-bg)");
    expect(ruleBody(CORE, ".system-success")).toContain("var(--shell-pass)");
    expect(ruleBody(CORE, ".system-success")).toContain("var(--shell-pass-bg)");
    expect(ruleBody(PLUGINS, ".plugin-blockers li")).toContain("var(--shell-warn)");
    expect(ruleBody(PLUGINS, ".plugin-confirmation")).toContain("var(--shell-warn-bg)");
    expect(
      ruleBody(PROFILES, '.profile-status[data-availability="unavailable"]'),
    ).toContain("var(--shell-fail)");
    expect(
      ruleBody(PROFILES, ".system-action--danger:hover:not(:disabled)"),
    ).toContain("var(--shell-fail-bg)");

    expect(`${CORE}\n${PLUGINS}\n${PROFILES}`).not.toMatch(
      /#(?:e8cfaa|ffc5c0|b9f1d3)\b/i,
    );
  });

  test("renders disabled System icon actions with the semantic disabled pair", () => {
    const disabled = ruleBody(CORE, ".system-icon-action:disabled");
    expect(disabled).toContain("color: var(--shell-disabled-text)");
    expect(disabled).toContain("border-color: var(--shell-disabled-border)");
    expect(disabled).toContain("background: var(--shell-disabled-bg)");
    expect(disabled).toContain("opacity: 1");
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
