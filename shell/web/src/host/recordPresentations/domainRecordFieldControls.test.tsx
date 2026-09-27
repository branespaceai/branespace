import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  DomainRecordControlKind,
  DomainRecordPresentation,
  DomainRecordType,
  DomainRecordTypeField,
} from "../../contracts/records/domainRecords";
import { renderField } from "./domainRecordFieldControls";
import { documentFromForm, type DomainRecordReferenceOption } from "./domainRecordFields";

const cleanups: (() => void)[] = [];
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => {
  cleanups.splice(0).forEach(cleanup => cleanup());
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function mount(control: DomainRecordControlKind, value: unknown, schema: Partial<DomainRecordTypeField> = {}, options: readonly DomainRecordReferenceOption[] = []) {
  const field = { name: "value", label: "Example field", control };
  const descriptor: DomainRecordPresentation = { id: "example.update", operation: "update", title: "Update", description: "", fields: [field] };
  const recordType: DomainRecordType = {
    declaringPluginId: "ai.example.records", recordTypeId: "example.record.v1", declarationDigest: "sha256:example",
    stableBraneType: "example.record", versionBraneType: "example.record.version", hasVersionRelationType: "example.has_version",
    recordSchemaId: "example.record.schema", references: [], presentations: [descriptor], fields: [{
      fieldId: "value", valueKind: control === "integer" ? "integer" : control === "tags" ? "tags" : "text",
      required: true, minLength: 1, maxLength: 120, ...schema,
    }],
  };
  const form = document.createElement("form");
  const fieldView = renderField(recordType, field, value, options);
  form.append(fieldView.element); document.body.append(form);
  cleanups.push(fieldView.dispose);
  return { form, fieldView, recordType, descriptor,
    parse: () => documentFromForm(form, recordType, descriptor, { untouched: { nested: true }, value: "old" }),
    control: () => form.elements.namedItem("value") as HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement };
}
function input(control: HTMLInputElement | HTMLTextAreaElement, value: string) {
  control.value = value;
  control.dispatchEvent(new InputEvent("input", { bubbles: true, cancelable: true, inputType: "insertText", data: value }));
}

describe("record field UIKit adapter", () => {
  it.each(["text", "email", "tel"] as const)("preserves native %s names, required state and bounds", kind => {
    const field = mount(kind, "original", { maxLength: 40 });
    const control = field.control() as HTMLInputElement;
    expect(control.type).toBe(kind);
    expect(control.required).toBe(true);
    expect(control.maxLength).toBe(40);
    expect(control.labels?.[0]?.textContent).toBe("Example field");
    input(control, kind === "email" ? "person@example.test" : "Changed");
    expect(field.parse()).toEqual({ untouched: { nested: true }, value: control.value });
    input(control, ""); expect(field.form.checkValidity()).toBe(false);
  });

  it("keeps multiline text, optional deletion, and one-value-per-line tags", () => {
    const text = mount("multiline_text", "Line one\nLine two", { required: false });
    expect((text.control() as HTMLTextAreaElement).rows).toBe(5);
    input(text.control() as HTMLTextAreaElement, "");
    expect(text.parse()).toEqual({ untouched: { nested: true } });
    const tags = mount("tags", ["first", "second"], { required: false, maxLength: 10, maxItems: 3 });
    expect(tags.control().value).toBe("first\nsecond");
    expect((tags.control() as HTMLTextAreaElement).rows).toBe(3);
    expect((tags.control() as HTMLTextAreaElement).maxLength).toBe(30);
    expect(tags.form.textContent).toContain("One value per line");
    input(tags.control() as HTMLTextAreaElement, " first \n\n second ");
    expect(tags.parse().value).toEqual(["first", "second"]);
    input(tags.control() as HTMLTextAreaElement, "same\nsame");
    expect(tags.parse).toThrow("duplicate values");
  });

  it("preserves every safe integer digit in exactly one native form control", () => {
    const field = mount("integer", 0);
    const control = field.control() as HTMLInputElement;
    input(control, String(Number.MAX_SAFE_INTEGER));
    control.dispatchEvent(new Event("change", { bubbles: true }));
    control.dispatchEvent(new FocusEvent("blur", { bubbles: true }));
    expect(control.value).toBe("9007199254740991");
    expect(new FormData(field.form).getAll("value")).toEqual(["9007199254740991"]);
    expect(field.form.checkValidity()).toBe(true);
    expect(field.parse().value).toBe(Number.MAX_SAFE_INTEGER);
    expect(field.form.querySelectorAll('[name="value"]')).toHaveLength(1);
  });

  it.each(["9007199254740993", "1.5", "-1", "101"])("retains invalid draft %s across change/blur, rejecting instead of clamping", value => {
    const field = mount("integer", 20, { minimum: 0, maximum: 100 });
    const control = field.control() as HTMLInputElement;
    input(control, value);
    control.dispatchEvent(new Event("change", { bubbles: true }));
    control.dispatchEvent(new FocusEvent("blur", { bubbles: true }));
    expect(control.value).toBe(value);
    expect(new FormData(field.form).get("value")).toBe(value);
    expect(field.form.checkValidity()).toBe(false);
    expect(field.parse).toThrow("whole number in range");
  });

  it("keeps empty optional integers absent and explicit stepper changes in range", () => {
    const field = mount("integer", undefined, { required: false, minimum: 0, maximum: 100 });
    expect(field.control().value).toBe("");
    expect(field.parse()).toEqual({ untouched: { nested: true } });
    (field.form.querySelector('[aria-label="Increase example field"]') as HTMLButtonElement).click();
    expect(field.control().value).toBe("1");
    expect(field.parse().value).toBe(1);
    input(field.control() as HTMLInputElement, "");
    expect(field.parse()).toEqual({ untouched: { nested: true } });
  });

  it("rejects empty required integers in the parser rather than converting them to zero", () => {
    const field = mount("integer", 0);
    input(field.control() as HTMLInputElement, "");
    expect(field.form.checkValidity()).toBe(false);
    expect(field.parse).toThrow("whole number in range");
  });

  it("keeps enum selects native for parsing while Kobalte owns the visible choice", async () => {
    const field = mount("select", undefined, { enumValues: ["open", "closed"] });
    const select = field.control() as HTMLSelectElement;
    expect(select).toBeInstanceOf(HTMLSelectElement);
    expect(select.required).toBe(true);
    expect(select.value).toBe("open");
    expect(new FormData(field.form).getAll("value")).toEqual(["open"]);
    select.value = "closed"; select.dispatchEvent(new Event("change", { bubbles: true }));
    await vi.waitFor(() => expect(field.form.querySelector('button[aria-haspopup="listbox"]')?.textContent).toContain("closed"));
    expect(field.parse().value).toBe("closed");
  });

  it("retains optional reference None and record IDs independently of labels", async () => {
    const field = mount("record_reference", "record-2", { required: false }, [
      { value: "record-1", label: "First account" }, { value: "record-2", label: "Second account" },
    ]);
    const select = field.control() as HTMLSelectElement;
    expect(field.form.querySelector('button[aria-haspopup="listbox"]')?.textContent).toContain("Second account");
    expect(field.parse().value).toBe("record-2");
    select.value = ""; select.dispatchEvent(new Event("change", { bubbles: true }));
    await vi.waitFor(() => expect(field.form.querySelector('button[aria-haspopup="listbox"]')?.textContent).toContain("None"));
    expect(field.parse()).toEqual({ untouched: { nested: true } });
    expect(new FormData(field.form).getAll("value")).toEqual([""]);
  });

  it.each(["select", "record_reference"] as const)("allows native form submission with a selected required %s", control => {
    const field = mount(control, "current", { enumValues: ["current"] }, [{ value: "current", label: "Current account" }]);
    const select = field.control() as HTMLSelectElement;
    expect(select.required).toBe(true);
    expect(select.value).toBe("current");
    expect(select.checkValidity()).toBe(true);
    // Reproduce actual form submission: every control participates, including
    // the invisible focus/autofill proxy created by Kobalte HiddenSelect.
    expect(field.form.checkValidity()).toBe(true);
    expect(field.form.reportValidity()).toBe(true);
    expect(field.form.querySelector('button[aria-haspopup="listbox"]')?.getAttribute("aria-required")).toBe("true");
    expect(new FormData(field.form).getAll("value")).toEqual(["current"]);
  });

  it.each(["select", "record_reference"] as const)("still rejects native submission when a required %s has no choice", control => {
    const field = mount(control, undefined, { enumValues: [] });
    const select = field.control() as HTMLSelectElement;
    expect(select.required).toBe(true);
    expect(select.value).toBe("");
    expect(select.validity.valueMissing).toBe(true);
    expect(field.form.checkValidity()).toBe(false);
    expect(field.form.reportValidity()).toBe(false);
    const trigger = field.form.querySelector('button[aria-haspopup="listbox"]');
    expect(document.activeElement).toBe(trigger);
    expect(trigger?.getAttribute("aria-invalid")).toBe("true");
    expect(field.form.textContent).toContain("Choose a value for example field.");
  });

  it.each(["select", "record_reference"] as const)("preserves unmatched stored %s values until the user changes them", control => {
    const field = mount(control, "old-record", { required: false, enumValues: ["new-record"] }, [{ value: "new-record", label: "Current account" }]);
    expect(field.form.textContent).toContain("Unavailable current value: old-record");
    expect(field.control().value).toBe("old-record");
    expect(field.parse().value).toBe("old-record");
  });

  it("mounts the choice portal inside its dialog and removes it with the control", async () => {
    const dialog = document.createElement("section"); dialog.setAttribute("role", "dialog"); document.body.append(dialog);
    const field = mount("select", "open", { enumValues: ["open", "closed"] }); dialog.append(field.form);
    const trigger = field.form.querySelector<HTMLButtonElement>('button[aria-haspopup="listbox"]')!;
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(dialog.querySelector('[role="listbox"]')).not.toBeNull());
    field.fieldView.dispose();
    expect(dialog.querySelector('[role="listbox"]')).toBeNull();
    expect(field.form.elements.namedItem("value")).toBeNull();
  });
});
