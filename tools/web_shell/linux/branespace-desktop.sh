#!/bin/sh
# The graphical entry is separate from the terminal command. Both stay paired
# with the same complete application and isolated bundled interpreter.
launcher=$(/usr/bin/readlink -e -- "$0") || exit 126
case "$launcher" in
    */bin/branespace-desktop) application=${launcher%/bin/branespace-desktop} ;;
    *) printf '%s\n' 'Keep the desktop launcher inside the complete Branespace application.' >&2; exit 126 ;;
esac
test -x "$application/runtime/bin/python3.14" && test -f "$application/desktop/desktop_ui.py" || {
    printf '%s\n' 'Restore or reinstall the complete Branespace application.' >&2
    exit 126
}
exec "$application/runtime/bin/python3.14" -I -B "$application/desktop/desktop_ui.py" \
    --resources "$application" "$@"
