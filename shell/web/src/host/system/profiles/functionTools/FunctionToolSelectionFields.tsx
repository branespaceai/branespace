import { ProfileCheckbox, ProfileDisclosure, ProfileIconAction, ProfileTextField } from "../configuration/ProfileControls";
import { UiKeyValueTable } from "../../../ui/UiPrimitives";
import { Button } from "@brane-uikit";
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
  function updatedSelection(item: SelectedFunctionTool) {
    if (item.current || !props.fresh) return;
    const matches = props.options?.options.filter(option => sameTool(item.option, option));
    return matches?.length === 1 ? matches[0] : undefined;
  }
  function selectedLabel(option: FunctionToolOption): string {
    return props.selected.filter(
      (item) => item.option.publicName === option.publicName,
    ).length > 1
      ? `${option.publicName} · ${sourceLabel(option)} · ${toolDefinitionLabel(option)}`
      : option.publicName;
  }
  function selectedAfter(option: FunctionToolOption, checked: boolean, selected = props.selected): readonly SelectedFunctionTool[] {
    if (!checked) return selected.filter((item) => !sameTool(item.option, option));
    const available = props.options?.options ?? [];
    const obsolete = selected.filter((item) => !item.current && sameRemoteToolTarget(item.option, option) &&
      !available.some((current) => sameTool(item.option, current)));
    // A deliberate row choice can replace one obsolete binding at the same
    // known target. Ambiguous/current alternatives and unknown accounts remain.
    const replaceObsolete = available.filter((current) => sameRemoteToolTarget(current, option)).length === 1 &&
      new Set(obsolete.map((item) => item.option.selectionKey)).size === 1 &&
      !selected.some((item) => item.current && sameRemoteToolTarget(item.option, option) && !sameTool(item.option, option));
    const matches = (item: SelectedFunctionTool) => sameTool(item.option, option) || replaceObsolete && obsolete.includes(item);
    const existing = selected.find(matches);
    return existing ? selected.flatMap((item) =>
      item === existing ? [{ option, current: true }] : matches(item) ? [] : [item])
      : [...selected, { option, current: true }];
  }
  function shownSelection(checked: boolean) {
    return visibleOptions().reduce((selected, option) => selectedAfter(option, checked, selected), props.selected);
  }
  function choose(options: readonly FunctionToolOption[], checked: boolean) {
    if (props.disabled || props.loading) return;
    const selected = options.reduce((values, option) => selectedAfter(option, checked, values), props.selected);
    if (selected.length <= 32) props.onChange(selected);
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
        <Button variant="quiet" type="button" class="system-action system-action--quiet ui-async-button" aria-busy={props.loading}
          disabled={props.disabled || !props.canLoad || props.loading} onClick={props.onLoad}>
          {props.options ? "Refresh tools" : "Browse installed tools"}
          <span class="ui-async-button__spinner" aria-hidden="true" hidden={!props.loading} />
        </Button>
      </div>
      <Show when={!props.options && !props.loading}>
        <p class="system-muted">{props.selected.length ? "Your saved tools are selected. Current availability is checked before saving." : "Choose a connection above to add its tools."}</p>
      </Show>
      <Show when={props.options && props.options.options.length === 0 && !needsCheck()}>
        <p class="system-empty">No compatible tools were found in the loaded tool lists.<Show when={props.selected.length === 0}> You can continue without tools.</Show></p>
      </Show>
      <Show when={visibleOptions().length > 0 || props.options?.options.length}>
        <div class="function-tool-toolbar">
          <ProfileTextField label="Search tools" search placeholder="Search tools…" value={search()} onChange={setSearch} disabled={props.disabled} />
          <small class="system-muted">Check rows to include them in this profile.</small>
        </div>
        <div class="function-tool-grid-scroll" role="region" aria-label="Available tools" tabIndex={0}>
          <table class="function-tool-grid" aria-label="Available tools">
            <thead><tr><th scope="col"><ProfileCheckbox hideLabel label="Select all shown tools"
              checked={visibleOptions().length > 0 && visibleOptions().every((option) => props.selected.some((item) => item.current && sameTool(item.option, option)))}
              disabled={props.disabled || props.loading || visibleOptions().length === 0 || shownSelection(true).length > 32}
              onChange={checked => choose(visibleOptions(), checked)} /></th><th scope="col">Tool</th><th scope="col">Connection / integration</th><th scope="col">Risk</th><th scope="col"><span class="system-visually-hidden">Details</span></th></tr></thead>
            <For each={groups()}>{(group) => <tbody class="function-tool-source-group">
              <For each={group}>{(option) => <>
                <tr classList={{ "function-tool-grid__selected": props.selected.some((item) => item.current && item.option.bindingId === option.bindingId) }}>
                  <td><ProfileCheckbox hideLabel label={`Select tool ${selectionLabel(option)}`}
                    checked={props.selected.some((item) => item.current && item.option.bindingId === option.bindingId)}
                    disabled={props.disabled || props.loading || selectedAfter(option, true).length > 32}
                    onChange={checked => choose([option], checked)} /></td>
                  <th scope="row"><span class="function-tool-cell-text" title={option.publicName}>{option.publicName}</span></th>
                  <td><span class="function-tool-cell-text" title={sourceLabel(option)}>{sourceLabel(option)}</span></td>
                  <td><span class="function-tool-risk" title={`${toolEffectLabel(option)} · ${egressLabel(option)}`}>{option.riskClass}</span></td>
                  <td><ProfileIconAction icon="info" label={`Details for ${selectionLabel(option)}`}
                    aria-expanded={expanded() === option.bindingId} aria-controls={`${detailsId}-${option.bindingId}`}
                    onClick={() => setExpanded(expanded() === option.bindingId ? undefined : option.bindingId)} /></td>
                </tr>
                <Show when={expanded() === option.bindingId}>
                  <tr class="function-tool-details-row"><td colSpan={5}>
                    <section id={`${detailsId}-${option.bindingId}`} aria-label={`Details for ${selectionLabel(option)}`} class="function-tool-details">
                      <p class="function-tool-description">{option.sourceClass === "remote_mcp" ? "Server-provided description: " : ""}{option.publicDescription}</p>
                      <UiKeyValueTable label="Tool details" compact>
                        <tr><th scope="row">Effect</th><td>{toolEffectLabel(option)}</td></tr>
                        <tr><th scope="row">Data access</th><td>{egressLabel(option)}</td></tr>
                        <tr><th scope="row">Definition</th><td class="function-tool-identity">{toolDefinitionLabel(option)}</td></tr>
                        <Show when={option.connectionId}><tr><th scope="row">Connection ID</th><td class="function-tool-identity">{option.connectionId}</td></tr></Show>
                      </UiKeyValueTable>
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
        <ProfileDisclosure class="function-tool-selected-details" open={needsCheck() || needsReview()} title={`Selected tools · ${props.selected.length} · Review order`}>
          <ol class="function-tool-selected"><For each={props.selected}>{(item, index) => <li>
            <span class="function-tool-selected-name" title={`${item.option.publicName} · ${sourceLabel(item.option)}`}>
              <strong>{item.option.publicName}</strong><small>{sourceLabel(item.option)}{!item.current ? hasCurrentToolList(item.option) ? " · Needs review" : " · Not checked yet" : ""}</small>
            </span>
            <div class="profile-inventory__row-actions">
              <Show when={updatedSelection(item)}>{current =>
                <Button variant="secondary" size="small" type="button" aria-label={`Use updated ${selectedLabel(item.option)}`}
                  disabled={props.disabled || props.loading} onClick={() => choose([current()], true)}>Use updated tool</Button>
              }</Show>
              <ProfileIconAction icon="up" label={`Move ${selectedLabel(item.option)} up`}
                disabled={props.disabled || index() === 0 || props.loading} onClick={() => move(index(), -1)} />
              <ProfileIconAction icon="chevron" label={`Move ${selectedLabel(item.option)} down`}
                disabled={props.disabled || index() === props.selected.length - 1 || props.loading} onClick={() => move(index(), 1)} />
              <ProfileIconAction icon="close" danger label={`Remove tool ${selectedLabel(item.option)}`}
                disabled={props.disabled || props.loading} onClick={() => props.onChange(props.selected.filter((other) => other !== item))} />
            </div>
          </li>}</For></ol>
        </ProfileDisclosure>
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

function sameRemoteToolTarget(previous: FunctionToolOption, current: FunctionToolOption): boolean {
  return previous.sourceClass === "remote_mcp" && current.sourceClass === "remote_mcp" &&
    previous.connectionId !== null && previous.connectionId === current.connectionId &&
    previous.sourceId === current.sourceId && previous.providerId === current.providerId &&
    previous.projectionId === current.projectionId && previous.remoteToolId !== null && previous.remoteToolId === current.remoteToolId;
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
