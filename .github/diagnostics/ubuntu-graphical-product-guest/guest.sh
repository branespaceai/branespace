#!/bin/bash
set -u
if ! mkdir /run/brane-gui-probe-started 2>/dev/null;then exit 0;fi
systemctl mask --runtime --now serial-getty@hvc0.service >/dev/null 2>&1 || true
run_check() {
    set -euo pipefail
    echo "SIGNED_DESKTOP $(cat /cdrom/.disk/info) $(uname -r -m)"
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
    install -d -m 0755 /var/tmp/brane-graphical-work
    mount -o rw,nodev,nosuid LABEL=BRANEWORK /var/tmp/brane-graphical-work
    install -d -m 0755 /var/tmp/brane-graphical-work/opt
    test ! -e /opt/branespace && test ! -e /opt/.branespace.branespace-consumers
    cp -a /opt/. /var/tmp/brane-graphical-work/opt/
    mount --bind /var/tmp/brane-graphical-work/opt /opt
    cd /mnt/braneq/ubuntu-dependencies
    if [ -s SHA256SUMS ];then
        sha256sum --quiet -c SHA256SUMS
        DEBIAN_FRONTEND=noninteractive apt-get -o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=- --no-install-recommends --no-remove -y install /mnt/braneq/ubuntu-dependencies/*.deb
    fi
    id braneversion >/dev/null 2>&1 || useradd --create-home --shell /bin/bash braneversion
    /bin/sh /mnt/braneq/guest_x86_install.sh /mnt/braneq/transfer braneversion
    echo "NATIVE_ACTUAL_DESKTOP_PACKAGE_RELEASE"
    /usr/bin/python3 -I -B - <<'PYREAD'
import json,pathlib
r=json.loads(pathlib.Path('/mnt/braneq/transfer/research.json').read_text())
keys=('version','source_core','source_plugins','application_sha256','package_sha256','core_wheel_sha256','release_qualified')
print({k:r[k] for k in keys if k in r})
PYREAD
    timeout 25 snap wait system seed.loaded
    snap list firefox
    systemctl restart display-manager.service
    end=$((SECONDS+290))
    while [ ! -e /home/braneqa/brane-gui-exit ] && [ "$SECONDS" -lt "$end" ]; do sleep 2; done
    loginctl list-sessions --no-legend --no-pager || true
    snap list firefox || true
    ls -1 /snap/bin | grep -E 'firefox|gecko' || true
    [ ! -f /home/braneqa/brane-gui-log ] || cat /home/braneqa/brane-gui-log
    if [ ! -e /home/braneqa/brane-gui-exit ];then
        echo "Ordinary GUI witness did not finish within its guest deadline"
        return 3
    fi
    return "$(cat /home/braneqa/brane-gui-exit)"
}
set +e
(run_check) >/run/brane-gui-root-result 2>&1
rc=$?
cat /run/brane-gui-root-result >/dev/hvc0
echo "BRANE_DESKTOP_GUEST_DONE $rc" >/dev/hvc0
sync
systemctl poweroff --no-block
