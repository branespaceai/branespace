import { createSignal } from "solid-js";
import { DialogWindow } from "@brane-uikit";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { ProfileDisclosure, ProfileFetchButton, ProfileModelCombobox, ProfileSelect, ProfileTextField } from "./ProfileControls";
import { chooseProfileOption, profileControl, profileOptions, profileValue } from "./profileTestControls";

const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

test("compound model and collection identifiers support keyboard selection without changing their values", async () => {
  const collection = JSON.stringify('Research "notes"');
  const model = JSON.stringify(["provider", "model:latest"]);
  const selected = vi.fn();
  disposers.push(render(() => {
    const [value, setValue] = createSignal("");
    return <>
      <ProfileSelect label="Collection" value={value()} options={[{ value: "", label: "Keep current collection" }, { value: collection, label: "Research notes" }]}
        onChange={next => { setValue(next); selected(next); }} />
      <ProfileModelCombobox label="Model" value={value()} options={[{ value: model, label: "Provider (model:latest)" }]}
        onChange={next => { setValue(next); selected(next); }} />
    </>;
  }, document.body));
  await Promise.resolve();
  expect(profileControl(document.body, "Collection").textContent).toContain("Keep current collection");
  chooseProfileOption(profileControl(document.body, "Collection"), collection);
  expect(selected).toHaveBeenLastCalledWith(collection);
  chooseProfileOption(profileControl(document.body, "Collection"), "");
  expect(selected).toHaveBeenLastCalledWith("");
  expect(profileControl(document.body, "Collection").textContent).toContain("Keep current collection");
  chooseProfileOption(profileControl(document.body, "Model"), model);
  expect(selected).toHaveBeenLastCalledWith(model);
  expect(profileValue(profileControl(document.body, "Model"))).toBe(model);
  expect(profileControl(document.body, "Model").getAttribute("aria-expanded")).toBe("false");
});

test("refreshing choices retains an existing model and Escape closes its popup without clearing it", async () => {
  const changed = vi.fn();
  const [options, setOptions] = createSignal([{ value: "saved", label: "Saved model" }]);
  disposers.push(render(() => <ProfileModelCombobox label="Model" value="saved" options={options()} onChange={changed} />, document.body));
  await Promise.resolve();
  setOptions([{ value: "new", label: "New model" }]);
  const control = profileControl(document.body, "Model");
  expect(profileOptions(control).map(item => item.dataset.value)).toEqual(["saved", "new"]);
  control.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  expect(control.getAttribute("aria-expanded")).toBe("false");
  expect(profileValue(control)).toBe("saved");
  expect(changed).not.toHaveBeenCalled();
});

test("required field errors are associated with the input and accordion drafts survive collapse", () => {
  const [open, setOpen] = createSignal(false);
  disposers.push(render(() => {
    const [name, setName] = createSignal("");
    return <ProfileDisclosure title="Details" open={open()}>
      <ProfileTextField label="Profile name" required value={name()} onChange={setName} />
    </ProfileDisclosure>;
  }, document.body));
  const trigger = document.querySelector<HTMLButtonElement>(".br-accordion__trigger")!;
  expect(trigger.getAttribute("aria-expanded")).toBe("false");
  setOpen(true);
  expect(trigger.getAttribute("aria-expanded")).toBe("true");
  const input = profileControl(document.body, "Profile name") as HTMLInputElement;
  input.focus(); input.blur();
  expect(input.getAttribute("aria-invalid")).toBe("true");
  expect(document.getElementById(input.getAttribute("aria-describedby")!)?.textContent).toBe("Profile name is required.");
  input.value = "Research"; input.dispatchEvent(new Event("input", { bubbles: true }));
  trigger.click(); trigger.click();
  expect(input.value).toBe("Research");
  expect(input.getAttribute("aria-invalid")).not.toBe("true");
});

test("a pending fetch disables its button and keeps progress inside the action", () => {
  const click = vi.fn();
  disposers.push(render(() => <ProfileFetchButton busy onClick={click} />, document.body));
  const button = document.querySelector<HTMLButtonElement>("button")!;
  expect(button.textContent).toBe("Fetch models");
  expect(button.getAttribute("aria-busy")).toBe("true");
  expect(button.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
  button.click();
  expect(click).not.toHaveBeenCalled();
});

test("pickers in a nested dialog keep their options inside the accessible dialog", async () => {
  disposers.push(render(() => <DialogWindow title="Settings" onClose={() => {}}>
    <DialogWindow title="Profile setup" onClose={() => {}}>
      <ProfileSelect label="Provider" value="provider" options={[{ value: "provider", label: "Provider" }]} onChange={() => {}} />
      <ProfileModelCombobox label="Model" value="model" options={[{ value: "model", label: "Model" }]} onChange={() => {}} />
    </DialogWindow>
  </DialogWindow>, document.body));
  await Promise.resolve();
  for (const label of ["Provider", "Model"]) {
    const control = profileControl(document.body, label);
    const [option] = profileOptions(control);
    expect(option).toBeDefined();
    expect(option.closest('[role="dialog"]')).toBe(control.closest('[role="dialog"]'));
    expect(option.closest('[aria-hidden="true"]')).toBeNull();
    option.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  }
});
