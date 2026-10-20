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

function input(host: HTMLElement, label: string): HTMLInputElement {
  return host.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
}

describe("function-tool selection and review", () => {
  // This full DOM boundary fixture exceeds five seconds on the hosted runner.
  test("shows every returned tool while enforcing the 32-selection limit and explicit review", () => {
    const tools = Array.from({ length: 40 }, (_, index) => ({ ...TOOL_OPTIONS[0]!,
      bindingId: `00000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`,
      projectionId: `fixture.tool.${index + 1}`, selectionKey: `sha256:${String(index + 1).padStart(64, "0")}`,
      publicName: `Tool ${index + 1}`, publicDescription: "Long description ".repeat(100),
    }));
    const [selected, setSelected] = createSignal<readonly SelectedFunctionTool[]>([]);
    const [available, setAvailable] = createSignal(tools);
    const host = document.createElement("div"); document.body.append(host);
    disposers.push(render(() => <FunctionToolSelectionFields options={{ ...OPTIONS, options: available() }} catalogs={[]}
      selected={selected()} fresh={true} disabled={false} canLoad={true} loading={false}
      onLoad={vi.fn()} onChange={setSelected} />, host));
    expect(host.querySelectorAll('tbody input[type="checkbox"]')).toHaveLength(40);
    expect(host.querySelector('.function-tool-description')).toBeNull();
    for (let index = 1; index <= 32; index++) input(host, `Select tool Tool ${index}`).click();
    expect(selected()).toHaveLength(32);
    expect(input(host, "Select tool Tool 33").disabled).toBe(true);
    input(host, "Select tool Tool 1").click();
    expect(input(host, "Select tool Tool 33").disabled).toBe(false);
    input(host, "Select tool Tool 33").click();
    expect(selected().at(-1)!.option.bindingId).toBe(tools[32]!.bindingId);
    setSelected(selected().map((item) => ({ ...item, current: false })));
    setAvailable(tools.map((item) => ({ ...item, bindingId: item.bindingId.replace(/^0/, "1") })));
    expect(input(host, "Select tool Tool 2").checked).toBe(false);
    expect(input(host, "Select tool Tool 2").disabled).toBe(false);
    input(host, "Select tool Tool 2").click();
    expect(selected()).toHaveLength(32);
    expect(selected()[0]).toEqual({ option: available()[1], current: true });
    expect(host.querySelector('.function-tool-selected-details .br-accordion__trigger')?.getAttribute('aria-expanded')).toBe('true');
  }, 15_000);

  test("an empty loaded account does not imply another saved account was checked", () => {
    const otherConnection = `conn_${"c".repeat(32)}`;
    const labels = [{ sourceId: SOURCE, connectionId: CONNECTION, label: "Work account" },
      { sourceId: SOURCE, connectionId: otherConnection, label: "Personal account" }];
    const selected = [{ option: { ...TOOL_OPTIONS[1]!, catalogOperationId: null }, current: false },
      { option: { ...TOOL_OPTIONS[1]!, connectionId: otherConnection, catalogOperationId: null,
        bindingId: UUID("e"), selectionKey: `sha256:${"e".repeat(64)}` }, current: false }];
    const changed = vi.fn();
    const host = document.createElement("div"); document.body.append(host);
    disposers.push(render(() => <FunctionToolSelectionFields options={{ ...OPTIONS, options: [] }}
      catalogs={[{ ...labels[0]!, operationId: UUID("9") }]} connectionLabels={labels}
      selected={selected} fresh disabled={false} canLoad loading={false} onLoad={vi.fn()} onChange={changed} />, host));
    const rows = [...host.querySelectorAll(".function-tool-selected li")];
    expect(rows).toHaveLength(2);
    expect(rows[0]!.textContent).toContain("Work account · Needs review");
    expect(rows[1]!.textContent).toContain("Personal account · Not checked yet");
    expect(host.textContent).not.toContain("0 available");
    expect(host.textContent).not.toContain("No compatible tools");
    expect(changed).not.toHaveBeenCalled();
  });

  test.each([
    { label: "another connection", previous: { ...TOOL_OPTIONS[1]!, connectionId: `conn_${"c".repeat(32)}` } },
    { label: "a saved binding for a different account", previous: { ...TOOL_OPTIONS[1]!, connectionId: null, selectionKey: `sha256:${"a".repeat(64)}` } },
    { label: "another source", previous: { ...TOOL_OPTIONS[1]!, sourceId: UUID("a") } },
    { label: "another provider", previous: { ...TOOL_OPTIONS[1]!, providerId: "fixture.other" } },
    { label: "another remote tool with the same name", previous: { ...TOOL_OPTIONS[1]!, remoteToolId: "other" } },
    { label: "a typed tool with the same name", previous: { ...TOOL_OPTIONS[0]!, publicName: TOOL_OPTIONS[1]!.publicName } },
  ])("reviewing a current row does not replace a selection from $label", ({ previous }) => {
    const option = { ...TOOL_OPTIONS[1]!, bindingId: UUID("f") };
    const [selected, setSelected] = createSignal<readonly SelectedFunctionTool[]>([{ option: previous, current: false }]);
    const host = document.createElement("div"); document.body.append(host);
    disposers.push(render(() => <FunctionToolSelectionFields options={{ ...OPTIONS, options: [option] }} catalogs={[]}
      selected={selected()} fresh disabled={false} canLoad loading={false}
      onLoad={vi.fn()} onChange={setSelected} />, host));
    input(host, "Select tool Remote lookup").click();
    expect(selected()).toEqual([{ option: previous, current: false }, { option, current: true }]);
  });

  test("an explicit row choice removes duplicate stale entries already left in an open draft", () => {
    const previous = TOOL_OPTIONS[1]!;
    const option = { ...previous, bindingId: UUID("f"), catalogOperationId: UUID("e") };
    const [selected, setSelected] = createSignal<readonly SelectedFunctionTool[]>([
      { option: previous, current: false },
      { option: TOOL_OPTIONS[0]!, current: true },
      { option: { ...previous, bindingId: UUID("d") }, current: false },
    ]);
    const host = document.createElement("div"); document.body.append(host);
    disposers.push(render(() => <FunctionToolSelectionFields options={{ ...OPTIONS, options: [option] }} catalogs={[]}
      selected={selected()} fresh disabled={false} canLoad loading={false}
      onLoad={vi.fn()} onChange={setSelected} />, host));
    expect(selected()).toHaveLength(3);
    input(host, "Select tool Remote lookup").click();
    expect(selected()).toEqual([{ option, current: true }, { option: TOOL_OPTIONS[0], current: true }]);
    input(host, "Select tool Remote lookup").click();
    expect(selected()).toEqual([{ option: TOOL_OPTIONS[0], current: true }]);
  });

  test("keeps same-named definitions and separate connections distinguishable without merging selections", () => {
    const secondConnection = `conn_${"c".repeat(32)}`;
    const tools = [
      TOOL_OPTIONS[0]!,
      {
        ...TOOL_OPTIONS[0]!,
        bindingId: UUID("a"),
        projectionId: "fixture.notes.read.recent", selectionKey: `sha256:${"a".repeat(64)}`,
      },
      TOOL_OPTIONS[1]!,
      {
        ...TOOL_OPTIONS[1]!,
        bindingId: UUID("b"),
        connectionId: secondConnection, selectionKey: `sha256:${"b".repeat(64)}`,
        catalogOperationId: UUID("c"),
      },
    ];
    const [selected, setSelected] = createSignal<
      readonly SelectedFunctionTool[]
    >([]);
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(
      render(
        () => (
          <FunctionToolSelectionFields
            options={{ ...OPTIONS, options: tools }}
            selected={selected()}
            fresh={true}
            disabled={false}
            canLoad={true}
            loading={false}
            onLoad={vi.fn()}
            onChange={setSelected}
            catalogs={[
              {
                operationId: UUID("9"),
                sourceId: SOURCE,
                connectionId: CONNECTION,
                label: "Fixture MCP · Personal",
              },
              {
                operationId: UUID("c"),
                sourceId: SOURCE,
                connectionId: secondConnection,
                label: "Fixture MCP · Work",
              },
            ]}
          />
        ),
        host,
      ),
    );
    const checkboxes = [
      ...host.querySelectorAll<HTMLInputElement>("tbody input[type=checkbox]"),
    ];
    expect(
      new Set(checkboxes.map((item) => item.getAttribute("aria-label"))).size,
    ).toBe(4);
    expect(host.querySelectorAll(".function-tool-source-group")).toHaveLength(
      3,
    );
    expect(host.textContent).toContain("Fixture MCP · Work");
    const details = [...host.querySelectorAll<HTMLButtonElement>('.function-tool-grid button[aria-label^="Details for"]')];
    details[1]!.click();
    expect(host.textContent).toContain("fixture.notes.read.recent");
    details[3]!.click();
    expect(host.textContent).toContain(secondConnection);
    checkboxes[1]!.click();
    checkboxes[3]!.click();
    expect(selected().map((item) => item.option.bindingId)).toEqual([
      UUID("a"),
      UUID("b"),
    ]);
    expect(checkboxes[0]!.checked).toBe(false);
    expect(checkboxes[2]!.checked).toBe(false);
  });

});
