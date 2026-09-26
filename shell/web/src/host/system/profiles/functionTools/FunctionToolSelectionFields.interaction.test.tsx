import "../configuration/profileTestControls";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { CONNECTION, OPTIONS, SOURCE, TOOL_OPTIONS, UUID } from "../../../../../test-support/functionTools";
import type { FunctionToolOption } from "../../../../contracts/functionTools/functionTools";
import { FunctionToolSelectionFields, reconcileFunctionToolSelection, type SelectedFunctionTool } from "./FunctionToolSelectionFields";

const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.restoreAllMocks(); });

function mount(selectedOptions: readonly SelectedFunctionTool[], options: readonly FunctionToolOption[]) {
  const [selected, setSelected] = createSignal(selectedOptions);
  const host = document.createElement("div"); document.body.append(host);
  disposers.push(render(() => <FunctionToolSelectionFields options={{ ...OPTIONS, options }}
    catalogs={[{ sourceId: SOURCE, connectionId: CONNECTION, operationId: UUID("9"), label: "Renamed connection" }]}
    selected={selected()} fresh disabled={false} canLoad loading={false} onLoad={vi.fn()} onChange={setSelected} />, host));
  const checkboxes = () => [...host.querySelectorAll<HTMLInputElement>('tbody input[type="checkbox"]')];
  const all = () => host.querySelector<HTMLInputElement>('thead input[type="checkbox"]')!;
  return { host, selected, checkboxes, all };
}

describe("explicit replacement of changed profile tools", () => {
  test.each([
    { label: "OAuth authorization generation", changedConnection: false },
    { label: "connection revision", changedConnection: true },
  ])(
    "replaces only explicitly selected current tools after the $label changes, preserving review order",
    ({ changedConnection }) => {
      // OAuth changes reviewed content; a connection edit also changes selection_key.
      const previous = ["docs", "execute", "search"].map((name, index) => ({
        ...TOOL_OPTIONS[1]!, remoteToolId: name, publicName: name,
        bindingId: UUID(String(index + 1)), selectionKey: `sha256:${String(index + 1).repeat(64)}`,
      }));
      const current = previous.map((option, index) => ({ ...option, publicName: `${option.publicName} updated`,
        bindingId: UUID(String(index + 5)),
        selectionKey: changedConnection ? `sha256:${String(index + 5).repeat(64)}` : option.selectionKey,
        reviewDigest: `sha256:${String(index + 7).repeat(64)}`, catalogOperationId: UUID("a"),
      }));
      const saved = [previous[0]!, TOOL_OPTIONS[0]!, previous[1]!, previous[2]!].map(option => ({ option, current: false }));
      const reconciled = reconcileFunctionToolSelection(saved, current);
      expect(reconciled).toEqual(saved);
      const context = mount(reconciled, [current[2]!, current[0]!, current[1]!]);
      expect(context.checkboxes().every(item => !item.checked)).toBe(true);
      context.checkboxes()[0]!.click();
      expect(context.selected()).toEqual([saved[0], saved[1], saved[2], { option: current[2], current: true }]);
      context.all().click();
      expect(context.selected()).toEqual([
        { option: current[0], current: true }, saved[1],
        { option: current[1], current: true }, { option: current[2], current: true },
      ]);
      expect(context.host.querySelectorAll(".function-tool-selected li")).toHaveLength(4);
      expect(context.all().checked).toBe(true);
    },
  );

  test.each([
    { label: "another account", change: { connectionId: `conn_${"c".repeat(32)}` } },
    { label: "an unknown saved account", change: { connectionId: null } },
    { label: "another source", change: { sourceId: UUID("c") } },
    { label: "another provider", change: { providerId: "fixture.other" } },
    { label: "another tool with the same displayed name", change: { remoteToolId: "different-tool" } },
    { label: "a different projection", change: { projectionId: "different-projection" } },
  ])("does not replace $label when display labels collide", ({ change }) => {
    const previous = { ...TOOL_OPTIONS[1]!, ...change };
    const option = { ...TOOL_OPTIONS[1]!, bindingId: UUID("f"), selectionKey: `sha256:${"f".repeat(64)}` };
    const context = mount([{ option: previous, current: false }], [option]);
    context.checkboxes()[0]!.click();
    expect(context.selected()).toEqual([{ option: previous, current: false }, { option, current: true }]);
  });

  test("keeps distinct current choices for the same tool instead of guessing a replacement", () => {
    const previous = TOOL_OPTIONS[1]!;
    const options = ["d", "e"].map(digit => ({ ...previous, bindingId: UUID(digit), selectionKey: `sha256:${digit.repeat(64)}` }));
    const context = mount([{ option: previous, current: false }], options);
    context.all().click();
    expect(context.selected()).toEqual([{ option: previous, current: false }, ...options.map(option => ({ option, current: true }))]);
  });

  test("keeps ambiguous prior choices and current selections with distinct bindings", () => {
    const previous = TOOL_OPTIONS[1]!;
    const other = { ...previous, bindingId: UUID("d"), selectionKey: `sha256:${"d".repeat(64)}` };
    const option = { ...previous, bindingId: UUID("f"), selectionKey: `sha256:${"f".repeat(64)}` };
    for (const current of [false, true]) {
      const selected = [{ option: previous, current: false }, { option: other, current }];
      const context = mount(selected, [option]);
      context.checkboxes()[0]!.click();
      expect(context.selected()).toEqual([...selected, { option, current: true }]);
    }
  });

  test("allows replacements at the 32-tool limit without adding a 33rd tool", () => {
    const previous = Array.from({ length: 32 }, (_, index) => ({ ...TOOL_OPTIONS[1]!,
      remoteToolId: `tool-${index}`, publicName: `Tool ${index}`,
      bindingId: `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
      selectionKey: `sha256:${String(index).padStart(64, "0")}`,
    }));
    const options = previous.map(option => ({ ...option, bindingId: option.bindingId.replace(/^0/, "1"),
      selectionKey: option.selectionKey.replace(/:0/, ":a"), reviewDigest: `sha256:${"b".repeat(64)}` }));
    const context = mount(previous.map(option => ({ option, current: false })), options);
    expect(context.checkboxes()[0]!.disabled).toBe(false);
    expect(context.all().disabled).toBe(false);
    context.all().click();
    expect(context.selected()).toEqual(options.map(option => ({ option, current: true })));
  });
});
