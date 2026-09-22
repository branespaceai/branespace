import { createEffect, createSignal, createUniqueId, For, onCleanup, onMount, Show } from "solid-js";
import { BraneMark, Icon } from "../icon/icon";
import { formatFileSize } from "./model";
import type { ChatMessage } from "./types";

/** Plain text is intentionally rendered as text, never as untrusted HTML. */
export type MessageItemProps = { message: ChatMessage; assistantName?: string; stoppedLabel?: string };

export function MessageItem(props: MessageItemProps) {
  const textId = createUniqueId();
  const [expanded, setExpanded] = createSignal(false);
  const [overflows, setOverflows] = createSignal(false);
  const [copyState, setCopyState] = createSignal<"idle" | "copied" | "failed">("idle");
  let textElement: HTMLParagraphElement | undefined;
  let resize: ResizeObserver | undefined;
  let resetCopy: ReturnType<typeof setTimeout> | undefined;
  let alive = true;
  const isUser = () => props.message.role === "user";

  function measure() {
    if (!textElement || !isUser()) return;
    const lineHeight = Number.parseFloat(getComputedStyle(textElement).lineHeight);
    // scrollHeight includes the clipped lines; the same test works when expanded.
    setOverflows(Number.isFinite(lineHeight) && textElement.scrollHeight > lineHeight * 8 + 2);
  }
  onMount(() => {
    measure();
    if (typeof ResizeObserver !== "undefined" && textElement) {
      resize = new ResizeObserver(measure);
      resize.observe(textElement);
    }
  });
  createEffect(() => {
    void props.message.text;
    queueMicrotask(() => { if (alive) measure(); });
  });
  onCleanup(() => { alive = false; resize?.disconnect(); clearTimeout(resetCopy); });

  async function copy() {
    clearTimeout(resetCopy);
    try {
      await navigator.clipboard.writeText(props.message.text);
      if (alive) setCopyState("copied");
    } catch { if (alive) setCopyState("failed"); }
    if (alive) resetCopy = setTimeout(() => setCopyState("idle"), 2200);
  }

  return <article class="br-chat-message" data-role={props.message.role} data-status={props.message.status}>
    <Show when={!isUser()}><span class="br-chat-message__mark" aria-hidden="true"><BraneMark /></span></Show>
    <div class="br-chat-message__body">
      <header class="br-chat-message__byline">
        <strong>{isUser() ? "You" : props.assistantName ?? "branespace"}</strong>
        <Show when={props.message.meta}><span>{props.message.meta}</span></Show>
      </header>
      <div class="br-chat-message__bubble">
        <Show when={props.message.attachments?.length}>
          <ul class="br-chat-files" aria-label="Message attachments">
            <For each={props.message.attachments}>{(file) => <li class="br-chat-file">
              <span class="br-chat-file__icon"><Icon name="file" /></span>
              <span><strong title={file.name}>{file.name}</strong><small>{file.detail ?? formatFileSize(file.size)}</small></span>
            </li>}</For>
          </ul>
        </Show>
        <Show when={props.message.text}><p id={textId} ref={textElement} class="br-chat-message__text"
          data-collapsed={isUser() && !expanded() ? "" : undefined}>{props.message.text}</p></Show>
        <Show when={isUser() && overflows()}>
          <button type="button" class="br-chat-expand" aria-expanded={expanded()} aria-controls={textId}
            onClick={() => setExpanded((value) => !value)}>
            {expanded() ? "Show less" : "Show more"}<Icon name="chevron" />
          </button>
        </Show>
      </div>
      <footer class="br-chat-message__actions">
        <Show when={props.message.text}><button type="button" class="br-chat-action" onClick={copy}
          aria-label={`Copy ${isUser() ? "your" : "assistant"} message`}>
          <Icon name={copyState() === "copied" ? "check" : "copy"} />
          <span>{copyState() === "copied" ? "Copied" : copyState() === "failed" ? "Copy unavailable" : "Copy"}</span>
        </button></Show>
        <span class="br-sr-only" role="status">{copyState() === "copied" ? "Message copied." : copyState() === "failed" ? "Clipboard unavailable. Select the text to copy it manually." : ""}</span>
        <Show when={props.message.status === "stopped"}><span class="br-caption">{props.stoppedLabel ?? "Response stopped"}</span></Show>
      </footer>
    </div>
  </article>;
}
