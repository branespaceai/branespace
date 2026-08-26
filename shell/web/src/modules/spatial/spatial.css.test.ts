import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const CSS = readFileSync(
  resolve(process.cwd(), "src/modules/spatial/spatial.css"),
  "utf8",
);

describe("spatial reader CSS contract", () => {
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
    expect(CSS).toContain(
      '.spatial-status:not([data-semantic-state="current"])',
    );
  });

  test("stacks the transparent depth-tested GPU layer above CSS3D cards", () => {
    expect(ruleBody(".spatial-three-canvas")).toContain("z-index: 2");
    expect(ruleBody(".spatial-three-canvas")).toContain("pointer-events: none");
    expect(ruleBody(".spatial-field")).toContain("pointer-events: none");
    expect(
      ruleBody(".spatial-enhancement--full .spatial-field"),
    ).toContain("pointer-events: auto");
    expect(ruleBody(".spatial-css3d-host")).toContain("z-index: 1");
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

  test("disables the attached preview transition for reduced motion", () => {
    const reducedMotion = mediaBody("@media (prefers-reduced-motion: reduce)");

    expect(reducedMotion).toContain(
      ".spatial-reader-semantic-card__details",
    );
    expect(reducedMotion).toContain("transition-duration: 0.001ms");
  });
});

function ruleBody(selector: string): string {
  const start = CSS.indexOf(`${selector} {`);
  if (start < 0) {
    throw new Error(`Missing CSS selector: ${selector}`);
  }
  const bodyStart = CSS.indexOf("{", start) + 1;
  const bodyEnd = CSS.indexOf("}", bodyStart);
  return CSS.slice(bodyStart, bodyEnd);
}

function mediaBody(query: string): string {
  const start = CSS.indexOf(`${query} {`);
  if (start < 0) {
    throw new Error(`Missing CSS media query: ${query}`);
  }
  const nextMedia = CSS.indexOf("\n@media ", start + query.length);
  return CSS.slice(start, nextMedia < 0 ? CSS.length : nextMedia);
}
