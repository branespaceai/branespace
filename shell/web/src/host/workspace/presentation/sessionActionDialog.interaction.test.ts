import { afterEach, expect, test, vi } from "vitest";
import { requestSessionAction } from "./sessionActionDialog";

const controllers: AbortController[] = [];
afterEach(() => {
  controllers.splice(0).forEach(controller => controller.abort());
  document.body.replaceChildren();
});
function request(action: "rename" | "archive") {
  const controller = new AbortController();
  controllers.push(controller);
  return { controller, result: requestSessionAction({ action, title: "My conversation", signal: controller.signal }) };
}
const tick = () => new Promise(resolve => setTimeout(resolve, 0));

test("rename validates a nonblank name and returns the accepted trimmed text", async () => {
  const opener = document.createElement("button");
  document.body.append(opener);
  opener.focus();
  const { result } = request("rename");
  const input = document.querySelector<HTMLInputElement>('[role="dialog"] input')!;
  await tick();
  expect(document.activeElement).toBe(input);
  input.value = "   ";
  input.form!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  expect(input.validationMessage).toBe("Enter a conversation name.");
  expect(document.querySelector('[role="dialog"]')).not.toBeNull();
  input.value = " New name ";
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.form!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await expect(result).resolves.toBe("New name");
  await vi.waitFor(() => expect(document.activeElement).toBe(opener));
});

test("archive requires explicit acceptance; Escape cancels and restores its opener", async () => {
  const opener = document.createElement("button");
  document.body.append(opener);
  opener.focus();
  const { result } = request("archive");
  await tick();
  expect(document.activeElement?.textContent).toBe("Cancel");
  document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  await expect(result).resolves.toBeUndefined();
  await vi.waitFor(() => expect(document.activeElement).toBe(opener));
  expect(document.querySelector('[role="alertdialog"]')).toBeNull();
});

test("disposing the requesting workspace cancels an open action", async () => {
  const { result, controller } = request("archive");
  controller.abort();
  await expect(result).resolves.toBeUndefined();
  expect(document.querySelector('[role="alertdialog"]')).toBeNull();
});
