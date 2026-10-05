
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, test } from "vitest";

import { readCssSource } from "../../../styles/foundation/cssSource.test.fixture";

const CSS = readCssSource("../modules/spatial/styles/spatial.css");


describe("spatial reader CSS contract", () => {
  test("keeps the reversible feedback control available in the reader toolbar", () => {
    expect(CSS).toContain(":not(.domain-record-create-menu):not(.spatial-feedback-hidden)");
    expect(ruleBody(".spatial-feedback-hidden[hidden]")).toContain("display: none !important");
    expect(ruleBody('.product-shell .spatial-enhancement:not(.spatial-enhancement--full) .spatial-feedback-hidden'))
      .toContain("min-height: 36px");
  });
  test("resolves the spatial renderer's palette through UIKit roles", () => {
 const palette = ruleBody(".spatial-enhancement");
 expect(palette).toContain("--spatial-text: var(--br-text)");
 expect(palette).toContain("--spatial-reader-response: var(--br-success)");
 expect(palette).toContain("--spatial-card-muted: var(--br-text-muted)");
});

  test("keeps Related out of the ordinary conversation reader", () => {
    expect(CSS).toContain('.spatial-enhancement:not(.spatial-enhancement--full)[data-reader-ready="false"] .spatial-alternative');
    expect(CSS).not.toContain('.spatial-enhancement[data-reader-ready="false"] .spatial-alternative');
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

  test("keeps pending source coverage reachable in the narrow reader without duplicating cards", () => {
    const narrow = mediaBody("@media (max-width: 1039px)");
    expect(ruleBody('.product-shell .spatial-enhancement[data-source-pending="true"]:not(.spatial-enhancement--full) .spatial-alternative', narrow))
      .toContain("display: block");
    expect(ruleBody(".product-shell .spatial-enhancement:not(.spatial-enhancement--full) .spatial-alternative__list", narrow))
      .toContain("display: none");
  });

  test("keeps pending coverage reachable with no current targets, regardless of earlier particles", () => {
    expect(ruleBody('.product-shell .spatial-enhancement[data-source-pending="true"][data-related-empty="true"]:not(.spatial-enhancement--full) .spatial-alternative'))
      .toContain("display: block !important");
  });

  test("gives the opened pending disclosure a readable theme surface", () => {
    const surface = ruleBody('.spatial-enhancement[data-source-pending="true"] .spatial-alternative[open]');
    expect(surface).toContain("background: var(--br-surface)");
    expect(surface).toContain("color: var(--br-text)");
    expect(surface).toContain("box-sizing: border-box");
    expect(ruleBody(".spatial-alternative__list[hidden]")).toContain("display: none !important");
  });

  test("retains the degraded semantic projection marker", () => {
    expect(CSS).toContain('.spatial-alternative[data-projection-state="degraded"] .spatial-alternative__summary');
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
    expect(skeleton).toContain("background: var(--br-inset)");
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
    expect(ruleBody(".spatial-inspector")).toContain("pointer-events: auto");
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
    // Text scales with the reader's size setting; the fixed card never spills.
    expect(ruleBody(".spatial-source-card__face")).toContain("overflow: hidden");
    expect(ruleBody(".spatial-source-card__face")).toContain("mask-image");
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
    expect(wallThumbnail).toContain("height: clamp(120px, 11vw, 180px)");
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
    const rail = ruleBody('.product-shell .spatial-enhancement:not(.spatial-enhancement--full) .spatial-toolbar');
    const gridAtmosphere = ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-atmosphere',
    );
    const gridPrimary = ruleBody(
      '.product-shell .spatial-enhancement:not(.spatial-enhancement--full) .spatial-control--primary',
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
    expect(gridLayer).toContain("column-gap: 12px");
    expect(gridLayer).toContain("row-gap: 8px");
    expect(gridLayer).toContain("padding: 12px");
    expect(CSS).toContain("min-height: 80px");
    // The fixed rail and card field occupy separate columns, with status above the cards.
    expect(gridRoot).toContain("grid-template-columns: 52px minmax(0, 1fr)");
    expect(gridRoot).toContain("grid-template-rows: auto minmax(0, 1fr)");
    expect(ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-status',
    )).toContain("grid-row: 1");
    expect(ruleBody(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-field',
    )).toContain("grid-row: 2");
    expect(gridLayer).toContain("overflow-y: auto");
    expect(CSS).toContain("--spatial-reader-preview-scale: 1;");

    expect(gridRoot).toContain("background: transparent");
    expect(gridAtmosphere).toContain("mask-image: linear-gradient(");
    expect(gridAtmosphere).toContain("transparent 100%");
    expect(rail).toContain("flex-direction: column");
    expect(rail).toContain("left: 0");
    expect(rail).toContain("width: 52px");
    expect(gridToolbar).toContain("grid-column: 1");
    expect(gridToolbar).toContain("grid-row: 1 / -1");
    expect(rail).toContain("border: 0");
    expect(rail).toContain("background: transparent");
    expect(rail).toContain("box-shadow: none");
    expect(rail).not.toContain("backdrop-filter:");
    expect(rail).not.toContain("border-bottom");
    expect(heading).toContain("position: absolute");
    expect(heading).toContain("clip-path: inset(50%)");
    expect(CSS).not.toContain(
      '.product-shell .spatial-enhancement[data-reader-layout="grid"]:not(.spatial-enhancement--full) .spatial-heading {',
    );
    expect(gridPrimary).toContain("width: 36px");
    expect(gridPrimary).toContain("height: 36px");
    expect(CSS).not.toContain(".spatial-reader-semantic-empty");
  });

  test("keeps the detached inspector out of the ordinary reader", () => {
    expect(
      ruleBody(
        ".spatial-enhancement:not(.spatial-enhancement--full) .spatial-inspector",
      ),
    ).toContain("display: none");
  });

  test("keeps the reader perspective label visible and unconstrained", () => {
    const control = ruleBody(".product-shell .spatial-enhancement:not(.spatial-enhancement--full) .spatial-control");
    expect(control).toContain("width: auto");
    expect(control).not.toContain("font-size: 0");
  });

  test("disables the attached preview transition for reduced motion", () => {
    const reducedMotion = mediaBody("@media (prefers-reduced-motion: reduce)");

    expect(reducedMotion).toContain(
      ".spatial-reader-semantic-card__details",
    );
    expect(reducedMotion).toContain("transition-duration: 0.001ms");
  });
});

describe("spatial scene CSS contract", () => {
  test("self-hosts the instrument face with its licence beside it", () => {
    const fonts = readFileSync(resolve(__dirname, "spatial-fonts.css"), "utf8");
    expect(fonts).toContain('font-family: "B612"');
    expect(fonts).toContain("font-display: swap");
    expect(fonts).toContain('url("/B612-Regular.ttf")');
    expect(fonts).toContain('url("/B612-Bold.ttf")');
    expect(readFileSync(resolve(__dirname, "spatial.css"), "utf8")).toContain('@import "./spatial-fonts.css";');
    for (const file of ["B612-Regular.ttf", "B612-Bold.ttf", "B612-OFL.txt"]) {
      expect(existsSync(resolve(__dirname, "../../../../public", file))).toBe(true);
    }
  });

  test("lights the full scene from one hologram token with a theme fallback", () => {
    const palette = ruleBody(".spatial-enhancement");
    expect(palette).toContain(
      "--spatial-hologram: var(--br-spatial-hologram, var(--br-accent))",
    );
    // Role tints belong to the skin too, in the hologram's family.
    expect(palette).toContain("--spatial-card-user: var(--br-spatial-user, var(--br-accent))");
    expect(palette).toContain(
      "--spatial-card-assistant: var(--br-spatial-assistant, var(--br-success))",
    );
    expect(ruleBody(".spatial-enhancement--full")).toContain(
      "var(--spatial-scene-background)",
    );
  });

  test("keeps the atmosphere decorative, static and behind the scene", () => {
    const atmosphere = ruleBody(".spatial-enhancement--full .spatial-atmosphere");
    expect(atmosphere).toContain("radial-gradient(");
    expect(atmosphere).toContain("var(--spatial-scene-background)");
    expect(atmosphere).not.toContain("animation");
    expect(
      ruleBody(".spatial-enhancement--full .spatial-atmosphere::after"),
    ).toContain("pointer-events: none");
    expect(ruleBody(".spatial-atmosphere")).toContain("z-index: -1");
  });

  test("styles full-spatial cards without owning their CSS3D geometry", () => {
    const card = ruleBody(".spatial-enhancement--full .spatial-card");
    expect(card).toContain("var(--spatial-hologram)");
    expect(card).not.toContain("transform:");
    expect(card).not.toContain("width:");
    expect(card).not.toContain("min-height:");
    expect(
      ruleBody(".spatial-enhancement--full .spatial-card::after"),
    ).toContain("pointer-events: none");
    expect(
      ruleBody(".spatial-enhancement--full .spatial-source-card__face"),
    ).toContain("var(--spatial-hologram)");
    expect(
      ruleBody(".spatial-enhancement--full .spatial-three-canvas"),
    ).toContain("opacity: 1");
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
