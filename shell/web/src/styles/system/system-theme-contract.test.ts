import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const CORE = css("system/system-core.css");
const PLUGINS = css("system/system-plugins.css");
const PROFILES = css("system/system-profiles.css");
const DATA_AUTHORITIES = css("system/system-domain-authorities.css");
const PRODUCT_SHELL = css("chrome/product-shell.css");
const THEMES = css("foundation/themes.css");
const UI_PRIMITIVES = css("foundation/ui-primitives.css");
const VITE_CONFIG = source("vite.config.ts");
const PRODUCTION_SERVER = source("serving/server.mjs");

describe("System settings semantic theme contract", () => {
  test("keeps bundled fonts compatible with the strict production Shell CSP", () => {
    expect(VITE_CONFIG).toMatch(/build:\s*\{[\s\S]*assetsInlineLimit:\s*0/);
    expect(PRODUCTION_SERVER).toContain("font-src 'self'");
    expect(PRODUCTION_SERVER).not.toContain("font-src 'self' data:");
  });

  test("keeps the shared portaled tooltip readable above every theme", () => {
    const tooltip = ruleBody(UI_PRIMITIVES, ".ui-tooltip");
    const dark = ruleBody(THEMES, '[data-theme="dark"]');
    const light = ruleBody(THEMES, '[data-theme="light"]');
    const windows98 = ruleBody(THEMES, '[data-theme="windows98"]');

    expect(tooltip).toContain("position: fixed");
    expect(Number(property(tooltip, "z-index"))).toBeGreaterThanOrEqual(10_000);
    expect(tooltip).toContain("color: var(--shell-tooltip-text)");
    expect(tooltip).toContain("background: var(--shell-tooltip-bg)");
    for (const block of [dark, light, windows98]) {
      expect(
        contrastRatio(
          property(block, "--shell-tooltip-text"),
          property(block, "--shell-tooltip-bg"),
        ),
      ).toBeGreaterThanOrEqual(4.5);
    }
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
    const danger = ruleBody(CORE, ".system-action--danger");
    expect(danger).toContain("color: var(--shell-on-danger)");
    expect(danger).toContain("background: var(--shell-danger)");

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

  test("keeps quiet inventory actions readable in the light theme", () => {
    const quiet = ruleBody(CORE, ".system-action--quiet");
    expect(quiet).toContain("color: var(--system-text");
    expect(THEMES).toContain(
      '.system-action:not(.system-action--danger):not(.system-action--quiet)',
    );
    expect(THEMES).toContain(
      '.system-action--quiet:not(.system-action--danger)',
    );
    expect(THEMES).not.toContain(
      '.system-action:not(.system-action--danger) {\n  color: var(--system-on-accent',
    );
  });

  test("styles nested System disclosure controls with semantic theme tokens", () => {
    expect(PRODUCT_SHELL).toMatch(
      /\.system-menu__submenu-options > button,\n\.system-menu__submenu-options > \.system-menu__link \{[^}]*color: var\(--shell-menu-text\)/,
    );
    expect(
      ruleBody(
        PRODUCT_SHELL,
        ".system-menu__submenu-options > button:hover:not(:disabled),\n.system-menu__submenu-options > .system-menu__link:hover",
      ),
    ).toContain("background: var(--shell-menu-hover-bg)");
    expect(ruleBody(PRODUCT_SHELL, ".system-menu__about-copy")).toContain(
      "color: var(--shell-menu-muted)",
    );
  });

  test("uses one semantic inventory surface for System tables", () => {
    const scroll = ruleBody(CORE, ".system-inventory__scroll");
    const table = ruleBody(CORE, ".system-inventory__table");
    expect(scroll).toContain("border: 1px solid var(--system-border)");
    expect(scroll).toContain("background: var(--system-panel)");
    expect(table).toContain("color: var(--system-text)");
  });

  test("keeps shared agenda controls and focused details on semantic theme tokens", () => {
    const summary = ruleBody(CORE, ".system-agenda__summary");
    const icon = ruleBody(CORE, ".system-agenda__icon-action");
    const dialogLayer = ruleBody(CORE, ".system-agenda-dialog-layer");
    const openDialogLayer = ruleBody(
      CORE,
      ".system-agenda-dialog-layer[open]",
    );
    const dialog = ruleBody(CORE, ".system-agenda-dialog");

    expect(summary).toContain("border: 1px solid var(--system-border)");
    expect(summary).toContain("color: var(--system-text)");
    expect(icon).toContain("color: var(--system-muted)");
    expect(dialogLayer).not.toContain("display: grid");
    expect(openDialogLayer).toContain("display: grid");
    expect(openDialogLayer).toContain("place-items: center");
    expect(dialog).toContain("color: var(--system-text)");
    expect(dialog).toContain("background: var(--system-bg)");
  });

  test("uses semantic status pairs for data-authority consent and blockers", () => {
    const disclosures = ruleBody(
      DATA_AUTHORITIES,
      ".domain-authority-disclosures li",
    );
    const blockers = ruleBody(DATA_AUTHORITIES, ".domain-authority-blockers");
    const current = ruleBody(
      DATA_AUTHORITIES,
      ".domain-authority-card__current,\n.domain-authority-mode__selected",
    );

    expect(disclosures).toContain("var(--shell-warn-bg)");
    expect(disclosures).toContain("var(--system-amber)");
    expect(blockers).toContain("color: var(--system-amber)");
    expect(blockers).toContain("background: var(--shell-warn-bg)");
    expect(current).toContain("color: var(--system-green)");
    expect(current).toContain("background: var(--shell-pass-bg)");
  });
});

function css(name: string): string {
  return readFileSync(resolve(process.cwd(), `src/styles/${name}`), "utf8");
}

function source(name: string): string {
  return readFileSync(resolve(process.cwd(), name), "utf8");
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
