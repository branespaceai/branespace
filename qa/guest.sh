#!/bin/bash
set -Eeuo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C DEBIAN_FRONTEND=noninteractive
umask 077
ulimit -c 0
phase=$1
stage=identity
report() { printf '\nPUBLIC_QA %s\n' "$1" > /dev/hvc0; }
trap 'report "failed $stage $LINENO"' ERR
source /etc/os-release
test "$ID/$VERSION_ID" = ubuntu/26.04
test "$(dpkg --print-architecture)" = amd64
grep -Eq '^vendor_id[[:space:]]*:[[:space:]]*[A-Za-z0-9_]{1,24}$' /proc/cpuinfo
test "$(uname -m)" = x86_64
report identity
if [[ $phase == provision ]]; then
    stage=vendor
    apt-get -qq -o DPkg::Lock::Timeout=90 update --error-on=any
    apt-get -qq -o DPkg::Lock::Timeout=90 -y --no-install-recommends install curl ca-certificates gnupg
    install -d -m 0755 /etc/apt/keyrings
    audit_home=$(mktemp -d /run/public-apt-fingerprint.XXXXXXXX)
    chmod 0700 "$audit_home"
    verify_primary() {
        local input=$1 fingerprint=$2
        gpg --no-options --homedir "$audit_home" --batch --with-colons --import-options show-only --dry-run --import "$input" >"$audit_home/keys"
        awk -F: -v expected="$fingerprint" '
          $1 == "pub" { primary++; reading = 1; next }
          $1 == "sub" { reading = 0; next }
          $1 == "fpr" && reading && !first { first = $10 }
          END { if (primary != 1 || first != expected) exit 1 }
        ' "$audit_home/keys"
    }
    key=/etc/apt/keyrings/branespace-baseline.asc
    curl --disable -fsSL --proto '=https' --proto-redir '=https' --max-time 35 https://branespace.ai/downloads/linux/production/application-key.asc -o "$key"
    printf '%s  %s\n' b67ca960e59b0e153da2f168c258e68070bd8d4c41d531a8dd49dafb504ba35b "$key" | sha256sum --strict -c -
    verify_primary "$key" 436605859CA9E92B0D52DB1918099D3764EAA143
    moz=/etc/apt/keyrings/mozilla-baseline.asc
    curl --disable -fsSL --proto '=https' --proto-redir '=https' --max-time 35 https://packages.mozilla.org/apt/repo-signing-key.gpg -o "$moz"
    verify_primary "$moz" 35BAA0B33E9EB396F59CA838C0BA5CE6DC6315A3
    chmod 0644 "$key" "$moz"
    printf '%s\n' 'deb [arch=amd64 signed-by=/etc/apt/keyrings/branespace-baseline.asc] https://branespace.ai/downloads/linux/production/apt/ubuntu/26.04/x86_64 production main' > /etc/apt/sources.list.d/branespace-baseline.list
    printf '%s\n' 'deb [arch=amd64 signed-by=/etc/apt/keyrings/mozilla-baseline.asc] https://packages.mozilla.org/apt mozilla main' > /etc/apt/sources.list.d/mozilla-baseline.list
    printf '%s\n' 'Package: firefox' 'Pin: origin packages.mozilla.org' 'Pin-Priority: 1000' > /etc/apt/preferences.d/mozilla-baseline
    chmod 0644 /etc/apt/sources.list.d/{mozilla,branespace}-baseline.list /etc/apt/preferences.d/mozilla-baseline
    apt-get -qq -o DPkg::Lock::Timeout=90 update --error-on=any
    stage=package
    mkdir -m 0755 /var/tmp/public-branespace-baseline
    cd /var/tmp/public-branespace-baseline
    apt-get -qq download branespace:amd64=0.1.0-3
    file=branespace_0.1.0-3_amd64.deb
    [[ $(stat -c %s "$file") == 223503800 ]]
    printf '%s  %s\n' e6aeb60e98959f8dcea993357583d99a50c998725e9393b08977e8df892d20cf "$file" | sha256sum --strict -c -
    # APT validates both vendors' normal archive signatures and the unaltered candidate stanza.
    apt-get -qq -o DPkg::Lock::Timeout=90 -y --no-install-recommends install "./$file" firefox
    [[ $(dpkg-query -W -f='${Version}' branespace) == 0.1.0-3 ]]
    [[ $(dpkg-query -W -f='${Version}' firefox) != *snap* ]]
    apt-cache policy firefox | grep -F 'packages.mozilla.org/apt' >/dev/null
    test -x /usr/bin/firefox
    [[ -z $(dpkg --audit) ]]
    printf '%s  %s\n' bcd4d375a2eb971743487607b37b2ba9bce1947e8ec3eaf8781ad182f44d7f0f /opt/branespace/release/core.whl | sha256sum --strict -c -
    test -x /usr/bin/branespace && test -x /opt/branespace/runtime/bin/python3.14
    test ! -e /home/braneqa
    useradd --uid 17701 --create-home --user-group --shell /bin/bash braneqa
    binary_version=$(setpriv --reuid=braneqa --regid=braneqa --clear-groups env -i HOME=/home/braneqa PATH=/usr/bin:/bin LANG=C /usr/bin/firefox --version)
    [[ "$binary_version" =~ ^Mozilla[[:space:]]Firefox[[:space:]][0-9]+([.][0-9]+){1,3}(esr)?$ ]]
    printf '%s\n' "$binary_version" >/var/lib/branespace-public-firefox-version
    setpriv --reuid=braneqa --regid=braneqa --clear-groups env -i HOME=/home/braneqa PATH=/usr/bin:/bin LANG=C /usr/bin/branespace shell desktop --help >/dev/null
    touch /var/lib/branespace-public-package-verified
    chmod 0600 /var/lib/branespace-public-package-verified
    report package-verified
    exit 0
fi

[[ $phase == observe && -f /var/lib/branespace-public-package-verified ]]
[[ $(ls /sys/class/net) == lo && $(id -u braneqa) == 17701 && $(id -G braneqa) == 17701 ]]
[[ ! -e /home/braneqa/.branespace ]]
ip link set lo up
stage=principal
systemd-run --quiet --unit=branespace-public-ordinary-session --property=User=braneqa --property=PAMName=login /usr/bin/sleep 600
for n in {1..35}; do [[ -S /run/user/17701/bus ]] && break; sleep 1; done
[[ -S /run/user/17701/bus && $(loginctl show-user 17701 --property=Linger --value) == no ]]
report ordinary-session
stage=first-open
rc=0
if setpriv --reuid=braneqa --regid=braneqa --clear-groups /usr/bin/test -r /mnt/braneq/open.py &&
   setpriv --reuid=braneqa --regid=braneqa --clear-groups /usr/bin/test -r /mnt/braneq/browser.py; then
    report observer-readable
fi
start=$SECONDS
setpriv --reuid=braneqa --regid=braneqa --clear-groups env -i HOME=/home/braneqa USER=braneqa LOGNAME=braneqa LANG=C LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin XDG_RUNTIME_DIR=/run/user/17701 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/17701/bus /opt/branespace/runtime/bin/python3.14 -I -B /mnt/braneq/open.py >/run/public-ordinary-observer.log 2>&1 || rc=$?
elapsed=$((SECONDS-start))
if [[ -f /home/braneqa/timing-phases ]]; then
    while IFS= read -r line; do
        case "$line" in blank|catalog-checked|prepared|personal-ready|sample-ready|open-requested|stop-requested) report "$line" ;; *) exit 2 ;; esac
    done < /home/braneqa/timing-phases
fi
if [[ $rc != 0 ]]; then
    /usr/bin/python3 -I -B /mnt/braneq/receipt.py failure /run/public-ordinary-observer.log /dev/hvc0 "$rc" "$elapsed"
fi
if [[ -f /home/braneqa/timing-result.json ]]; then
    /usr/bin/python3 -I -B /mnt/braneq/receipt.py /home/braneqa/timing-result.json /dev/hvc0
fi
[[ $rc == 0 ]]
report completed
