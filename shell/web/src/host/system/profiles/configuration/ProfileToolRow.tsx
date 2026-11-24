import { Button, Icon, type IconName } from "@brane-uikit";
import { createUniqueId, type JSX } from "solid-js";

export function ProfileToolRow(props: {
  title: string;
  icon: IconName;
  summary: string;
  action: string;
  expanded: boolean;
  disabled?: boolean;
  onToggle: () => void;
  children: JSX.Element;
}) {
  const title = createUniqueId();
  const body = createUniqueId();
  return <section class="profile-tool-row" aria-labelledby={title}>
    <header class="profile-tool-row__header">
      <Icon name={props.icon} />
      <div>
        <h3 id={title}>{props.title}</h3>
        <span class="profile-tool-row__summary" aria-live="polite">{props.summary}</span>
      </div>
      <Button type="button" variant="secondary" aria-expanded={props.expanded} aria-controls={body} aria-describedby={title}
        disabled={props.disabled} onClick={props.onToggle}>{props.action}</Button>
    </header>
    <div id={body} class="profile-tool-row__body" hidden={!props.expanded}>{props.children}</div>
  </section>;
}
