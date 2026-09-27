import { Button as KButton } from "@kobalte/core/button";
import { splitProps } from "solid-js";
import type { ComponentProps } from "solid-js";

/** A thin styled button. Kobalte remains responsible for its behavior. */
export type ButtonProps = ComponentProps<"button"> & {
  variant?: "primary" | "secondary" | "quiet" | "danger" | "danger-quiet";
  size?: "small" | "normal";
};
export function Button(props: ButtonProps) {
  const [local, rest] = splitProps(props, ["variant", "size", "class", "children"]);
  return <KButton type="button" {...rest} class={`br-button ${local.class ?? ""}`}
    data-variant={local.variant ?? "secondary"} data-size={local.size ?? "normal"}>
    {local.children}
  </KButton>;
}
