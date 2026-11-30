#!/bin/bash
set -u
exec >"$HOME/brane-gui-log" 2>&1
umask 077
run_gui(){
    set -euo pipefail
    test "$(id -un)" = braneqa && test "$(id -u)" -ne 0
    test -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}"
    echo "ORDINARY_GRAPHICAL_LOGIN uid=$(id -u) desktop=${XDG_CURRENT_DESKTOP:-} type=${XDG_SESSION_TYPE:-} seat=${XDG_SEAT:-} display=${DISPLAY:-} wayland=${WAYLAND_DISPLAY:-}"
    gsettings set org.gnome.desktop.session idle-delay 0
    gsettings set org.gnome.desktop.screensaver lock-enabled false
    echo "DEFAULT_BROWSER $(xdg-settings get default-web-browser)"
    timeout 24 snap wait system seed.loaded
    snap list firefox
    for f in /snap/bin/geckodriver /snap/bin/firefox.geckodriver /snap/bin/firefox /usr/bin/firefox; do test ! -e "$f" || ls -ld "$f"; done
    cd "$(mktemp -d)"
    tar xzf /mnt/braneq/runtime.tgz
    tar xzf /mnt/braneq/coordinate-source.tgz
    runtime/bin/python3.14 -I -S -B /mnt/braneq/coordinates.py || echo "Ubuntu stock browser coordinate capture returned $?"
    exec /usr/bin/python3 -IB /mnt/braneq/browser.py
}
set +e
(run_gui)
rc=$?
printf '%s\n' "$rc" >"$HOME/brane-gui-exit"
