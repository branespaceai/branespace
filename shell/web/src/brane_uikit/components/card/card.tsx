import { createUniqueId, Show } from "solid-js";
import type { JSX } from "solid-js";
import { Icon } from "../icon/icon";
import type { IconName } from "../icon/icon";

export type CardProps = {
  title: string; icon: IconName; note?: string; class?: string; id?: string;
  action?: JSX.Element; children: JSX.Element;
};

export function Card(props: CardProps) {
  const label = createUniqueId();
  return <section id={props.id} class={`br-card ${props.class ?? ""}`} aria-labelledby={label}>
    <header class="br-card__header">
      <div class="br-card__title"><Icon name={props.icon} /><h2 id={label}>{props.title}</h2></div>
      {props.action}
      <Show when={props.note}><span class="br-card__note">{props.note}</span></Show>
    </header>
    <div class="br-card__body">{props.children}</div>
  </section>;
}
