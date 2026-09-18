import { For, Show, createMemo, createSignal, createUniqueId } from "solid-js";
import type {
  FunctionToolOption,
  FunctionToolOptions,
} from "../../../../contracts/functionTools/functionTools";
import type { FunctionToolConnectionLabel, SelectedFunctionCatalog } from "./FunctionToolCatalogPicker";
import { ProfileFieldLabel } from "../configuration/ProfileWizard";

export interface SelectedFunctionTool {
  readonly option: FunctionToolOption;
  readonly current: boolean;
}

export function FunctionToolSelectionFields(props: {
  readonly options: FunctionToolOptions | undefined;
  readonly catalogs: readonly SelectedFunctionCatalog[];
  readonly connectionLabels?: readonly FunctionToolConnectionLabel[];
  readonly selected: readonly SelectedFunctionTool[];
  readonly fresh: boolean;
  readonly disabled: boolean;
  readonly canLoad: boolean;
  readonly loading: boolean;
  readonly onLoad: () => void;
  readonly onChange: (values: readonly SelectedFunctionTool[]) => void;
}) {
  const [search, setSearch] = createSignal("");
  const [expanded, setExpanded] = createSignal<string>();
  const detailsId = createUniqueId();
  const visibleOptions = createMemo(() => {
    const query = search().trim().toLocaleLowerCase();
    return (props.options?.options ?? props.selected.map((item) => item.option)).filter((item) => !query ||
      `${item.publicName} ${item.publicDescription} ${sourceLabel(item)}`.toLocaleLowerCase().includes(query));
  });
  // A saved binding has no catalog operation. Missing from an installed-only
  // snapshot says nothing about whether its connection still exposes the tool.
  function hasCurrentToolList(option: FunctionToolOption): boolean {
    return !!props.options && props.fresh && (option.sourceClass === "typed_capability" ||
      props.catalogs.some((catalog) => catalog.sourceId === option.sourceId && catalog.connectionId === option.connectionId) ||
      props.options.options.some((current) => sameTool(option, current)));
  }
  const needsCheck = createMemo(() => props.selected.some((item) => !item.current && !hasCurrentToolList(item.option)));
  const needsReview = createMemo(() => props.selected.some((item) => !item.current && hasCurrentToolList(item.option)));
  const groups = createMemo(() => {
    const values = new Map<string, FunctionToolOption[]>();
    for (const item of visibleOptions()) {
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
        item.connectionId === option.connectionId,
    );
    return catalog?.label ?? props.connectionLabels?.find((item) =>
      item.sourceId === option.sourceId && item.connectionId === option.connectionId)?.label ?? "Saved connection";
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
    if (props.disabled || props.loading) return;
    const matches = (item: SelectedFunctionTool) => sameTool(item.option, option);
    const existing = props.selected.find(matches);
    if (checked) {
      // The host key retains exact tool/account identity across snapshots and
      // saved summaries. This explicit choice also accepts a changed definition.
      if (existing) props.onChange(props.selected.flatMap((item) =>
        item === existing ? [{ option, current: true }] : matches(item) ? [] : [item]));
      else if (props.selected.length < 32) props.onChange([...props.selected, { option, current: true }]);
    } else props.onChange(props.selected.filter((item) => !matches(item)));
  }
  function move(index: number, direction: -1 | 1) {
    const next = index + direction;
    if (next < 0 || next >= props.selected.length) return;
    const items = [...props.selected];
    [items[index], items[next]] = [items[next]!, items[index]!];
    props.onChange(items);
  }
  return (
    <fieldset class="function-tool-selection" disabled={props.disabled} aria-busy={props.loading}>
      <legend><ProfileFieldLabel label="Tools" help="Select up to 32 tools. Selection order is saved with the profile. Permissions and approval still apply when a tool runs." /></legend>
      <div class="function-tool-toolbar">
        <p class="system-muted" role="status">{props.selected.length} selected<Show when={props.options && !needsCheck()}> · {props.options!.options.length} available</Show></p>
        <button type="button" class="system-action system-action--quiet ui-async-button" aria-busy={props.loading}
          disabled={props.disabled || !props.canLoad || props.loading} onClick={props.onLoad}>
          {props.loading ? "Loading tools…" : props.options ? "Refresh tools" : "Browse installed tools"}
          <span class="ui-async-button__spinner" aria-hidden="true" hidden={!props.loading} />
        </button>
      </div>
      <Show when={!props.options && !props.loading}>
        <p class="system-muted">{props.selected.length ? "Your saved tools are selected. Current availability is checked before saving." : "Choose a connection above to add its tools."}</p>
      </Show>
      <Show when={props.options && props.options.options.length === 0 && !needsCheck()}>
        <p class="system-empty">No compatible tools were found in the loaded tool lists.<Show when={props.selected.length === 0}> You can continue without tools.</Show></p>
      </Show>
      <Show when={visibleOptions().length > 0 || props.options?.options.length}>
        <div class="function-tool-toolbar">
          <input class="function-tool-search" type="search" aria-label="Search tools" placeholder="Search tools…"
            value={search()} onInput={(event) => setSearch(event.currentTarget.value)} />
          <small class="system-muted">Check rows to include them in this profile.</small>
        </div>
        <div class="function-tool-grid-scroll" role="region" aria-label="Available tools" tabIndex={0}>
          <table class="function-tool-grid" aria-label="Available tools">
            <thead><tr><th scope="col"><input type="checkbox" aria-label="Select all shown tools"
              checked={visibleOptions().length > 0 && visibleOptions().every((option) => props.selected.some((item) => item.current && sameTool(item.option, option)))}
              disabled={props.loading || visibleOptions().length === 0 || new Set([...props.selected.map((item) => item.option.selectionKey), ...visibleOptions().map((item) => item.selectionKey)]).size > 32}
              onChange={(event) => { const checked = event.currentTarget.checked; visibleOptions().forEach((option) => choose(option, checked)); }} /></th><th scope="col">Tool</th><th scope="col">Connection / integration</th><th scope="col">Risk</th><th scope="col"><span class="system-visually-hidden">Details</span></th></tr></thead>
            <For each={groups()}>{(group) => <tbody class="function-tool-source-group">
              <For each={group}>{(option) => <>
                <tr classList={{ "function-tool-grid__selected": props.selected.some((item) => item.current && item.option.bindingId === option.bindingId) }}>
                  <td><input type="checkbox" aria-label={`Select tool ${selectionLabel(option)}`}
                    checked={props.selected.some((item) => item.current && item.option.bindingId === option.bindingId)}
                    disabled={props.loading || (props.selected.length >= 32 && !props.selected.some((item) => sameTool(item.option, option)))}
                    onChange={(event) => choose(option, event.currentTarget.checked)} /></td>
                  <th scope="row"><span class="function-tool-cell-text" title={option.publicName}>{option.publicName}</span></th>
                  <td><span class="function-tool-cell-text" title={sourceLabel(option)}>{sourceLabel(option)}</span></td>
                  <td><span class="function-tool-risk" title={`${toolEffectLabel(option)} · ${egressLabel(option)}`}>{option.riskClass}</span></td>
                  <td><button type="button" class="function-tool-details-button" aria-label={`Details for ${selectionLabel(option)}`}
                    aria-expanded={expanded() === option.bindingId} aria-controls={`${detailsId}-${option.bindingId}`}
                    onClick={() => setExpanded(expanded() === option.bindingId ? undefined : option.bindingId)}>Details</button></td>
                </tr>
                <Show when={expanded() === option.bindingId}>
                  <tr class="function-tool-details-row"><td colSpan={5}>
                    <section id={`${detailsId}-${option.bindingId}`} aria-label={`Details for ${selectionLabel(option)}`} class="function-tool-details">
                      <p class="function-tool-description">{option.sourceClass === "remote_mcp" ? "Server-provided description: " : ""}{option.publicDescription}</p>
                      <dl>
                        <div><dt>Effect</dt><dd>{toolEffectLabel(option)}</dd></div>
                        <div><dt>Data access</dt><dd>{egressLabel(option)}</dd></div>
                        <div><dt>Definition</dt><dd class="function-tool-identity">{toolDefinitionLabel(option)}</dd></div>
                        <Show when={option.connectionId}><div><dt>Connection ID</dt><dd class="function-tool-identity">{option.connectionId}</dd></div></Show>
                      </dl>
                    </section>
                  </td></tr>
                </Show>
              </>}</For>
            </tbody>}</For>
          </table>
          <Show when={visibleOptions().length === 0}><p class="system-empty">No tools match “{search()}”.</p></Show>
        </div>
        <Show when={props.options?.options.some((item) => item.sourceClass === "remote_mcp")}>
          <p class="function-tool-catalog-note">This list shows tools exposed by the server. A tool may cover many service actions; the count is not the number of API endpoints.</p>
        </Show>
      </Show>
      <Show when={props.selected.length > 0}>
        <Show when={needsCheck()}><p role="status" class="system-muted">{props.selected.some((item) => !item.current && item.option.sourceClass === "remote_mcp" && !hasCurrentToolList(item.option))
          ? "Your selections are kept. Load their connection tools above to check current availability, or remove tools you no longer need."
          : "Your selections are kept. Refresh tools to check current availability before saving."}</p></Show>
        <Show when={needsReview()}><p role="status" class="function-tool-needs-review">Some selected tools changed or are unavailable. Select their updated rows to keep them, or remove them below.</p></Show>
        <details class="function-tool-selected-details" open={needsCheck() || needsReview()}>
          <summary>Selected tools · {props.selected.length}<span class="system-muted"> · Review order</span></summary>
          <ol class="function-tool-selected"><For each={props.selected}>{(item, index) => <li>
            <span class="function-tool-selected-name" title={`${item.option.publicName} · ${sourceLabel(item.option)}`}>
              <strong>{item.option.publicName}</strong><small>{sourceLabel(item.option)}{!item.current ? hasCurrentToolList(item.option) ? " · Needs review" : " · Not checked yet" : ""}</small>
            </span>
            <div class="profile-inventory__row-actions">
              <button type="button" class="system-action system-action--quiet" aria-label={`Move ${selectedLabel(item.option)} up`}
                disabled={index() === 0 || props.loading} onClick={() => move(index(), -1)}>↑</button>
              <button type="button" class="system-action system-action--quiet" aria-label={`Move ${selectedLabel(item.option)} down`}
                disabled={index() === props.selected.length - 1 || props.loading} onClick={() => move(index(), 1)}>↓</button>
              <button type="button" class="system-action system-action--quiet" aria-label={`Remove tool ${selectedLabel(item.option)}`}
                disabled={props.loading} onClick={() => props.onChange(props.selected.filter((other) => other !== item))}>Remove</button>
            </div>
          </li>}</For></ol>
        </details>
      </Show>
    </fieldset>
  );
}

function sameTool(previous: FunctionToolOption, current: FunctionToolOption): boolean {
  return previous.selectionKey === current.selectionKey &&
    (previous.connectionId === null || current.connectionId === null || previous.connectionId === current.connectionId) &&
    previous.sourceClass === current.sourceClass && previous.sourceId === current.sourceId &&
    previous.providerId === current.providerId && previous.projectionId === current.projectionId &&
    previous.remoteToolId === current.remoteToolId;
}

export function reconcileFunctionToolSelection(
  selected: readonly SelectedFunctionTool[], options: readonly FunctionToolOption[],
): readonly SelectedFunctionTool[] {
  const result: SelectedFunctionTool[] = [];
  for (const item of selected) {
    if (result.some((previous) => sameTool(previous.option, item.option))) continue;
    const current = options.find((option) => sameTool(item.option, option));
    result.push(current && selected.some((candidate) => sameTool(candidate.option, current) && candidate.option.reviewDigest === current.reviewDigest)
      ? { option: current, current: true }
      : { ...item, current: false });
  }
  return result;
}

function egressLabel(option: FunctionToolOption): string {
  return option.dataEgressClass === "none" ? "No external data transfer" : `Data transfer: ${option.dataEgressClass.replaceAll("_", " ")}`;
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
