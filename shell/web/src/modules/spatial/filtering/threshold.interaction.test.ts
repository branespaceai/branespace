import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DEFAULT_COSINE_THRESHOLD, mountCosineThreshold } from "./threshold";
import { bindUiTooltips } from "../../../host/ui/tooltipOverlay";

const disposers: Array<() => void> = [];
beforeEach(() => {
  const setProperty = CSSStyleDeclaration.prototype.setProperty;
  // Before its thumb registers, Kobalte briefly writes calc(NaN%). Browsers
  // ignore this invalid length; jsdom 29's CSS parser throws instead.
  vi.spyOn(CSSStyleDeclaration.prototype, "setProperty").mockImplementation(function (
    this: CSSStyleDeclaration, property, value, priority,
  ) {
    if (value === "calc(NaN%)") return;
    setProperty.call(this, property, value, priority);
  });
});
afterEach(() => {
  for (const dispose of disposers.splice(0)) dispose();
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

function mount() {
  const root = document.createElement("div");
  document.body.append(root);
  const onChange = vi.fn();
  const dispose = mountCosineThreshold(root, onChange, "related-particles");
  disposers.push(dispose);
  return { root, onChange, dispose, thumb: root.querySelector<HTMLElement>('[role="slider"]')! };
}

function key(thumb: HTMLElement, key: string) {
  thumb.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
}

describe("spatial cosine threshold", () => {
  it("starts at 0.64 with a named, keyboard-operable Kobalte slider", () => {
    const { root, thumb, onChange } = mount();
    expect(DEFAULT_COSINE_THRESHOLD).toBe(0.64);
    expect(thumb.getAttribute("aria-valuenow")).toBe("0.64");
    expect(thumb.getAttribute("aria-controls")).toBe("related-particles");
    expect(thumb.getAttribute("aria-orientation")).toBe("vertical");
    expect(thumb.dataset.uiTooltip).toBe("Minimum relevance: ≥ 0.64");
    expect(document.getElementById(thumb.getAttribute("aria-labelledby")!)?.textContent).toBe("Minimum relevance");
    expect(root.querySelector(".spatial-threshold__value")?.textContent).toBe("≥ 0.64");
    expect(onChange).not.toHaveBeenCalled();

    thumb.focus();
    key(thumb, "ArrowUp");
    expect(onChange).toHaveBeenLastCalledWith(0.65);
    expect(root.querySelector(".spatial-threshold__value")?.textContent).toBe("≥ 0.65");
    expect(document.activeElement).toBe(thumb);
    expect(thumb.dataset.uiTooltip).toBe("Minimum relevance: ≥ 0.65");
    key(thumb, "ArrowDown");
    expect(onChange).toHaveBeenLastCalledWith(0.64);
  });

  it("supports the full cosine range and bounds keyboard changes", () => {
    const { root, thumb, onChange } = mount();
    expect(thumb.getAttribute("aria-valuemin")).toBe("-1");
    expect(thumb.getAttribute("aria-valuemax")).toBe("1");
    thumb.focus();
    key(thumb, "Home");
    expect(onChange).toHaveBeenLastCalledWith(-1);
    expect(root.querySelector(".spatial-threshold__value")?.textContent).toBe("≥ -1.00");
    key(thumb, "ArrowDown");
    expect(Number(thumb.getAttribute("aria-valuenow"))).toBe(-1);
    key(thumb, "End");
    expect(onChange).toHaveBeenLastCalledWith(1);
    key(thumb, "ArrowUp");
    expect(Number(thumb.getAttribute("aria-valuenow"))).toBe(1);
    expect(root.querySelector(".spatial-threshold__value")?.textContent).toBe("≥ 1.00");
  });

  it("updates the visible tooltip while keyboard focus remains on the slider", async () => {
    const { root, thumb } = mount();
    const binding = bindUiTooltips(root, { enterDelayMs: 0 });
    disposers.push(() => binding.dispose());
    thumb.focus();
    const tooltip = document.getElementById(binding.descriptionId)!;
    await vi.waitFor(() => expect(tooltip.getAttribute("aria-hidden")).toBe("false"));
    expect(tooltip.textContent).toBe("Minimum relevance: ≥ 0.64");
    key(thumb, "ArrowUp");
    await vi.waitFor(() => expect(tooltip.textContent).toBe("Minimum relevance: ≥ 0.65"));
    expect(document.activeElement).toBe(thumb);
  });

  it("disposes the mounted controls without leaking state into another pane", () => {
    const first = mount();
    first.thumb.focus();
    key(first.thumb, "ArrowUp");
    const previousCalls = first.onChange.mock.calls.length;
    first.dispose();
    expect(first.root.childElementCount).toBe(0);
    const second = mount();
    expect(second.thumb.getAttribute("aria-valuenow")).toBe("0.64");
    second.thumb.focus();
    key(second.thumb, "ArrowDown");
    expect(second.onChange).toHaveBeenLastCalledWith(0.63);
    expect(first.onChange).toHaveBeenCalledTimes(previousCalls);
  });
});
