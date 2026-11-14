import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { archiveShortcutAriaKeys, archiveShortcutLabel, bindArchiveShortcut } from "./archiveShortcut";

describe("active conversation archive shortcut", () => {
  let dispose: () => void;
  let enabled = true;
  let active: string | undefined;
  const archive = vi.fn(async (_viewId: string) => undefined);
  const press = (overrides: KeyboardEventInit = {}, target: EventTarget = window) => {
    const event = new KeyboardEvent("keydown", {
      key: "A", ctrlKey: true, shiftKey: true, bubbles: true, cancelable: true, ...overrides,
    });
    target.dispatchEvent(event);
    return event;
  };
  beforeEach(() => {
    document.body.replaceChildren();
    vi.spyOn(navigator, "platform", "get").mockReturnValue("Linux x86_64");
    enabled = true;
    active = "view-one";
    archive.mockClear();
    dispose = bindArchiveShortcut({ activeConversationView: () => active, enabled: () => enabled, archive });
  });
  afterEach(() => { dispose(); vi.restoreAllMocks(); document.body.replaceChildren(); });

  test.each(["MacIntel", "Win32", "Linux x86_64"])("uses the platform modifier on %s", platform => {
    vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
    const mac = platform === "MacIntel";
    expect(press({ ctrlKey: !mac, metaKey: mac }).defaultPrevented).toBe(true);
    expect(archive).toHaveBeenCalledExactlyOnceWith("view-one");
    expect(archiveShortcutLabel()).toBe(mac ? "⇧⌘A" : "Ctrl+Shift+A");
    expect(archiveShortcutAriaKeys()).toBe(mac ? "Meta+Shift+A" : "Control+Shift+A");
    press({ ctrlKey: mac, metaKey: !mac });
    expect(archive).toHaveBeenCalledTimes(1);
  });

  test.each([
    { repeat: true }, { isComposing: true }, { shiftKey: false }, { altKey: true },
    { metaKey: true }, { key: "b" }, { ctrlKey: false },
  ])("does not archive for %j", modifiers => {
    press(modifiers);
    expect(archive).not.toHaveBeenCalled();
  });

  test("honors consumed events, disabled authority, non-conversation views and disposal", () => {
    const handled = new KeyboardEvent("keydown", { key: "A", ctrlKey: true, shiftKey: true, cancelable: true });
    handled.preventDefault();
    window.dispatchEvent(handled);
    enabled = false;
    press();
    enabled = true;
    active = undefined;
    press();
    active = "view-two";
    dispose();
    press();
    expect(archive).not.toHaveBeenCalled();
  });

  test.each(["dialog", "alertdialog", "menu", "listbox"])("does not archive behind an open %s", role => {
    const overlay = document.createElement("div");
    overlay.setAttribute("role", role);
    document.body.append(overlay);
    press();
    expect(archive).not.toHaveBeenCalled();
    overlay.hidden = true;
    press();
    expect(archive).toHaveBeenCalledExactlyOnceWith("view-one");
  });

  test("works from the composer without changing its text", () => {
    const composer = document.createElement("textarea");
    composer.value = "Unsent draft";
    document.body.append(composer);
    composer.focus();
    expect(press({ key: "a" }, composer).defaultPrevented).toBe(true);
    expect(composer.value).toBe("Unsent draft");
    expect(archive).toHaveBeenCalledExactlyOnceWith("view-one");
  });
});
