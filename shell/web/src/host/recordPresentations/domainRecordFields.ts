import type {
  DomainRecordControlKind,
  DomainRecordDocument,
  DomainRecordPresentation,
  DomainRecordPresentationField,
  DomainRecordType,
} from "../../contracts/records/domainRecords";

export interface DomainRecordReferenceOption {
  readonly value: string;
  readonly label: string;
}

export type DomainRecordReferenceOptions = ReadonlyMap<
  string,
  readonly DomainRecordReferenceOption[]
>;

export function renderField(
  recordType: DomainRecordType,
  presentationField: DomainRecordPresentationField,
  value: unknown,
  referenceOptions: readonly DomainRecordReferenceOption[],
): HTMLElement {
  const schema = recordType.fields.find(
    (candidate) => candidate.fieldId === presentationField.name,
  );
  if (schema === undefined) throw new TypeError("Presentation field schema is unavailable.");
  const label = document.createElement("label");
  label.className = "domain-record-field";
  const caption = document.createElement("span");
  caption.textContent = presentationField.label;
  let control: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
  if (presentationField.control === "multiline_text" || presentationField.control === "tags") {
    control = document.createElement("textarea");
    if (presentationField.control === "tags") {
      control.rows = 3;
      control.value = Array.isArray(value)
        ? value.filter((item): item is string => typeof item === "string").join("\n")
        : "";
      control.setAttribute("aria-description", "Enter one value per line.");
    } else {
      control.rows = 5;
      control.value = typeof value === "string" ? value : "";
    }
  } else if (
    presentationField.control === "select" ||
    presentationField.control === "record_reference"
  ) {
    control = document.createElement("select");
    if (!schema.required) {
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = "None";
      control.append(empty);
    }
    const options = presentationField.control === "record_reference"
      ? referenceOptions
      : (schema.enumValues ?? []).map((item) => ({ value: item, label: item }));
    for (const item of options) {
      const option = document.createElement("option");
      option.value = item.value;
      option.textContent = item.label;
      option.selected = item.value === value;
      control.append(option);
    }
  } else {
    control = document.createElement("input");
    if (presentationField.control === "integer") {
      control.type = "number";
      control.step = "1";
      control.min = String(schema.minimum ?? Number.MIN_SAFE_INTEGER);
      control.max = String(schema.maximum ?? Number.MAX_SAFE_INTEGER);
      control.value = typeof value === "number" ? String(value) : "";
    } else {
      control.type = inputType(presentationField.control);
      control.value = typeof value === "string" ? value : "";
    }
  }
  control.className = control instanceof HTMLSelectElement ? "br-input br-native-select" : "br-input";
  control.name = presentationField.name;
  control.required = schema.required;
  if (control instanceof HTMLInputElement || control instanceof HTMLTextAreaElement) {
    control.maxLength = schema.valueKind === "tags"
      ? Math.min(32_768, schema.maxLength * (schema.maxItems ?? 1))
      : schema.maxLength;
  }
  label.append(caption, control);
  if (presentationField.control === "tags") {
    const hint = document.createElement("small");
    hint.textContent = "One value per line";
    label.append(hint);
  }
  return label;
}

export function documentFromForm(
  form: HTMLFormElement,
  recordType: DomainRecordType,
  descriptor: DomainRecordPresentation,
  existing: DomainRecordDocument | undefined,
): DomainRecordDocument {
  const result: Record<string, unknown> = { ...(existing ?? {}) };
  for (const field of descriptor.fields) {
    const schema = recordType.fields.find((candidate) => candidate.fieldId === field.name);
    const control = form.elements.namedItem(field.name);
    if (
      schema === undefined ||
      !(control instanceof HTMLInputElement ||
        control instanceof HTMLTextAreaElement ||
        control instanceof HTMLSelectElement)
    ) throw new TypeError("A declared record field is unavailable.");
    if (field.control === "tags") {
      const values = control.value
        .split(/\r?\n/u)
        .map((item) => item.trim())
        .filter((item) => item.length > 0);
      if (new Set(values).size !== values.length) {
        throw new TypeError(`${field.label} contains duplicate values.`);
      }
      if (values.length > (schema.maxItems ?? 0)) {
        throw new TypeError(`${field.label} contains too many values.`);
      }
      if (values.some((item) => [...item].length > schema.maxLength)) {
        throw new TypeError(`${field.label} contains a value that is too long.`);
      }
      result[field.name] = values;
    } else if (field.control === "integer") {
      if (!schema.required && control.value.length === 0) {
        delete result[field.name];
      } else {
        const integer = Number(control.value);
        if (
          !Number.isSafeInteger(integer) ||
          integer < (schema.minimum ?? Number.MIN_SAFE_INTEGER) ||
          integer > (schema.maximum ?? Number.MAX_SAFE_INTEGER)
        ) throw new TypeError(`${field.label} must be a whole number in range.`);
        result[field.name] = integer;
      }
    } else {
      if (!schema.required && control.value.length === 0) {
        delete result[field.name];
      } else {
        result[field.name] = control.value;
      }
    }
  }
  return result as DomainRecordDocument;
}

function inputType(control: DomainRecordControlKind): "text" | "email" | "tel" {
  return control === "email" ? "email" : control === "tel" ? "tel" : "text";
}
