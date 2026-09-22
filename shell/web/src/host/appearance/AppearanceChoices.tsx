import { DropdownMenu, Icon } from "@brane-uikit";
import { SHELL_THEMES, type ShellAppearance } from "./appearance";

export function AppearanceChoices(props: {
  value: ShellAppearance;
  onChange: (appearance: ShellAppearance) => void;
}) {
  return <>
    <DropdownMenu.RadioGroup value={props.value.skin} aria-label="Theme choices">
      {SHELL_THEMES.map(option => <DropdownMenu.RadioItem class="br-menu-item" value={option.id}
        onSelect={() => props.onChange({ ...props.value, skin: option.id })}>
        <DropdownMenu.ItemLabel>{option.label}</DropdownMenu.ItemLabel>
        <DropdownMenu.ItemIndicator><Icon name="check" /></DropdownMenu.ItemIndicator>
      </DropdownMenu.RadioItem>)}
    </DropdownMenu.RadioGroup>
    <DropdownMenu.Separator class="br-menu-separator" />
    <DropdownMenu.RadioGroup value={props.value.density} aria-label="Density">
      {(["compact", "comfortable"] as const).map(density => <DropdownMenu.RadioItem class="br-menu-item" value={density}
        onSelect={() => props.onChange({ ...props.value, density })}>
        <DropdownMenu.ItemLabel>{density === "compact" ? "Compact" : "Comfortable"}</DropdownMenu.ItemLabel>
        <DropdownMenu.ItemIndicator><Icon name="check" /></DropdownMenu.ItemIndicator>
      </DropdownMenu.RadioItem>)}
    </DropdownMenu.RadioGroup>
    <DropdownMenu.Separator class="br-menu-separator" />
    <DropdownMenu.CheckboxItem class="br-menu-item" checked={props.value.glass}
      onChange={glass => props.onChange({ ...props.value, glass })}>
      <DropdownMenu.ItemLabel>A touch of glass</DropdownMenu.ItemLabel>
      <DropdownMenu.ItemIndicator><Icon name="check" /></DropdownMenu.ItemIndicator>
    </DropdownMenu.CheckboxItem>
    <DropdownMenu.CheckboxItem class="br-menu-item" checked={props.value.motion === "reduced"}
      onChange={reduced => props.onChange({ ...props.value, motion: reduced ? "reduced" : "system" })}>
      <DropdownMenu.ItemLabel>Reduce motion</DropdownMenu.ItemLabel>
      <DropdownMenu.ItemIndicator><Icon name="check" /></DropdownMenu.ItemIndicator>
    </DropdownMenu.CheckboxItem>
  </>;
}
