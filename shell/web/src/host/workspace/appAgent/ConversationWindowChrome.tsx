import { Button, Icon } from "@brane-uikit";
import { For, onCleanup, onMount } from "solid-js";
import { adjustWindow, placeWindow, readWindow, storeWindow, type Grip, type Rect } from "./windowGeometry";

const edges = ["n", "ne", "e", "se", "s", "sw", "w", "nw"] as const;

export function ConversationWindowChrome(props: {
  titleId: string; title: string; placementKey: string; close(): void;
}) {
  let header!: HTMLElement;
  let pane: HTMLElement, deck: HTMLElement, rect: Rect;
  const key = "branespace.app-conversation.placement.v1." + props.placementKey;
  let preferred = readWindow(key);
  let drag: { id: number; handle: HTMLElement; grip: Grip; start: Rect; x: number; y: number } | undefined;
  const area = () => ({ width: deck.clientWidth, height: deck.clientHeight });
  function draw(next: Rect) {
    rect = next;
    Object.assign(pane.style, { left: next.x + "px", top: next.y + "px", width: next.width + "px", height: next.height + "px" });
  }
  function remember() { preferred = rect; storeWindow(key, rect); }
  function finish(save: boolean) {
    if (!drag) return;
    const { id, handle } = drag;
    drag = undefined;
    delete deck.dataset.adjustingConversation;
    if (handle.hasPointerCapture(id)) handle.releasePointerCapture(id);
    if (save) remember();
    else draw(placeWindow(area(), preferred));
  }
  function begin(event: PointerEvent, grip: Grip) {
    if (drag || event.button !== 0 || !event.isPrimary || (event.target as Element).closest("button")) return;
    const handle = event.currentTarget as HTMLElement;
    handle.setPointerCapture(event.pointerId);
    drag = { id: event.pointerId, handle, grip, start: rect, x: event.clientX, y: event.clientY };
    deck.dataset.adjustingConversation = "";
    event.preventDefault();
    document.getElementById(props.titleId)?.focus({ preventScroll: true });
  }
  function move(event: PointerEvent) {
    if (drag && event.pointerId === drag.id) {
      draw(adjustWindow(drag.start, drag.grip, event.clientX - drag.x, event.clientY - drag.y, area()));
    }
  }
  function end(event: PointerEvent) { if (drag?.id === event.pointerId) finish(event.type === "pointerup"); }
  function keydown(event: KeyboardEvent) {
    if (event.key === "Escape" && !event.defaultPrevented && !event.isComposing) {
      event.preventDefault();
      if (drag) finish(false); else props.close();
      return;
    }
    if (event.target !== header.querySelector("h2") || !event.key.startsWith("Arrow")) return;
    const dx = event.key === "ArrowRight" ? 16 : event.key === "ArrowLeft" ? -16 : 0;
    const dy = event.key === "ArrowDown" ? 16 : event.key === "ArrowUp" ? -16 : 0;
    event.preventDefault();
    draw(adjustWindow(rect, event.shiftKey ? "se" : "move", dx, dy, area()));
    remember();
  }
  onMount(() => {
    pane = header.parentElement!;
    deck = pane.parentElement!;
    const place = () => { if (!drag) draw(placeWindow(area(), preferred)); };
    place();
    const observer = new ResizeObserver(() => { finish(false); place(); });
    observer.observe(deck);
    pane.addEventListener("pointermove", move);
    pane.addEventListener("pointerup", end);
    pane.addEventListener("pointercancel", end);
    pane.addEventListener("lostpointercapture", end);
    pane.addEventListener("keydown", keydown);
    onCleanup(() => {
      finish(false);
      observer.disconnect();
      pane.removeEventListener("pointermove", move);
      pane.removeEventListener("pointerup", end);
      pane.removeEventListener("pointercancel", end);
      pane.removeEventListener("lostpointercapture", end);
      pane.removeEventListener("keydown", keydown);
      for (const name of ["left", "top", "width", "height"]) pane.style.removeProperty(name);
    });
  });
  return <>
    <header ref={header} class="br-dialog-window__header workspace-conversation__header" onPointerDown={e => begin(e, "move")}>
      <h2 id={props.titleId} class="br-dialog-window__title" tabIndex={0}
        title="Arrow keys move the window. Shift and arrow keys resize it.">{props.title}</h2>
      <Button variant="quiet" type="button" aria-label="Close conversation" class="br-icon-button br-dialog-window__close"
        onClick={props.close}><Icon name="close" /></Button>
    </header>
    <For each={edges}>{edge => <span class="workspace-conversation__grip" data-edge={edge}
      aria-hidden="true" onPointerDown={e => begin(e, edge)} />}</For>
  </>;
}
