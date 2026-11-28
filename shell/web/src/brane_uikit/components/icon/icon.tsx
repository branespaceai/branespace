import { For } from "solid-js";
import branespaceMark from "./branespace-mark.png";

const paths = {
  plus: ["M12 5v14M5 12h14"],
  minus: ["M5 12h14"],
  arrow: ["M5 12h14m-5-5 5 5-5 5"],
  up: ["M12 19V5m-5 5 5-5 5 5"],
  chevron: ["m8 10 4 4 4-4"],
  left: ["m14 7-5 5 5 5"],
  right: ["m10 7 5 5-5 5"],
  close: ["m6 6 12 12M6 18 18 6"],
  check: ["m5 12 4 4L19 6"],
  search: ["M20 20l-5-5", "M10.5 3a7.5 7.5 0 1 0 0 15 7.5 7.5 0 0 0 0-15Z"],
  grid: ["M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z"],
  expandHorizontal: ["M3 5v14M21 5v14M8 8l-4 4 4 4m8-8 4 4-4 4M4 12h16"],
  collapseHorizontal: ["M3 5v14M21 5v14M4 12h6m-3-3 3 3-3 3m13-3h-6m3-3-3 3 3 3"],
  resize: ["M14 4h6v6M10 20H4v-6M20 4l-6.5 6.5M4 20l6.5-6.5"],
  grip: ["M9 5h.01M15 5h.01M9 12h.01M15 12h.01M9 19h.01M15 19h.01"],
  density: ["M5 5.5h14M5 10h14M5 14.5h14M5 19h14"],
  layers: ["m12 3 9 5-9 5-9-5 9-5ZM3 12l9 5 9-5M3 16l9 5 9-5"],
  sliders: ["M5 3v6m0 4v8M12 3v12m0 4v2M19 3v2m0 4v12M2 9h6m1 6h6m1-10h6"],
  moon: ["M20 13a8.5 8.5 0 0 1-9-9 8.5 8.5 0 1 0 9 9Z"],
  sun: ["M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19"],
  orbit: ["M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z", "M19.5 4.5c2.5 2.5 1.2 8-3 12s-9.5 5.5-12 3-1.2-8 3-12 9.5-5.5 12-3Z"],
  exit: ["M10 4H4v16h6", "M9 12h12m-5-5 5 5-5 5"],
  spark: ["m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3Z"],
  command: ["M8 8h8v8H8zM8 8V5a3 3 0 1 0-3 3h3Zm8 0h3a3 3 0 1 0-3-3v3ZM8 16H5a3 3 0 1 0 3 3v-3Zm8 0v3a3 3 0 1 0 3-3h-3Z"],
  more: ["M4 12h.01M12 12h.01M20 12h.01"],
  star: ["m12 3 2.8 5.7 6.2.9-4.5 4.4 1 6.2-5.5-2.9-5.5 2.9 1-6.2L3 9.6l6.2-.9L12 3Z"],
  copy: ["M9 8h10v13H9zM15 8V3H4v13h5"],
  download: ["M12 3v12m-4-4 4 4 4-4M5 16v5h14v-5"],
  reset: ["M4 9a8 8 0 1 1 0 7M4 3v6h6"],
  bell: ["M5 16h14l-2-3V9a5 5 0 0 0-10 0v4l-2 3Zm5 4h4"],
  lock: ["M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3"],
  file: ["M6 3h8l4 4v14H6zM14 3v5h4M9 12h6m-6 4h6"],
  folder: ["M3 6h7l2 3h9v11H3z"],
  link: ["m9 15 6-6M7 14l-1 1a3.5 3.5 0 0 0 5 5l3-3a3.5 3.5 0 0 0 0-5M17 10l1-1a3.5 3.5 0 0 0-5-5l-3 3a3.5 3.5 0 0 0 0 5"],
  thumbsUp: ["M7 10v11H3V10h4Zm0 0 5-8h1a2 2 0 0 1 2 2v5h4a2 2 0 0 1 2 2l-2 8a2 2 0 0 1-2 2H7"],
  thumbsDown: ["M7 14V3H3v11h4Zm0 0 5 8h1a2 2 0 0 0 2-2v-5h4a2 2 0 0 0 2-2l-2-8a2 2 0 0 0-2-2H7"],
  message: ["M4 4h16v12H9l-5 4V4Z"],
  code: ["m8 6-6 6 6 6m8-12 6 6-6 6m-3-14-2 16"],
  globe: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM3 12h18M12 3c5 5 5 13 0 18-5-5-5-13 0-18Z"],
  cpu: ["M6 6h12v12H6zM9 9h6v6H9zM9 2v4m6-4v4M9 18v4m6-4v4M2 9h4m-4 6h4M18 9h4m-4 6h4"],
  stop: ["M7 7h10v10H7z"],
  play: ["m8 5 11 7-11 7V5Z"],
  info: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 11v6m0-10v.01"],
  edit: ["m16 4 4 4M3 21l5-1L21 7a2.8 2.8 0 0 0-4-4L4 16l-1 5Z"],
  trash: ["M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7"],
  eye: ["M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12ZM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z"],
} as const;
export type IconName = keyof typeof paths;

export function Icon(props: { name: IconName; class?: string }) {
  return <svg class={`br-icon ${props.class ?? ""}`} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" stroke-width={props.name === "more" || props.name === "grip" ? 3.5 : 1.5}
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <For each={paths[props.name]}>{(d) => <path d={d} />}</For>
  </svg>;
}

/** Static UIKit icon for imperative DOM owners; uses the same icon catalog. */
export function createIconElement(name: IconName, className = ""): SVGSVGElement {
  const namespace = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(namespace, "svg");
  for (const [attribute, value] of Object.entries({
    class: `br-icon ${className}`, viewBox: "0 0 24 24", fill: "none",
    stroke: "currentColor", "stroke-width": name === "more" || name === "grip" ? "3.5" : "1.5",
    "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true",
  })) icon.setAttribute(attribute, value);
  for (const d of paths[name]) {
    const path = document.createElementNS(namespace, "path");
    path.setAttribute("d", d);
    icon.append(path);
  }
  return icon;
}

/** Official decorative brand mark; nearby text supplies the accessible name. */
export function BraneMark(props: { class?: string }) {
  return <img src={branespaceMark} class={`brane-mark ${props.class ?? ""}`}
    width={256} height={256} alt="" aria-hidden="true" draggable={false} />;
}

/** The same brand mark for imperative DOM owners. */
export function createBraneMarkElement(className = ""): HTMLImageElement {
  const mark = document.createElement("img");
  mark.src = branespaceMark;
  mark.className = `brane-mark ${className}`;
  mark.width = 256;
  mark.height = 256;
  mark.alt = "";
  mark.setAttribute("aria-hidden", "true");
  mark.draggable = false;
  return mark;
}
