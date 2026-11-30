#!/bin/bash
set -u
if ! mkdir /run/brane-gui-probe-started 2>/dev/null;then exit 0;fi
systemctl mask --runtime --now serial-getty@hvc0.service >/dev/null 2>&1 || true
run_check() {
    set -euo pipefail
    echo
    echo "SIGNED_DESKTOP $(cat /cdrom/.disk/info) $(uname -r -m)"
    cat /usr/lib/os-release | grep -E '^(ID|VERSION_ID|VERSION_CODENAME)='
    uname -srvm
    getconf GNU_LIBC_VERSION
    systemctl --version | head -n 1
    systemctl is-active display-manager.service || true
    loginctl list-sessions --no-legend --no-pager || true
    cat /etc/gdm3/custom.conf | grep -E '^[^#;].*(Login|daemon|Wayland)' || true
    id braneqa 2>/dev/null || useradd --create-home --shell /bin/bash braneqa
    passwd -d braneqa >/dev/null
    install -o braneqa -g braneqa -d -m 0700 /home/braneqa/.config /home/braneqa/.config/autostart
    cat >/home/braneqa/.config/autostart/branespace-gui-probe.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=Branespace local graphical R&D probe
Exec=/bin/bash /mnt/braneq/autostart.sh
Terminal=false
X-GNOME-Autostart-enabled=true
EOF
    chown braneqa:braneqa /home/braneqa/.config/autostart/branespace-gui-probe.desktop
    /usr/bin/python3 - <<'PY'
import configparser
from pathlib import Path
p=Path('/etc/gdm3/custom.conf')
c=configparser.ConfigParser(strict=False);c.optionxform=str
c.read(p);c['daemon']['AutomaticLoginEnable']='true';c['daemon']['AutomaticLogin']='braneqa'
with p.open('w') as f:c.write(f,space_around_delimiters=False)
PY
    # Close only the disposable optical live session and log in the ordinary test account.
    # Additional official distribution only for measuring the validation protocol.
    install -d -m 0755 /opt/ubuntu-browser-research
    tar -xJf /mnt/braneq/firefox-vendor.tar.xz --no-same-owner -C /opt/ubuntu-browser-research
    tar -xzf /mnt/braneq/geckodriver-vendor.tgz --no-same-owner -C /opt/ubuntu-browser-research
    chmod 0755 /opt/ubuntu-browser-research /opt/ubuntu-browser-research/geckodriver
    timeout 25 snap wait system seed.loaded
    snap list firefox
    systemctl restart display-manager.service
    end=$((SECONDS+145))
    while [ ! -e /home/braneqa/brane-gui-exit ] && [ "$SECONDS" -lt "$end" ]; do sleep 2; done
    loginctl list-sessions --no-legend --no-pager || true
    snap list firefox || true
    ls -1 /snap/bin | grep -E 'firefox|gecko' || true
    [ ! -f /home/braneqa/brane-gui-log ] || cat /home/braneqa/brane-gui-log
    if [ ! -e /home/braneqa/brane-gui-exit ];then
        journalctl --no-pager -b -u gdm3 -u gdm -n 20
        journalctl --no-pager -b _UID="$(id -u braneqa)" -n 12
        return 3
    fi
    return "$(cat /home/braneqa/brane-gui-exit)"
}
set +e
(run_check) >/run/brane-gui-root-result 2>&1
rc=$?
printf '\n\n' >/dev/hvc0
cat /run/brane-gui-root-result >/dev/hvc0
echo "BRANE_DESKTOP_GUEST_DONE $rc" >/dev/hvc0
sync
systemctl poweroff --no-block
