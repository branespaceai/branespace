import { Button, DialogWindow } from "@brane-uikit";
import { Show, createEffect, createSignal, createUniqueId, onCleanup, type JSX } from "solid-js";
import { UiAlert } from "../../ui/UiPrimitives";
import { ConnectionIconAction } from "./ConnectionControls";

export interface ConnectionWizardStep {
  readonly id: string;
  readonly label: string;
  readonly title: string;
  readonly description: string;
  readonly issue?: string;
}

/** Dialog presentation and navigation; the editor owns drafts and save operations. */
export function ConnectionWizard(props: {
  steps: readonly ConnectionWizardStep[];
  step: string;
  onStep: (id: string) => void;
  editing: boolean;
  busy: boolean;
  canFinish: boolean;
  finishLabel?: string;
  onFinish: () => void;
  onClose: () => void;
  notices: JSX.Element;
  children: JSX.Element;
}) {
  const formId = `connection-wizard-${createUniqueId()}`;
  const [attemptedStep, setAttemptedStep] = createSignal<string>();
  const [closeRequested, setCloseRequested] = createSignal(false);
  const index = () => Math.max(0, props.steps.findIndex(item => item.id === props.step));
  const current = () => props.steps[index()]!;
  const singleStep = () => props.steps.length === 1;
  const last = () => index() === props.steps.length - 1;
  const issue = () => props.busy ? undefined : last()
    ? props.steps.find(item => item.issue)?.issue
    : attemptedStep() === props.step ? current().issue : undefined;
  let heading: HTMLHeadingElement | undefined;
  let continueButton: HTMLButtonElement | undefined;
  let disposed = false;
  onCleanup(() => { disposed = true; });
  createEffect(() => {
    props.step;
    queueMicrotask(() => {
      if (disposed) return;
      const viewport = heading?.closest<HTMLElement>(".br-dialog-window__body");
      if (viewport) viewport.scrollTop = 0;
      heading?.focus({ preventScroll: true });
    });
  });
  function move(target: number) {
    if (props.busy || target < 0 || target >= props.steps.length) return;
    setAttemptedStep(undefined);
    props.onStep(props.steps[target]!.id);
  }
  function submit() {
    if (props.busy || closeRequested()) return;
    setAttemptedStep(props.step);
    if (current().issue) return;
    if (!last()) move(index() + 1);
    else {
      const invalid = props.steps.findIndex(item => item.issue);
      if (invalid >= 0) {
        move(invalid);
        setAttemptedStep(props.steps[invalid]!.id);
      } else if (props.canFinish) props.onFinish();
    }
  }
  return <>
    <DialogWindow class="connection-wizard" size={singleStep() ? "large" : "wide"} fill={!singleStep()}
      title={singleStep() ? "Review connection" : props.editing ? "Edit connection" : "Add connection"}
      closeLabel="Close connection editor" closeDisabled={props.busy} dismissOnOutside={false}
      initialFocus={() => heading} onClose={() => setCloseRequested(true)}
      titleAccessory={<Show when={!singleStep()}><ConnectionIconAction label="About connection setup" icon="info"
        tooltip="Choose a service, configure its connection, then review and save. Changes are saved only at the final step. Credentials are kept in your device’s vault. A saved connection’s service type cannot be changed. MCP sign-in and tool access have their own review after saving." /></Show>}
      footer={<div class="connection-wizard__footer-stack">
        <Show when={issue()}>{message =>
          <UiAlert severity="warning" title="Check this step" role="alert" class="connection-wizard__notice">{message()}</UiAlert>
        }</Show>
        {props.notices}
        <div class="connection-wizard__footer">
          <Show when={!singleStep()}><span>Step {index() + 1} of {props.steps.length}<small>{current().label}</small></span></Show>
          <div>
            <Show when={!singleStep()} fallback={
              <Button variant="secondary" type="button" disabled={props.busy} onClick={() => setCloseRequested(true)}>Cancel</Button>
            }><Button variant="secondary" type="button" disabled={props.busy || index() === 0} onClick={() => move(index() - 1)}>Back</Button></Show>
            <Button variant="primary" type="submit" form={formId} class="ui-async-button"
              aria-busy={props.busy} disabled={props.busy || (last() && !props.canFinish)}>
              {singleStep() ? "Save and continue" : last() ? props.finishLabel ?? (props.editing ? "Save changes" : "Save connection") : `Next: ${props.steps[index() + 1]!.label}`}
              <span class="ui-async-button__spinner" aria-hidden="true" hidden={!props.busy} />
            </Button>
          </div>
        </div>
      </div>}>
      <form id={formId} class="connection-editor" noValidate aria-busy={props.busy}
        onSubmit={event => { event.preventDefault(); submit(); }}>
        <header class="connection-wizard__intro">
          <Show when={!singleStep()}><p>Step {index() + 1} of {props.steps.length}</p></Show>
          <h3 ref={heading} tabIndex={-1}>{current().title}</h3>
          <span>{current().description}</span>
        </header>
        {props.children}
      </form>
    </DialogWindow>
    <Show when={closeRequested()}>
      <DialogWindow role="alertdialog" size="small" title="Close connection setup?"
        description="Unsaved changes and entered credentials will be cleared. Any changes already saved will remain."
        closeLabel="Continue connection setup" closeDisabled={props.busy} dismissOnOutside={false}
        initialFocus={() => continueButton} onClose={() => setCloseRequested(false)}>
        <div class="br-dialog__actions">
          <Button ref={continueButton} variant="secondary" onClick={() => setCloseRequested(false)}>Continue editing</Button>
          <Button variant="primary" disabled={props.busy} onClick={props.onClose}>Close setup</Button>
        </div>
      </DialogWindow>
    </Show>
  </>;
}
