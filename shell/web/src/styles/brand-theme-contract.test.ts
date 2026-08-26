import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const PRODUCT_SHELL = css("product-shell.css");
const THEMES = css("themes.css");
const DIAGNOSTICS = css("diagnostics.css");

describe("Branespace brand mark theme contract", () => {
  test("keeps the original artwork in dark and Windows 98 themes", () => {
    expect(ruleBody(PRODUCT_SHELL, ".product-shell")).toContain(
      "--product-brand-mark-filter: none",
    );
    expect(
      ruleBody(THEMES, '.product-shell[data-theme="windows98"]'),
    ).toContain("--product-brand-mark-filter: none");
    expect(ruleBody(PRODUCT_SHELL, ".product-brand__mark")).toContain(
      "filter: var(--product-brand-mark-filter)",
    );
  });

  test("uses a reversible luminance treatment for light product and developer headers", () => {
    const lightTheme = ruleBody(
      THEMES,
      '.product-shell[data-theme="light"]',
    );
    const developerMark = ruleBody(DIAGNOSTICS, ".shell-brand__logo");

    for (const block of [lightTheme, developerMark]) {
      expect(block).toContain("invert(0.94)");
      expect(block).toContain("hue-rotate(180deg)");
      expect(block).toContain("drop-shadow");
    }
    expect(
      ruleBody(
        THEMES,
        '.product-shell[data-theme="light"] .product-brand__mark',
      ),
    ).toContain("box-shadow: none");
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
