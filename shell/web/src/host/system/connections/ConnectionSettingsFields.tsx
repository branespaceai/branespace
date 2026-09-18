import { For, Show } from "solid-js";
import type { JsonValue } from "../../../contracts/plugins/pluginSettings";
import { ProfileFieldLabel } from "../profiles/configuration/ProfileWizard";

export function jsonObject(
  value: JsonValue | undefined,
): value is Record<string, JsonValue> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function connectionFields(
  schema: JsonValue,
): [string, Record<string, JsonValue>][] {
  if (!jsonObject(schema) || !jsonObject(schema.properties)) return [];
  return Object.entries(schema.properties).filter(
    (entry): entry is [string, Record<string, JsonValue>] =>
      jsonObject(entry[1]),
  );
}

export function connectionDefaults(
  schema: JsonValue,
): Record<string, JsonValue> {
  return Object.fromEntries(
    connectionFields(schema)
      .filter(([, field]) => field.default !== undefined)
      .map(([name, field]) => [name, field.default!]),
  );
}

export function connectionSettingsIssue(
  schema: JsonValue,
  settings: Record<string, JsonValue>,
): string | undefined {
  if (!jsonObject(schema)) return;
  const required = Array.isArray(schema.required) ? schema.required : [];
  for (const [name, field] of connectionFields(schema)) {
    const value = settings[name];
    const label = fieldLabel(name, field);
    if (required.includes(name) && (value === undefined || value === ""))
      return `${label} is required.`;
    if (value === undefined) continue;
    if (
      typeof field.type === "string" &&
      ["string", "boolean", "number", "integer"].includes(field.type) &&
      typeof value !== (field.type === "integer" ? "number" : field.type)
    )
      return `${label} has an invalid value.`;
    if (
      typeof value === "string" &&
      ((typeof field.minLength === "number" &&
        value.length < field.minLength) ||
        (typeof field.maxLength === "number" && value.length > field.maxLength))
    )
      return `Check the length of ${label.toLowerCase()}.`;
    if (
      typeof value === "number" &&
      (!Number.isFinite(value) ||
        (field.type === "integer" && !Number.isInteger(value)) ||
        (typeof field.minimum === "number" && value < field.minimum) ||
        (typeof field.maximum === "number" && value > field.maximum))
    )
      return `Check the value of ${label.toLowerCase()}.`;
    if (Array.isArray(field.enum) && !field.enum.includes(value))
      return `Choose a value for ${label.toLowerCase()}.`;
  }
}

export function ConnectionSettingsFields(props: {
  schema: JsonValue;
  settings: Record<string, JsonValue>;
  disabled?: boolean;
  onChange: (settings: Record<string, JsonValue>) => void;
}) {
  const fields = () => connectionFields(props.schema);
  const simple = () =>
    fields().every(([, field]) =>
      ["string", "boolean", "number", "integer"].includes(String(field.type)),
    );
  function change(name: string, value: JsonValue | undefined) {
    const next = { ...props.settings };
    if (value === undefined) delete next[name];
    else next[name] = value;
    props.onChange(next);
  }
  return (
    <>
      <Show
        when={simple()}
        fallback={
          <p>
            This plugin has structured settings. Use its settings document
            below.
          </p>
        }
      >
        <For each={fields()}>
          {([name, field]) => (
            <label>
              <ProfileFieldLabel
                label={fieldLabel(name, field)}
                help={
                  typeof field.description === "string"
                    ? field.description
                    : `A setting declared by this connection's plugin. ${Array.isArray((props.schema as Record<string, JsonValue>).required) && ((props.schema as Record<string, JsonValue>).required as JsonValue[]).includes(name) ? "Required." : "Optional."}`
                }
              />
              <Show
                when={Array.isArray(field.enum)}
                fallback={
                  field.type === "boolean" ? (
                    <input
                      type="checkbox"
                      aria-label={fieldLabel(name, field)}
                      checked={props.settings[name] === true}
                      disabled={props.disabled}
                      onChange={(event) =>
                        change(name, event.currentTarget.checked)
                      }
                    />
                  ) : (
                    <input
                      type={field.type === "string" ? "text" : "number"}
                      aria-label={fieldLabel(name, field)}
                      value={String(props.settings[name] ?? "")}
                      disabled={props.disabled}
                      onInput={(event) =>
                        change(
                          name,
                          event.currentTarget.value === ""
                            ? undefined
                            : field.type === "string"
                              ? event.currentTarget.value
                              : Number(event.currentTarget.value),
                        )
                      }
                    />
                  )
                }
              >
                <select
                  aria-label={fieldLabel(name, field)}
                  value={String(props.settings[name] ?? "")}
                  disabled={props.disabled}
                  onChange={(event) =>
                    change(
                      name,
                      (field.enum as JsonValue[]).find(
                        (item) => String(item) === event.currentTarget.value,
                      ),
                    )
                  }
                >
                  <option value="">Choose…</option>
                  <For each={field.enum as JsonValue[]}>
                    {(value) => (
                      <option value={String(value)}>{String(value)}</option>
                    )}
                  </For>
                </select>
              </Show>
            </label>
          )}
        </For>
      </Show>
    </>
  );
}

function fieldLabel(name: string, field: Record<string, JsonValue>): string {
  if (typeof field.title === "string") return field.title;
  if (name === "endpoint") return "Server URL";
  return name
    .replaceAll("_", " ")
    .replace(/^[a-z]/, (letter) => letter.toUpperCase());
}
