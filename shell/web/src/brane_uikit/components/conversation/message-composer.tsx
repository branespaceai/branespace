import { createUniqueId, For, Show } from "solid-js";
import type { JSX } from "solid-js";
import { TextField } from "@kobalte/core/text-field";
import { Tooltip } from "@kobalte/core/tooltip";
import { Button } from "../button/button";
import { Icon } from "../icon/icon";
import { canSendMessage, formatFileSize, isSendShortcut, MAX_MESSAGE_LENGTH } from "./model";
import type { ChatAttachment } from "./types";

export type MessageComposerProps = {
  value: string;
  onValueChange: (value: string) => void;
  onSend: () => void;
  onStop?: () => void;
  busy?: boolean;
  disabled?: boolean;
  attachments?: readonly ChatAttachment[];
  onFilesSelected?: (files: File[]) => void;
  onRemoveAttachment?: (id: string) => void;
  /** Composable toolbar slot, e.g. a model/mode picker owned by the host. */
  tools?: JSX.Element;
  hint?: string;
  notice?: string;
  label?: string;
  placeholder?: string;
  class?: string;
  inputRef?: (element: HTMLTextAreaElement) => void;
};

export function MessageComposer(props: MessageComposerProps) {
  const hintId = createUniqueId();
  let picker: HTMLInputElement | undefined;
  let textarea: HTMLTextAreaElement | undefined;
  let composing = false;
  const canSend = () => canSendMessage(props.value, props.attachments?.length ?? 0, props.busy, props.disabled);
  function send(event: SubmitEvent) {
    event.preventDefault();
    if (!canSend()) return;
    props.onSend(); // The host owns clearing the draft, errors, and transport.
    textarea?.focus({ preventScroll: true });
  }
  function onKeyDown(event: KeyboardEvent & { currentTarget: HTMLTextAreaElement }) {
    if (composing || !canSend()) return;
    const touch = typeof matchMedia === "function" && matchMedia("(pointer: coarse)").matches;
    if (isSendShortcut(event, touch)) {
      event.preventDefault();
      event.currentTarget.form?.requestSubmit();
    }
  }
  return <div class="br-compose-region">
    <form class={`br-composer ${props.class ?? ""}`} onSubmit={send} aria-label="Message composer" data-busy={props.busy ? "" : undefined}>
      <Show when={props.attachments?.length}>
        <ul class="br-composer__attachments" aria-label="Selected attachments">
          <For each={props.attachments}>{(file) => <li class="br-composer__attachment">
            <Icon name="file" /><span><strong title={file.name}>{file.name}</strong><small>{formatFileSize(file.size)}</small></span>
            <Show when={props.onRemoveAttachment}><button type="button" class="br-attachment-remove"
              disabled={props.disabled || props.busy} aria-label={`Remove ${file.name}`}
              onClick={() => { props.onRemoveAttachment?.(file.id); textarea?.focus({ preventScroll: true }); }}><Icon name="close" /></button></Show>
          </li>}</For>
        </ul>
      </Show>
      <TextField class="br-composer__field" value={props.value} onChange={props.onValueChange} disabled={props.disabled}>
        <TextField.Label class="br-sr-only">{props.label ?? "Message"}</TextField.Label>
        <TextField.TextArea ref={(element) => { textarea = element; props.inputRef?.(element); }} class="br-composer__input" autoResize rows={2} maxLength={MAX_MESSAGE_LENGTH}
          placeholder={props.placeholder ?? "Give your next idea a little space…"} aria-describedby={hintId}
          onKeyDown={onKeyDown} onCompositionStart={() => { composing = true; }} onCompositionEnd={() => { composing = false; }} />
      </TextField>
      <div class="br-composer__footer">
        <div class="br-composer__tools">
          <Show when={props.onFilesSelected}>
            <input ref={picker} type="file" multiple hidden aria-label="Choose attachments" disabled={props.disabled || props.busy}
              onChange={(event) => {
                const files = Array.from(event.currentTarget.files ?? []);
                event.currentTarget.value = ""; // Selecting the same file after removal must work.
                if (files.length) props.onFilesSelected?.(files);
                textarea?.focus({ preventScroll: true });
              }} />
            <Tooltip openDelay={350} placement="top">
              <Tooltip.Trigger type="button" class="br-icon-button br-composer__attach" aria-label="Attach files"
                disabled={props.disabled || props.busy} onClick={() => picker?.click()}><Icon name="plus" /></Tooltip.Trigger>
              <Tooltip.Portal><Tooltip.Content class="br-tooltip br-frosted br-frosted--dense">Attach files</Tooltip.Content></Tooltip.Portal>
            </Tooltip>
          </Show>
          {props.tools}
        </div>
        <div class="br-composer__submit">
          <Show when={props.value.length > MAX_MESSAGE_LENGTH - 1000}>
            <span class="br-composer__count">{props.value.length.toLocaleString()} / {MAX_MESSAGE_LENGTH.toLocaleString()}</span>
          </Show>
          <Show when={props.busy && props.onStop} fallback={
            <Button class="br-send" variant="primary" type="submit" disabled={!canSend()} aria-label="Send message"><Icon name="up" /></Button>
          }>
            <Button class="br-send" variant="primary" type="button" onClick={() => { props.onStop?.(); textarea?.focus({ preventScroll: true }); }} aria-label="Stop response"><Icon name="stop" /></Button>
          </Show>
        </div>
      </div>
    </form>
    <div class="br-compose-caption" id={hintId}>
      <span><Icon name="lock" />{props.hint ?? "Enter to send · Shift+Enter for a new line"}</span>
      <span class="br-compose-shortcut" aria-hidden="true">Shift + Enter <span>↵</span></span>
    </div>
    <Show when={props.notice}><p class="br-compose-notice" role="status">{props.notice}</p></Show>
  </div>;
}
