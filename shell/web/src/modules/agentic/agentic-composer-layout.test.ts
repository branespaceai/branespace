import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const AGENTIC = readFileSync(
  resolve(process.cwd(), "src/modules/agentic/agentic.css"),
  "utf8",
);

describe("Agentic composer layout contract", () => {
  test("keeps the desktop composer compact without removing its controls", () => {
    const composer = ruleBody(AGENTIC, ".product-shell .agentic-composer");
    const goal = ruleBody(
      AGENTIC,
      ".product-shell textarea.agentic-control",
    );
    const footer = ruleBody(
      AGENTIC,
      ".product-shell .agentic-composer-footer",
    );
    const attachment = ruleBody(
      AGENTIC,
      ".product-shell .agentic-attachment-action",
    );
    const send = ruleBody(AGENTIC, ".product-shell .agentic-run-action");

    expect(composer).toContain("bottom: 12px");
    expect(composer).toContain("padding: 10px 12px 8px");
    expect(composer).toContain("border-radius: 20px");
    expect(goal).toContain("min-height: 60px");
    expect(goal).toContain("font-size: 0.875rem");
    expect(footer).toContain("min-height: 36px");
    expect(footer).toContain("gap: 6px");
    expect(attachment).toContain("width: 36px");
    expect(send).toContain("width: 38px");
  });

  test("uses an overflow-safe mobile grid with zoom-safe text and touch targets", () => {
    const mobile = atRuleBody(AGENTIC, "@media (max-width: 760px)");
    const goal = ruleBody(
      mobile,
      ".product-shell textarea.agentic-control",
    );
    const footer = ruleBody(
      mobile,
      ".product-shell .agentic-composer-footer",
    );
    const groups = ruleBody(
      mobile,
      [
        ".product-shell .agentic-composer-footer__start,",
        ".product-shell .agentic-composer-footer__end",
      ].join("\n  "),
    );
    const attachmentAndSend = ruleBody(
      mobile,
      [
        ".product-shell .agentic-attachment-action,",
        ".product-shell .agentic-run-action",
      ].join("\n  "),
    );

    expect(goal).toContain("min-height: 68px");
    expect(goal).toContain("font-size: 1rem");
    expect(footer).toContain(
      "grid-template-columns: 44px minmax(0, 1.15fr) minmax(0, 0.85fr) 44px",
    );
    expect(groups).toContain("display: contents");
    expect(attachmentAndSend).toContain("width: 44px");
    expect(attachmentAndSend).toContain("min-height: 44px");
  });

  test("retains touch-size controls for coarse primary pointers", () => {
    const coarse = atRuleBody(AGENTIC, "@media (pointer: coarse)");
    const attachmentAndSend = ruleBody(
      coarse,
      [
        ".product-shell .agentic-attachment-action,",
        ".product-shell .agentic-run-action",
      ].join("\n  "),
    );

    expect(coarse).toContain("font-size: 1rem");
    expect(attachmentAndSend).toContain("width: 44px");
    expect(attachmentAndSend).toContain("min-height: 44px");
  });
});

function ruleBody(source: string, selector: string): string {
  const start = source.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`Missing CSS selector: ${selector}`);
  return balancedBody(source, source.indexOf("{", start));
}

function atRuleBody(source: string, atRule: string): string {
  const start = source.indexOf(`${atRule} {`);
  if (start < 0) throw new Error(`Missing CSS at-rule: ${atRule}`);
  return balancedBody(source, source.indexOf("{", start));
}

function balancedBody(source: string, openBrace: number): string {
  let depth = 0;
  for (let index = openBrace; index < source.length; index += 1) {
    if (source[index] === "{") depth += 1;
    if (source[index] !== "}") continue;
    depth -= 1;
    if (depth === 0) return source.slice(openBrace + 1, index);
  }
  throw new Error("Unterminated CSS rule");
}
