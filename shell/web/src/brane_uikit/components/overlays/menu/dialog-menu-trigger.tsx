import { DropdownMenu } from "@kobalte/core/dropdown-menu";
import { useMenuContext } from "@kobalte/core/menu";

import { Button, type ButtonProps } from "../../button/button";

/** Open a dropdown inside a scroll-locked dialog while keeping focus inside its menu. */
export function DialogMenuTrigger(props: ButtonProps) {
  const menu = useMenuContext();
  return <DropdownMenu.Trigger as={Button} {...props}
    onMouseDown={(event: MouseEvent) => {
      // WebKit would return focus to the dialog after the menu opens on pointerdown.
      if (event.button === 0) event.preventDefault();
    }}
    oncapture:keydown={(event: KeyboardEvent) => {
      if (event.key !== "Enter" && event.key !== " " && event.key !== "ArrowDown") return;
      event.preventDefault();
      event.stopPropagation();
      // Kobalte's trigger scroll helper loops on the dialog's scrollable body.
      // The focused button is already visible. Use the menu's normal keyboard focus strategy.
      menu.open("first");
    }}
  />;
}
