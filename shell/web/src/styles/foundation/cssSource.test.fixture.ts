import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";

/** Read the local stylesheets in the same import order as the Shell build. */
export function readCssSource(name: string): string {
  const path = resolve(process.cwd(), "src/styles", name);
  return readFileSync(path, "utf8").replace(
    /^@import "([^"]+)";$/gm,
    (_statement, imported: string) => readCssSource(resolve(dirname(path), imported)),
  );
}
