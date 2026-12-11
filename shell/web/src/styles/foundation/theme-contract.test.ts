// @vitest-environment node
import { readFileSync, readdirSync } from "node:fs";
import { resolve, relative, dirname } from "node:path";
import { createRequire } from "node:module";
import type { Node } from "typescript";
const ts: typeof import("typescript") = createRequire(import.meta.url)("typescript");
import { describe, expect, test } from "vitest";

const root = resolve(process.cwd(), "src");
function files(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap(e =>
    e.isDirectory() ? files(resolve(dir, e.name)) : [resolve(dir, e.name)]);
}
const all = files(root);
const css = all.filter(p => p.endsWith(".css")).map(path => ({ path, text: readFileSync(path, "utf8") }));
function contrast(a: string, b: string): number {
  const luminance = (hex: string) => {
    const c = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
      .map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
    return c[0]! * .2126 + c[1]! * .7152 + c[2]! * .0722;
  };
  const x = luminance(a), y = luminance(b);
  return (Math.max(x, y) + .05) / (Math.min(x, y) + .05);
}

describe("canonical UIKit boundary", () => {
  test.each(["lunar", "pearl", "eclipse"])("%s preserves readable text and semantic pairs", skin => {
    const source = readFileSync(resolve(root, `brane_uikit/skins/${skin}.css`), "utf8");
    const token = (name: string) => {
      const value = source.match(new RegExp(`--br-${name}:\\s*(#[0-9a-f]{6})`, "i"))?.[1];
      if (!value) throw new Error(`Missing ${skin}/${name}`);
      return value;
    };
    for (const foreground of ["text", "text-secondary", "text-muted", "success", "warning", "danger"]) {
      for (const background of ["canvas", "surface", "inset"]) {
        expect(contrast(token(foreground), token(background)), `${skin}: ${foreground}/${background}`).toBeGreaterThanOrEqual(4.5);
      }
    }
    for (const [fg, bg] of [["on-primary", "primary"], ["on-accent", "accent"], ["on-danger", "danger"]]) {
      expect(contrast(token(fg!), token(bg!))).toBeGreaterThanOrEqual(4.5);
    }
  });

  test("every CSS custom property without a fallback has an owner", () => {
    const definitions = new Set(css.flatMap(({text}) => [...text.matchAll(/(--[\w-]+)\s*:/g)].map(m => m[1])));
    // Browser/renderer-computed geometry, not a second palette.
    const runtime = new Set(["--spatial-reader-x", "--spatial-reader-y", "--spatial-reader-z", "--spatial-reader-scale", "--spatial-reader-opacity", "--spatial-reader-rotate", "--spatial-reader-preview-scale", "--kb-accordion-content-height", "--kb-toast-swipe-move-x", "--kb-progress-fill-width", "--kb-popper-content-available-height"]);
    const missing = css.flatMap(({path,text}) => [...text.matchAll(/var\(\s*(--[\w-]+)\s*\)/g)]
      .filter(m => !definitions.has(m[1]) && !runtime.has(m[1]!)).map(m => `${relative(root,path)}: ${m[1]}`));
    expect([...new Set(missing)]).toEqual([]);
  });

  test("UIKit imports remain inside its boundary or its approved dependencies", () => {
    const violations: string[] = [];
    const kit = resolve(root, "brane_uikit");
    for (const path of files(kit).filter(p => /\.tsx?$/.test(p))) {
      const source = ts.createSourceFile(path, readFileSync(path, "utf8"), ts.ScriptTarget.Latest, true);
      function visit(node: Node): void {
        if ((ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) && node.moduleSpecifier && ts.isStringLiteral(node.moduleSpecifier)) {
          const spec = node.moduleSpecifier.text;
          const valid = spec.startsWith(".") ? resolve(dirname(path), spec).startsWith(kit + "/")
            : /^(solid-js|@kobalte\/core)(\/|$)/.test(spec)
              || (spec === "vitest" && /\.test\.tsx?$/.test(path));
          if (!valid) violations.push(`${relative(root, path)}: ${spec}`);
        }
        ts.forEachChild(node, visit);
      }
      visit(source);
    }
    expect(violations).toEqual([]);
  });
});
