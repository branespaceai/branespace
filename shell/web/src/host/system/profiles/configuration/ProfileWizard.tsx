import {
  For,
  Show,
  createEffect,
  createSignal,
  onCleanup,
  type JSX,
} from "solid-js";
import { ProfileHelpTip } from "../catalog/SystemProfilePresentation";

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
  readonly finishIssue?: string;
  readonly onFinish: () => void;
  readonly onCancel: () => void;
  readonly class?: string;
  readonly notices?: JSX.Element;
  readonly subject?: string;
  readonly saveNotice?: string;
  readonly children: JSX.Element;
}) {
  const [issue, setIssue] = createSignal<string>();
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
      if (!disposed) heading?.focus({ preventScroll: true });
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
      class={`profile-editor-form profile-wizard ${props.class ?? ""}`}
      aria-busy={props.busy}
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <nav class="profile-wizard__steps" aria-label={`${props.subject ?? "Profile"} setup steps`}>
        <ol>
          <For each={props.steps}>
            {(item, position) => (
              <li>
                <button
                  type="button"
                  aria-label={item.title}
                  aria-current={item.id === props.step ? "step" : undefined}
                  disabled={props.busy}
                  onClick={() => move(position())}
                >
                  <span class="profile-wizard__number" aria-hidden="true">
                    {position() + 1}
                  </span>
                  <span>{item.title}</span>
                </button>
              </li>
            )}
          </For>
        </ol>
      </nav>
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
        {props.notices}
        <Show when={issue()}>
          <p class="system-error" role="alert">
            {issue()}
          </p>
        </Show>
        <Show when={last() && !props.canFinish && !props.busy}>
          <p class="system-callout" role="status">
            {props.steps.find((item) => item.issue)?.issue ??
              props.finishIssue ??
              "Complete the required choices before saving."}
          </p>
        </Show>
        {props.children}
      </div>
      <footer class="profile-wizard__footer">
        <button
          type="button"
          class="system-action system-action--quiet"
          disabled={props.busy}
          onClick={props.onCancel}
        >
          Cancel
        </button>
        <p>
          {props.saveNotice ?? (props.editing
            ? "Changes are saved only when you finish."
            : `Your ${(props.subject ?? "profile").toLowerCase()} is saved only when you finish.`)}
        </p>
        <Show when={index() > 0}>
          <button
            type="button"
            class="system-action system-action--quiet"
            disabled={props.busy}
            onClick={() => move(index() - 1)}
          >
            Previous
          </button>
        </Show>
        <button
          type="submit"
          class="system-action"
          disabled={props.busy || (last() && !props.canFinish)}
        >
          {last() ? "Finish" : "Next"}
        </button>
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

export type ProfileRunType = "model-only" | "sequential" | "function-tools";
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
] as const;

export function ProfileBasicsFields(props: {
  readonly name: string;
  readonly onName: (value: string) => void;
  readonly family: ProfileRunType;
  readonly onFamily?: (value: ProfileRunType) => void;
  readonly disabled?: boolean;
}) {
  const visibleFamily = () => props.family === "model-only" ? "model-only" : "sequential";
  return (
    <>
      <div class="profile-editor-fields profile-editor-fields--identity">
        <label>
          <ProfileFieldLabel
            label="Profile name"
            help="A name you will recognize when choosing a profile in a conversation. You can change it later."
          />
          <input
            aria-label="Profile name"
            maxLength={128}
            value={props.name}
            placeholder="e.g. Research assistant"
            disabled={props.disabled}
            onInput={(event) => props.onName(event.currentTarget.value)}
          />
        </label>
      </div>
      <fieldset class="profile-type-cards" disabled={props.disabled}>
        <legend>
          <ProfileFieldLabel
            label="How should this profile work?"
            help="Basic Inference provides a direct model response. Agent plans and works through a goal, with optional Memory, MCP connections and tools that you can change later."
          />
        </legend>
        <For
          each={PROFILE_RUN_TYPES.filter(
            (item) => props.onFamily || item.id === visibleFamily(),
          )}
        >
          {(item) => (
            <label classList={{ "is-selected": visibleFamily() === item.id }}>
              <Show when={props.onFamily}>
                <input
                  type="radio"
                  name="run-profile-family"
                  value={item.id}
                  checked={visibleFamily() === item.id}
                  disabled={props.disabled}
                  onChange={() => props.onFamily?.(item.id)}
                />
              </Show>
              <span>
                <strong>{item.title}</strong>
                <span>{item.description}</span>
                <small>{item.example}</small>
                <Show when={item.id === visibleFamily()}>
                  <small class="profile-type-cards__detail">
                    {item.detail}
                  </small>
                </Show>
              </span>
            </label>
          )}
        </For>
      </fieldset>
    </>
  );
}

export function ProfileReview(props: {
  readonly items: readonly { label: string; value: string }[];
}) {
  return (
    <dl class="profile-wizard__review">
      <For each={props.items}>
        {(item) => (
          <div>
            <dt>{item.label}</dt>
            <dd>{item.value || "Not selected"}</dd>
          </div>
        )}
      </For>
    </dl>
  );
}
