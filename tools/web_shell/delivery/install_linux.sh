#!/bin/bash
# Rendered exact-version Linux bootstrap. HTTPS/script trust is the initial root.
# Parse the complete function before executing, including when piped into Bash.
branespace_install() (
    set -euo pipefail
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
    umask 022
    # RELEASE_PINS

    fail() { printf 'Branespace installation stopped: %s\n' "$*" >&2; exit 1; }
    need() { command -v "$1" >/dev/null || fail "Install the OS prerequisite: $1."; }
    if [[ $# == 1 && $1 == --help ]]; then
        printf 'Install Branespace %s (%s, %s): sudo bash install.sh --version %s\n' \
            "$RELEASE_VERSION" "$CHANNEL" "$ARCHITECTURE" "$RELEASE_VERSION"
        exit 0
    fi
    [[ $# == 2 && $1 == --version && $2 == "$RELEASE_VERSION" ]] || \
        fail "Specify --version $RELEASE_VERSION for this inspected installer."
    [[ $(uname -s) == Linux ]] || fail 'This installer requires Linux.'
    [[ $EUID == 0 ]] || fail 'Native package installation requires sudo or a root shell.'
    case "$(uname -m)" in
        aarch64|arm64) arch=arm64; deb_arch=arm64; rpm_arch=aarch64 ;;
        x86_64|amd64) arch=x86_64; deb_arch=amd64; rpm_arch=x86_64 ;;
        *) fail 'This CPU architecture is unsupported.' ;;
    esac
    [[ $arch == "$ARCHITECTURE" ]] || fail 'Use the installer for this CPU architecture.'
    for tool in curl gpg gpgv awk install mktemp flock cmp; do need "$tool"; done
    if command -v apt-get >/dev/null && command -v dpkg-query >/dev/null; then
        manager=apt
        [[ $(dpkg --print-architecture) == "$deb_arch" ]] || fail 'Native APT architecture differs.'
        apt_feed="apt/$ARCHITECTURE"
        apt_distribution=
        if [[ -n $APT_DISTRIBUTIONS ]]; then
            need apt-cache
            os_release=/etc/os-release
            [[ -r $os_release ]] || os_release=/usr/lib/os-release
            apt_distribution=$(awk APT_OS_RELEASE_PARSER "$os_release") || \
                fail 'Could not read the Linux distribution ID and version.'
            case " $APT_DISTRIBUTIONS " in
                *" $apt_distribution "*) apt_feed="apt/$apt_distribution/$ARCHITECTURE" ;;
                *) fail 'This installer has no package for this Linux distribution and version.' ;;
            esac
        fi
        if existing=$(dpkg-query -W -f='${db:Status-Status}' "$PACKAGE" 2> /dev/null); then
            :
        else
            [[ $? == 1 ]] || fail 'The native package database could not be inspected.'
        fi
        [[ -z $existing || $existing == not-installed || $existing == config-files ]] || \
            fail 'Branespace is already installed; use its coordinated update workflow.'
    elif command -v dnf5 >/dev/null && command -v rpm >/dev/null; then
        manager=dnf
        [[ $(rpm --eval '%{_arch}') == "$rpm_arch" ]] || fail 'Native RPM architecture differs.'
        installed_names=$(rpm -qa --qf '%{NAME}\n') || \
            fail 'The native package database could not be inspected.'
        if printf '%s\n' "$installed_names" | awk -v name="$PACKAGE" \
            '$0==name {found=1} END {exit !found}'; then
            fail 'Branespace is already installed; use its coordinated update workflow.'
        fi
    else
        fail 'This bootstrap requires APT or DNF5; no archive-install fallback is used.'
    fi

    # Serialize bootstrap configuration only; native package managers retain their locks.
    exec 9>/run/lock/branespace-bootstrap.lock
    flock -n 9 || fail 'Another Branespace bootstrap is running.'
    work=$(mktemp -d /var/tmp/branespace-install.XXXXXXXX)
    trap 'rm -rf -- "$work"' EXIT
    chmod 755 "$work"
    install -d -m 700 "$work/gnupg"
    status=$(curl --disable --fail --silent --show-error --proto '=https' --tlsv1.2 \
        --connect-timeout 20 --max-time 120 --max-filesize 1048576 \
        --output "$work/key.asc" --write-out '%{http_code}' "$BASE_URL/application-key.asc")
    [[ $status == 200 ]] || fail 'The pinned channel key was not returned directly over HTTPS.'
    gpg --no-options --homedir "$work/gnupg" --batch --with-colons \
        --show-keys "$work/key.asc" >"$work/key-info"
    key=$(awk -F: '
        $1=="sec" {bad=1} $1=="pub" {count++; primary=1; next}
        $1=="fpr" && primary {fingerprint=$10; primary=0}
        END {if (bad || count!=1 || !fingerprint) exit 1; print fingerprint}
    ' "$work/key-info") || fail 'The response must contain one public signing identity.'
    [[ $key == "$KEY_FINGERPRINT" ]] || fail 'The channel signing-key fingerprint differs.'
    gpg --no-options --homedir "$work/gnupg" --batch --dearmor \
        --output "$work/key.gpg" "$work/key.asc"
    chmod 644 "$work/key.asc" "$work/key.gpg"

    # Existing channel/root changes require deliberate operator configuration.
    check_file() {
        [[ ! -L $2 ]] || fail "Repository configuration is indirect: $2."
        if [[ -e $2 ]]; then
            [[ -f $2 ]] && cmp -s "$1" "$2" || \
                fail "Repository configuration differs: $2. Review the channel/key change first."
        fi
    }
    put_file() { check_file "$1" "$2"; [[ -e $2 ]] || install -m 644 "$1" "$2"; }
    repo_id=branespace-$CHANNEL
    if [[ $manager == apt ]]; then
        key_path=/etc/apt/keyrings/branespace-application.gpg
        source_path=/etc/apt/sources.list.d/branespace.sources
        prefs_path=/etc/apt/preferences.d/branespace
        apt_source() {
            cat <<EOF
Types: deb
URIs: $BASE_URL/$apt_feed
Suites: $CHANNEL
Components: main
Architectures: $deb_arch
Signed-By: $1 $KEY_FINGERPRINT
Check-Date: yes
Check-Valid-Until: yes
Allow-Insecure: no
Allow-Weak: no
Allow-Downgrade-To-Insecure: no
EOF
        }
        apt_source "$key_path" >"$work/branespace.sources"
        # Package-specific preference wins; every other name from this host is excluded.
        cat >"$work/preferences" <<EOF
Package: $PACKAGE
Pin: origin $REPOSITORY_HOST
Pin-Priority: 990

Package: *
Pin: origin $REPOSITORY_HOST
Pin-Priority: -1
EOF
        check_file "$work/key.gpg" "$key_path"
        check_file "$work/branespace.sources" "$source_path"
        check_file "$work/preferences" "$prefs_path"
        apt_source "$work/key.gpg" >"$work/bootstrap.sources"
        install -d -m 755 "$work/lists/partial" "$work/packages"
        apt_options=(
            -o "Dir::Etc::sourcelist=$work/bootstrap.sources" -o Dir::Etc::sourceparts=-
            -o "Dir::State::lists=$work/lists" -o Acquire::Languages=none
            -o APT::Update::Error-Mode=any -o APT::Get::AllowUnauthenticated=false
            -o Acquire::https::Verify-Peer=true -o Acquire::https::Verify-Host=true
        )
        apt-get "${apt_options[@]}" update
        # Inspect the authenticated release used by this exact native cache, not a second fetch.
        shopt -s nullglob
        releases=("$work/lists/"*_InRelease)
        [[ ${#releases[@]} == 1 ]] || fail 'Expected one authenticated InRelease.'
        gpgv --homedir "$work/gnupg" --keyring "$work/key.gpg" \
            --output "$work/release" "${releases[0]}"
        awk '/^Valid-Until: .+/ {count++} END {exit count!=1}' "$work/release" || \
            fail 'The signed repository must declare an expiry time.'
        if [[ -n $apt_distribution ]]; then
            matches_apt_distribution() {
                awk -v target="$apt_distribution" '/^X-Branespace-APT-Distribution:/ {
                    count++; if ($0 != "X-Branespace-APT-Distribution: " target) bad=1
                } END {exit bad || count!=1}' "$1"
            }
            matches_apt_distribution "$work/release" || \
                fail 'The signed repository belongs to a different Linux distribution.'
            apt-cache "${apt_options[@]}" show "$PACKAGE:$deb_arch=$DEB_VERSION" >"$work/package-entry"
            matches_apt_distribution "$work/package-entry" || \
                fail 'The signed package index belongs to a different Linux distribution.'
        fi
        (cd "$work/packages"; apt-get "${apt_options[@]}" download "$PACKAGE:$deb_arch=$DEB_VERSION")
        packages=("$work/packages/"*.deb)
        [[ ${#packages[@]} == 1 ]] || fail 'Expected exactly one authenticated package.'
        [[ $(dpkg-deb -f "${packages[0]}" Package) == "$PACKAGE" && \
           $(dpkg-deb -f "${packages[0]}" Version) == "$DEB_VERSION" && \
           $(dpkg-deb -f "${packages[0]}" Architecture) == "$deb_arch" ]] || \
            fail 'The acquired package coordinates differ.'
        if [[ -n $apt_distribution ]]; then
            [[ $(dpkg-deb -f "${packages[0]}" X-Branespace-APT-Distribution) == "$apt_distribution" ]] || \
                fail 'The authenticated package belongs to a different Linux distribution.'
        fi
        install -d -m 755 /etc/apt/keyrings /etc/apt/sources.list.d /etc/apt/preferences.d
        put_file "$work/key.gpg" "$key_path"
        put_file "$work/preferences" "$prefs_path"
        put_file "$work/branespace.sources" "$source_path"
        apt-get -o APT::Update::Error-Mode=any update
        apt-get -o APT::Get::AllowUnauthenticated=false -y --no-remove install "${packages[0]}"
        [[ $(dpkg-query -W -f='${Version}:${Architecture}:${db:Status-Status}' "$PACKAGE") == \
            "$DEB_VERSION:$deb_arch:installed" ]] || fail 'Native installation did not complete.'
    else
        key_path=/etc/pki/rpm-gpg/branespace-application.asc
        repo_path=/etc/yum.repos.d/branespace.repo
        dnf_repo() {
            cat <<EOF
[$repo_id]
name=Branespace $CHANNEL
baseurl=$BASE_URL/dnf/$ARCHITECTURE
gpgkey=file://$1
enabled=1
gpgcheck=1
pkg_gpgcheck=1
repo_gpgcheck=1
sslverify=1
skip_if_unavailable=0
metadata_expire=0
includepkgs=$PACKAGE
EOF
        }
        dnf_repo "$key_path" >"$work/branespace.repo"
        check_file "$work/key.asc" "$key_path"
        check_file "$work/branespace.repo" "$repo_path"
        install -d -m 755 "$work/repos"
        dnf_repo "$work/key.asc" >"$work/repos/bootstrap.repo"
        dnf5 --no-plugins -y --refresh --repo="$repo_id" \
            --setopt="reposdir=$work/repos" --setopt="cachedir=$work/cache" \
            --setopt="system_cachedir=$work/cache" --setopt="persistdir=$work/persist" \
            --setopt="logdir=$work/logs" makecache
        install -d -m 755 /etc/pki/rpm-gpg /etc/yum.repos.d
        put_file "$work/key.asc" "$key_path"
        put_file "$work/branespace.repo" "$repo_path"
        dnf5 --no-plugins -y --refresh install --no-allow-downgrade --from-repo="$repo_id" \
            "$PACKAGE-$RPM_VERSION-$RPM_RELEASE.$rpm_arch"
        [[ $(rpm -q --qf '%{VERSION}-%{RELEASE}.%{ARCH}' "$PACKAGE") == \
            "$RPM_VERSION-$RPM_RELEASE.$rpm_arch" ]] || fail 'Native installation did not complete.'
    fi
    printf 'Branespace %s installed from %s. Open Branespace as your ordinary user to set up an instance.\n' \
        "$RELEASE_VERSION" "$CHANNEL"
)
branespace_install "$@"
