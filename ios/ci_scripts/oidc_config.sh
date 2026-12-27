#!/bin/bash
# Usage: oidc_config.sh write       Turn STICKERS_OIDC_* into the ignored OIDC.local.xcconfig.
#        oidc_config.sh check APP   Verify the values in a built app, against the environment when it is set.
# The values are public client identifiers. All three unset means sign-in is unavailable in the build.
set -euo pipefail
cd_ios() { cd "$(dirname "${BASH_SOURCE[0]}")/.."; }
fail() { echo "$1" >&2; exit 1; }

validate() {
    local LC_ALL=C
    [[ -n "$1$2$3" ]] || return 0
    [[ -n "$1" && -n "$2" && -n "$3" ]] ||
        fail "Set all of STICKERS_OIDC_ISSUER, STICKERS_OIDC_CLIENT_ID and STICKERS_OIDC_PROJECT_ID, or none."
    [[ "$1" =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~-]+)*$ ]] ||
        fail "STICKERS_OIDC_ISSUER must be an HTTPS URL without a trailing slash, query or fragment."
    [[ "$2" =~ ^[A-Za-z0-9._@-]+$ ]] || fail "STICKERS_OIDC_CLIENT_ID has unexpected characters."
    [[ "$3" =~ ^[0-9]+$ ]] || fail "STICKERS_OIDC_PROJECT_ID must be numeric."
}

issuer=${STICKERS_OIDC_ISSUER:-}
client=${STICKERS_OIDC_CLIENT_ID:-}
project=${STICKERS_OIDC_PROJECT_ID:-}
validate "$issuer" "$client" "$project"

case "${1:-}" in
    write)
        [[ $# == 1 ]] || fail "Usage: oidc_config.sh write"
        cd_ios
        if [[ -z "$issuer" ]]; then
            rm -f OIDC.local.xcconfig
            echo "warning: STICKERS_OIDC_* is unset. Submission sign-in will be unavailable in this build." >&2
            exit 0
        fi
        # xcconfig treats // as a comment, so split it with an empty build setting.
        # shellcheck disable=SC2016
        printf 'STICKERS_OIDC_ISSUER = %s\nSTICKERS_OIDC_CLIENT_ID = %s\nSTICKERS_OIDC_PROJECT_ID = %s\n' \
            "${issuer/\/\///\$()/}" "$client" "$project" > OIDC.local.xcconfig
        echo "Wrote the sign-in configuration."
        ;;
    check)
        [[ $# == 2 && -f "$2/Info.plist" ]] || fail "Usage: oidc_config.sh check path/to/App.app"
        read_key() { /usr/libexec/PlistBuddy -c "Print :$1" "$2/Info.plist" || fail "Missing $1 in the app."; }
        app_issuer=$(read_key STICKERS_OIDC_ISSUER "$2")
        app_client=$(read_key STICKERS_OIDC_CLIENT_ID "$2")
        app_project=$(read_key STICKERS_OIDC_PROJECT_ID "$2")
        validate "$app_issuer" "$app_client" "$app_project"
        # Cloud and Actions must match exactly, including when unset. A local build may use an earlier file.
        if [[ -n "$issuer" || -n "${CI:-}" ]]; then
            [[ "$app_issuer" == "$issuer" && "$app_client" == "$client" && "$app_project" == "$project" ]] ||
                fail "The app's sign-in configuration does not match STICKERS_OIDC_*."
        fi
        if [[ -n "$app_issuer" ]]; then
            echo "Verified the app's sign-in configuration."
        else
            echo "warning: submission sign-in is unavailable in this app." >&2
        fi
        ;;
    *) fail "Usage: oidc_config.sh write | check path/to/App.app" ;;
esac
