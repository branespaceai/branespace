// @vitest-environment node
import { dirname, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import * as ts from "typescript";
import { describe, expect, test } from "vitest";

const ownerDirectory = dirname(fileURLToPath(import.meta.url));
const sourceRoot = resolve(ownerDirectory, "..") + sep;
const configPath = resolve(ownerDirectory, "../../tsconfig.json");
const isTestSource = (path: string): boolean => /\.(?:test|spec)\./.test(path);

function dependencies(source: string, filename: string): string[] {
  const parsed = ts.createSourceFile(filename, source, ts.ScriptTarget.Latest, true);
  const result: string[] = [];
  function visit(node: ts.Node): void {
    let specifier: ts.Node | undefined;
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
      specifier = node.moduleSpecifier;
    } else if (ts.isImportTypeNode(node) && ts.isLiteralTypeNode(node.argument)) {
      specifier = node.argument.literal;
    } else if (
      ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword
    ) {
      specifier = node.arguments[0];
    }
    if (specifier && ts.isStringLiteralLike(specifier)) result.push(specifier.text);
    ts.forEachChild(node, visit);
  }
  visit(parsed);
  return result;
}

describe("production composition dependency boundary", () => {
  test("keeps test suites and fixtures out of production dependencies", () => {
    const config = ts.readConfigFile(configPath, ts.sys.readFile);
    expect(config.error).toBeUndefined();
    const parsed = ts.parseJsonConfigFileContent(config.config, ts.sys, dirname(configPath));
    expect(parsed.errors).toEqual([]);
    const productionFiles = parsed.fileNames.filter(
      (file) => file.startsWith(sourceRoot) && !isTestSource(file),
    );
    expect(productionFiles).toContain(resolve(sourceRoot, "bootstrap/main.tsx"));
    const violations: string[] = [];
    for (const file of productionFiles) {
      const source = ts.sys.readFile(file);
      if (source === undefined) throw new Error(`Cannot read ${file}`);
      for (const specifier of dependencies(source, file)) {
        const target = ts.resolveModuleName(specifier, file, parsed.options, ts.sys)
          .resolvedModule?.resolvedFileName;
        if (target && target.startsWith(sourceRoot) && isTestSource(target)) {
          violations.push(`${file.slice(sourceRoot.length)} -> ${target.slice(sourceRoot.length)}`);
        }
      }
    }
    expect(violations).toEqual([]);
  });

  test("finds static, re-exported, dynamic and type-only dependencies, ignoring text", () => {
    expect(dependencies(`
      import { fixture } from "./fixture.test.fixture";
      export { fixture } from "./reexport.test.fixture";
      export * from "./star.test.fixture";
      const lazy = () => import("./lazy.test.fixture");
      type Fixture = import("./types.test.fixture").Fixture;
      // import "./comment.test.fixture";
      const text = 'import "./string.test.fixture"';
    `, "owner.ts")).toEqual([
      "./fixture.test.fixture",
      "./reexport.test.fixture",
      "./star.test.fixture",
      "./lazy.test.fixture",
      "./types.test.fixture",
    ]);
  });
});
