// @vitest-environment node
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, test } from "vitest";

const WORKSPACE = readFileSync(
  resolve(process.cwd(), "src/styles/workspace/workspace.css"),
  "utf8",
);

describe("Installed plugin view consent layout", () => {
  test("bounds the centered consent card to the workspace pane", () => {
    const pane = ruleBody(WORKSPACE, ".workspace-plugin-pane--consent");
    const consent = ruleBody(WORKSPACE, ".plugin-view-consent");

    expect(pane).toContain("display: grid");
    expect(pane).toContain("place-items: center");
    expect(pane).toContain("overflow: hidden");
    expect(consent).toContain("grid-template-rows: minmax(0, 1fr) auto");
    expect(consent).toContain("max-height: 100%");
    expect(consent).toContain("overflow: hidden");
  });

  test("scrolls release details without scrolling the consent actions away", () => {
    const details = ruleBody(WORKSPACE, ".plugin-view-consent__details");
    const actions = ruleBody(WORKSPACE, ".plugin-view-consent__actions");

    expect(details).toContain("min-height: 0");
    expect(details).toContain("overflow-y: auto");
    expect(details).toContain("overscroll-behavior: contain");
    expect(actions).toContain("flex: 0 0 auto");
  });
});

function ruleBody(source: string, selector: string): string {
  const start = source.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`Missing CSS selector: ${selector}`);
  const bodyStart = source.indexOf("{", start) + 1;
  const bodyEnd = source.indexOf("}", bodyStart);
  return source.slice(bodyStart, bodyEnd);
}
