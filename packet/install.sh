#!/bin/bash
# Rendered for one exact release. HTTPS and this script are initial trust inputs.
# Keep the invocation last: a truncated download must not execute a partial body.
branespace_install() (
    set -euo pipefail
    export PATH=/usr/bin:/bin:/usr/sbin:/sbin
    export LC_ALL=C
    umask 077
    readonly RELEASE_VERSION=0.1.0
    readonly ARCHITECTURE=arm64
    readonly OS_VERSION=27.0.1
    readonly OS_MAXIMUM_EXCLUSIVE=28.0
    readonly BUNDLE_BUILD=1
    readonly COMPATIBILITY_SHA256=893df3ec1ee20641212f56139e3d03c6bf5ee2c2306a30dfa8555aec4a6cefef
    readonly IMAGE_SHA256=acc9b3e9627bf389a9f9d23997d312fd8378b9cca9cfc81c34b5bc1152e27447
    readonly IMAGE_SIZE=113668640
    readonly IMAGE_URL=https://branespace.ai/downloads/0.1.0/macos-27.0.1/arm64/1/Branespace.dmg
    readonly TEAM_ID=5CB3KJH4XF

    fail() { printf 'Branespace: %s\n' "$1" >&2; exit 1; }
    local_image=''
    verify_only=0
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --verify-only) verify_only=1; shift ;;
            --image)
                [ "$#" -ge 2 ] || fail '--image needs an absolute local file path.'
                local_image=$2; shift 2 ;;
            --help)
                printf 'Branespace %s for macOS %s (%s)\n' "$RELEASE_VERSION" "$OS_VERSION" "$ARCHITECTURE"
                printf 'Usage: bash install.sh [--verify-only] [--image /absolute/release.dmg]\n'
                printf 'Verification precedes the interactive native installer. No sudo is needed.\n'
                exit 0 ;;
            *) fail 'Unknown argument; use --help.' ;;
        esac
    done
    [ "$(/usr/bin/uname -s)" = Darwin ] || fail 'This installer requires macOS.'
    [ "$(/usr/bin/id -u)" != 0 ] || fail 'Run as your ordinary macOS user, without sudo.'
    machine=$(/usr/bin/uname -m)
    if [ "$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null || true)" = 1 ]; then
        machine=arm64
    fi
    [ "$machine" = "$ARCHITECTURE" ] || fail "This release requires $ARCHITECTURE; this Mac is $machine."
    current_os=$(/usr/bin/sw_vers -productVersion)
    if [ -z "$OS_MAXIMUM_EXCLUSIVE" ]; then
        [ "$current_os" = "$OS_VERSION" ] || fail "This release requires macOS $OS_VERSION; choose a release prepared for your macOS version."
    else
        # Match Core's numeric, lower-inclusive / upper-exclusive version bounds.
        # Only native tools run here, before download or candidate-code execution.
        /usr/bin/awk -v actual="$current_os" -v lower="$OS_VERSION" -v upper="$OS_MAXIMUM_EXCLUSIVE" '
            function parts(v, a, n, i) {
                n=split(v,a,"."); if(n<2 || n>4) exit 1;
                for(i=1;i<=n;i++) if(a[i] !~ /^(0|[1-9][0-9]*)$/ || length(a[i])>6) exit 1;
                for(i=n+1;i<=4;i++) a[i]=0;
            }
            function compare(a,b,i) { for(i=1;i<=4;i++) { if(a[i]+0<b[i]+0) return -1; if(a[i]+0>b[i]+0) return 1; } return 0; }
            BEGIN { parts(actual,a); parts(lower,l); parts(upper,u); exit !(compare(l,u)<0 && compare(a,l)>=0 && compare(a,u)<0); }
        ' || fail "This release supports macOS $OS_VERSION up to (excluding) $OS_MAXIMUM_EXCLUSIVE; choose a compatible release."
    fi
    [ "$(/usr/sbin/spctl --status)" = 'assessments enabled' ] || fail 'Gatekeeper must be enabled for verification. No system policy was changed.'

    work=$(/usr/bin/mktemp -d /private/tmp/branespace-install.XXXXXXXX)
    mount="$work/mounted"
    attached=0
    cleanup() {
        status=$?
        trap - EXIT
        if [ "$attached" = 1 ]; then
            if ! /usr/bin/hdiutil detach "$mount" -quiet; then
                printf 'Branespace: could not confirm image detachment. Retained files at %s\n' "$work" >&2
                exit 1
            fi
        fi
        /bin/rm -rf "$work"
        exit "$status"
    }
    trap cleanup EXIT
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
    image="$work/release.dmg"
    if [ -n "$local_image" ]; then
        case "$local_image" in /*) ;; *) fail '--image needs an absolute path.' ;; esac
        [ -f "$local_image" ] && [ ! -L "$local_image" ] || fail 'Local image must be a regular file, not a symlink.'
        /bin/cat "$local_image" > "$image"
    else
        printf 'Downloading Branespace %s…\n' "$RELEASE_VERSION"
        response_code=$(/usr/bin/curl --disable --fail --show-error --silent \
            --proto '=https' --connect-timeout 15 --max-time 300 \
            --write-out '%{http_code}' --max-filesize "$IMAGE_SIZE" --output "$image" "$IMAGE_URL") \
            || fail 'Download failed; no application code was run.'
        [ "$response_code" = 200 ] || fail 'The exact download URL did not return HTTP 200; redirects are not followed.'
    fi
    [ "$(/usr/bin/stat -f %z "$image")" = "$IMAGE_SIZE" ] || fail 'Image size differs from this exact release.'
    digest=$(/usr/bin/shasum -a 256 "$image")
    [ "${digest%% *}" = "$IMAGE_SHA256" ] || fail 'Image digest differs from this exact release.'
    requirement="anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists and certificate leaf[field.1.2.840.113635.100.6.1.13] exists and certificate leaf[subject.OU] = \"$TEAM_ID\""
    /usr/bin/codesign --verify --strict -R "=$requirement and identifier \"ai.branespace.desktop.diskimage\"" "$image" \
        || fail 'Image signature is not the approved Branespace Developer ID.'

    assess() {
        /usr/sbin/spctl --assess --ignore-cache --no-cache --raw "$@" > "$work/assessment.plist" \
            || fail 'Gatekeeper rejected this release. No platform check was disabled.'
        [ "$(/usr/bin/plutil -extract 'assessment:verdict' raw -o - "$work/assessment.plist")" = true ] \
            || fail 'Gatekeeper did not approve this release.'
        [ "$(/usr/bin/plutil -extract 'assessment:authority.assessment:authority:source' raw -o - "$work/assessment.plist")" = 'Notarized Developer ID' ] \
            || fail 'Gatekeeper did not confirm a notarized Developer ID release.'
    }
    assess --type open --context context:primary-signature "$image"
    /bin/mkdir "$mount"
    attached=1  # An interrupted/failed attach must not cause blind tree deletion.
    /usr/bin/hdiutil attach "$image" -readonly -nobrowse -noautoopen -mountpoint "$mount" \
        || fail 'Could not mount the verified image.'
    app="$mount/Branespace.app"
    [ -d "$app" ] && [ ! -L "$app" ] || fail 'The image does not contain Branespace.app.'
    /usr/bin/codesign --verify --deep --strict -R "=$requirement and identifier \"ai.branespace.desktop\"" "$app" \
        || fail 'App signature or sealed resources are invalid.'
    assess --type execute "$app"
    field() { /usr/bin/plutil -extract "$1" raw -expect string -o - "$app/Contents/Info.plist"; }
    [ "$(field CFBundleIdentifier)" = ai.branespace.desktop ] || fail 'App identity differs.'
    [ "$(field BranespaceReleaseVersion)" = "$RELEASE_VERSION" ] || fail 'App release version differs.'
    [ "$(field CFBundleVersion)" = "$BUNDLE_BUILD" ] || fail 'App build differs.'
    [ "$(field BranespaceArchitecture)" = "$ARCHITECTURE" ] || fail 'App architecture differs.'
    [ "$(field BranespaceTargetOSVersion)" = "$OS_VERSION" ] || fail 'App macOS target differs.'
    [ "$(field LSMinimumSystemVersion)" = "$OS_VERSION" ] || fail 'App macOS lower bound differs.'
    if [ -n "$OS_MAXIMUM_EXCLUSIVE" ]; then
        [ "$(field BranespaceRuntimeAdmission)" = bounded-v2 ] || fail 'App runtime support policy differs.'
        [ "$(field BranespaceOSMaximumExclusive)" = "$OS_MAXIMUM_EXCLUSIVE" ] || fail 'App macOS upper bound differs.'
    fi
    [ "$(field BranespaceCompatibilitySHA256)" = "sha256:$COMPATIBILITY_SHA256" ] || fail 'App compatibility coordinate differs.'
    digest=$(/usr/bin/shasum -a 256 "$app/Contents/Resources/release/shell-compatibility.json")
    [ "${digest%% *}" = "$COMPATIBILITY_SHA256" ] || fail 'App compatibility record differs.'

    printf 'Verified Branespace %s (%s).\n' "$RELEASE_VERSION" "$ARCHITECTURE"
    if [ "$verify_only" = 0 ]; then
        printf 'Opening the native installer. Finish or close its window before this image is removed.\n'
        /usr/bin/open -n -W "$app" || fail 'The native installer could not be opened.'
        printf 'Installer closed. Application setup and storage review remain in the native app.\n'
    fi
)
branespace_install "$@"
