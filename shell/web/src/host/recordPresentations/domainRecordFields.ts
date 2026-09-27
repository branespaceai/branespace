import type {
  DomainRecordDocument,
  DomainRecordPresentation,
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
          control.value.trim().length === 0 ||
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
