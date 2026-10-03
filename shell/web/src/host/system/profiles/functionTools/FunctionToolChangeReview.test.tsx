import "../configuration/profileTestControls";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { CONNECTION, SOURCE, TOOL_OPTIONS, UUID } from "../../../../../test-support/functionTools";
import type { FunctionToolOption } from "../../../../contracts/functionTools/functionTools";
import type { SelectedFunctionTool } from "./FunctionToolSelectionFields";
import { FunctionToolChangeReview } from "./FunctionToolChangeReview";

const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.restoreAllMocks(); });
const choose = (option: FunctionToolOption, current = true): SelectedFunctionTool => ({ option, current });
function mount(saved: readonly FunctionToolOption[], selected: readonly SelectedFunctionTool[], ready = true) {
  const [current, setCurrent] = createSignal(selected);
  const [comparisonReady, setReady] = createSignal(ready);
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => <FunctionToolChangeReview saved={saved} selected={current()} comparisonReady={comparisonReady()}
    connectionLabels={[{ sourceId: SOURCE, connectionId: CONNECTION, label: "Work account" }]} />, host));
  const rows = (kind: string) => [...host.querySelectorAll<HTMLElement>(`[data-tool-change="${kind}"]`)];
  return { host, rows, setCurrent, setReady };
}

describe("non-authorizing tool change review", () => {
  test("groups explicit additions/removals by connection and renders untrusted text without HTML", () => {
    const context = mount([TOOL_OPTIONS[0]!], [choose(TOOL_OPTIONS[1]!)]);
    expect(context.rows("added")).toHaveLength(1);
    expect(context.rows("removed")).toHaveLength(1);
    expect(context.host.querySelector('section[aria-label="Work account"]')).not.toBeNull();
    expect(context.host.querySelector("script")).toBeNull();
    expect(context.host.textContent).toContain("<script>untrusted description</script>");
    expect(context.host.textContent).toContain("Permissions are reviewed separately");
    expect(context.host.querySelectorAll("input, select")).toHaveLength(0);
    expect(context.host.textContent).not.toContain("permissions allowed");
  });

  test("unchanged exact tool survives fresh binding IDs and stays collapsed", () => {
    const prior = TOOL_OPTIONS[1]!;
    const next = { ...prior, bindingId: UUID("f"), catalogOperationId: UUID("a") };
    const context = mount([prior], [choose(next)]);
    expect(context.rows("unchanged")).toHaveLength(1);
    expect(context.rows("changed")).toHaveLength(0);
    const disclosure = [...context.host.querySelectorAll("button")].find(item => item.textContent?.includes("Unchanged tools · 1"));
    expect(disclosure?.getAttribute("aria-expanded")).toBe("false");
  });

  test("shows public-field changes exactly, without inferring hidden digest causes", () => {
    const prior = { ...TOOL_OPTIONS[1]!, publicName: "list_items", publicDescription: "old_description" };
    const next: FunctionToolOption = { ...prior, publicName: "edit_items", publicDescription: "new_description",
      riskClass: "high", effectClass: "idempotent_write", dataEgressClass: "user_owned_remote",
      reviewDigest: `sha256:${"a".repeat(64)}` };
    const context = mount([prior], [choose(next)]);
    expect(context.rows("changed")).toHaveLength(1);
    const details = context.host.querySelector('table[aria-label="Changes to edit_items"]');
    expect(details?.textContent).toContain("list_items → edit_items");
    expect(details?.textContent).toContain("old_description → new_description");
    expect(details?.textContent).toContain("critical → high");
    expect(details?.textContent).toContain("unclassified external → idempotent write");
    expect(details?.textContent).toContain("external provider → user owned remote");
    expect(context.host.textContent).not.toContain("OAuth expired");
  });

  test.each(["reviewDigest", "selectionKey"] as const)("a changed %s at one exact target is a binding change", (key) => {
    const prior = TOOL_OPTIONS[1]!;
    const context = mount([prior], [choose({ ...prior, [key]: `sha256:${"b".repeat(64)}` })]);
    expect(context.rows("changed")).toHaveLength(1);
    expect(context.rows("unchanged")).toHaveLength(0);
    expect(context.host.textContent).toContain("Definition or access binding changed");
    expect(context.host.textContent).not.toContain("requires reauthorization");
  });

  test.each([
    { name: "account", change: { connectionId: `conn_${"c".repeat(32)}` } },
    { name: "source", change: { sourceId: "fixture.other.source" } },
    { name: "provider", change: { providerId: "fixture.other.default" } },
    { name: "tool", change: { remoteToolId: "other" } },
  ])("matching display names/digests never merge another $name", ({ change }) => {
    const prior = TOOL_OPTIONS[1]!;
    const context = mount([prior], [choose({ ...prior, ...change })]);
    expect(context.rows("added")).toHaveLength(1);
    expect(context.rows("removed")).toHaveLength(1);
    expect(context.rows("unchanged")).toHaveLength(0);
    expect(context.rows("changed")).toHaveLength(0);
  });

  test("unknown remote accounts cannot be called unchanged even with equal comparison digests", () => {
    const unknown = { ...TOOL_OPTIONS[1]!, connectionId: null };
    const context = mount([unknown], [choose(unknown)]);
    expect(context.rows("unknown")).toHaveLength(2);
    expect(context.rows("unchanged")).toHaveLength(0);
    expect(context.host.textContent).toContain("Connection not identified");
  });

  test("ambiguous bindings at one target are not silently paired", () => {
    const prior = TOOL_OPTIONS[1]!;
    const alternative = { ...prior, bindingId: UUID("e"), selectionKey: `sha256:${"e".repeat(64)}` };
    const context = mount([prior, alternative], [choose(prior)]);
    expect(context.rows("unknown")).toHaveLength(3);
    expect(context.rows("unchanged")).toHaveLength(0);
    expect(context.rows("removed")).toHaveLength(0);
    expect(context.host.textContent).toContain("Several bindings match this target");
  });

  test("unready or stale selection is unknown; a fresh comparison can update the presentation", () => {
    const prior = TOOL_OPTIONS[0]!;
    const context = mount([prior], [choose(prior)], false);
    expect(context.rows("unknown")).toHaveLength(1);
    context.setReady(true);
    expect(context.rows("unchanged")).toHaveLength(1);
    context.setCurrent([choose(prior, false)]);
    expect(context.rows("unknown")).toHaveLength(1);
    expect(context.rows("unchanged")).toHaveLength(0);
  });

  test("order changes are disclosed separately from unchanged definitions", () => {
    const context = mount(TOOL_OPTIONS, [...TOOL_OPTIONS].reverse().map(option => choose(option)));
    expect(context.rows("unchanged")).toHaveLength(2);
    expect(context.host.textContent).toContain("Selected tool order changed.");
    context.setCurrent(TOOL_OPTIONS.map(option => choose(option)));
    expect(context.host.textContent).not.toContain("Selected tool order changed.");
  });

  test("display differences cannot hide behind equal digests and inputs are never mutated", () => {
    const prior = Object.freeze({ ...TOOL_OPTIONS[0]! });
    const selected = Object.freeze([Object.freeze(choose(Object.freeze({ ...prior, publicName: "Changed display" })))]);
    const saved = Object.freeze([prior]);
    const context = mount(saved, selected);
    expect(context.rows("unchanged")).toHaveLength(0);
    expect(context.rows("changed")).toHaveLength(1);
    expect(prior.publicName).toBe(TOOL_OPTIONS[0]!.publicName);
    expect(selected).toHaveLength(1);
  });
});
