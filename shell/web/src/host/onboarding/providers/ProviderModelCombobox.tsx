import { Button, Combobox, Icon, TextField } from "@brane-uikit";
import { createMemo, createSignal, onMount, Show, type JSX } from "solid-js";
import { UiTooltip } from "../../ui/UiPrimitives";
import { providerModelLabel, isSelectableModel, type ProviderModelOption, type ProviderRole } from "./providerSelection";

export function ProviderModelCombobox(props: {
  role: ProviderRole;
  allowManual?: boolean;
  manual?: boolean;
  onManualChange?: (manual: boolean) => void;
  value: string;
  options: readonly ProviderModelOption[];
  suggestions: readonly string[];
  disabled: boolean;
  error: string | undefined;
  help?: string;
  helpLabel?: string;
  actions?: JSX.Element;
  onChange: (value: string) => void;
  onBlur: () => void;
}) {
  let root!: HTMLDivElement;
  const [localManual, setManual] = createSignal(false);
  const manual = () => props.manual ?? localManual();
  let interactedOutside = false;
  const [portalOwner, setPortalOwner] = createSignal<HTMLElement>();
  onMount(() => setPortalOwner(root.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]') ?? root));
  const options = createMemo(() => {
    const available = props.options.length ? [...props.options] :
      props.suggestions.map((modelId) => ({ modelId, availability: "adapter_supported_unconfirmed" }));
    if (props.value && !available.some((item) => item.modelId === props.value)) {
      available.unshift({ modelId: props.value, availability: "saved_unavailable" });
    }
    return available;
  });
  return (
    <div ref={root} class="onboarding__model-combobox" onFocusOut={(event) => {
      // Entering manual mode or fetching models is still part of editing this field.
      if (!(event.relatedTarget instanceof Node && root.contains(event.relatedTarget))) props.onBlur();
    }}>
      <Show when={!manual()}>
      <Combobox<ProviderModelOption>
        options={options()}
        optionValue="modelId"
        optionTextValue="modelId"
        optionLabel="modelId"
        optionDisabled={(item) => !isSelectableModel(item)}
        defaultFilter={(item, query) => query === props.value || item.modelId.toLowerCase().includes(query.toLowerCase())}
        value={options().find((item) => item.modelId === props.value) ?? null}
        onChange={(item) => props.onChange(item?.modelId ?? "")}
        onOpenChange={(open) => { if (open) interactedOutside = false; }}
        disabled={props.disabled}
        required
        validationState={props.error ? "invalid" : "valid"}
        placeholder="Search available models…"
        triggerMode="focus"
        allowsEmptyCollection
        placement="bottom-start"
        gutter={6}
        fitViewport
        itemComponent={(item) => (
          <Combobox.Item item={item.item} class="br-menu-item">
            <Combobox.ItemLabel>{providerModelLabel(item.item.rawValue)}</Combobox.ItemLabel>
            <Combobox.ItemIndicator><Icon name="check" /></Combobox.ItemIndicator>
          </Combobox.Item>
        )}
      >
        <div class="onboarding__model-label">
          <Combobox.Label class="br-label">{props.role === "inference" ? "Inference" : "Embedding"} model ID <span aria-hidden="true">*</span></Combobox.Label>
          <Show when={props.help}>{(help) => (
            <UiTooltip material="glass" label={help()}>
              {(tooltipId) => <Button variant="quiet" size="small" type="button" class="br-icon-button"
                aria-label={props.helpLabel} aria-describedby={tooltipId}><Icon name="info" /></Button>}
            </UiTooltip>
          )}</Show>
        </div>
        <Combobox.Control class="br-combobox" data-invalid={props.error ? "" : undefined}>
          <Combobox.Input class="br-combobox__input"
            onKeyDown={(event) => {
              // Kobalte closes its picker after this handler, but does not consume Escape.
              // Keep that same key from also requesting closure of the parent dialog.
              if (event.key === "Escape" && event.currentTarget.getAttribute("aria-expanded") === "true") {
                event.preventDefault();
                event.stopPropagation();
              }
            }} />
          <Combobox.Trigger class="br-combobox__trigger" aria-label={`Show ${props.role} models`}>
            <Icon name="chevron" />
          </Combobox.Trigger>
        </Combobox.Control>
        <Combobox.ErrorMessage class="br-error">{props.error}</Combobox.ErrorMessage>
        <Combobox.Portal mount={portalOwner()}>
          <Combobox.Content class="br-popup br-select-popup onboarding__model-popup"
            onInteractOutside={(event) => { if (!event.defaultPrevented) interactedOutside = true; }}
            onCloseAutoFocus={(event) => {
              // After the exit animation, restoring input focus would reopen a focus-triggered picker.
              // An outside interaction should leave focus where the user moved it.
              if (interactedOutside) event.preventDefault();
            }}>
            <Combobox.Listbox class="br-listbox" />
            <Show when={options().length === 0}>
              <p class="onboarding__field-note">Connect this provider and fetch its models.</p>
            </Show>
            <Show when={options().length > 0}>
              <p class="onboarding__model-empty">No matching models. Adjust your search or fetch this provider's models.</p>
            </Show>
          </Combobox.Content>
        </Combobox.Portal>
      </Combobox>
      </Show>
      <Show when={manual()}>
        <TextField class="br-field" value={props.value} onChange={props.onChange} disabled={props.disabled} required
          validationState={props.error ? "invalid" : "valid"}>
          <TextField.Label class="br-label">{props.role === "inference" ? "Inference" : "Embedding"} model ID</TextField.Label>
          <TextField.Input class="br-input" />
          <TextField.Description class="br-caption">Use the exact model ID or deployment name supplied by your provider.</TextField.Description>
          <TextField.ErrorMessage class="br-error">{props.error}</TextField.ErrorMessage>
        </TextField>
      </Show>
      <Show when={props.allowManual || props.actions}>
        <div class="onboarding__model-actions">
          <Show when={props.allowManual}>
            <Button variant="secondary" size="small" disabled={props.disabled} onClick={() => { const next = !manual(); setManual(next); props.onManualChange?.(next); }}>
              {manual() ? "Choose from model list" : "Enter model ID manually"}
            </Button>
          </Show>
          {props.actions}
        </div>
      </Show>
    </div>
  );
}
