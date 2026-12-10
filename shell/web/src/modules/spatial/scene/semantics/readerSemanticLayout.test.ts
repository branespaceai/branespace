// @vitest-environment node
import {
  describe,
  expect,
  test,
} from "vitest";
import {
  readerMasonryRowSpan,
  readerArtifactPresentation,
  readerArtifactClusterTransform,
  readerContentColumnExclusion,
} from "./readerSemanticLayout";
import {
  rect,
} from "./fixtures.test.fixture";

describe("readerSemanticLayout", () => {


  test("reserves the complete reader content column between sparse messages", () => {
    const reader = rect(100, 50, 1000, 700);
    const assistantMessage = rect(340, 180, 520, 120);
    const userMessage = rect(630, 390, 350, 80);
    const composer = rect(280, 610, 700, 120);

    expect(
      readerContentColumnExclusion(
        reader,
        [assistantMessage, userMessage, composer],
      ),
    ).toEqual({
      left: 280,
      top: 50,
      right: 980,
      bottom: 750,
      width: 700,
      height: 700,
    });
  });


  test("converts variable measured card heights to non-overlapping masonry rows", () => {
    expect(readerMasonryRowSpan(160, 4, 16)).toBe(9);
    expect(readerMasonryRowSpan(220, 4, 16)).toBe(12);
    expect(readerMasonryRowSpan(Number.NaN, 4, 4)).toBe(1);
  });


  test("keeps one legible cluster face with quieter rear layers", () => {
    const presentations = Array.from({ length: 3 }, (_, index) =>
      readerArtifactPresentation(index, 3, 0.9)
    );

    expect(presentations.map((item) => item.band)).toEqual([
      "near",
      "middle",
      "far",
    ]);
    expect(presentations[0]!.opacity).toBe(0.98);
    expect(presentations[1]!.opacity).toBeLessThan(0.5);
    expect(presentations[2]!.opacity).toBeLessThan(presentations[1]!.opacity);
    expect(presentations.map((item) => item.cssDepthPx)).toEqual([0, -24, -48]);
  });


  test("uses deterministic tight stacks and mirrored expanded fans", () => {
    expect(readerArtifactClusterTransform(2, 3, 1, false)).toEqual({
      x: 8,
      y: 6,
      rotationDegrees: 2,
    });
    const right = readerArtifactClusterTransform(1, 3, 1, true);
    const left = readerArtifactClusterTransform(1, 3, -1, true);
    expect(right.x).toBeGreaterThan(70);
    expect(left.x).toBeCloseTo(-right.x);
    expect(left.y).toBeCloseTo(right.y);
  });
});
