import { For, Show, createMemo } from "solid-js";
import type {
  FunctionToolOption,
  FunctionToolOptions,
} from "../contracts/functionTools";
import type { SelectedFunctionCatalog } from "./FunctionToolCatalogPicker";

export interface SelectedFunctionTool {
  readonly option: FunctionToolOption;
  readonly current: boolean;
}

export function FunctionToolSelectionFields(props: {
  readonly options: FunctionToolOptions | undefined;
  readonly catalogs: readonly SelectedFunctionCatalog[];
  readonly selected: readonly SelectedFunctionTool[];
  readonly fresh: boolean;
  readonly disabled: boolean;
  readonly canLoad: boolean;
  readonly loading: boolean;
  readonly onLoad: () => void;
  readonly onChange: (values: readonly SelectedFunctionTool[]) => void;
}) {
  const groups = createMemo(() => {
    const values = new Map<string, FunctionToolOption[]>();
    for (const item of props.options?.options ?? []) {
      const key = `${item.sourceClass}\0${item.sourceId}\0${item.connectionId ?? ""}`;
      values.set(key, [...(values.get(key) ?? []), item]);
    }
    return [...values.values()];
  });
  function sourceLabel(option: FunctionToolOption): string {
    if (option.sourceClass === "typed_capability") return option.sourceId;
    const catalog = props.catalogs.find(
      (item) =>
        item.sourceId === option.sourceId &&
        item.connectionId === option.connectionId &&
        item.operationId === option.catalogOperationId,
    );
    return catalog?.label ?? option.sourceId;
  }
  function selectionLabel(option: FunctionToolOption): string {
    const duplicates = (props.options?.options ?? []).filter(
      (item) => item.publicName === option.publicName,
    );
    return duplicates.length > 1
      ? `${option.publicName} · ${sourceLabel(option)} · ${toolDefinitionLabel(option)}`
      : option.publicName;
  }
  function selectedLabel(option: FunctionToolOption): string {
    return props.selected.filter(
      (item) => item.option.publicName === option.publicName,
    ).length > 1
      ? `${option.publicName} · ${sourceLabel(option)} · ${toolDefinitionLabel(option)}`
      : option.publicName;
  }
  function choose(option: FunctionToolOption, checked: boolean) {
    if (props.disabled || !props.fresh) return;
    if (
      checked &&
      !props.selected.some((item) => item.option.bindingId === option.bindingId)
    ) {
      if (props.selected.length < 32)
        props.onChange([...props.selected, { option, current: true }]);
    } else if (!checked)
      props.onChange(
        props.selected.filter(
          (item) => item.option.bindingId !== option.bindingId,
        ),
      );
  }
  function move(index: number, direction: -1 | 1) {
    const next = index + direction;
    if (next < 0 || next >= props.selected.length) return;
    const items = [...props.selected];
    [items[index], items[next]] = [items[next]!, items[index]!];
    props.onChange(items);
  }
  return (
    <fieldset
      class="function-tool-selection"
      disabled={props.disabled}
      aria-busy={props.loading}
    >
      <legend>Tools (optional)</legend>
      <p class="system-muted">
        Select up to 32 tools in the order you want saved. Saving a profile does
        not grant permission to use them.
      </p>
      <button
        type="button"
        class="system-action"
        disabled={!props.canLoad || props.loading}
        onClick={props.onLoad}
      >
        {props.loading ? "Loading tools…" : "Load current tool options"}
      </button>
      <Show when={props.options && !props.fresh}>
        <p role="status" class="system-callout system-callout--warning">
          Tool options expired. Load current options and review your selections
          before saving.
        </p>
      </Show>
      <Show when={props.options && props.options.options.length === 0}>
        <p class="system-empty">
          No compatible tools are available for this model and catalog
          selection. You can save a profile with no tools.
        </p>
      </Show>
      <For each={groups()}>
        {(group) => (
          <section class="function-tool-source-group">
            <h5>
              {group[0]!.sourceClass === "remote_mcp"
                ? "MCP source"
                : "Typed integration"}{" "}
              · {sourceLabel(group[0]!)}
            </h5>
            <Show when={group[0]!.connectionId}>
              <p class="function-tool-identity">
                Connection · {group[0]!.connectionId}
              </p>
            </Show>
            <For each={group}>
              {(option) => (
                <label class="function-tool-choice">
                  <input
                    type="checkbox"
                    aria-label={`Select tool ${selectionLabel(option)}`}
                    checked={props.selected.some(
                      (item) => item.option.bindingId === option.bindingId,
                    )}
                    disabled={
                      !props.fresh ||
                      (props.selected.length >= 32 &&
                        !props.selected.some(
                          (item) => item.option.bindingId === option.bindingId,
                        ))
                    }
                    onChange={(event) =>
                      choose(option, event.currentTarget.checked)
                    }
                  />
                  <span>
                    <strong>{option.publicName}</strong>
                    <span class="function-tool-identity">
                      {toolDefinitionLabel(option)}
                    </span>
                    <span class="function-tool-description">
                      {option.sourceClass === "remote_mcp"
                        ? "Server-provided description: "
                        : ""}
                      {option.publicDescription}
                    </span>
                    <span class="function-tool-policy">
                      {toolEffectLabel(option)} · {option.riskClass} risk ·{" "}
                      {option.dataEgressClass === "none"
                        ? "No external data transfer"
                        : `Data transfer: ${option.dataEgressClass.replaceAll("_", " ")}`}
                    </span>
                  </span>
                </label>
              )}
            </For>
          </section>
        )}
      </For>
      <Show when={props.selected.length > 0}>
        <h5>Selected tools · {props.selected.length}</h5>
        <ol class="function-tool-selected">
          <For each={props.selected}>
            {(item, index) => (
              <li>
                <div>
                  <strong>{item.option.publicName}</strong>
                  <span class="system-muted">{sourceLabel(item.option)}</span>
                  <span class="function-tool-identity">
                    {toolDefinitionLabel(item.option)}
                  </span>
                  <Show when={!item.current}>
                    <span class="function-tool-needs-review">
                      Saved selection needs review. Remove it and explicitly
                      select its current definition above, or leave it removed.
                    </span>
                  </Show>
                </div>
                <div class="profile-inventory__row-actions">
                  <button
                    type="button"
                    class="system-action system-action--quiet"
                    aria-label={`Move ${selectedLabel(item.option)} up`}
                    disabled={index() === 0}
                    onClick={() => move(index(), -1)}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    class="system-action system-action--quiet"
                    aria-label={`Move ${selectedLabel(item.option)} down`}
                    disabled={index() === props.selected.length - 1}
                    onClick={() => move(index(), 1)}
                  >
                    ↓
                  </button>
                  <button
                    type="button"
                    class="system-action system-action--quiet"
                    aria-label={`Remove tool ${selectedLabel(item.option)}`}
                    onClick={() =>
                      props.onChange(
                        props.selected.filter((other) => other !== item),
                      )
                    }
                  >
                    Remove
                  </button>
                </div>
              </li>
            )}
          </For>
        </ol>
      </Show>
    </fieldset>
  );
}

export function toolEffectLabel(option: FunctionToolOption): string {
  return option.effectClass === "read_only"
    ? "Read-only"
    : option.effectClass === "unclassified_external"
      ? "Unclassified external tool"
      : "Can make changes";
}

export function toolDefinitionLabel(option: FunctionToolOption): string {
  const definition = `${option.providerId} · ${option.projectionId ?? option.remoteToolId}`;
  return option.sourceClass === "remote_mcp" && option.connectionId === null
    ? `${definition} · Saved binding ${option.bindingId}`
    : definition;
}
