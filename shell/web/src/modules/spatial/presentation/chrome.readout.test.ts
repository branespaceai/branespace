import { afterEach, describe, expect, test, vi } from "vitest";
import { SpatialChrome } from "./chrome";

afterEach(() => { document.body.innerHTML = ""; });

describe("SpatialChrome instrument readout", () => {
  test("formats bearing and counts, turns the compass needle, and hides outside a scene", () => {
    const abort = new AbortController();
    const container = document.createElement("section");
    document.body.append(container);
    const chrome = new SpatialChrome(container, abort.signal, vi.fn(), vi.fn());
    chrome.mount();
    expect(chrome.readout.hidden).toBe(true);
    expect(chrome.readout.getAttribute("aria-hidden")).toBe("true");
    expect(chrome.readout.parentElement).toBe(chrome.root);

    chrome.setReadout({
      azimuthDegrees: -348,
      elevationDegrees: -15,
      distance: 14.25,
      messages: 12,
      related: 8,
      sources: 1,
    });
    expect(chrome.readout.hidden).toBe(false);
    const values = [...chrome.readout.querySelectorAll(".spatial-readout__value")].map((node) => node.textContent);
    expect(values).toEqual(["012°", "−15°", "14.3"]);
    expect(chrome.readout.querySelector(".spatial-readout__counts")?.textContent)
      .toBe("12 messages · 8 related · 1 source");
    const needle = chrome.readout.querySelector(".spatial-readout__needle")?.parentElement;
    expect(needle?.getAttribute("transform")).toBe("rotate(12)");

    chrome.setReadout({ azimuthDegrees: 0, elevationDegrees: 4, distance: 9, messages: 1, related: 0, sources: 0 });
    expect([...chrome.readout.querySelectorAll(".spatial-readout__value")].map((node) => node.textContent))
      .toEqual(["000°", "+04°", "9.0"]);
    expect(chrome.readout.querySelector(".spatial-readout__counts")?.textContent)
      .toBe("1 message · 0 related · 0 sources");

    chrome.setReadout(undefined);
    expect(chrome.readout.hidden).toBe(true);
    abort.abort();
  });
});
