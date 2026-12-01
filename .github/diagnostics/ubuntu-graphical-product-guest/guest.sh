#!/bin/bash
set -u
if ! mkdir /run/brane-gui-probe-started 2>/dev/null;then exit 0;fi
systemctl mask --runtime --now serial-getty@hvc0.service >/dev/null 2>&1 || true
run_check() {
    set -euo pipefail
    echo
    echo "SIGNED_DESKTOP $(cat /cdrom/.disk/info) $(uname -r -m)"
    systemctl is-active display-manager.service || true
    loginctl list-sessions --no-legend --no-pager || true
    cat /etc/gdm3/custom.conf | grep -E '^[^#;].*(Login|daemon|Wayland)' || true
    id braneqa 2>/dev/null || useradd --create-home --shell /bin/bash braneqa
    port=/dev/virtio-ports/org.branespace.rd.tablet
    if [ -c "$port" ];then chown braneqa:braneqa "$port"; chmod 0600 "$port";fi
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
    /bin/sh /mnt/braneq/guest_install.sh /mnt/braneq/transfer braneversion
    echo "NATIVE_ACTUAL_DESKTOP_PACKAGE_RELEASE"
    /usr/bin/python3 -I -B - <<'PYREAD'
import json,pathlib
root=pathlib.Path('/mnt/braneq')
selected=json.loads((root/'selected-feed.json').read_bytes())
receipt=json.loads((root/'transfer/independent-ubuntu-feed.json').read_bytes())
package=json.loads((root/'transfer/native-apt.json').read_bytes())
assert receipt['source_core']==selected['core'] and receipt['source_plugins']==selected['plugins']
assert receipt['apt_download_sha256']==package['package_sha256']==selected['debSha256']
assert package['wheel_sha256']==selected['wheelSha256']
assert receipt['gpgv_valid_fingerprint']==selected['testFingerprint'] and receipt['published'] is False
print('FROZEN_GUI_FEED',json.dumps({key:selected[key] for key in ('core','plugins','wheelSha256','debSha256','feedSha256','testFingerprint')},sort_keys=True))
PYREAD
    timeout 25 snap wait system seed.loaded
    snap list firefox
    /opt/branespace/runtime/bin/python3.14 -I -S -B /mnt/braneq/startup_observer.py > /run/brane-core-startup-observation 2>/dev/null &
    observer=$!
    systemctl restart display-manager.service
    end=$((SECONDS+600))
    while [ ! -e /home/braneqa/brane-gui-exit ] && [ "$SECONDS" -lt "$end" ]; do sleep 2; done
    loginctl list-sessions --no-legend --no-pager || true
    snap list firefox || true
    ls -1 /snap/bin | grep -E 'firefox|gecko' || true
    [ ! -f /home/braneqa/brane-gui-log ] || cat /home/braneqa/brane-gui-log
    if [ ! -e /home/braneqa/brane-gui-exit ];then
        echo "Ordinary GUI witness did not finish within its guest deadline"
        return 3
    fi
    wait "$observer" || true
    cat /run/brane-core-startup-observation
    if ! grep -Fxq '0' /home/braneqa/brane-gui-exit &&
        grep -Fxq 'INSTALLED_CORE_STOP_CONFIRMED' /home/braneqa/brane-gui-log &&
        grep -Eq '^NORMAL_NATIVE_PROCESS exited desktop-open .*exit_code 1$' /home/braneqa/brane-gui-log &&
        ! grep -Fxq 'INSTALLED_GRAPHICAL_SHELL_PAIRED_AND_REOPENED' /home/braneqa/brane-gui-log; then
        # A separate mount namespace preserves the saved absolute path on an independent copy.
        # The installed GUI has already failed and the scenario's own status stays red.
        target=/var/tmp/brane-graphical-work/phase-control-home
        test ! -e "$target"
        test -d /home/braneqa/.branespace
        cp -a --reflink=auto /home/braneqa/.branespace "$target"
        /usr/bin/unshare --mount --propagation private -- /bin/bash -eu -c '
            mount --bind /var/tmp/brane-graphical-work/phase-control-home /home/braneqa/.branespace
            exec runuser -u braneqa -- /usr/bin/timeout 115 /opt/branespace/runtime/bin/python3.14 -I -B /mnt/braneq/measure_ready.py
        ' >/dev/null 2>&1 || true
        if [ -f /home/braneqa/brane-qa-copy-startup.jsonl ];then
            sed -n '1,200s/^/UBUNTU_ISOLATED_READY_CONTROL /p' /home/braneqa/brane-qa-copy-startup.jsonl
        fi
    fi
    # Component measurements follow the real fresh-user lifecycle and cannot warm it.
    for entry in supervisor core_child; do
        runuser -u braneqa -- /usr/bin/timeout 48 /opt/branespace/runtime/bin/python3.14 -I -B /mnt/braneq/actual_host_imports.py "$entry" || true
    done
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
