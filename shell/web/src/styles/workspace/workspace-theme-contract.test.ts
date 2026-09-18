import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const WORKSPACE = css("workspace/workspace.css");
const PRODUCT_SURFACE = css("chrome/product-surface.css");
const THEMES = css("foundation/themes.css");
const UI_PRIMITIVES = css("foundation/ui-primitives.css");

describe("Workspace theme contract", () => {
  test("uses semantic disabled colors instead of fading workspace controls", () => {
    const disabled = ruleBody(
      WORKSPACE,
      ".workspace-action:disabled,\n.workspace-view-menu__items button:disabled,\n.workspace-tab-menu__items button:disabled",
    );

    expect(disabled).toContain("color: var(--shell-disabled-text");
    expect(disabled).toContain("border-color: var(--shell-disabled-border");
    expect(disabled).toContain("background: var(--shell-disabled-bg");
    expect(disabled).toContain("opacity: 1");
    expect(disabled).not.toContain("opacity: 0.5");

    const productDisabled = ruleBody(
      PRODUCT_SURFACE,
      ".product-view--workspace .workspace-action:disabled",
    );
    expect(productDisabled).toContain("color: var(--shell-disabled-text)");
    expect(productDisabled).toContain("background: var(--shell-disabled-bg)");
    expect(productDisabled).toContain("opacity: 1");
  });

  test("gives light workspace utilities readable surfaces and hover feedback", () => {
    const action = ruleBody(
      THEMES,
      '.product-shell[data-theme="light"] .product-view--workspace .workspace-action:not(:disabled)',
    );
    const toolbarHover = ruleBody(
      THEMES,
      '.product-shell[data-theme="light"] .product-toolbar__action:hover',
    );

    expect(action).toContain("color: var(--shell-text)");
    expect(action).toContain("background: color-mix");
    expect(toolbarHover).toContain("background: var(--shell-control-hover)");
    expect(THEMES).toContain(
      '.product-shell[data-theme="light"] .workspace-utility-menu__items,',
    );
  });

  test("keeps overflow navigation on the shared theme control contract", () => {
    const navigation = ruleBody(
      PRODUCT_SURFACE,
      ".product-toolbar-tabs .workspace-tab-scroll",
    );

    expect(navigation).toContain("color: var(--shell-text)");
    expect(navigation).toContain("border-color: var(--shell-border)");
    expect(navigation).toContain("background: var(--shell-control-bg)");
    expect(navigation).not.toMatch(/#|rgba?\(/);
  });

  test("keeps approval attention persistent and semantic across themes", () => {
    const attention = ruleBody(WORKSPACE, ".workspace-tab__attention");

    expect(attention).toContain("color: var(--shell-warn)");
    expect(attention).toContain("border: 1px solid var(--shell-warn)");
    expect(attention).toContain("background: var(--shell-warn-bg)");
    expect(attention).not.toMatch(/#|rgba?\(/);
  });

  test("keeps portaled notifications on the document-level theme contract", () => {
    const toast = ruleBody(WORKSPACE, ".workspace-toast");
    const close = ruleBody(WORKSPACE, ".workspace-toast__close");
    const closeHover = ruleBody(WORKSPACE, ".workspace-toast__close:hover");
    const closeFocus = ruleBody(
      WORKSPACE,
      ".workspace-toast__close:focus-visible",
    );

    expect(toast).toContain("color: var(--shell-text)");
    expect(toast).toContain("var(--shell-panel)");
    expect(toast).toContain("var(--shell-border)");
    expect(toast).toContain("box-shadow: var(--shell-shadow)");
    expect(toast).toContain("left: max(18px, env(safe-area-inset-left))");
    expect(toast).toContain("env(safe-area-inset-right)");
    expect(toast).not.toContain("right:");
    expect(close).toContain("color: var(--shell-muted)");
    expect(close).toContain("border: 1px solid var(--shell-border)");
    expect(close).toContain("background: var(--shell-control-bg)");
    expect(closeHover).toContain("color: var(--shell-text)");
    expect(closeHover).toContain("background: var(--shell-control-hover)");
    expect(closeFocus).toContain("outline: 2px solid var(--shell-focus)");
    expect(`${toast}\n${close}\n${closeHover}`).not.toContain("--workspace-");
  });

  test("includes the utility menu in the Windows 98 surface contract", () => {
    const utilityAction = ruleBody(
      THEMES,
      '.product-shell[data-theme="windows98"] .product-view--workspace .workspace-utility-menu__items .workspace-action:not(:disabled)',
    );

    expect(THEMES).toContain(
      '.product-shell[data-theme="windows98"] .workspace-utility-menu__items,',
    );
    expect(utilityAction).toContain("color: #000000");
    expect(utilityAction).toContain("background: transparent");
    expect(utilityAction).toContain("backdrop-filter: none");
  });

  test("uses shared semantic action pairs throughout archived conversations", () => {
    const archiveAction = ruleBody(
      WORKSPACE,
      ".workspace-archive-dialog__item-actions > .ui-action",
    );
    const confirmation = ruleBody(
      WORKSPACE,
      ".workspace-archive-dialog__confirmation",
    );
    const confirmationTitle = ruleBody(
      WORKSPACE,
      ".workspace-archive-dialog__confirmation h4",
    );

    expect(archiveAction).not.toMatch(/\b(?:color|background|border-color)\s*:/);
    expect(ruleBody(UI_PRIMITIVES, ".ui-action--primary")).toContain(
      "var(--shell-on-accent)",
    );
    expect(ruleBody(UI_PRIMITIVES, ".ui-action--danger")).toContain(
      "var(--shell-on-danger)",
    );
    expect(confirmation).toContain("border: 1px solid var(--shell-fail)");
    expect(confirmation).toContain("background: var(--shell-fail-bg)");
    expect(confirmationTitle).toContain("color: var(--shell-fail)");
    expect(WORKSPACE).not.toMatch(/#(?:ffd9d9|9b2938|7fe3e5|67cda4)\b/i);
  });
});

function css(name: string): string {
  return readFileSync(resolve(process.cwd(), `src/styles/${name}`), "utf8");
}

function ruleBody(source: string, selector: string): string {
  const start = source.indexOf(`${selector} {`);
  if (start < 0) {
    throw new Error(`Missing CSS selector: ${selector}`);
  }
  const bodyStart = source.indexOf("{", start) + 1;
  const bodyEnd = source.indexOf("}", bodyStart);
  return source.slice(bodyStart, bodyEnd);
}
