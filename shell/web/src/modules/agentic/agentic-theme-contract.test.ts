import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const AGENTIC = readFileSync(
  resolve(process.cwd(), "src/modules/agentic/agentic.css"),
  "utf8",
);
const ATTACHMENTS = readFileSync(
  resolve(process.cwd(), "src/modules/agentic/attachments.css"),
  "utf8",
);

describe("Agentic composer theme contract", () => {
  test("uses the semantic accent pair for enabled light-theme authorization actions", () => {
    const selector = [
      '.product-shell[data-theme="light"]',
      ".agentic-authority-actions",
      ".agentic-secondary-action:not(:disabled)",
    ].join("\n  ");
    const rule = ruleBody(AGENTIC, selector);

    expect(rule).toContain("color: var(--shell-on-accent)");
    expect(rule).toContain("border-color: var(--shell-accent)");
    expect(rule).toContain("background: var(--shell-accent)");
  });

  test("maps badges, outcomes, and turn states to complete semantic pairs", () => {
    const badge = ruleBody(
      AGENTIC,
      [".agentic-status,", ".agentic-transient-badge,", ".agentic-egress"].join("\n"),
    );
    const completed = ruleBody(AGENTIC, ".agentic-outcome--completed");
    const running = ruleBody(
      AGENTIC,
      [".agentic-outcome--running,", ".agentic-notice--working"].join("\n"),
    );
    const unknown = ruleBody(AGENTIC, ".agentic-outcome--unknown");
    const failed = ruleBody(
      AGENTIC,
      [".agentic-outcome--failed,", ".agentic-notice--error"].join("\n"),
    );

    expect(badge).toContain("color: var(--shell-text)");
    expect(badge).toContain("background: var(--shell-panel-subtle)");
    expect(completed).toContain("color: var(--shell-pass)");
    expect(completed).toContain("background: var(--shell-pass-bg)");
    expect(running).toContain("color: var(--shell-on-accent)");
    expect(running).toContain("background: var(--shell-accent)");
    expect(unknown).toContain("color: var(--shell-warn)");
    expect(unknown).toContain("background: var(--shell-warn-bg)");
    expect(failed).toContain("color: var(--shell-fail)");
    expect(failed).toContain("background: var(--shell-fail-bg)");
    expect(ruleBody(AGENTIC, ".agentic-session-turn-status--failed")).toContain(
      "color: var(--shell-fail)",
    );
  });

  test("keeps disabled attachment controls opaque and semantically paired", () => {
    for (const selector of [
      ".agentic-attachment-consent:has(.agentic-attachment-consent__input:disabled)",
      ".agentic-attachment-remove:disabled",
    ]) {
      const rule = ruleBody(ATTACHMENTS, selector);
      expect(rule).toContain("color: var(--shell-disabled-text)");
      expect(rule).toContain("border-color: var(--shell-disabled-border)");
      expect(rule).toContain("background: var(--shell-disabled-bg)");
      expect(rule).toContain("opacity: 1");
    }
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
