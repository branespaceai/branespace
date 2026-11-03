import { Button, DropdownMenu, Icon, RadioGroup } from "@brane-uikit";
import {
  For,
  Show,
  createEffect,
  createSignal,
  onCleanup,
  onMount,
  type JSX,
} from "solid-js";
import { UiAlert, UiKeyValueTable } from "../../../ui/UiPrimitives";
import { ProfileTextField } from "./ProfileControls";
import { ProfileHelpTip, useProfileDialog } from "../catalog/SystemProfilePresentation";

export interface ProfileWizardStep {
  readonly id: string;
  readonly title: string;
  readonly description: string;
  readonly issue?: string;
}

/** Presentation only: editors retain their drafts and own their save operations. */
export function ProfileWizard(props: {
  readonly steps: readonly ProfileWizardStep[];
  readonly step: string;
  readonly onStep: (id: string) => void;
  readonly editing?: boolean;
  readonly busy?: boolean;
  readonly canFinish: boolean;
  readonly finishIssue?: string | null;
  readonly onFinish: () => void;
  readonly onCancel: () => void;
  readonly class?: string;
  readonly notices?: JSX.Element;
  readonly subject?: string;
  readonly noValidate?: boolean;
  readonly saveNotice?: string;
  readonly finishLabel?: string;
  readonly children: JSX.Element;
}) {
  const dialog = useProfileDialog();
  const [issue, setIssue] = createSignal<string>();
  const [popupOwner, setPopupOwner] = createSignal<HTMLElement>();
  let form!: HTMLFormElement;
  onMount(() => setPopupOwner(form.closest<HTMLElement>('[role="dialog"]') ?? undefined));
  const index = () =>
    Math.max(
      0,
      props.steps.findIndex((item) => item.id === props.step),
    );
  const current = () => props.steps[index()]!;
  const last = () => index() === props.steps.length - 1;
  let heading: HTMLHeadingElement | undefined;
  let disposed = false;
  onCleanup(() => {
    disposed = true;
  });
  createEffect(() => {
    props.step;
    setIssue(undefined);
    queueMicrotask(() => {
      if (!disposed) {
        const viewport = heading?.closest<HTMLElement>(".profile-wizard__body");
        if (viewport) viewport.scrollTop = 0;
        heading?.focus({ preventScroll: true });
      }
    });
  });
  function move(target: number) {
    if (props.busy) return;
    props.onStep(props.steps[target]!.id);
  }
  function submit() {
    if (props.busy) return;
    if (!last()) {
      if (current().issue) {
        setIssue(current().issue);
        return;
      }
      move(index() + 1);
      return;
    }
    const invalid = props.steps.find((item) => item.issue);
    if (invalid) {
      props.onStep(invalid.id);
      setIssue(invalid.issue);
      return;
    }
    if (props.canFinish) props.onFinish();
    else
      setIssue(
        props.finishIssue ?? "Complete the required choices before saving.",
      );
  }
  return (
    <form
      ref={form}
      class={`profile-editor-form profile-wizard ${props.class ?? ""}`}
      aria-busy={props.busy}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <div class="profile-wizard__body">
        <header class="profile-wizard__intro">
          <p class="profile-wizard__eyebrow">
            Step {index() + 1} of {props.steps.length}
          </p>
          <h3 ref={heading} tabIndex={-1}>
            {current().title}
          </h3>
          <p>{current().description}</p>
        </header>
        {props.children}
      </div>
      <footer class="profile-wizard__footer-stack">
        <div class="profile-wizard__notices">
          <Show when={dialog?.notice()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
        {props.notices}
        <Show when={issue()}>
          <UiAlert severity="warning" role="alert">{issue()}</UiAlert>
        </Show>
        <Show when={last() && !props.canFinish && !props.busy && props.finishIssue !== null}>
          <UiAlert severity="warning" role="status">
            {props.steps.find((item) => item.issue)?.issue ??
              props.finishIssue ??
              "Complete the required choices before saving."}
          </UiAlert>
        </Show>
        </div>
        <div class="profile-wizard__footer">
          <div class="profile-wizard__progress">
            <DropdownMenu placement="top-start">
              <DropdownMenu.Trigger as={Button} variant="quiet" type="button" disabled={props.busy}
                aria-label="Go to profile step" class="profile-wizard__step-menu">
                Step {index() + 1} of {props.steps.length}<small>{current().title}</small><Icon name="chevron" />
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal mount={popupOwner()}><DropdownMenu.Content class="br-popup br-menu">
                <For each={props.steps}>{(item, position) =>
                  <DropdownMenu.Item class="br-menu-item"
                    disabled={props.busy} aria-label={item.title} aria-current={item.id === props.step ? "step" : undefined}
                    onSelect={() => move(position())}>
                    <span>{item.title}</span><Show when={item.id === props.step}><Icon name="check" /></Show>
                  </DropdownMenu.Item>
                }</For>
              </DropdownMenu.Content></DropdownMenu.Portal>
            </DropdownMenu>
          </div>
        <Button variant="quiet"
          type="button"
          class="system-action system-action--quiet"
          disabled={props.busy}
          onClick={() => dialog ? dialog.requestClose() : props.onCancel()}
        >
          Cancel
        </Button>
        <Show when={index() > 0}>
          <Button variant="quiet"
            type="button"
            class="system-action system-action--quiet"
            disabled={props.busy}
            onClick={() => move(index() - 1)}
          >
            Previous
          </Button>
        </Show>
        <Button variant="primary"
          type="submit"
          class="system-action ui-async-button"
          aria-busy={props.busy ?? false}
          disabled={props.busy || (last() && !props.canFinish)}
        >
          {last() ? props.finishLabel ?? "Finish" : "Next"}
          <span class="ui-async-button__spinner" aria-hidden="true" hidden={!props.busy || !last()} />
        </Button>
        </div>
      </footer>
    </form>
  );
}

export function ProfileFieldLabel(props: {
  readonly label: string;
  readonly help: string;
}) {
  return (
    <span class="profile-field-label">
      {props.label}
      <ProfileHelpTip
        ariaLabel={`About ${props.label.toLowerCase()}`}
        label={props.help}
      />
    </span>
  );
}

export type ProfileRunType = "model-only" | "sequential" | "function-tools" | "routing";
export const PROFILE_RUN_TYPES = [
  {
    id: "model-only",
    title: "Basic Inference",
    description: "A direct model response for a focused request.",
    example: "Draft, explain, translate or summarize.",
    detail:
      "Uses an agent engine and a model. This type has no learned Memory or computer binding.",
  },
  {
    id: "sequential",
    title: "Agent",
    description: "An agent that plans, breaks goals into tasks and subtasks, and checks its results.",
    example: "Work on files, run commands, build artifacts and use your selected MCP services and tools.",
    detail:
      "Uses an agent engine, model and computer. Memory and tools are optional, and you can add them to this profile later. Actions follow your permissions.",
  },
  {
    id: "routing", title: "Router",
    description: "Choose a saved profile for each request.",
    example: "Use Basic Inference for simple requests and an Agent for tasks needing tools.",
    detail: "Uses a routing plugin and your exact saved destination choices. Routing access and destination permissions are reviewed separately.",
  },
] as const;

export function ProfileBasicsFields(props: {
  readonly name: string;
  readonly onName: (value: string) => void;
  readonly family: ProfileRunType;
  readonly onFamily?: (value: ProfileRunType) => void;
  readonly disabled?: boolean;
}) {
  const visibleFamily = () => props.family === "function-tools" ? "sequential" : props.family;
  return (
    <>
      <div class="profile-editor-fields profile-editor-fields--identity">
        <ProfileTextField label="Profile name" required maxLength={128} value={props.name}
          placeholder="e.g. Research assistant" disabled={props.disabled} onChange={props.onName} />
      </div>
      <RadioGroup class="profile-type-cards" value={visibleFamily()} disabled={props.disabled || !props.onFamily}
        onChange={value => props.onFamily?.(value as ProfileRunType)}>
        <RadioGroup.Label class="br-label">How should this profile work?</RadioGroup.Label>
        <div class="profile-type-cards__choices">
          <For each={PROFILE_RUN_TYPES.filter(item => props.onFamily || item.id === visibleFamily())}>{item =>
            <RadioGroup.Item class="profile-type-card" value={item.id}>
              <RadioGroup.ItemInput aria-label={item.title} />
              <RadioGroup.ItemControl class="br-radio__control"><RadioGroup.ItemIndicator class="br-radio__indicator" /></RadioGroup.ItemControl>
              <RadioGroup.ItemLabel><strong>{item.title}</strong><span>{item.description}</span><small>{item.example}</small></RadioGroup.ItemLabel>
            </RadioGroup.Item>
          }</For>
        </div>
      </RadioGroup>
      <p class="profile-wizard__hint">{PROFILE_RUN_TYPES.find(item => item.id === visibleFamily())?.detail}</p>
    </>
  );
}

export function ProfileReview(props: {
  readonly items: readonly { label: string; value: string }[];
}) {
  return <UiKeyValueTable label="Review profile" compact>
    <For each={props.items}>{item => <tr><th scope="row">{item.label}</th><td>{item.value || "Not selected"}</td></tr>}</For>
  </UiKeyValueTable>;
}
