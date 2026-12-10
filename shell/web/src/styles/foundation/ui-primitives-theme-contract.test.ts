// @vitest-environment node
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const UI_PRIMITIVES = readFileSync(
  resolve(process.cwd(), "src/styles/foundation/ui-primitives.css"),
  "utf8",
);

describe("UI primitive theme contract", () => {
  test("keeps both loading layouts semantic and honors reduced motion", () => {
    const base = ruleBody(UI_PRIMITIVES, ".ui-loading-indicator");
    const hidden = ruleBody(UI_PRIMITIVES, ".ui-loading-indicator[hidden]");
    const circular = ruleBody(
      UI_PRIMITIVES,
      ".ui-loading-indicator--circular .ui-loading-indicator__graphic",
    );
    const linearTrack = ruleBody(
      UI_PRIMITIVES,
      ".ui-loading-indicator--linear .ui-loading-indicator__graphic",
    );
    const linearBar = ruleBody(
      UI_PRIMITIVES,
      ".ui-loading-indicator--linear .ui-loading-indicator__bar",
    );

    expect(base).toContain("color: var(--br-text-muted)");
    expect(hidden).toContain("display: none");
    expect(circular).toContain("var(--br-accent)");
    expect(circular).toContain("var(--br-border)");
    expect(circular).toContain("ui-loading-indicator-spin");
    expect(linearTrack).toContain("var(--br-accent)");
    expect(linearTrack).toContain("var(--br-border)");
    expect(linearBar).toContain("background: var(--br-accent)");
    expect(linearBar).toContain("ui-loading-indicator-slide");
    expect(`${base}\n${circular}\n${linearTrack}\n${linearBar}`).not.toMatch(
      /(?:#|rgba?\(|hsla?\()/,
    );
    expect(UI_PRIMITIVES).toContain("@media (prefers-reduced-motion: reduce)");
    expect(UI_PRIMITIVES).toContain("animation: none");
  });
});

function ruleBody(source: string, selector: string): string {
  const start = source.indexOf(`${selector} {`);
  if (start < 0) {
    throw new Error(`Missing CSS selector: ${selector}`);
  }
  const bodyStart = source.indexOf("{", start) + 1;
  const bodyEnd = source.indexOf("}", bodyStart);
  return source.slice(bodyStart, bodyEnd);
}
