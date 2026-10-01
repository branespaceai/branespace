import { describe, expect, test } from "vitest";
import { plainSpatialText, spatialCardShape, spatialHeadline, splitSpatialLead } from "./dom";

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
