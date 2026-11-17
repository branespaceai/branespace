import { describe, expect, test } from "vitest";
import { plainSpatialText, spatialAgeLabel, spatialCardShape, spatialHeadline, splitSpatialLead } from "./dom";

describe("spatial tile text", () => {
  test("leads with a sentence, then a clause, then a word boundary", () => {
    expect(splitSpatialLead("Try again")).toEqual({ lead: "Try again", rest: "" });
    expect(splitSpatialLead(
      "Files found on your Desktop. Including hidden files, there are sixteen of them in total.",
    )).toEqual({
      lead: "Files found on your Desktop.",
      rest: "Including hidden files, there are sixteen of them in total.",
    });
    expect(splitSpatialLead(
      "Your Cloudflare account has eight Workers: branespace-site, issues24-api, issues24-api-staging and more.",
    )).toEqual({
      lead: "Your Cloudflare account has eight Workers:",
      rest: "branespace-site, issues24-api, issues24-api-staging and more.",
    });
    const words = splitSpatialLead(
      "Absolutely here is a self contained version of our little program that opens a window and draws",
    );
    expect(words.lead.length).toBeLessThanOrEqual(72);
    expect(words.lead.endsWith(" ")).toBe(false);
    expect(`${words.lead} ${words.rest}`).toBe(
      "Absolutely here is a self contained version of our little program that opens a window and draws",
    );
    expect(splitSpatialLead("  spaced   out   text  ")).toEqual({ lead: "spaced out text", rest: "" });
  });

  test("states a card's age in words and never invents one", () => {
    const now = Date.parse("2026-11-17T12:00:00Z");
    expect(spatialAgeLabel("2026-11-17T11:59:40Z", now)).toBe("just now");
    expect(spatialAgeLabel("2026-11-17T12:00:30Z", now)).toBe("just now");
    expect(spatialAgeLabel("2026-11-17T11:59:00Z", now)).toBe("1 minute ago");
    expect(spatialAgeLabel("2026-11-17T11:55:00Z", now)).toBe("5 minutes ago");
    expect(spatialAgeLabel("2026-11-17T11:00:00Z", now)).toBe("1 hour ago");
    expect(spatialAgeLabel("2026-11-17T09:00:00Z", now)).toBe("3 hours ago");
    expect(spatialAgeLabel("2026-11-16T12:00:00Z", now)).toBe("1 day ago");
    expect(spatialAgeLabel("2026-10-19T12:00:00Z", now)).toBe("29 days ago");
    expect(spatialAgeLabel("2026-09-01T12:00:00Z", now)).toBe(
      `on ${new Date("2026-09-01T12:00:00Z").toLocaleDateString(undefined, { month: "short", day: "numeric" })}`);
    expect(spatialAgeLabel("2025-09-01T12:00:00Z", now)).toContain("2025");
    expect(spatialAgeLabel("not a date", now)).toBeUndefined();
    expect(spatialAgeLabel("2026-11-17T12:01:01Z", now)).toBeUndefined();
  });

  test("lets a reader-card lead reach its sentence end instead of stopping mid-phrase", () => {
    const pdf = "I created a short PDF summary of the picture's three-panel scene and its themes of disorientation and dread. Download the PDF summary";
    // Without reach the split is unchanged for every other surface.
    expect(splitSpatialLead(pdf, 96)).toEqual({
      lead: "I created a short PDF summary of the picture's three-panel scene and its themes of",
      rest: "disorientation and dread. Download the PDF summary",
    });
    expect(splitSpatialLead(pdf, 96, 160)).toEqual({
      lead: "I created a short PDF summary of the picture's three-panel scene and its themes of disorientation and dread.",
      rest: "Download the PDF summary",
    });
    // The plain word cut here would end "details of the"; the lead backs off past both words.
    const dangling = "Here is a long sentence that describes the careful arrangement and the many small details of the" +
      " panels and keeps on going without any punctuation for quite a while longer than the reach allows";
    expect(splitSpatialLead(dangling, 96)).toEqual({
      lead: "Here is a long sentence that describes the careful arrangement and the many small details of the",
      rest: "panels and keeps on going without any punctuation for quite a while longer than the reach allows",
    });
    expect(splitSpatialLead(dangling, 96, 160).lead)
      .toBe("Here is a long sentence that describes the careful arrangement and the many small details");
    // The reach is exclusive: a sentence ending exactly at it does not stretch the lead past it.
    const boundary = `${"x".repeat(20)} ${"y ".repeat(69)}z.${" tail".repeat(30)}`;
    expect(splitSpatialLead(boundary, 96, 160).lead.length).toBeLessThanOrEqual(160);
    const whole = "A short excerpt that ends inside the reach without any sentence break at all, so it stays whole";
    expect(splitSpatialLead(whole, 60, 160)).toEqual({ lead: whole, rest: "" });
    expect(spatialHeadline("I created a short PDF summary", pdf, 96, 160).lead.endsWith("dread.")).toBe(true);
  });

  test("shapes a tile by what the message is", () => {
    expect(spatialCardShape("Try again", 0)).toBe("strip");
    expect(spatialCardShape("Try again", 1)).toBe("visual");
    expect(spatialCardShape("x".repeat(97), 0)).toBe("pane");
    expect(spatialCardShape("x".repeat(96), 0)).toBe("strip");
  });
});

describe("spatial plain text and headlines", () => {
  test("drops markdown syntax without touching the words", () => {
    expect(plainSpatialText("I created **ostrava-winter-version.webp**. It's a `seasonal` [illustration](https://x), *not* a forecast.")).toBe(
      "I created ostrava-winter-version.webp. It's a seasonal illustration, not a forecast.",
    );
    expect(plainSpatialText("# Heading\n\n- item one\n- item two")).toBe("Heading - item one - item two");
    expect(plainSpatialText("a truncated **bold title*")).toBe("a truncated bold title");
    expect(plainSpatialText("snake_case_name stays and __strong__ goes")).toBe("snake_case_name stays and strong goes");
  });

  test("never says a thing twice: a title that repeats the excerpt gives way to its first phrase", () => {
    const summary = "I created a winter version of the Ostrava picture, with snowy rooftops: **file.webp**. Seasonal only.";
    expect(spatialHeadline("I created a winter version of the Ostrava picture, with snowy…", summary)).toEqual({
      lead: "I created a winter version of the Ostrava picture, with snowy rooftops:",
      rest: "file.webp. Seasonal only.",
    });
    expect(spatialHeadline("Assistant", "Try again")).toEqual({ lead: "Try again", rest: "" });
    expect(spatialHeadline("Related answer", "")).toEqual({ lead: "Related answer", rest: "" });
    expect(spatialHeadline("Assistant", "")).toEqual({ lead: "", rest: "" });
    expect(spatialHeadline("Related answer", "A prior conversation about John von Neumann.")).toEqual({
      lead: "Related answer",
      rest: "A prior conversation about John von Neumann.",
    });
    expect(spatialHeadline("Agent Run · running", "Waiting for the model.")).toEqual({
      lead: "Agent Run · running",
      rest: "Waiting for the model.",
    });
  });
});
