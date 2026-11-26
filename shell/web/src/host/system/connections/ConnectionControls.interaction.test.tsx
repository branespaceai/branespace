import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { ConnectionCheckbox, ConnectionDisclosure, ConnectionSelect, ConnectionTextField } from "./ConnectionControls";
import { SchemaFields, schemaValuesIssue } from "../../ui/SchemaFields";
import { chooseConnectionOption, openConnectionDisclosure } from "../../../../test-support/connectionControls";
import type { JsonValue } from "../../../contracts/plugins/pluginSettings";

const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); });

test("service choices support keyboard selection, retain the selected value, and close on Escape", async () => {
  const changed = vi.fn();
  disposers.push(render(() => {
    const [value, setValue] = createSignal("");
    return <ConnectionSelect label="Service" value={value()} options={[{ value: "one", label: "First service" }, { value: "two", label: "Second service" }]}
      onChange={next => { setValue(next); changed(next); }} />;
  }, document.body));
  await chooseConnectionOption(document.body, "Service", "two");
  expect(changed).toHaveBeenLastCalledWith("two");
  await chooseConnectionOption(document.body, "Service", "two");
  expect(changed).not.toHaveBeenCalledWith("");
  const trigger = document.querySelector<HTMLButtonElement>('[aria-label="Service"]')!;
  trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  await vi.waitFor(() => expect(document.querySelector('[role="listbox"]')).not.toBeNull());
  document.querySelector('[role="listbox"]')!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  await vi.waitFor(() => expect(trigger.getAttribute("aria-expanded")).toBe("false"));
  expect(trigger.textContent).toContain("Second service");
});

test("accordion drafts survive collapse and required fields report an associated error after blur", () => {
  disposers.push(render(() => {
    const [value, setValue] = createSignal("");
    return <ConnectionDisclosure title="Advanced connection">
      <ConnectionTextField label="Account name" required value={value()} onChange={setValue} />
    </ConnectionDisclosure>;
  }, document.body));
  openConnectionDisclosure(document.body, "Advanced connection");
  const input = document.querySelector<HTMLInputElement>('[aria-label="Account name"]')!;
  expect(input.getAttribute("aria-invalid")).not.toBe("true");
  input.focus(); input.blur();
  expect(input.getAttribute("aria-invalid")).toBe("true");
  expect(document.getElementById(input.getAttribute("aria-describedby")!)?.textContent).toBe("Account name is required.");
  input.value = "Work"; input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(input.getAttribute("aria-invalid")).not.toBe("true");
  openConnectionDisclosure(document.body, "Advanced connection");
  expect(document.querySelector('.br-accordion__trigger')?.getAttribute("aria-expanded")).toBe("false");
  openConnectionDisclosure(document.body, "Advanced connection");
  expect(document.querySelector<HTMLInputElement>('[aria-label="Account name"]')?.value).toBe("Work");
});

test("checkbox labels toggle their value and plugin numeric fields use bounded increment controls", () => {
  const checked = vi.fn();
  const schema = { properties: { attempts: { type: "integer", minimum: 1, maximum: 3 } }, required: ["attempts"] };
  let settings: () => Record<string, JsonValue> = () => ({});
  disposers.push(render(() => {
    const [value, setValue] = createSignal<Record<string, JsonValue>>({ attempts: 1 });
    settings = value;
    return <><ConnectionCheckbox label="Show deleted" checked={false} onChange={checked} />
      <SchemaFields schema={schema} values={value()} onChange={setValue} /></>;
  }, document.body));
  document.querySelector<HTMLLabelElement>('.br-checkbox label')!.click();
  expect(checked).toHaveBeenCalledWith(true);
  const increment = document.querySelector<HTMLButtonElement>('[aria-label="Increase attempts"]')!;
  increment.click(); increment.click(); increment.click();
  expect(settings()).toEqual({ attempts: 3 });
  expect(increment.disabled).toBe(true);
  expect(schemaValuesIssue(schema, settings())).toBeUndefined();
});

test("an optional numeric setting stays blank until entered and can be cleared without becoming zero", () => {
  const changed = vi.fn();
  let settings: () => Record<string, JsonValue> = () => ({});
  disposers.push(render(() => {
    const [value, setValue] = createSignal<Record<string, JsonValue>>({});
    settings = value;
    return <SchemaFields schema={{ properties: { limit: { type: "number" } } }} values={value()}
      onChange={next => { setValue(next); changed(next); }} />;
  }, document.body));
  const input = document.querySelector<HTMLInputElement>('[aria-label="Limit"]')!;
  expect(input.value).toBe("");
  expect(changed).not.toHaveBeenCalled();
  input.value = "0"; input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(settings()).toEqual({ limit: 0 });
  expect(input.value).toBe("0");
  input.value = "2.5"; input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(settings()).toEqual({ limit: 2.5 });
  input.value = ""; input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(settings()).toEqual({});
  expect(input.value).toBe("");
  document.querySelector<HTMLButtonElement>('[aria-label="Increase limit"]')!.click();
  expect(settings()).toEqual({ limit: 1 });
});
