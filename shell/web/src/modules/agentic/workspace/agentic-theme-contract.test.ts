import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

import { readCssSource } from "../../../styles/foundation/cssSource.test.fixture";

const AGENTIC = readCssSource("../modules/agentic/workspace/agentic.css");
const ATTACHMENTS = readFileSync(
  resolve(process.cwd(), "src/modules/agentic/artifacts/attachments.css"),
  "utf8",
);

const FEEDBACK = readFileSync(
  resolve(process.cwd(), "src/styles/foundation/feedback-notice.css"),
  "utf8",
);

describe("Agentic composer theme contract", () => {
  test("inherits foreground roles and complete control pairs from the Shell theme", () => {
    const workspace = ruleBody(AGENTIC, ".agentic-workspace");
    const primary = ruleBody(AGENTIC, ".agentic-run-action");
    const secondary = standaloneRuleBody(AGENTIC, ".agentic-secondary-action");
    const disabled = ruleBody(
      AGENTIC,
      [
        ".agentic-run-action:disabled,",
        ".agentic-secondary-action:disabled,",
        ".agentic-control:disabled",
      ].join("\n"),
    );
    const placeholder = ruleBody(
      AGENTIC,
      ".product-shell textarea.agentic-control::placeholder",
    );

    expect(workspace).toContain("--agentic-text: var(--shell-text)");
    expect(workspace).toContain("--agentic-muted: var(--shell-muted)");
    expect(workspace).toContain("--agentic-cyan: var(--shell-link)");
    expect(workspace).toContain("--agentic-green: var(--shell-pass)");
    expect(workspace).toContain("--agentic-amber: var(--shell-warn)");
    expect(primary).toContain("color: var(--shell-on-accent)");
    expect(primary).toContain("background: var(--shell-accent)");
    expect(secondary).toContain("color: var(--shell-text)");
    expect(secondary).toContain("background: var(--shell-control-bg)");
    expect(disabled).toContain("color: var(--shell-disabled-text)");
    expect(disabled).toContain("border-color: var(--shell-disabled-border)");
    expect(disabled).toContain("background: var(--shell-disabled-bg)");
    expect(disabled).toContain("opacity: 1");
    expect(placeholder).toContain("color: var(--shell-muted)");
    expect(placeholder).toContain("opacity: 1");
  });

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
    const running = ruleBody(AGENTIC, ".agentic-outcome--running");
    const unknown = ruleBody(AGENTIC, ".agentic-outcome--unknown");
    const failed = ruleBody(AGENTIC, ".agentic-outcome--failed");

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
    // Feedback notices are shared with supporting panels, so their semantic
    // pairs belong to the shared stylesheet rather than the composer sheet.
    for (const [state, foreground, background] of [
      ["working", "--shell-on-accent", "--shell-accent"],
      ["warning", "--shell-warn", "--shell-warn-bg"],
      ["error", "--shell-fail", "--shell-fail-bg"],
    ]) {
      const notice = allRuleBodies(FEEDBACK, `.agentic-notice--${state}`).join("\n");
      expect(notice).toContain(`color: var(${foreground})`);
      expect(notice).toContain(`background: var(${background})`);
    }
    expect(ruleBody(AGENTIC, ".agentic-session-turn-status--failed")).toContain(
      "color: var(--shell-fail)",
    );
  });

  test("keeps the generic notice layout from overriding semantic state pairs", () => {
    const sharedNoticeRules = allRuleBodies(FEEDBACK, ".agentic-notice");
    const noticeRules = [...sharedNoticeRules, ...allRuleBodies(AGENTIC, ".agentic-notice")];

    expect(sharedNoticeRules.length).toBeGreaterThan(0);
    for (const body of noticeRules) {
      expect(body).not.toMatch(/(^|\n)\s*color\s*:/);
      expect(body).not.toMatch(/(^|\n)\s*background(?:-color)?\s*:/);
    }
  });

  test("keeps disabled attachment controls opaque and semantically paired", () => {
    for (const selector of [".agentic-attachment-remove:disabled"]) {
      const rule = ruleBody(ATTACHMENTS, selector);
      expect(rule).toContain("color: var(--shell-disabled-text)");
      expect(rule).toContain("border-color: var(--shell-disabled-border)");
      expect(rule).toContain("background: var(--shell-disabled-bg)");
      expect(rule).toContain("opacity: 1");
    }
  });

  test("uses semantic surface and focus roles for artifact previews", () => {
    const preview = ruleBody(ATTACHMENTS, ".agentic-artifact-preview");
    const dialog = ruleBody(ATTACHMENTS, ".agentic-artifact-dialog");
    const dialogBody = ruleBody(
      ATTACHMENTS,
      ".agentic-artifact-dialog__body",
    );
    const closeFocus = ruleBody(
      ATTACHMENTS,
      ".agentic-artifact-dialog__close:focus-visible",
    );
    const textPreview = standaloneRuleBody(
      ATTACHMENTS,
      ".agentic-artifact-dialog__text-frame",
    );
    const fallback = standaloneRuleBody(
      ATTACHMENTS,
      ".agentic-artifact-dialog__fallback",
    );

    expect(preview).toContain("color: var(--shell-link)");
    expect(preview).toContain("border: 1px solid var(--shell-border)");
    expect(preview).toContain("background: var(--shell-panel-subtle)");
    expect(dialog).toContain("color: var(--shell-text)");
    expect(dialog).toContain("background: var(--shell-panel)");
    expect(dialogBody).toContain("background: var(--shell-panel-subtle)");
    expect(textPreview).toContain("color: var(--shell-text)");
    expect(textPreview).toContain("background: var(--shell-panel-subtle)");
    expect(fallback).toContain("color: var(--shell-muted)");
    expect(fallback).toContain("background: var(--shell-panel-subtle)");
    expect(closeFocus).toContain("outline: 2px solid var(--shell-focus)");
  });

  test("keeps source highlighting and preview controls legible across themes", () => {
    const sourceSurface = standaloneRuleBody(
      ATTACHMENTS,
      '.agentic-artifact-dialog__text-frame[data-syntax-highlighted="true"]',
    );
    const highlightedCode = standaloneRuleBody(
      ATTACHMENTS,
      ".agentic-artifact-dialog__text.hljs",
    );
    const textFrame = standaloneRuleBody(
      ATTACHMENTS,
      ".agentic-artifact-dialog__text-frame",
    );
    const textViewport = standaloneRuleBody(
      ATTACHMENTS,
      ".agentic-artifact-dialog__text-viewport",
    );
    const windowsSourceSurface = ruleBody(
      ATTACHMENTS,
      [
        '.product-shell[data-theme="windows98"]',
        '  .agentic-artifact-dialog__text-frame[data-syntax-highlighted="true"]',
      ].join("\n"),
    );
    const copy = standaloneRuleBody(
      ATTACHMENTS,
      ".agentic-artifact-dialog__copy",
    );
    const copyDone = standaloneRuleBody(
      ATTACHMENTS,
      '.agentic-artifact-dialog__copy[data-state="done"]',
    );
    const copyError = standaloneRuleBody(
      ATTACHMENTS,
      '.agentic-artifact-dialog__copy[data-state="error"]',
    );

    for (const surface of [sourceSurface, windowsSourceSurface]) {
      expect(surface).toContain("color: var(--shell-code-text)");
      expect(surface).toContain("background: var(--shell-code-bg)");
    }
    expect(highlightedCode).toContain("padding: 0");
    expect(highlightedCode).toContain("overflow: visible");
    expect(highlightedCode).toContain("background: transparent");
    expect(textFrame).toContain("position: relative");
    expect(textFrame).toContain("overflow: hidden");
    expect(textViewport).toContain("height: 100%");
    expect(textViewport).toContain("overflow: auto");
    expect(copy).toContain("width: 36px");
    expect(copy).toContain("min-width: 36px");
    expect(copy).toContain("position: absolute");
    expect(copy).toContain("top: 10px");
    expect(copy).toContain("right: 10px");
    expect(copyDone).toContain("color: var(--shell-pass)");
    expect(copyError).toContain("color: var(--shell-fail)");
  });

  test("keeps computer approval in a centered, compact, bounded attention modal", () => {
    const approvalDock = ruleBody(
      AGENTIC,
      ".agentic-operation-approval-dock",
    );
    const activeApprovalDock = ruleBody(
      AGENTIC,
      [
        ".agentic-operation-approval-dock:has(",
        "    > .agentic-operation-approval:not([hidden])",
        "  )",
      ].join("\n"),
    );
    const dockedApproval = ruleBody(
      AGENTIC,
      ".agentic-operation-approval-dock > .agentic-operation-approval",
    );
    const approval = standaloneRuleBody(AGENTIC, ".agentic-operation-approval");
    const approvalCopy = lastRuleBody(
      AGENTIC,
      [
        ".agentic-operation-approval__copy,",
        ".agentic-operation-approval__status",
      ].join("\n"),
    );
    const command = ruleBody(
      AGENTIC,
      ".agentic-operation-approval__command",
    );
    const approvalActions = ruleBody(
      AGENTIC,
      ".agentic-operation-approval__actions > .ui-action",
    );
    const productApprovalSelector =
      ".product-shell .agentic-card.agentic-operation-approval";
    const productApproval = ruleBody(AGENTIC, productApprovalSelector);
    const genericProductCardOffset = AGENTIC.indexOf(
      ".product-shell .agentic-card {",
    );
    const productApprovalOffset = AGENTIC.indexOf(
      `${productApprovalSelector} {`,
    );

    expect(approval).toContain("border-color: var(--shell-warn)");
    expect(approval).toContain("color: var(--shell-text)");
    expect(approval).toContain("var(--shell-warn-bg)");
    expect(approval).toContain("var(--shell-panel)");
    expect(approvalCopy).toContain("color: var(--shell-muted)");
    expect(command).toContain("font-family: var(--shell-font-mono)");
    expect(approvalActions).not.toMatch(/\b(?:color|background|border-color)\s*:/);
    expect(approvalDock).toContain("position: fixed");
    expect(approvalDock).toContain("inset: 0");
    expect(approvalDock).toContain("place-items: center");
    expect(approvalDock).toContain("pointer-events: none");
    expect(activeApprovalDock).toContain("pointer-events: auto");
    expect(activeApprovalDock).toContain("backdrop-filter: blur(10px)");
    expect(dockedApproval).toContain("pointer-events: auto");
    expect(dockedApproval).toContain("width: min(680px, 100%)");
    expect(dockedApproval).toContain(
      "max-height: min(640px, calc(100dvh - 32px))",
    );
    expect(AGENTIC).toContain(
      ".spatial-enhancement:not(.spatial-enhancement--full)",
    );
    expect(AGENTIC).toContain("--agentic-semantic-field-width: clamp(");
    expect(productApproval).toContain("position: relative");
    expect(productApproval).toContain("width: min(680px, 100%)");
    expect(productApproval).toContain(
      "max-height: min(640px, calc(100dvh - 32px))",
    );
    expect(productApproval).toContain("padding: 16px");
    expect(productApproval).toContain("overflow: hidden");
    expect(productApproval).toContain("color: var(--shell-text)");
    expect(productApproval).toContain("var(--shell-warn-bg)");
    expect(productApproval).toContain("var(--shell-panel)");
    expect(productApprovalOffset).toBeGreaterThan(genericProductCardOffset);
    expect(AGENTIC).not.toMatch(
      /var\(--(?:shell-text-muted|shell-border-strong|font-mono)\)/,
    );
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

function standaloneRuleBody(source: string, selector: string): string {
  const match = new RegExp(
    `(?:^|\\})\\s*${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{`,
  ).exec(source);
  if (!match) {
    throw new Error(`Missing standalone CSS selector: ${selector}`);
  }
  const start = match.index;
  const bodyStart = source.indexOf("{", start) + 1;
  const bodyEnd = source.indexOf("}", bodyStart);
  return source.slice(bodyStart, bodyEnd);
}

function allRuleBodies(source: string, selector: string): readonly string[] {
  const bodies: string[] = [];
  for (const match of source.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const selectors = (match[1] ?? "").split(",").map((value) => value.trim());
    if (selectors.includes(selector)) bodies.push(match[2] ?? "");
  }
  return bodies;
}

function lastRuleBody(source: string, selector: string): string {
  const start = source.lastIndexOf(`${selector} {`);
  if (start < 0) {
    throw new Error(`Missing CSS selector: ${selector}`);
  }
  const bodyStart = source.indexOf("{", start) + 1;
  const bodyEnd = source.indexOf("}", bodyStart);
  return source.slice(bodyStart, bodyEnd);
}
