import { For, Show } from "solid-js";
import { BraneMark } from "../icon/icon";
import { MessageItem } from "./message-item";
import type { ChatMessage } from "./types";

export type MessageThreadProps = {
  messages: readonly ChatMessage[];
  busy?: boolean;
  busyLabel?: string;
  assistantName?: string;
  stoppedLabel?: string;
};

export function MessageThread(props: MessageThreadProps) {
  // Natural document flow: no nested scroll area, history truncation, or forced auto-scroll.
  return <div class="br-chat-thread" role="log" aria-label="Conversation" aria-live="polite" aria-relevant="additions">
    <For each={props.messages}>{(message) => <MessageItem message={message} assistantName={props.assistantName} stoppedLabel={props.stoppedLabel} />}</For>
    <Show when={props.busy}>
      <div class="br-chat-pending">
        <span class="br-chat-message__mark" aria-hidden="true"><BraneMark /></span>
        <span class="br-chat-pending__dots" aria-hidden="true"><i /><i /><i /></span>
        <span>{props.busyLabel ?? "Preparing a response…"}</span>
      </div>
    </Show>
  </div>;
}
