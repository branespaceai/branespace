import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const UI_PRIMITIVES = readFileSync(
  resolve(process.cwd(), "src/styles/foundation/ui-primitives.css"),
  "utf8",
);

describe("UI primitive theme contract", () => {
  test("provides semantic primary, danger, disabled, and focus action states", () => {
    const base = ruleBody(UI_PRIMITIVES, ".ui-action");
    const primary = ruleBody(UI_PRIMITIVES, ".ui-action--primary");
    const danger = ruleBody(UI_PRIMITIVES, ".ui-action--danger");
    const disabled = ruleBody(UI_PRIMITIVES, ".ui-action:disabled");

    expect(base).toContain("color: var(--shell-text)");
    expect(base).toContain("background: var(--shell-control-bg)");
    expect(primary).toContain("color: var(--shell-on-accent)");
    expect(primary).toContain("background: var(--shell-accent)");
    expect(danger).toContain("color: var(--shell-on-danger)");
    expect(danger).toContain("background: var(--shell-danger)");
    expect(disabled).toContain("color: var(--shell-disabled-text)");
    expect(disabled).toContain("background: var(--shell-disabled-bg)");
    expect(`${base}\n${primary}\n${danger}\n${disabled}`).not.toMatch(
      /(?:#|rgba?\(|hsla?\()/,
    );
  });

  test("uses semantic foreground and hover pairs for alert dismissal", () => {
    const dismiss = ruleBody(UI_PRIMITIVES, ".ui-alert__dismiss");
    const interactive = ruleBody(
      UI_PRIMITIVES,
      [".ui-alert__dismiss:hover,", ".ui-alert__dismiss:focus-visible"].join("\n"),
    );

    expect(dismiss).toContain("color: var(--system-muted, var(--shell-muted))");
    expect(interactive).toContain(
      "color: var(--system-text, var(--shell-text))",
    );
    expect(interactive).toContain("background: var(--shell-control-hover)");
  });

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

    expect(base).toContain("color: var(--shell-muted)");
    expect(hidden).toContain("display: none");
    expect(circular).toContain("var(--shell-accent)");
    expect(circular).toContain("var(--shell-border)");
    expect(circular).toContain("ui-loading-indicator-spin");
    expect(linearTrack).toContain("var(--shell-accent)");
    expect(linearTrack).toContain("var(--shell-border)");
    expect(linearBar).toContain("background: var(--shell-accent)");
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
