import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

import { readCssSource } from "../../../styles/foundation/cssSource.test.fixture";
import { buildWorkspace } from "./view";

const AGENTIC = readCssSource("../modules/agentic/workspace/agentic.css");
const PRODUCT_SHELL = readFileSync(
  resolve(process.cwd(), "src/styles/chrome/product-shell.css"),
  "utf8",
);
const PRODUCT_SURFACE = readFileSync(
  resolve(process.cwd(), "src/styles/chrome/product-surface.css"),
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
    expect(send).toContain("place-items: center");
    expect(send).not.toContain("font-size: 0");
    const sendIcon = ruleBody(
      AGENTIC,
      ".product-shell .agentic-run-action__icon",
    );
    expect(sendIcon).toContain("display: block");
    expect(sendIcon).toContain("width: 20px");
    expect(sendIcon).toContain("height: 20px");
    expect(AGENTIC).not.toContain(".agentic-run-action::before {");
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
    // The current composer has attachment, profile and send tracks; its model
    // is selected by the profile rather than a second footer picker.
    const workspace = buildWorkspace("mobile-css-contract");
    const footerGroups = workspace.composer.querySelectorAll(
      ".agentic-composer-footer > div",
    );
    const controls = Array.from(footerGroups).flatMap((group) => Array.from(group.children));
    expect(controls.map((control) => control.className)).toEqual([
      "agentic-attachment-action", "agentic-profile-control-group", "agentic-run-action",
    ]);
    expect(workspace.composer.querySelectorAll("select")).toHaveLength(1);
    expect(workspace.profile.closest(".agentic-profile-control-group")).toBe(controls[1]);
    expect(footer).toContain("grid-template-columns: 44px minmax(0, 1fr) 44px");
    expect(groups).toContain("display: contents");
    expect(attachmentAndSend).toContain("width: 44px");
    expect(attachmentAndSend).toContain("min-height: 44px");
  });

  test("keeps the conversation split without constraining the fixed approval modal", () => {
    const split = atRuleBody(AGENTIC, "@media (min-width: 1040px)");

    expect(split).toContain("--agentic-semantic-field-width: clamp(");
    expect(split).toContain("420px");
    expect(split).toContain("calc(100% - 580px)");
    expect(split).toContain(
      "width: calc(100% - var(--agentic-semantic-field-width))",
    );
    expect(split).toContain(
      "margin-left: var(--agentic-semantic-field-width)",
    );
    expect(split).not.toContain(
      "border-left: 1px solid var(--shell-border)",
    );
    expect(split).toContain(
      "right: calc(100% - var(--agentic-semantic-field-width))",
    );
    expect(split).not.toContain(".agentic-operation-approval-dock");
  });

  test("keeps the Agentic reader as the sole product conversation scrollport", () => {
    expect(ruleBody(PRODUCT_SHELL, ".shell-root--product")).toContain(
      "overflow: hidden",
    );
    expect(ruleBody(PRODUCT_SHELL, ".product-shell")).toContain(
      "overflow: hidden",
    );
    expect(ruleBody(PRODUCT_SHELL, ".product-stage")).toContain(
      "overflow: hidden",
    );
    expect(
      ruleBody(
        PRODUCT_SURFACE,
        ".product-view--workspace .contribution-workspace",
      ),
    ).toContain("overflow: hidden");
    expect(
      ruleBody(PRODUCT_SURFACE, ".product-view--workspace .workspace-deck"),
    ).toContain("overflow: hidden");
    expect(ruleBody(AGENTIC, ".product-shell .agentic-layout")).toContain(
      "overflow: hidden",
    );
    const reader = ruleBody(AGENTIC, ".product-shell .agentic-reader");
    expect(reader).toContain("height: 100%");
    expect(reader).toContain("overflow-y: auto");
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
    const approvalActions = ruleBody(
      coarse,
      ".agentic-operation-approval__actions > .ui-action",
    );

    expect(coarse).toContain("font-size: 1rem");
    expect(attachmentAndSend).toContain("width: 44px");
    expect(attachmentAndSend).toContain("min-height: 44px");
    expect(approvalActions).toContain("min-height: 44px");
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
