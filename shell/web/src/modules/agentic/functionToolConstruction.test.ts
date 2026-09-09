// @vitest-environment jsdom
import { expect, test, vi } from "vitest";
import { FunctionToolConstructionControls } from "./functionToolConstruction";

test("requires explicit selection, preserves ordered filters, and clears them on reset", () => {
  const changed = vi.fn();
  const controls = new FunctionToolConstructionControls(changed);
  const toggle = controls.root.querySelector("input")!;
  const input = controls.root.querySelector("textarea")!;
  expect(controls.value).toBeNull();
  toggle.checked = true;
  toggle.dispatchEvent(new Event("change"));
  expect(controls.value).toEqual([]);
  input.value = "example.first\nexample.second\nexample.first";
  input.dispatchEvent(new Event("input"));
  expect(controls.value).toEqual(["example.first", "example.second", "example.first"]);
  expect(changed).toHaveBeenCalledTimes(2);
  controls.clear();
  expect(controls.value).toBeNull();
  expect(input.value).toBe("");
});

test("rejects excessive or malformed filter selections without silently truncating them", () => {
  const controls = new FunctionToolConstructionControls(vi.fn());
  controls.root.querySelector("input")!.checked = true;
  const input = controls.root.querySelector("textarea")!;
  for (const text of ["not a provider", "x".repeat(256), Array(33).fill("example.filter").join("\n")]) {
    input.value = text;
    input.dispatchEvent(new Event("input"));
    expect(controls.value).toBeUndefined();
    expect(controls.root.querySelector('[role="status"]')!.textContent).not.toBe("");
  }
});
