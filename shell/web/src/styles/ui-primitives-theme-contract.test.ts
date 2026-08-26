import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const UI_PRIMITIVES = readFileSync(
  resolve(process.cwd(), "src/styles/ui-primitives.css"),
  "utf8",
);

describe("UI primitive theme contract", () => {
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
