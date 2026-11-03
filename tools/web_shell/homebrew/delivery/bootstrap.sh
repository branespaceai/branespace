        # This snippet is rendered into the authenticated ordinary-account script.
        # Its root payload is trusted bootstrap text, never a script from the image.
        helper="$work/BranespacePackageGuard"
        source_helper="$app/Contents/MacOS/BranespaceCLI"
        [ -f "$source_helper" ] && [ ! -L "$source_helper" ] || fail 'The app has no regular native installer.'
        [ "$(/usr/bin/stat -f %z "$source_helper")" = "$HELPER_SIZE" ] || fail 'Native installer size differs.'
        /bin/cp "$source_helper" "$helper"
        /bin/chmod 500 "$helper"
        helper_digest=$(/usr/bin/shasum -a 256 "$helper")
        [ "${helper_digest%% *}" = "$HELPER_SHA256" ] || fail 'Native installer bytes differ.'
        /usr/bin/codesign --verify --strict -R "=$requirement" "$helper" || fail 'Native installer signature is invalid.'
# ELEVATED_ACTION
        root_code=''
        IFS= read -r -d '' root_code <<'BRANESPACE_PACKAGE_ROOT' || :
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export LC_ALL=C
umask 077
# ROOT_RELEASE_PINS
[ "$#" = 2 ] && [ "$(/usr/bin/id -u)" = 0 ] && [ "$(/usr/bin/id -ru)" = 0 ] || exit 75
source_image=$1
source_app=$2
case "$source_image:$source_app" in /*:/*) ;; *) exit 75 ;; esac
[ -d "$source_app" ] && [ ! -L "$source_app" ] || exit 75
work=$(/usr/bin/mktemp -d /private/tmp/branespace-package-bootstrap.XXXXXXXX)
phase='retaining the native installer'
coordinate=''
finish() {
    status=$?
    trap - EXIT
    if [ "$status" = 0 ]; then
        /bin/rm -rf "$work"
    else
        printf 'Branespace could not finish %s. Installer files are retained at %s.\n' "$phase" "$work" >&2
        [ -z "$coordinate" ] || printf 'Package files are retained at %s; no uncertain operation was retried.\n' "$coordinate" >&2
    fi
    exit "$status"
}
trap finish EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
captured_app="$work/Authenticated.app"
/usr/bin/ditto "$source_app" "$captured_app"
requirement="anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists and certificate leaf[field.1.2.840.113635.100.6.1.13] exists and certificate leaf[subject.OU] = \"$TEAM_ID\""
/usr/bin/codesign --verify --deep --strict -R "=$requirement and identifier \"ai.branespace.desktop\"" "$captured_app" || exit 75
field() { /usr/bin/plutil -extract "$1" raw -expect string -o - "$captured_app/Contents/Info.plist"; }
[ "$(field CFBundleIdentifier)" = ai.branespace.desktop ] || exit 75
[ "$(field BranespaceReleaseVersion)" = "$RELEASE_VERSION" ] || exit 75
[ "$(field CFBundleVersion)" = "$BUNDLE_BUILD" ] || exit 75
[ "$(field BranespaceArchitecture)" = "$ARCHITECTURE" ] || exit 75
[ "$(field BranespaceTargetOSVersion)" = "$OS_VERSION" ] || exit 75
[ "$(field LSMinimumSystemVersion)" = "$OS_VERSION" ] || exit 75
[ "$(field BranespaceCompatibilitySHA256)" = "sha256:$COMPATIBILITY_SHA256" ] || exit 75
if [ -n "$OS_MAXIMUM_EXCLUSIVE" ]; then
    [ "$(field BranespaceRuntimeAdmission)" = bounded-v2 ] || exit 75
    [ "$(field BranespaceOSMaximumExclusive)" = "$OS_MAXIMUM_EXCLUSIVE" ] || exit 75
fi
record_digest=$(/usr/bin/shasum -a 256 "$captured_app/Contents/Resources/release/shell-compatibility.json")
[ "${record_digest%% *}" = "$COMPATIBILITY_SHA256" ] || exit 75
[ "$(/usr/sbin/spctl --status)" = 'assessments enabled' ] || exit 75
/usr/sbin/spctl --assess --ignore-cache --no-cache --raw --type execute "$captured_app" > "$work/assessment.plist" || exit 75
[ "$(/usr/bin/plutil -extract 'assessment:verdict' raw -expect bool -o - "$work/assessment.plist")" = true ] || exit 75
[ "$(/usr/bin/plutil -extract 'assessment:authority.assessment:authority:source' raw -expect string -o - "$work/assessment.plist")" = 'Notarized Developer ID' ] || exit 75
# Notarization is assessed on the complete sealed app. A standalone CLI is not
# an app-assessment target; its exact captured bytes must match the trusted pin.
source_helper="$captured_app/Contents/MacOS/BranespaceCLI"
[ -f "$source_helper" ] && [ ! -L "$source_helper" ] || exit 75
[ "$(/usr/bin/stat -f %z "$source_helper")" = "$HELPER_SIZE" ] || exit 75
helper="$work/BranespacePackageGuard"
/bin/cp "$source_helper" "$helper"
/bin/chmod 500 "$helper"
[ -f "$helper" ] && [ ! -L "$helper" ] && [ "$(/usr/bin/stat -f '%u:%l:%Lp' "$helper")" = '0:1:500' ] || exit 75
[ "$(/usr/bin/stat -f %z "$helper")" = "$HELPER_SIZE" ] || exit 75
helper_digest=$(/usr/bin/shasum -a 256 "$helper")
[ "${helper_digest%% *}" = "$HELPER_SHA256" ] || exit 75
/usr/bin/codesign --verify --strict -R "=$requirement" "$helper" || exit 75
# Only now may the independently pinned, signed and notarized native code run.
phase='preparing the authenticated application'
base='/Applications/.branespace-package-candidates'
[ -d /Applications ] && [ ! -L /Applications ] || exit 75
if [ ! -e "$base" ] && [ ! -L "$base" ]; then
    /bin/mkdir -m 755 "$base"
fi
[ -d "$base" ] && [ ! -L "$base" ] && [ "$(/usr/bin/stat -f '%u:%Lp' "$base")" = '0:755' ] || exit 75
update=$(/usr/bin/uuidgen | /usr/bin/tr 'A-F' 'a-f')
[[ "$update" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] || exit 75
coordinate="$base/$update"
/bin/mkdir -m 755 "$coordinate"
capture_result=$("$helper" --branespace-macos-package-image "$source_image" "$coordinate/release.dmg" "$TEAM_ID" "$IMAGE_SHA256" "$IMAGE_SIZE")
[ "$capture_result" = captured ] || exit 75
candidate_digest=$("$helper" --branespace-macos-package-prepare-image "$coordinate/release.dmg" "$coordinate/application" "$TEAM_ID" "$RELEASE_VERSION" "$BUNDLE_BUILD" "$ARCHITECTURE" "$OS_VERSION" "$OS_MAXIMUM_EXCLUSIVE" "$COMPATIBILITY_SHA256" "$IMAGE_SHA256" "$IMAGE_SIZE")
[[ "$candidate_digest" =~ ^[0-9a-f]{64}$ ]] || exit 75
phase='installing or updating Branespace'
result=$("$helper" --branespace-macos-package-apply '/Applications/Branespace.app' "$coordinate/application" "$candidate_digest")
case "$result" in installed|updated) ;; *) exit 75 ;; esac
printf 'Branespace %s.\n' "$result"
BRANESPACE_PACKAGE_ROOT
        printf 'The verified package installer requires macOS administrator authorization.\n'
        /usr/bin/sudo -- /usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin LC_ALL=C /bin/bash -c "$root_code" branespace-package "$image" "$app"
