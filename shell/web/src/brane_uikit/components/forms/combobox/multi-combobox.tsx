import { createSignal, For, Show } from "solid-js";
import { Combobox } from "@kobalte/core/combobox";
import { Icon } from "../../icon/icon";

export interface MultiComboboxOption {
  /** Stable, unique identity. Labels can change without changing the selection. */
  id: string;
  label: string;
  disabled?: boolean;
}

export interface MultiComboboxProps {
  id?: string;
  label: string;
  options: MultiComboboxOption[];
  value: MultiComboboxOption[];
  onChange: (options: MultiComboboxOption[]) => void;
  placeholder?: string;
  description?: string;
  disabled?: boolean;
  readOnly?: boolean;
  validationState?: "valid" | "invalid";
  errorMessage?: string;
}

/**
 * A controlled, styled Kobalte composition. Kobalte owns filtering, selection,
 * option identity, keyboard navigation and the popup; tags read that same state.
 * Keep selected options in `options`, even when the search is filtering the list.
 */
export function MultiCombobox(props: MultiComboboxProps) {
  let input: HTMLInputElement | undefined;
  const [composing, setComposing] = createSignal(false);
  const locked = () => Boolean(props.disabled || props.readOnly);

  // A remove/clear press must not steal focus or open the field underneath it.
  const keepInputFocus = (event: PointerEvent) => {
    event.stopPropagation();
    if (event.button === 0) event.preventDefault();
  };
  const changeSelection = (action: () => void, event: MouseEvent) => {
    event.stopPropagation();
    if (locked()) return;
    action();
    input?.focus({ preventScroll: true });
  };

  return <Combobox<MultiComboboxOption>
    id={props.id}
    class="br-field br-multicombobox"
    multiple
    options={props.options}
    optionValue="id"
    optionTextValue="label"
    optionLabel="label"
    optionDisabled="disabled"
    value={props.value}
    onChange={(options) => { if (!locked()) props.onChange(options); }}
    placeholder={props.placeholder ?? "Search and select…"}
    disabled={props.disabled}
    readOnly={props.readOnly}
    validationState={props.validationState}
    closeOnSelection={false}
    selectionBehavior="toggle"
    removeOnBackspace={!composing() && !locked()}
    allowsEmptyCollection
    triggerMode="focus"
    placement="bottom-start"
    gutter={6}
    fitViewport
    itemComponent={(item) => <Combobox.Item item={item.item} class="br-menu-item">
      <Combobox.ItemLabel>{item.item.rawValue.label}</Combobox.ItemLabel>
      <Combobox.ItemIndicator><Icon name="check" /></Combobox.ItemIndicator>
    </Combobox.Item>}
  >
    <Combobox.Label class="br-label">{props.label}</Combobox.Label>
    <Combobox.Control<MultiComboboxOption> class="br-combobox br-multicombobox__control"
      onClick={(event) => {
        if (!locked() && !(event.target as HTMLElement).closest("button, input")) {
          input?.focus({ preventScroll: true });
        }
      }}>
      {(state) => <>
        <div class="br-multicombobox__values">
          <For each={state.selectedOptions()}>{(option) =>
            <span class="br-multicombobox__tag">
              <span class="br-multicombobox__tag-label">{option.label}</span>
              <button type="button" class="br-multicombobox__remove"
                aria-label={`Remove ${option.label}`}
                disabled={locked() || option.disabled}
                onPointerDown={keepInputFocus}
                onClick={(event) => changeSelection(() => state.remove(option), event)}>
                <Icon name="close" />
              </button>
            </span>
          }</For>
          <Combobox.Input ref={(element) => { input = element; }}
            class="br-combobox__input br-multicombobox__input"
            onCompositionStart={() => setComposing(true)}
            onCompositionEnd={() => setComposing(false)} />
        </div>
        <div class="br-multicombobox__actions">
          <Show when={state.selectedOptions().length > 0}>
            <button type="button" class="br-multicombobox__clear"
              aria-label={`Clear all selections in ${props.label}`}
              disabled={locked()}
              onPointerDown={keepInputFocus}
              onClick={(event) => changeSelection(state.clear, event)}>
              <Icon name="close" />
            </button>
          </Show>
          <Combobox.Trigger class="br-combobox__trigger br-multicombobox__trigger"
            disabled={locked()} aria-label={`Show options for ${props.label}`}>
            <Icon name="chevron" />
          </Combobox.Trigger>
        </div>
      </>}
    </Combobox.Control>
    <Show when={props.description}>
      <Combobox.Description class="br-caption">{props.description}</Combobox.Description>
    </Show>
    <Show when={props.errorMessage}>
      <Combobox.ErrorMessage class="br-error">{props.errorMessage}</Combobox.ErrorMessage>
    </Show>
    <Combobox.Portal>
      <Combobox.Content class="br-popup br-select-popup br-multicombobox__popup">
        <Combobox.Listbox class="br-listbox" />
        {/* CSS observes the rendered list, not a second, possibly divergent filter. */}
        <p class="br-multicombobox__empty" role="status">No matches. Try another search.</p>
      </Combobox.Content>
    </Combobox.Portal>
  </Combobox>;
}
