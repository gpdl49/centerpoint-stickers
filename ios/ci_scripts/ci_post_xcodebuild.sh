#!/bin/bash
set -euo pipefail
[[ "${CI_XCODEBUILD_ACTION:-}" == archive && "${CI_XCODEBUILD_EXIT_CODE:-0}" == 0 ]] || exit 0
cd "$(dirname "$0")/.."
export_path=${CI_APP_STORE_SIGNED_APP_PATH:?Missing App Store distribution export}
if [[ -d "$export_path" ]]; then
    set -- "$export_path"/*.ipa
    [[ $# == 1 && -f "$1" ]] || { echo "Expected one exported IPA." >&2; exit 1; }
    export_path=$1
fi
workspace=$(mktemp -d)
trap 'rm -rf -- "$workspace"' EXIT
/usr/bin/ditto -x -k "$export_path" "$workspace"
app="$workspace/Payload/CenterpointStickers.app"
/usr/bin/codesign --verify --strict --deep "$app"
signature=$(/usr/bin/codesign -dv --verbose=4 "$app" 2>&1)
config() { plutil -extract "$1" raw -o - cloud.json; }
grep -Fxq "TeamIdentifier=$(config developmentTeam)" <<< "$signature"
grep -Eq '^Authority=(Apple Distribution:|iPhone Distribution:)' <<< "$signature"
expect() {
    [[ "$(/usr/libexec/PlistBuddy -c "Print :$1" "$app/Info.plist")" == "$2" ]] ||
        { echo "Unexpected $1 in the exported app." >&2; exit 1; }
}
expect CFBundleIdentifier "$(config bundleIdentifier)"
expect CFBundleVersion "${CI_BUILD_NUMBER:?Missing Cloud build number}"
expect DTSDKName "$(config sdk)"
ci_scripts/oidc_config.sh check "$app"
echo "Verified Xcode Cloud distribution signature, bundle ID, build number and SDK."
