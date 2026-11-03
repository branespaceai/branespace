import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import { SchemaFields, jsonObject, schemaDefaults, schemaFields, schemaValuesIssue } from "./SchemaFields";

const disposers: (() => void)[] = [];
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => {
  disposers.splice(0).forEach(dispose => dispose());
  document.body.replaceChildren();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function mount(schema: JsonValue, initial: Record<string, JsonValue> = {}, showDefaultHints = false) {
  const [values, setValues] = createSignal(initial);
  const changed = vi.fn((next: Record<string, JsonValue>) => setValues(next));
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(render(() => <SchemaFields schema={schema} values={values()} onChange={changed} showDefaultHints={showDefaultHints} />, host));
  return { host, values, changed };
}

function input(host: HTMLElement, label: string): HTMLInputElement {
  const field = host.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`);
  expect(field, `Input ${label}`).not.toBeNull();
  return field!;
}

function associatedText(field: HTMLElement): string {
  return (field.getAttribute("aria-describedby") ?? "").split(/\s+/)
    .map(id => document.getElementById(id)?.textContent ?? "").join(" ");
}

test("schema helpers keep only supplied fields and preserve explicit false, zero and empty defaults", () => {
  const schema: JsonValue = { properties: {
    enabled: { type: "boolean", default: false },
    threshold: { type: "number", default: 0 },
    caption: { type: "string", default: "" },
    endpoint: { type: "string" },
    invalid: null,
  } };
  expect(schemaFields(schema).map(([name]) => name)).toEqual(["enabled", "threshold", "caption", "endpoint"]);
  expect(schemaDefaults(schema)).toEqual({ enabled: false, threshold: 0, caption: "" });
  expect(schemaDefaults({ properties: { computer_allowance: { type: "integer" } } })).toEqual({});
  expect(schemaFields(null)).toEqual([]);
  expect(schemaFields({ properties: [] })).toEqual([]);
  expect(jsonObject({})).toBe(true);
  expect(jsonObject(null)).toBe(false);
  expect(jsonObject([])).toBe(false);
});

test("validation respects declared scalar types, required values, numeric bounds and enum membership", () => {
  const schema: JsonValue = { properties: {
    enabled: { type: "boolean" },
    attempts: { type: "integer", minimum: 0, maximum: 3 },
    mode: { type: "number", enum: [0, 2] },
  }, required: ["enabled", "attempts", "mode"] };
  const valid = { enabled: false, attempts: 0, mode: 0 };
  expect(schemaValuesIssue(schema, valid)).toBeUndefined();
  expect(schemaValuesIssue(schema, { ...valid, enabled: "false" })).toBe("Enabled has an invalid value.");
  expect(schemaValuesIssue(schema, { enabled: false, mode: 0 })).toBe("Attempts is required.");
  for (const attempts of [-1, 4, 1.5, Number.POSITIVE_INFINITY]) {
    expect(schemaValuesIssue(schema, { ...valid, attempts })).toBe("Check the value of attempts.");
  }
  expect(schemaValuesIssue(schema, { ...valid, mode: 1 })).toBe("Choose a value for mode.");
  expect(schemaValuesIssue({ properties: { name: { type: "string", title: "Display name", minLength: 2 } } }, { name: "A" }))
    .toBe("Check the length of display name.");
});

test("string length counts Unicode scalar values at exact and exceeded schema bounds", () => {
  const schema: JsonValue = { properties: { notes: { type: "string", minLength: 2, maxLength: 8192 } } };
  expect(schemaValuesIssue(schema, { notes: "😀".repeat(8192) })).toBeUndefined();
  expect(schemaValuesIssue(schema, { notes: "😀".repeat(8193) })).toBe("Check the length of notes.");
  expect(schemaValuesIssue(schema, { notes: "😀" })).toBe("Check the length of notes.");
  expect(schemaValuesIssue(schema, { notes: "😀a" })).toBeUndefined();
  for (const notes of ["x\ud800", "\udfffy"]) {
    expect(schemaValuesIssue(schema, { notes })).toBe("Notes contains an invalid character.");
  }
});

test("multiline emoji input is valid at the character limit and invalid only after exceeding it", () => {
  const { host, values } = mount({ properties: { notes: { type: "string", maxLength: 8192,
    "x-branespace-ui": "multiline" } } });
  const notes = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="Notes"]')!;
  expect(notes.hasAttribute("maxlength")).toBe(false);
  notes.value = "😀".repeat(8192);
  notes.dispatchEvent(new Event("input", { bubbles: true }));
  expect(values().notes).toBe(notes.value);
  expect(notes.getAttribute("aria-invalid")).not.toBe("true");
  notes.value += "😀";
  notes.dispatchEvent(new Event("input", { bubbles: true }));
  expect(notes.getAttribute("aria-invalid")).toBe("true");
  expect(associatedText(notes)).toContain("Check the length of notes.");
});

test("rendering uses caller values without applying schema defaults or interpreting a field name", () => {
  const { host, values, changed } = mount({ properties: {
    endpoint: { type: "string", default: "Declared recommendation" },
    display_name: { type: "string", title: "Display name" },
  } }, { display_name: "Saved value", retained: "unrelated value" });
  const endpoint = input(host, "Endpoint");
  expect(endpoint.value).toBe("");
  expect(input(host, "Display name").value).toBe("Saved value");
  expect(changed).not.toHaveBeenCalled();
  endpoint.value = "Chosen value";
  endpoint.dispatchEvent(new Event("input", { bubbles: true }));
  expect(values()).toEqual({ endpoint: "Chosen value", display_name: "Saved value", retained: "unrelated value" });
  expect(host.textContent).not.toContain("Server URL");
});

test("default hints display declared values without submitting them or replacing explicit values", () => {
  const { host, values, changed } = mount({ properties: {
    endpoint: { type: "string", default: "http://127.0.0.1:11434" },
    budget: { type: "integer", default: 8 },
    zero: { type: "number", default: 0 },
    custom: { type: "string", default: "Suggested" },
    unset: { type: "string" },
  } }, { custom: "Saved" }, true);
  expect(input(host, "Endpoint").placeholder).toBe("Default: http://127.0.0.1:11434");
  expect(input(host, "Budget").placeholder).toBe("Default: 8");
  expect(input(host, "Zero").placeholder).toBe("Default: 0");
  expect(input(host, "Unset").placeholder).toBe("");
  expect(input(host, "Endpoint").value).toBe("");
  expect(input(host, "Budget").value).toBe("");
  expect(input(host, "Custom").value).toBe("Saved");
  expect(changed).not.toHaveBeenCalled();
  input(host, "Custom").value = "Edited";
  input(host, "Custom").dispatchEvent(new Event("input", { bubbles: true }));
  expect(values()).toEqual({ custom: "Edited" });
});

test("declared multiline defaults stay inherited until edited and reset removes only the override", () => {
  const schema: JsonValue = { properties: {
    notes: { type: "string", title: "Notes", description: "Guidance for this module.", default: "Default\ntext",
      minLength: 1, maxLength: 40, "x-branespace-ui": "multiline" },
    label: { type: "string", default: "Ordinary default" },
  } };
  expect(schemaDefaults(schema)).toEqual({ label: "Ordinary default" });
  const { host, values, changed } = mount(schema, { retained: "Keep this" });
  const notes = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="Notes"]')!;
  const reset = host.querySelector<HTMLButtonElement>('[aria-label="Use plugin default for notes"]')!;
  expect(notes.value).toBe("Default\ntext");
  expect(associatedText(notes)).toContain("Guidance for this module.");
  expect(host.textContent).toContain("Plugin default");
  expect(reset.disabled).toBe(true);
  expect(changed).not.toHaveBeenCalled();
  notes.value = "Chosen\ntext";
  notes.dispatchEvent(new Event("input", { bubbles: true }));
  expect(values()).toEqual({ notes: "Chosen\ntext", retained: "Keep this" });
  expect(host.textContent).toContain("Custom");
  expect(reset.disabled).toBe(false);
  notes.value = "";
  notes.dispatchEvent(new Event("input", { bubbles: true }));
  expect(values()).toEqual({ notes: "", retained: "Keep this" });
  expect(notes.getAttribute("aria-invalid")).toBe("true");
  reset.click();
  expect(values()).toEqual({ retained: "Keep this" });
  expect(notes.value).toBe("Default\ntext");
  expect(notes.getAttribute("aria-invalid")).not.toBe("true");
});

test("required multiline fields use explicit defaults and never offer an unset reset", () => {
  const schema: JsonValue = { properties: { notes: {
    type: "string", title: "Notes", default: "Required\ndefault", "x-branespace-ui": "multiline",
  } }, required: ["notes"] };
  expect(schemaDefaults(schema)).toEqual({ notes: "Required\ndefault" });
  const { host } = mount(schema, schemaDefaults(schema));
  const notes = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="Notes"]')!;
  expect(notes.value).toBe("Required\ndefault");
  expect(notes.getAttribute("aria-required")).toBe("true");
  expect(host.querySelector('[aria-label="Use plugin default for notes"]')).toBeNull();
});

test("an explicit override equal to the default still remains custom", () => {
  const { host, values, changed } = mount({ properties: { notes: {
    type: "string", default: "Same text", "x-branespace-ui": "multiline",
  } } }, { notes: "Same text" });
  expect(host.textContent).toContain("Custom");
  expect(host.querySelector<HTMLButtonElement>('[aria-label="Use plugin default for notes"]')!.disabled).toBe(false);
  expect(values()).toEqual({ notes: "Same text" });
  expect(changed).not.toHaveBeenCalled();
});

test("numeric fields associate descriptions and required errors while increment controls enforce bounds", () => {
  const { host, values } = mount({ properties: {
    attempts: { type: "integer", title: "Attempt limit", description: "Maximum attempts for this operation.", minimum: 1, maximum: 3 },
  }, required: ["attempts"] });
  const field = input(host, "Attempt limit");
  expect(field.value).toBe("");
  expect(field.getAttribute("aria-required")).toBe("true");
  expect(host.textContent).toContain("Attempt limit *");
  expect(associatedText(field)).toContain("Maximum attempts for this operation.");
  field.focus();
  field.blur();
  expect(field.getAttribute("aria-invalid")).toBe("true");
  expect(associatedText(field)).toContain("Attempt limit is required.");
  const increment = host.querySelector<HTMLButtonElement>('[aria-label="Increase attempt limit"]')!;
  const decrement = host.querySelector<HTMLButtonElement>('[aria-label="Decrease attempt limit"]')!;
  increment.click(); increment.click(); increment.click(); increment.click();
  expect(values()).toEqual({ attempts: 3 });
  expect(field.getAttribute("aria-invalid")).not.toBe("true");
  expect(increment.disabled).toBe(true);
  decrement.click(); decrement.click(); decrement.click();
  expect(values()).toEqual({ attempts: 1 });
  expect(decrement.disabled).toBe(true);
});

test("optional numbers distinguish omitted values from zero and retain decimals without inventing a default", () => {
  const { host, values, changed } = mount({ properties: { threshold: { type: "number" } } });
  const field = input(host, "Threshold");
  expect(field.value).toBe("");
  expect(changed).not.toHaveBeenCalled();
  field.value = "0"; field.dispatchEvent(new Event("input", { bubbles: true }));
  expect(values()).toEqual({ threshold: 0 });
  field.value = "2.5"; field.dispatchEvent(new Event("input", { bubbles: true }));
  expect(values()).toEqual({ threshold: 2.5 });
  field.value = ""; field.dispatchEvent(new Event("input", { bubbles: true }));
  expect(values()).toEqual({});
  expect(field.value).toBe("");
});

test("numeric fields without a declared maximum accept larger values without adding a ceiling", () => {
  const { host, values } = mount({ properties: {
    allowance: { type: "integer", title: "Allowance", minimum: 1 },
    duration: { type: "integer", title: "Duration", minimum: 1 },
  }, required: ["allowance", "duration"] }, { allowance: 16, duration: 1800 });
  for (const [label, value] of [["Allowance", "42"], ["Duration", "7200"]]) {
    const field = input(host, label!);
    expect(field.getAttribute("aria-valuemax")).toBe(String(Number.MAX_SAFE_INTEGER));
    field.value = value!; field.dispatchEvent(new Event("input", { bubbles: true }));
    field.focus(); field.blur();
    expect(field.value).toBe(value);
    expect(field.getAttribute("aria-invalid")).not.toBe("true");
  }
  expect(values()).toEqual({ allowance: 42, duration: 7200 });
  host.querySelector<HTMLButtonElement>('[aria-label="Increase allowance"]')!.click();
  expect(values()).toEqual({ allowance: 43, duration: 7200 });
});

test("checkbox and enum interaction preserve boolean and numeric values instead of serializing their labels", async () => {
  const { host, values } = mount({ properties: {
    enabled: { type: "boolean", title: "Enabled" },
    strategy: { type: "number", title: "Strategy", enum: [0, 2] },
  } }, { enabled: false, strategy: 0 });
  const checkbox = host.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
  const label = document.querySelector<HTMLLabelElement>(`label[for="${checkbox.id}"]`)!;
  label.click();
  expect(values()).toEqual({ enabled: true, strategy: 0 });
  const trigger = host.querySelector<HTMLButtonElement>('button[aria-label="Strategy"]')!;
  await new Promise(resolve => setTimeout(resolve, 0));
  trigger.focus();
  trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  await vi.waitFor(() => expect(document.querySelector('[role="listbox"]')).not.toBeNull());
  const option = Array.from(document.querySelectorAll<HTMLElement>('[role="option"]')).find(item => item.textContent?.trim() === "2")!;
  expect(option).toBeDefined();
  option.focus();
  option.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await vi.waitFor(() => expect(values()).toEqual({ enabled: true, strategy: 2 }));
  expect(typeof values().strategy).toBe("number");
  expect(trigger.getAttribute("aria-expanded")).toBe("false");
});

test("structured schemas explain the unsupported form without attributing ownership or modifying values", () => {
  const { host, values, changed } = mount({ properties: {
    rules: { type: "array", items: { type: "object" } },
  } }, { rules: [{ name: "Keep this rule" }] });
  expect(host.textContent?.toLowerCase()).toContain("structured");
  expect(host.textContent?.toLowerCase()).not.toMatch(/plugin|connection|policy/);
  expect(host.querySelector("input,select,textarea")).toBeNull();
  expect(values()).toEqual({ rules: [{ name: "Keep this rule" }] });
  expect(changed).not.toHaveBeenCalled();
});

test("model override rows can be added, edited and removed without losing focus", () => {
  const schema: JsonValue = { properties: { model_overrides: {
    type: "array", title: "Unknown model overrides", items: {
      type: "object", required: ["provider_id", "model_id", "context_window_tokens"],
      properties: {
        provider_id: { type: "string", title: "Provider", minLength: 1 },
        model_id: { type: "string", title: "Model", minLength: 1 },
        context_window_tokens: { type: "integer", title: "Context tokens", minimum: 1 },
      },
    },
  } } };
  const { host, values } = mount(schema, { model_overrides: [] });
  host.querySelector<HTMLButtonElement>('[aria-label="Add unknown model overrides entry"]')!.click();
  const model = input(host, "Model");
  model.focus();
  model.value = "exotic-model";
  model.dispatchEvent(new Event("input", { bubbles: true }));
  expect(values().model_overrides).toEqual([{ model_id: "exotic-model" }]);
  expect(document.activeElement).toBe(model);
  expect(schemaValuesIssue(schema, values())).toContain("Provider is required");
  host.querySelector<HTMLButtonElement>('[aria-label="Add unknown model overrides entry"]')!.click();
  host.querySelector<HTMLButtonElement>('[aria-label="Remove unknown model overrides entry 1"]')!.click();
  expect(values().model_overrides).toEqual([{}]);
  expect(host.querySelectorAll('input[aria-label="Model"]')).toHaveLength(1);
});
