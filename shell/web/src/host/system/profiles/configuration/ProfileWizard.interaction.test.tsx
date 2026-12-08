import { profileButton, profileStep } from "./profileTestControls";
import { waitForDialogCleanup } from "../../../../../test-support/dialogCleanup";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { ProfileWizard, ProfileFieldLabel } from "./ProfileWizard";
import { ProfileDialog } from "../catalog/SystemProfilePresentation";

let dispose: (() => void) | undefined;
afterEach(async () => {
  dispose?.();
  await waitForDialogCleanup();
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

function fixture(editing = false) {
  const [step, setStep] = createSignal("name");
  const [name, setName] = createSignal(editing ? "Existing profile" : "");
  const [busy, setBusy] = createSignal(false);
  const save = vi.fn(),
    cancel = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  dispose = render(
    () => (
      <ProfileDialog
        title="Profile test"
        description="Setup"
        closeLabel="Close profile"
        wizard
        locked={busy()}
        onClose={cancel}
      >
        <ProfileWizard
          steps={[
            {
              id: "name",
              title: "Name",
              description: "Choose a name",
              issue: name().trim() ? undefined : "Enter a name.",
            },
            { id: "model", title: "Model", description: "Pick your model" },
            { id: "review", title: "Review", description: "Ready to save" },
          ]}
          step={step()}
          onStep={setStep}
          editing={editing}
          busy={busy()}
          canFinish={!!name().trim()}
          onFinish={() => save(name())}
          onCancel={cancel}
        >
          <section hidden={step() !== "name"}>
            <label>
              <ProfileFieldLabel
                label="Profile name"
                help="A recognizable name for your conversation profile."
              />
              <input
                aria-label="Profile name"
                value={name()}
                onInput={(event) => setName(event.currentTarget.value)}
              />
            </label>
          </section>
          <section hidden={step() !== "model"}>Model settings</section>
          <section hidden={step() !== "review"}>{name()}</section>
        </ProfileWizard>
      </ProfileDialog>
    ),
    host,
  );
  const button = (label: string) => profileButton(document.body, label);
  const input = document.body.querySelector<HTMLInputElement>(
    'input[aria-label="Profile name"]',
  )!;
  return { host: document.body, button, input, save, cancel, step, setBusy };
}

test("finishing releases conditional save eligibility when the editor closes", () => {
  const [ready, setReady] = createSignal(true);
  const [busy] = createSignal(false);
  const observedReady = vi.fn(ready);
  const save = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  dispose = render(() => <ProfileWizard steps={[{ id: "save", title: "Save", description: "" }]}
    step="save" onStep={() => {}} canFinish={observedReady() && !busy()} onFinish={save}
    onCancel={() => {}}>Review</ProfileWizard>, host);
  profileButton(host, "Finish").click();
  expect(save).toHaveBeenCalledOnce();
  dispose();
  dispose = undefined;
  observedReady.mockClear();
  setReady(false);
  expect(observedReady).not.toHaveBeenCalled();
});

test("Next validates this step, Previous preserves the draft, and only Finish saves", async () => {
  const { host: _host, button, input, save, step } = fixture();
  button("Next").click();
  expect(step()).toBe("name");
  expect(document.body.querySelector('[role="alert"]')?.textContent).toBe(
    "Enter a name.",
  );
  input.value = "Research";
  input.dispatchEvent(new Event("input", { bubbles: true }));
  document.body
    .querySelector("form")!
    .dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  expect(step()).toBe("model");
  expect(save).not.toHaveBeenCalled();
  expect(input.closest("section")?.hidden).toBe(true);
  button("Previous").click();
  expect(input.value).toBe("Research");
  button("Next").click();
  button("Next").click();
  await Promise.resolve();
  expect(document.activeElement?.textContent).toBe("Review");
  expect(
    document.body.querySelector('.profile-wizard__progress')?.textContent,
  ).toContain("Review");
  expect(save).not.toHaveBeenCalled();
  button("Finish").click();
  expect(save).toHaveBeenCalledExactlyOnceWith("Research");
});

test("review explains missing choices and cannot save an incomplete draft", () => {
  const { host: _host, button, save } = fixture();
  const review = profileStep(document.body, "Review");
  expect(review.closest('[role="menu"]')?.classList.contains("br-popup")).toBe(true);
  expect(review.closest('[role="menu"]')?.classList.contains("br-menu")).toBe(true);
  expect(review.closest('[role="dialog"]')).toBe(button("Go to profile step").closest('[role="dialog"]'));
  expect(review.closest('[aria-hidden="true"]')).toBeNull();
  review.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  expect(button("Finish").disabled).toBe(true);
  expect(document.body.querySelector('[role="status"]')?.textContent).toBe(
    "Enter a name.",
  );
  document.body
    .querySelector("form")!
    .dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  expect(save).not.toHaveBeenCalled();
});

test("editing can jump between steps; cancellation saves nothing", () => {
  const { button, input, save, cancel } = fixture(true);
  profileStep(document.body, "Review").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  profileStep(document.body, "Name").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  expect(input.value).toBe("Existing profile");
  button("Cancel").click();
  expect(cancel).not.toHaveBeenCalled();
  button("Close setup").click();
  expect(cancel).toHaveBeenCalledOnce();
  expect(save).not.toHaveBeenCalled();
});

test("a save locks navigation and cancellation, while keyboard focus stays in the dialog", async () => {
  const { host: _host, button, cancel, setBusy } = fixture(true);
  profileStep(document.body, "Review").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await vi.waitFor(() => expect(button("Go to profile step").getAttribute("aria-expanded")).toBe("false"));
  await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
  // Kobalte removes the closed menu's focus scope on the next timer task.
  await new Promise<void>((resolve) => window.setTimeout(resolve, 0));
  button("Finish").focus();
  const outside = document.createElement("button");
  document.body.append(outside);
  outside.focus();
  expect(document.querySelector('[role="dialog"]')?.contains(document.activeElement)).toBe(true);
  setBusy(true);
  expect(button("Previous").disabled).toBe(true);
  expect(button("Cancel").disabled).toBe(true);
  document.body
    .querySelector('[role="dialog"]')!
    .dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
  expect(cancel).not.toHaveBeenCalled();
});

test("field info is available on keyboard focus", async () => {
  const { button } = fixture();
  const help = button("About profile name");
  help.focus();
  await vi.waitFor(() =>
    expect(
      document.getElementById(help.getAttribute("aria-describedby")!)
        ?.textContent,
    ).toContain("recognizable name"),
  );
});

test("step navigation uses standard menu items, preserves the draft, and never submits", async () => {
  const { button, input, step, save, cancel } = fixture(true);
  await Promise.resolve();
  const trigger = button("Go to profile step");
  trigger.focus();
  trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  const items = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')];
  expect(items.map(item => item.textContent)).toEqual(["Name", "Model", "Review"]);
  for (const item of items) {
    expect(item.classList.contains("br-menu-item")).toBe(true);
    expect(item.classList.contains("br-button")).toBe(false);
    expect(item.tagName).not.toBe("BUTTON");
  }
  expect(items[0]!.getAttribute("aria-current")).toBe("step");
  items[1]!.focus();
  items[1]!.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await vi.waitFor(() => expect(trigger.getAttribute("aria-expanded")).toBe("false"));
  expect(step()).toBe("model");
  expect(input.value).toBe("Existing profile");
  expect(save).not.toHaveBeenCalled();
  expect(cancel).not.toHaveBeenCalled();
});
