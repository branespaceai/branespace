import { SegmentedControl } from "@brane-uikit";
import { For, createSignal } from "solid-js";
import { render } from "solid-js/web";

export type FileFace = "text" | "3d";

export function fileFaceControl(title: string, change: (face: FileFace) => void) {
  const element = document.createElement("span");
  element.className = "contextual-view__faces";
  const [face, setFace] = createSignal<FileFace>("text");
  const dispose = render(() =>
    <SegmentedControl class="br-segmented" aria-label={`Preview of ${title}`} value={face()}
      onChange={value => { if (value === "text" || value === "3d") change(value); }}>
      <For each={["text", "3d"] as const}>{id =>
        <SegmentedControl.Item class="br-segmented__item" value={id}>
          <SegmentedControl.ItemInput />
          <SegmentedControl.ItemLabel class="br-segmented__label">{id === "text" ? "Text" : "3D"}</SegmentedControl.ItemLabel>
        </SegmentedControl.Item>}
      </For>
    </SegmentedControl>, element);
  return { element, face, setFace, dispose };
}
