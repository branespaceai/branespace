import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const PRODUCT_SHELL = readFileSync(
  resolve(process.cwd(), "src/styles/chrome/product-shell.css"),
  "utf8",
);
const PRODUCT_SURFACE = readFileSync(
  resolve(process.cwd(), "src/styles/chrome/product-surface.css"),
  "utf8",
);

describe("Workspace toolbar layout", () => {
  test("reserves viewport space for managed-runtime recovery feedback", () => {
    const productShell = ruleBody(PRODUCT_SHELL, ".product-shell");
    const recoveryRegion = ruleBody(
      PRODUCT_SHELL,
      ".product-shell > .shell-recovery-region",
    );

    expect(productShell).toContain(
      "grid-template-rows: auto 54px minmax(0, 1fr)",
    );
    expect(productShell).toContain("height: 100%");
    expect(productShell).toContain("overflow: hidden");
    expect(recoveryRegion).toContain("color: var(--shell-text)");
    expect(recoveryRegion).toContain("background: var(--shell-panel)");
    expect(recoveryRegion).not.toContain("display: none");
  });

  test("keeps portaled workspace tabs inside the toolbar scrollport", () => {
    const portalHost = ruleBody(PRODUCT_SHELL, ".product-toolbar-tabs > div");
    const toolbarActions = ruleBody(
      PRODUCT_SHELL,
      ".product-toolbar__actions",
    );
    const tabList = ruleBody(
      PRODUCT_SURFACE,
      ".product-toolbar-tabs .workspace-tab-list",
    );

    expect(portalHost).toContain("display: flex");
    expect(portalHost).toContain("min-width: 0");
    expect(portalHost).toContain("max-width: 100%");
    expect(portalHost).toContain("flex: 1 1 0");
    expect(toolbarActions).toContain("flex: 0 0 auto");
    expect(tabList).toContain("min-width: 0");
    expect(tabList).toContain("flex: 1 1 0");
    expect(tabList).toContain("overflow-x: auto");
  });
});

function ruleBody(source: string, selector: string): string {
  const start = source.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`Missing CSS selector: ${selector}`);
  const bodyStart = source.indexOf("{", start) + 1;
  const bodyEnd = source.indexOf("}", bodyStart);
  return source.slice(bodyStart, bodyEnd);
}
