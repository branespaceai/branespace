import { afterEach, describe, expect, test, vi } from "vitest";
import { SpatialChrome } from "./chrome";

afterEach(() => { document.body.innerHTML = ""; });

describe("SpatialChrome annunciator", () => {
  test("renders one lamp per state with its reason, and the ring takes the master caution", () => {
    const abort = new AbortController();
    const container = document.createElement("section");
    document.body.append(container);
    const chrome = new SpatialChrome(container, abort.signal, vi.fn(), vi.fn());
    chrome.mount();
    chrome.setAnnunciator([
      { id: "index", label: "INDEX", state: "lit", reason: "Relevance work is still pending for this view." },
      { id: "approval", label: "APPR", state: "caution", reason: "A turn is waiting for your approval." },
    ]);
    const lamps = [...chrome.readout.querySelectorAll<HTMLElement>(".spatial-annunciator__lamp")];
    expect(lamps.map((lamp) => [lamp.dataset.lamp, lamp.dataset.state, lamp.textContent])).toEqual([
      ["index", "lit", "INDEX"],
      ["approval", "caution", "APPR"],
    ]);
    expect(lamps[1]?.title).toBe("A turn is waiting for your approval.");
    expect(chrome.readout.dataset.caution).toBe("true");
    chrome.setAnnunciator([{ id: "index", label: "INDEX", state: "off", reason: "Relevance index settled." }]);
    expect(chrome.readout.querySelectorAll(".spatial-annunciator__lamp")).toHaveLength(1);
    expect(chrome.readout.dataset.caution).toBe("false");
  });
});

describe("SpatialChrome instrument readout", () => {
  test("formats bearing and counts, turns the compass needle, and hides outside a scene", () => {
    const abort = new AbortController();
    const container = document.createElement("section");
    document.body.append(container);
    const chrome = new SpatialChrome(container, abort.signal, vi.fn(), vi.fn());
    chrome.mount();
    expect(chrome.readout.hidden).toBe(true);
    expect(chrome.readout.getAttribute("aria-hidden")).toBe("true");
    expect(chrome.hud.contains(chrome.readout)).toBe(true);

    chrome.setReadout({
      azimuthDegrees: -348,
      elevationDegrees: -15,
      distance: 14.25,
      messages: 12,
      related: 8,
      sources: { conversation: 4, module: 1, source: 0 }, indexing: false
    });
    expect(chrome.readout.hidden).toBe(false);
    const values = [...chrome.readout.querySelectorAll(".spatial-readout__value")].map((node) => node.textContent);
    expect(values).toEqual(["012°", "−15°", "14.3"]);
    expect(chrome.readout.querySelector(".spatial-readout__counts")?.textContent)
      .toBe("12 messages · 8 related in view · 4 conversations · 1 module");
    const needle = chrome.readout.querySelector(".spatial-readout__needle")?.parentElement;
    expect(needle?.getAttribute("transform")).toBe("rotate(12)");

    const singleConversation = { azimuthDegrees: 0, elevationDegrees: 4, distance: 9,
      messages: 1, related: 0, sources: { conversation: 1, module: 0, source: 0 } };
    chrome.setReadout({ ...singleConversation, indexing: true });
    expect(chrome.readout.querySelector(".spatial-readout__counts")?.textContent).toContain(" · indexing");
    chrome.setReadout({ ...singleConversation, indexing: false });
    expect([...chrome.readout.querySelectorAll(".spatial-readout__value")].map((node) => node.textContent))
      .toEqual(["000°", "+04°", "9.0"]);
    expect(chrome.readout.querySelector(".spatial-readout__counts")?.textContent)
      .toBe("1 message · 0 related in view · 1 conversation");

    chrome.setReadout(undefined);
    expect(chrome.readout.hidden).toBe(true);
    abort.abort();
  });
});
