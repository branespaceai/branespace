import { readFileSync, readdirSync } from "node:fs";
import { relative, resolve } from "node:path";

import { describe, expect, test } from "vitest";

const TOKENS = css("foundation/tokens.css");
const PRODUCT_SHELL = css("chrome/product-shell.css");
const PRODUCT_SURFACE = css("chrome/product-surface.css");
const THEMES = css("foundation/themes.css");
const SYSTEM_CORE = css("system/system-core.css");
const ONBOARDING = css("setup/onboarding.css");
const UI_PRIMITIVES = css("foundation/ui-primitives.css");
const WORKSPACE = css("workspace/workspace.css");
const AGENTIC = readFileSync(
  resolve(process.cwd(), "src/modules/agentic/workspace/agentic.css"),
  "utf8",
);
const CSS_SOURCES = cssSources(resolve(process.cwd(), "src"));
const THEME_VALUE_FILES = new Set([
  "src/styles/foundation/tokens.css",
  "src/styles/foundation/themes.css",
]);
const LITERAL_FOREGROUND_ALLOWLIST = new Set([
  foregroundKey(
    "src/styles/system/system-core.css",
    ".system-chart__track",
    "fill",
  ),
  ...[
    "--system-plugin-kind-default",
    "--system-plugin-kind-provider",
    "--system-plugin-kind-core",
    "--system-plugin-kind-system",
  ].map((property) =>
    foregroundKey("src/styles/system/system-core.css", ".system-surface", property),
  ),
]);
const FOREGROUND_PROPERTIES = new Set([
  "caret-color",
  "color",
  "fill",
  "stroke",
  "text-decoration-color",
]);
const FOREGROUND_ROLE =
  /(?:^|-)(?:accent|amber|assistant|cyan|danger|emphasis|fail|green|kind|link|muted|neutral|on-accent|pass|question|red|response|summary|text|title|user|warn)(?:-|$)/i;
const LITERAL_COLOR =
  /(?:#[0-9a-f]{3,8}\b|(?:color|device-cmyk|light-dark|rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(|\b(?:black|white)\b)|^\s*(?!(?:auto|currentcolor|inherit|initial|none|revert(?:-layer)?|transparent|unset)(?:\s*!important)?\s*$)[a-z][a-z0-9-]*(?:\s*!important)?\s*$/i;

describe("Shell semantic theme contract", () => {
  test("defines complete foreground and surface pairs for every product theme", () => {
    const root = ruleBody(TOKENS, ":root");
    const dark = ruleBody(THEMES, '[data-theme="dark"]');
    const light = ruleBody(THEMES, '[data-theme="light"]');
    const windows98 = ruleBody(THEMES, '[data-theme="windows98"]');

    for (const block of [root, dark, light, windows98]) {
      for (const token of [
        "--shell-bg",
        "--shell-panel",
        "--shell-panel-subtle",
        "--shell-text",
        "--shell-muted",
        "--shell-border",
        "--shell-accent",
        "--shell-on-accent",
        "--shell-control-bg",
        "--shell-control-hover",
        "--shell-input-bg",
        "--shell-disabled-bg",
        "--shell-disabled-text",
        "--shell-disabled-border",
        "--shell-link",
        "--shell-pass",
        "--shell-pass-bg",
        "--shell-warn",
        "--shell-warn-bg",
        "--shell-fail",
        "--shell-fail-bg",
        "--shell-danger",
        "--shell-on-danger",
        "--shell-focus",
        "--shell-tooltip-text",
        "--shell-tooltip-bg",
        "--shell-menu-text",
        "--shell-menu-bg",
        "--shell-code-text",
        "--shell-code-bg",
      ]) {
        expect(property(block, token), `missing ${token}`).toBeTruthy();
      }
    }

    for (const block of [root, dark, light]) {
      expect(
        pairContrast(block, "--shell-text", "--shell-bg"),
      ).toBeGreaterThanOrEqual(4.5);
      expect(
        pairContrast(block, "--shell-muted", "--shell-bg"),
      ).toBeGreaterThanOrEqual(4.5);
      expect(
        pairContrast(block, "--shell-link", "--shell-bg"),
      ).toBeGreaterThanOrEqual(4.5);
    }

    for (const block of [root, dark, light, windows98]) {
      expect(
        pairContrast(block, "--shell-text", "--shell-panel"),
      ).toBeGreaterThanOrEqual(4.5);
      expect(
        pairContrast(block, "--shell-muted", "--shell-panel"),
      ).toBeGreaterThanOrEqual(4.5);
      for (const surface of ["--shell-panel", "--shell-panel-subtle"]) {
        expect(
          pairContrast(block, "--shell-link", surface),
        ).toBeGreaterThanOrEqual(4.5);
      }
      for (const [foreground, background] of [
        ["--shell-pass", "--shell-pass-bg"],
        ["--shell-warn", "--shell-warn-bg"],
        ["--shell-fail", "--shell-fail-bg"],
      ] as const) {
        expect(
          pairContrast(block, foreground, "--shell-panel"),
        ).toBeGreaterThanOrEqual(4.5);
        expect(
          pairContrastOver(block, foreground, background, "--shell-panel"),
        ).toBeGreaterThanOrEqual(4.5);
      }
      expect(
        pairContrast(block, "--shell-on-accent", "--shell-accent"),
      ).toBeGreaterThanOrEqual(4.5);
      expect(
        pairContrast(block, "--shell-disabled-text", "--shell-disabled-bg"),
      ).toBeGreaterThanOrEqual(4.5);
      expect(
        pairContrast(block, "--shell-on-danger", "--shell-danger"),
      ).toBeGreaterThanOrEqual(4.5);
      expect(
        pairContrast(block, "--shell-tooltip-text", "--shell-tooltip-bg"),
      ).toBeGreaterThanOrEqual(4.5);
      expect(
        pairContrast(block, "--shell-menu-text", "--shell-menu-bg"),
      ).toBeGreaterThanOrEqual(4.5);
      expect(
        pairContrast(block, "--shell-code-text", "--shell-code-bg"),
      ).toBeGreaterThanOrEqual(4.5);
    }
  });

  test("keeps theme values centralized and literal foregrounds out of component styles", () => {
    expect(ruleBody(PRODUCT_SHELL, ".product-shell")).not.toMatch(
      /--shell-bg\s*:/,
    );

    expect(literalForegroundViolations(CSS_SOURCES)).toEqual([]);
  });

  test("rejects nested module foreground literals without broad allowlist escapes", () => {
    expect(
      literalForegroundViolations([
        {
          path: "src/modules/example/example.css",
          source: `
            .example {
              --example-muted: rgba(10, 20, 30, 0.7);
              color: var(--example-text, #ffffff);
              stroke: red;
              background: #000000;
            }
          `,
        },
      ]),
    ).toHaveLength(3);

    expect(
      literalForegroundViolations([
        {
          path: "src/styles/system/system-core.css",
          source: `
            .system-chart__track { fill: rgba(255, 255, 255, 0.06); }
            .system-chart__value { fill: rgba(255, 255, 255, 0.06); }
          `,
        },
      ]),
    ).toEqual([
      "src/styles/system/system-core.css:3 .system-chart__value { fill: rgba(255, 255, 255, 0.06); }",
    ]);
  });

  test("defines every custom property used without an explicit fallback", () => {
    const definitions = new Set<string>();
    for (const { source } of CSS_SOURCES) {
      const uncommented = stripCssComments(source);
      for (const match of uncommented.matchAll(
        /(?:^|[;{])\s*(--[a-zA-Z0-9_-]+)\s*:/g,
      )) {
        definitions.add(match[1] ?? "");
      }
    }

    const unresolved: string[] = [];
    for (const { path, source } of CSS_SOURCES) {
      const uncommented = stripCssComments(source);
      for (const match of uncommented.matchAll(
        /var\(\s*(--[a-zA-Z0-9_-]+)\s*([,)])/g,
      )) {
        const name = match[1] ?? "";
        const delimiter = match[2];
        if (delimiter === "," || definitions.has(name)) continue;
        const line = uncommented.slice(0, match.index).split("\n").length;
        unresolved.push(`${path}:${line} ${name}`);
      }
    }

    expect(unresolved).toEqual([]);
  });

  test("keeps primary and disabled actions legible in inherited product surfaces", () => {
    const systemAction = ruleBody(SYSTEM_CORE, ".system-action");
    const primary = ruleBody(
      PRODUCT_SURFACE,
      ".product-shell .shell-button--primary",
    );
    const productDisabled = ruleBody(
      PRODUCT_SURFACE,
      '.product-shell :is(.shell-button, .system-action):disabled:not([aria-busy="true"])',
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
      expect(block).toContain("var(--shell-link)");
    }
    expect(lightAgentic).toContain("var(--shell-pass)");
    expect(lightAgentic).toContain("var(--shell-warn)");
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

type CssSource = {
  readonly path: string;
  readonly source: string;
};

type CssDeclaration = {
  readonly selector: string;
  readonly property: string;
  readonly value: string;
  readonly line: number;
};

function literalForegroundViolations(
  sources: readonly CssSource[],
): readonly string[] {
  const violations: string[] = [];
  for (const { path, source } of sources) {
    if (THEME_VALUE_FILES.has(path)) continue;
    for (const declaration of cssDeclarations(source)) {
      const isForegroundProperty = FOREGROUND_PROPERTIES.has(
        declaration.property,
      );
      const isForegroundRole =
        declaration.property.startsWith("--") &&
        FOREGROUND_ROLE.test(declaration.property);
      if (
        (!isForegroundProperty && !isForegroundRole) ||
        !LITERAL_COLOR.test(declaration.value)
      ) {
        continue;
      }
      const key = foregroundKey(
        path,
        declaration.selector,
        declaration.property,
      );
      if (LITERAL_FOREGROUND_ALLOWLIST.has(key)) continue;
      violations.push(
        `${path}:${declaration.line} ${declaration.selector} { ${declaration.property}: ${declaration.value}; }`,
      );
    }
  }
  return violations;
}

function cssDeclarations(source: string): readonly CssDeclaration[] {
  const uncommented = stripCssComments(source);
  const declarations: CssDeclaration[] = [];
  const blocks: string[] = [];
  let segmentStart = 0;
  let quote = "";
  let parenthesisDepth = 0;

  const recordDeclaration = (end: number): void => {
    if (blocks.length === 0) return;
    const raw = uncommented.slice(segmentStart, end).trim();
    const colon = raw.indexOf(":");
    if (colon <= 0) return;
    const property = raw.slice(0, colon).trim().toLowerCase();
    const value = raw.slice(colon + 1).trim();
    if (!property || !value) return;
    const selector = [...blocks]
      .reverse()
      .find((block) => !block.startsWith("@"));
    if (!selector) return;
    const declarationOffset = uncommented.indexOf(raw, segmentStart);
    declarations.push({
      selector: normalizeSelector(selector),
      property,
      value,
      line:
        uncommented.slice(0, Math.max(declarationOffset, segmentStart)).split(
          "\n",
        ).length,
    });
  };

  for (let index = 0; index < uncommented.length; index += 1) {
    const character = uncommented[index] ?? "";
    if (quote) {
      if (character === "\\") {
        index += 1;
      } else if (character === quote) {
        quote = "";
      }
      continue;
    }
    if (character === '"' || character === "'") {
      quote = character;
      continue;
    }
    if (character === "(") {
      parenthesisDepth += 1;
      continue;
    }
    if (character === ")") {
      parenthesisDepth = Math.max(0, parenthesisDepth - 1);
      continue;
    }
    if (parenthesisDepth > 0) continue;
    if (character === "{") {
      blocks.push(uncommented.slice(segmentStart, index).trim());
      segmentStart = index + 1;
    } else if (character === ";") {
      recordDeclaration(index);
      segmentStart = index + 1;
    } else if (character === "}") {
      recordDeclaration(index);
      blocks.pop();
      segmentStart = index + 1;
    }
  }
  return declarations;
}

function foregroundKey(
  path: string,
  selector: string,
  property: string,
): string {
  return [path, normalizeSelector(selector), property.toLowerCase()].join("|");
}

function normalizeSelector(selector: string): string {
  return selector.replace(/\s+/g, " ").trim();
}

function cssSources(directory: string): readonly CssSource[] {
  const sources: CssSource[] = [];
  for (const entry of readdirSync(directory, { withFileTypes: true }).sort(
    (left, right) => left.name.localeCompare(right.name),
  )) {
    const path = resolve(directory, entry.name);
    if (entry.isDirectory()) {
      sources.push(...cssSources(path));
    } else if (entry.isFile() && entry.name.endsWith(".css")) {
      sources.push({
        path: relative(process.cwd(), path),
        source: readFileSync(path, "utf8"),
      });
    }
  }
  return sources;
}

function stripCssComments(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, (comment) =>
    comment.replace(/[^\n]/g, " "),
  );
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
  const match = block.match(
    new RegExp(`${escapeRegExp(name)}\\s*:\\s*([^;]+);`),
  );
  return match?.[1]?.trim() ?? "";
}

function pairContrast(
  block: string,
  foreground: string,
  background: string,
): number {
  return contrastRatio(property(block, foreground), property(block, background));
}

function pairContrastOver(
  block: string,
  foreground: string,
  background: string,
  backdrop: string,
): number {
  const backdropColor = cssColor(property(block, backdrop));
  const backgroundColor = composite(
    cssColor(property(block, background)),
    backdropColor,
  );
  const foregroundColor = composite(
    cssColor(property(block, foreground)),
    backgroundColor,
  );
  return contrastRgb(foregroundColor, backgroundColor);
}

function contrastRatio(foreground: string, background: string): number {
  return contrastRgb(hexRgb(foreground), hexRgb(background));
}

function contrastRgb(
  foreground: readonly [number, number, number],
  background: readonly [number, number, number],
): number {
  const a = luminance(foreground);
  const b = luminance(background);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

function cssColor(value: string): readonly [number, number, number, number] {
  const hex = /^#([0-9a-f]{6})$/i.exec(value);
  if (hex) {
    const [red, green, blue] = hexRgb(value);
    return [red, green, blue, 1];
  }
  const rgba =
    /^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)$/i.exec(
      value,
    );
  if (!rgba) {
    throw new Error(`Expected a hex or RGB color, received: ${value}`);
  }
  return [
    Number(rgba[1]),
    Number(rgba[2]),
    Number(rgba[3]),
    rgba[4] === undefined ? 1 : Number(rgba[4]),
  ];
}

function composite(
  foreground: readonly [number, number, number, number],
  background:
    | readonly [number, number, number]
    | readonly [number, number, number, number],
): readonly [number, number, number] {
  const backgroundAlpha = background[3] ?? 1;
  const alpha = foreground[3] + backgroundAlpha * (1 - foreground[3]);
  if (alpha === 0) return [0, 0, 0];
  const channel = (index: 0 | 1 | 2): number =>
    (foreground[index] * foreground[3] +
      background[index] * backgroundAlpha * (1 - foreground[3])) /
    alpha;
  return [channel(0), channel(1), channel(2)];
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
