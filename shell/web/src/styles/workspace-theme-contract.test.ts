import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const WORKSPACE = css("workspace.css");
const PRODUCT_SURFACE = css("product-surface.css");
const THEMES = css("themes.css");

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
