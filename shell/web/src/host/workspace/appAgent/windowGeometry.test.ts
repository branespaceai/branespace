import { afterEach, describe, expect, it, vi } from "vitest";
import { adjustWindow, placeWindow, readWindow, storeWindow, type Grip } from "./windowGeometry";

const area = { width: 1000, height: 700 };
const start = { x: 260, y: 100, width: 420, height: 350 };
describe("app conversation window placement", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("opens at the right, and fits even when the workspace is smaller than the minimum", () => {
    expect(placeWindow(area)).toEqual({ x: 568, y: 12, width: 420, height: 676 });
    expect(placeWindow({ width: 260, height: 150 }, start)).toEqual({ x: 0, y: 0, width: 260, height: 150 });
  });
  it.each([
    ["n", 260, 120, 420, 330], ["ne", 260, 120, 430, 330], ["e", 260, 100, 430, 350],
    ["se", 260, 100, 430, 370], ["s", 260, 100, 420, 370], ["sw", 270, 100, 410, 370],
    ["w", 270, 100, 410, 350], ["nw", 270, 120, 410, 330], ["move", 270, 120, 420, 350],
  ] as const)("adjusts from %s while preserving the opposite edge", (grip: Grip, x, y, width, height) => {
    expect(adjustWindow(start, grip, 10, 20, area)).toEqual({ x, y, width, height });
  });
  it("clamps a drag, an inward resize and an outward resize to the available bounds", () => {
    expect(adjustWindow(start, "move", 2000, -900, area)).toEqual({ ...start, x: 580, y: 0 });
    expect(adjustWindow(start, "nw", 2000, 900, area)).toEqual({ x: 360, y: 210, width: 320, height: 240 });
    expect(adjustWindow(start, "se", 2000, 900, area)).toEqual({ ...start, width: 740, height: 600 });
  });
  it("remembers only valid geometry and tolerates unavailable browser storage", () => {
    storeWindow("scene", start);
    expect(readWindow("scene")).toEqual(start);
    localStorage.setItem("scene", '{"x":2,"y":1,"width":"300","height":400}');
    expect(readWindow("scene")).toBeUndefined();
    localStorage.removeItem("scene");
    const denied = () => { throw new Error("Storage disabled"); };
    vi.stubGlobal("localStorage", { getItem: denied, setItem: denied });
    expect(readWindow("scene")).toBeUndefined();
    expect(() => storeWindow("scene", start)).not.toThrow();
  });
});
