import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { ProfileWizard, ProfileFieldLabel } from "./ProfileWizard";
import { ProfileDialog } from "../catalog/SystemProfilePresentation";

let dispose: (() => void) | undefined;
afterEach(() => {
  dispose?.();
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
  const button = (label: string) =>
    [...host.querySelectorAll<HTMLButtonElement>("button")].find(
      (item) => (item.getAttribute("aria-label") ?? item.textContent) === label,
    )!;
  const input = host.querySelector<HTMLInputElement>(
    'input[aria-label="Profile name"]',
  )!;
  return { host, button, input, save, cancel, step, setBusy };
}

test("Next validates this step, Previous preserves the draft, and only Finish saves", async () => {
  const { host, button, input, save, step } = fixture();
  button("Next").click();
  expect(step()).toBe("name");
  expect(host.querySelector('[role="alert"]')?.textContent).toBe(
    "Enter a name.",
  );
  input.value = "Research";
  input.dispatchEvent(new Event("input", { bubbles: true }));
  host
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
    host.querySelector('[aria-current="step"]')?.getAttribute("aria-label"),
  ).toBe("Review");
  expect(save).not.toHaveBeenCalled();
  button("Finish").click();
  expect(save).toHaveBeenCalledExactlyOnceWith("Research");
});

test("review explains missing choices and cannot save an incomplete draft", () => {
  const { host, button, save } = fixture();
  button("Review").click();
  expect(button("Finish").disabled).toBe(true);
  expect(host.querySelector('[role="status"]')?.textContent).toBe(
    "Enter a name.",
  );
  host
    .querySelector("form")!
    .dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  expect(save).not.toHaveBeenCalled();
});

test("editing can jump between steps; cancellation saves nothing", () => {
  const { button, input, save, cancel } = fixture(true);
  button("Review").click();
  button("Name").click();
  expect(input.value).toBe("Existing profile");
  button("Cancel").click();
  expect(cancel).toHaveBeenCalledOnce();
  expect(save).not.toHaveBeenCalled();
});

test("a save locks navigation and cancellation, while keyboard focus stays in the dialog", () => {
  const { host, button, cancel, setBusy } = fixture(true);
  button("Review").click();
  button("Finish").focus();
  button("Finish").dispatchEvent(
    new KeyboardEvent("keydown", {
      key: "Tab",
      bubbles: true,
      cancelable: true,
    }),
  );
  expect(document.activeElement).toBe(button("Close profile"));
  button("Close profile").dispatchEvent(
    new KeyboardEvent("keydown", {
      key: "Tab",
      shiftKey: true,
      bubbles: true,
      cancelable: true,
    }),
  );
  expect(document.activeElement).toBe(button("Finish"));
  setBusy(true);
  expect(button("Previous").disabled).toBe(true);
  expect(button("Cancel").disabled).toBe(true);
  host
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
