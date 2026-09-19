import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

import { readCssSource } from "../../../styles/foundation/cssSource.test.fixture";

const CSS = readCssSource("../modules/spatial/workspace/spatial.css");
const THEME_CSS = readFileSync(
  resolve(process.cwd(), "src/styles/foundation/themes.css"),
  "utf8",
);

describe("spatial reader CSS contract", () => {
  test("inherits readable reader, status, and control roles from the Shell theme", () => {
    const enhancement = ruleBody(".spatial-enhancement");
    const primary = ruleBody(".spatial-control--primary");
    const disabled = ruleBody(".spatial-control:disabled");
    const lightReader = ruleBody(
      '.product-shell[data-theme="light"] .spatial-enhancement:not(.spatial-enhancement--full)',
    );

    expect(enhancement).toContain("--spatial-text: var(--shell-text)");
    expect(enhancement).toContain("--spatial-muted: var(--shell-muted)");
    expect(enhancement).toContain("--spatial-cyan: var(--shell-link)");
    expect(enhancement).toContain(
      "--spatial-reader-question: var(--shell-link)",
    );
    expect(enhancement).toContain(
      "--spatial-reader-response: var(--shell-pass)",
    );
    expect(primary).toContain("color: var(--shell-on-accent)");
    expect(primary).toContain("background: var(--shell-accent)");
    expect(disabled).toContain("color: var(--shell-disabled-text)");
    expect(disabled).toContain("border-color: var(--shell-disabled-border)");
    expect(disabled).toContain("background: var(--shell-disabled-bg)");
    expect(disabled).toContain("opacity: 1");
    expect(lightReader).toContain(
      "--spatial-reader-summary: var(--shell-muted)",
    );
  });

  test("keeps Related out of the ordinary conversation reader", () => {
    expect(
      ruleBody(
        ".product-shell .spatial-enhancement:not(.spatial-enhancement--full) .spatial-alternative",
      ),
    ).toContain("display: none");
    expect(
      ruleBody(".spatial-enhancement--full .spatial-alternative"),
    ).not.toContain("display: none");
  });

  test("does not restore Related in the reduced-motion reader", () => {
    const reducedMotion = mediaBody("@media (prefers-reduced-motion: reduce)");

    expect(reducedMotion).not.toContain("display: block");
    expect(reducedMotion).not.toContain(".spatial-three-canvas");
    expect(reducedMotion).not.toContain("opacity: 0.28");
  });

  test("renders retained stale semantic targets as disabled context", () => {
    expect(
      ruleBody(".spatial-alternative__item:disabled"),
    ).toContain("cursor: not-allowed");
    expect(CSS).toContain(
      '.spatial-alternative[data-projection-state="degraded"] .spatial-alternative__summary',
    );
    const disabled = ruleBody(".spatial-alternative__item:disabled");
    expect(disabled).toContain("color: var(--shell-disabled-text)");
    expect(disabled).toContain("background: var(--shell-disabled-bg)");
    expect(disabled).toContain("opacity: 1");
    // Freshness alone is not a user-facing failure. Confirmed problems use
    // the shared feedback notice; CSS must not unhide status by freshness.
    expect(CSS).not.toMatch(/\.spatial-status[^{}]*data-semantic-state/);
  });

  test("keeps accessible particle placeholders inside the semantic field", () => {
    const loading = ruleBody(".spatial-semantic-loading");
    const skeleton = ruleBody(".spatial-particle-skeleton");
    const label = ruleBody(".spatial-semantic-loading__label");

    expect(loading).toContain("position: absolute");
    expect(loading).toContain("inset: 0");
    expect(loading).toContain("display: grid");
    expect(loading).toContain("minmax(min(100%, 240px), 1fr)");
    expect(loading).toContain("overflow: hidden");
    expect(loading).toContain("pointer-events: none");
    expect(skeleton).toContain("min-width: 0");
    expect(skeleton).toContain("background: var(--shell-panel-subtle)");
    expect(label).toContain("clip-path: inset(50%)");
    expect(ruleBody(
      ".product-shell .spatial-enhancement:not(.spatial-enhancement--full) .spatial-semantic-loading",
      mediaBody("@media (max-width: 1039px)"),
    )).toContain("display: none");
    expect(ruleBody(
      ".spatial-particle-skeleton::after",
      mediaBody("@media (prefers-reduced-motion: reduce)"),
    )).toContain("animation: none");
  });

  test("keeps expected empty-conversation status out of the reader", () => {
    expect(ruleBody(".spatial-status[hidden]")).toContain(
      "display: none !important",
    );
  });

  test("stacks the transparent depth-tested GPU layer above CSS3D cards", () => {
    const fullField = ruleBody(".spatial-enhancement--full .spatial-field");
    expect(ruleBody(".spatial-three-canvas")).toContain("z-index: 2");
    expect(ruleBody(".spatial-three-canvas")).toContain("pointer-events: none");
    expect(ruleBody(".spatial-field")).toContain("pointer-events: none");
    expect(fullField).toContain("inset: 0");
    expect(fullField).toContain("pointer-events: auto");
    expect(fullField).toContain("-webkit-user-select: none");
    expect(fullField).toContain("user-select: none");
    expect(ruleBody(".spatial-inspector")).toContain("pointer-events: none");
    expect(mediaBody("@media (max-width: 900px)")).not.toContain(
      ".spatial-enhancement--full .spatial-field",
    );
    expect(ruleBody(".spatial-css3d-host")).toContain("z-index: 1");
  });

  test("gives one accessible source control readable front and rear faces", () => {
    expect(ruleBody(".spatial-card")).toContain(
      "backface-visibility: hidden",
    );
    expect(ruleBody(".spatial-source-card")).toContain(
      "backface-visibility: visible",
    );
    expect(ruleBody(".spatial-source-card__face")).toContain(
      "backface-visibility: hidden",
    );
    expect(ruleBody(".spatial-source-card__face--back")).toContain(
      "transform: rotateY(180deg)",
    );
    expect(
      ruleBody(
        '.spatial-source-card[data-spatial-face="front"] ' +
          ".spatial-source-card__face--back",
      ),
    ).toContain("display: none");
    expect(
      ruleBody(
        '.spatial-source-card[data-spatial-face="back"] ' +
          ".spatial-source-card__face--front",
      ),
    ).toContain("display: none");
    expect(ruleBody(".spatial-source-card::before")).toContain("display: none");
    expect(ruleBody(".spatial-source-card__summary")).toContain(
      "-webkit-line-clamp",
    );
    expect(ruleBody(".spatial-source-card__media:empty")).toContain(
      "display: none",
    );
    expect(ruleBody(".spatial-source-card__media")).toContain(
      "grid-template-columns: repeat(3",
    );
    expect(ruleBody(".spatial-source-card__thumbnail")).toContain(
      "object-fit: contain",
    );
    expect(ruleBody(".spatial-source-card__file")).toContain(
      "align-items: center",
    );
    expect(
      ruleBody(".spatial-enhancement--full .spatial-source-card"),
    ).toContain("padding: 0");
  });

  test("keeps source metadata above small-text AA contrast in every theme", () => {
    const windowsPalette = ruleBody(
      '.product-shell[data-theme="windows98"] .spatial-enhancement',
    );
    const sourceFaceRule = ruleBody(".spatial-source-card__face");
    const surfaceWeight = Number(
      sourceFaceRule.match(
        /var\(--spatial-card-surface\)\s+([0-9.]+)%/,
      )?.[1],
    ) / 100;
    expect(surfaceWeight).toBeGreaterThan(0);
    expect(windowsPalette).toContain(
      "--spatial-card-muted: var(--shell-muted)",
    );

    for (const theme of ["dark", "light", "windows98"] as const) {
      const themeTokens = ruleBody(`[data-theme="${theme}"]`, THEME_CSS);
      const muted = cssHexProperty(themeTokens, "--shell-muted");
      const sourceFace = mixSrgb(
        cssHexProperty(themeTokens, "--shell-panel"),
        cssHexProperty(themeTokens, "--shell-link"),
        1 - surfaceWeight,
      );

      expect(
        contrastRatio(muted, sourceFace),
        `${theme} source metadata contrast`,
      ).toBeGreaterThanOrEqual(4.5);
    }
  });

  test("gives reader semantic-card clusters bounded depth and accessible interaction", () => {
    expect(ruleBody(".spatial-reader-semantic-layer")).toContain(
      "perspective: 900px",
    );
    expect(ruleBody(".spatial-reader-semantic-layer")).toContain(
      "pointer-events: none",
    );
    expect(ruleBody(".spatial-reader-semantic-card")).toContain(
      "opacity: var(--spatial-reader-opacity)",
    );
    expect(ruleBody(".spatial-reader-semantic-card")).toContain(
      "translate3d(",
    );
    expect(ruleBody(".spatial-reader-semantic-card")).toContain(
      "scale(var(--spatial-reader-scale))",
    );
    expect(ruleBody(".spatial-reader-semantic-card")).toContain(
      "scale(var(--spatial-reader-preview-scale))",
    );
    expect(ruleBody(".spatial-reader-semantic-card")).toContain(
      "pointer-events: auto",
    );
    expect(CSS).toContain(
      '.spatial-reader-semantic-card[data-spatial-cluster-expanded="true"]',
    );
    expect(
      ruleBody(
        '.spatial-reader-semantic-card[data-spatial-previewed="true"]',
      ),
    ).toContain("--spatial-reader-preview-scale: 1.21");
    expect(
      ruleBody(
        '.spatial-reader-semantic-card[data-spatial-previewed="true"]\n  .spatial-reader-semantic-card__summary',
      ),
    ).toContain("-webkit-line-clamp: 2");
    expect(
      ruleBody(".spatial-reader-semantic-card__details"),
    ).toContain("max-height: 0");
    expect(CSS).toContain(
      '.spatial-reader-semantic-card[data-spatial-previewed="true"]\n  .spatial-reader-semantic-card__details',
    );
    expect(CSS).toContain(
      '.product-shell[data-theme="light"] .spatial-enhancement:not(.spatial-enhancement--full) .spatial-reader-semantic-card',
    );
    expect(CSS).toContain(
      '.product-shell[data-theme="windows98"] .spatial-enhancement:not(.spatial-enhancement--full) .spatial-reader-semantic-card',
    );
  });

  test("preserves complete thumbnail proportions in wall and full-spatial cards", () => {
    const media = ruleBody(
      ".spatial-reader-semantic-card__media,\n.spatial-card__media",
    );
    const thumbnail = ruleBody(
      ".spatial-reader-semantic-card__thumbnail,\n.spatial-card__thumbnail",
    );
    const fullThumbnail = ruleBody(
      ".spatial-enhancement--full .spatial-card__thumbnail",
    );
    const wallThumbnail = ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-reader-semantic-card__thumbnail',
    );

    expect(media).toContain("overflow: hidden");
    expect(thumbnail).toContain("object-fit: cover");
    expect(thumbnail).toContain("height: 38px");
    expect(fullThumbnail).toContain("width: 100%");
    expect(fullThumbnail).toContain("max-width: 100%");
    expect(fullThumbnail).toContain("height: auto");
    expect(fullThumbnail).toContain("object-fit: contain");
    expect(fullThumbnail).not.toContain("object-fit: cover");
    expect(wallThumbnail).toContain("width: 100%");
    expect(wallThumbnail).toContain("max-width: 100%");
    expect(wallThumbnail).toContain("height: auto");
    expect(wallThumbnail).toContain("object-fit: contain");
    expect(wallThumbnail).not.toContain("object-fit: cover");
  });

  test("presents a dedicated semantic grid on wide product workspaces", () => {
    const heading = ruleBody(".spatial-heading");
    const gridRoot = ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full)',
    );
    const gridToolbar = ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-toolbar',
    );
    const gridAtmosphere = ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-atmosphere',
    );
    const gridPrimary = ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-control--primary',
    );
    const gridLayer = ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-reader-semantic-layer',
    );

    expect(CSS).toContain("@media (min-width: 1040px)");
    expect(CSS).toContain(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full)',
    );
    expect(CSS).toContain(
      '.spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-reader-semantic-card',
    );
    expect(gridLayer).toContain(
      "grid-template-columns: repeat(2, minmax(0, 1fr))",
    );
    expect(gridLayer).toContain("grid-auto-rows: 4px");
    expect(gridLayer).toContain("column-gap: 24px");
    expect(gridLayer).toContain("row-gap: 16px");
    expect(gridLayer).toContain("padding: 24px");
    expect(CSS).toContain("min-height: 160px");
    // Keep feedback in its own row rather than overlaying the toolbar or grid.
    expect(gridRoot).toContain("grid-template-rows: auto auto minmax(0, 1fr)");
    expect(ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-status',
    )).toContain("grid-row: 2");
    expect(ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-field',
    )).toContain("grid-row: 3");
    expect(gridLayer).toContain("overflow-y: auto");
    expect(CSS).toContain("--spatial-reader-preview-scale: 1.04");
    expect(CSS).toContain(".spatial-reader-semantic-more:focus-visible");
    const showMore = ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-reader-semantic-more',
    );
    const showMoreHover = ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-reader-semantic-more:hover',
    );
    const showMoreFocus = ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-reader-semantic-more:focus-visible',
    );
    expect(showMore).toContain("color: var(--shell-text)");
    expect(showMore).toContain("border: 1px solid var(--shell-border)");
    expect(showMore).toContain("background: var(--shell-control-bg)");
    expect(showMoreHover).toContain("background: var(--shell-control-hover)");
    expect(showMoreFocus).toContain("outline: 3px solid var(--shell-focus)");
    expect(gridRoot).toContain("background: transparent");
    expect(gridAtmosphere).toContain("mask-image: linear-gradient(");
    expect(gridAtmosphere).toContain("transparent 100%");
    expect(gridToolbar).toContain(
      "grid-template-columns: auto minmax(0, 1fr) auto",
    );
    expect(gridToolbar).toContain("border: 0");
    expect(gridToolbar).toContain("background: transparent");
    expect(gridToolbar).toContain("box-shadow: none");
    expect(gridToolbar).toContain("backdrop-filter: none");
    expect(gridToolbar).not.toContain("border-bottom");
    expect(heading).toContain("position: absolute");
    expect(heading).toContain("clip-path: inset(50%)");
    expect(CSS).not.toContain(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-heading {',
    );
    expect(gridPrimary).toContain("grid-column: 1");
    expect(gridPrimary).toContain("justify-self: start");
    expect(CSS).not.toContain(".spatial-reader-semantic-empty");
  });

  test("keeps the detached inspector out of the ordinary reader", () => {
    expect(
      ruleBody(
        ".spatial-enhancement:not(.spatial-enhancement--full) .spatial-inspector",
      ),
    ).toContain("display: none");
  });

  test("presents the ordinary-reader perspective control as an icon only", () => {
    const control = ruleBody(
      ".product-shell .spatial-enhancement:not(.spatial-enhancement--full) .spatial-control",
    );
    const icon = ruleBody(
      ".product-shell .spatial-enhancement:not(.spatial-enhancement--full) .spatial-control--primary::before",
    );

    expect(control).toContain("width: 36px");
    expect(control).toContain("font-size: 0");
    expect(icon).toContain('content: "\\25C8"');
  });

  test("disables the attached preview transition for reduced motion", () => {
    const reducedMotion = mediaBody("@media (prefers-reduced-motion: reduce)");

    expect(reducedMotion).toContain(
      ".spatial-reader-semantic-card__details",
    );
    expect(reducedMotion).toContain("transition-duration: 0.001ms");
  });
});

describe("CSS contract rule selection", () => {
  test("matches grouped selectors without borrowing descendant declarations", () => {
    const css = ".parent .target { display: block; } /* grouped hidden controls */\n" +
      ".target,\n.sibling { display: none; }";
    expect(ruleBody(".target", css)).toContain("display: none");
    expect(() => ruleBody(".missing", css)).toThrow("Missing CSS selector");
  });

  test("collects repeated media blocks and excludes intervening base rules", () => {
    const css = "@media (prefers-reduced-motion: reduce) { .loader { animation: none; } }\n" +
      ".canvas { display: block; }\n" +
      "@media (max-width: 900px) { .card { width: 100%; } }\n" +
      "@media (prefers-reduced-motion: reduce) { .card { transition: none; } }";
    const reduced = mediaBody("@media (prefers-reduced-motion: reduce)", css);
    expect(ruleBody(".loader", reduced)).toContain("animation: none");
    expect(ruleBody(".card", reduced)).toContain("transition: none");
    expect(reduced).not.toContain(".canvas");
    expect(reduced).not.toContain("width: 100%");
  });
});

function normalizeSelector(selector: string): string {
  return selector.trim().replace(/\s+/g, " ");
}

function ruleBody(selector: string, css = CSS): string {
  const requested = selector.split(",").map(normalizeSelector);
  const source = css.replace(/\/\*[\s\S]*?\*\//g, "");
  for (const match of source.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const selectors = match[1]!.split(",").map(normalizeSelector);
    if (requested.every((value) => selectors.includes(value))) return match[2]!;
  }
  throw new Error(`Missing CSS selector: ${selector}`);
}

function mediaBody(query: string, css = CSS): string {
  const bodies: string[] = [];
  for (const match of css.matchAll(/@media\s+[^{}]+\{/g)) {
    if (normalizeSelector(match[0].slice(0, -1)) !== normalizeSelector(query)) continue;
    const openBrace = match.index + match[0].length - 1;
    let depth = 1;
    let index = openBrace + 1;
    for (; index < css.length && depth > 0; index += 1) {
      if (css[index] === "{") depth += 1;
      if (css[index] === "}") depth -= 1;
    }
    if (depth !== 0) throw new Error(`Unterminated CSS media query: ${query}`);
    bodies.push(css.slice(openBrace + 1, index - 1));
  }
  if (bodies.length === 0) throw new Error(`Missing CSS media query: ${query}`);
  return bodies.join("\n");
}

function cssHexProperty(body: string, name: string): string {
  const value = body.match(
    new RegExp(`${name}:\\s*(#[0-9a-f]{6})`, "i"),
  )?.[1];
  if (value === undefined) throw new Error(`Missing hex CSS property: ${name}`);
  return value;
}

function mixSrgb(
  background: string,
  foreground: string,
  foregroundWeight: number,
): string {
  const a = hexRgb(background);
  const b = hexRgb(foreground);
  return `#${a.map((channel, index) =>
    Math.round(channel * (1 - foregroundWeight) + b[index]! * foregroundWeight)
      .toString(16)
      .padStart(2, "0")
  ).join("")}`;
}

function contrastRatio(foreground: string, background: string): number {
  const a = luminance(hexRgb(foreground));
  const b = luminance(hexRgb(background));
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

function hexRgb(value: string): [number, number, number] {
  const channels = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(value);
  if (channels === null) {
    throw new Error(`Expected a six-digit hex color: ${value}`);
  }
  return [
    Number.parseInt(channels[1]!, 16),
    Number.parseInt(channels[2]!, 16),
    Number.parseInt(channels[3]!, 16),
  ];
}

function luminance(rgb: readonly [number, number, number]): number {
  const channels = rgb.map((channel) => {
    const value = channel / 255;
    return value <= 0.04045
      ? value / 12.92
      : ((value + 0.055) / 1.055) ** 2.4;
  });
  return channels[0]! * 0.2126 +
    channels[1]! * 0.7152 +
    channels[2]! * 0.0722;
}
