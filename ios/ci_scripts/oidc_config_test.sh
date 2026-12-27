#!/bin/bash
# Exercise oidc_config.sh and both Xcode Cloud hooks in a scratch copy, with stand-ins for signing.
set -euo pipefail
source_dir=$(cd "$(dirname "$0")/.." && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
mkdir -p "$scratch/ios/CenterpointStickers.xcodeproj"
cp -R "$source_dir/ci_scripts" "$source_dir/cloud.json" "$source_dir/OIDC.xcconfig" "$scratch/ios/"
cp "$source_dir/CenterpointStickers.xcodeproj/project.pbxproj" "$scratch/ios/CenterpointStickers.xcodeproj/"
cd "$scratch/ios"
unset CI STICKERS_OIDC_ISSUER STICKERS_OIDC_CLIENT_ID STICKERS_OIDC_PROJECT_ID
local_config=OIDC.local.xcconfig
values=(STICKERS_OIDC_ISSUER=https://identity.example.invalid STICKERS_OIDC_CLIENT_ID=ios-test-client STICKERS_OIDC_PROJECT_ID=100000000000000001)
cloud=(CI=TRUE CI_XCODEBUILD_ACTION=archive CI_BRANCH=main CI_BUILD_NUMBER=7)

rejects() { if "$@" >/dev/null 2>&1; then echo "Expected failure: $*" >&2; exit 1; fi; }
make_app() { # directory issuer client project
    mkdir -p "$1"
    rm -f "$1/Info.plist"
    /usr/libexec/PlistBuddy -c "Add :CFBundleIdentifier string xyz.vidur.stickers" -c "Add :CFBundleVersion string 7" \
        -c "Add :DTSDKName string $(plutil -extract sdk raw -o - cloud.json)" -c "Add :STICKERS_OIDC_ISSUER string $2" \
        -c "Add :STICKERS_OIDC_CLIENT_ID string $3" -c "Add :STICKERS_OIDC_PROJECT_ID string $4" "$1/Info.plist" >/dev/null
}

# The post-clone hook writes the settings for every action, and the build number only for an archive.
env "${values[@]}" CI=TRUE CI_XCODEBUILD_ACTION=build-for-testing ci_scripts/ci_post_clone.sh
[[ -f "$local_config" ]]
rejects grep -q 'CURRENT_PROJECT_VERSION = 7;' CenterpointStickers.xcodeproj/project.pbxproj
rm "$local_config"
env "${values[@]}" "${cloud[@]}" ci_scripts/ci_post_clone.sh
# shellcheck disable=SC2016
grep -Fxq 'STICKERS_OIDC_ISSUER = https:/$()/identity.example.invalid' "$local_config"
grep -Fxq 'STICKERS_OIDC_CLIENT_ID = ios-test-client' "$local_config"
grep -Fxq 'STICKERS_OIDC_PROJECT_ID = 100000000000000001' "$local_config"
[[ "$(grep -c 'CURRENT_PROJECT_VERSION = 7;' CenterpointStickers.xcodeproj/project.pbxproj)" == 2 ]]

# Unset disables sign-in. Partial or malformed values stop the build.
ci_scripts/oidc_config.sh write 2>/dev/null
[[ ! -e "$local_config" ]]
rejects env STICKERS_OIDC_ISSUER=https://identity.example.invalid ci_scripts/oidc_config.sh write
for bad in STICKERS_OIDC_ISSUER=http://identity.example.invalid STICKERS_OIDC_ISSUER=https://identity.example.invalid/ \
    'STICKERS_OIDC_CLIENT_ID=a b' STICKERS_OIDC_CLIENT_ID=$'a\nOTHER = b' STICKERS_OIDC_PROJECT_ID=abc; do
    rejects env "${values[@]}" "$bad" ci_scripts/oidc_config.sh write
done

# The post-xcodebuild hook compares the exported IPA with the workflow variables.
sed -i '' 's|/usr/bin/codesign|codesign|g' ci_scripts/ci_post_xcodebuild.sh
mkdir "$scratch/bin"
# shellcheck disable=SC2016
printf '#!/bin/bash\n[[ "$1" != -dv ]] || printf "TeamIdentifier=%s\\nAuthority=Apple Distribution: Test\\n"\n' \
    "$(plutil -extract developmentTeam raw -o - cloud.json)" > "$scratch/bin/codesign"
chmod +x "$scratch/bin/codesign"
post_build() { env "$@" "${cloud[@]}" PATH="$scratch/bin:$PATH" CI_XCODEBUILD_EXIT_CODE=0 \
    CI_APP_STORE_SIGNED_APP_PATH="$scratch/export" ci_scripts/ci_post_xcodebuild.sh; }
make_ipa() {
    make_app "$scratch/Payload/CenterpointStickers.app" "$@"
    mkdir -p "$scratch/export"
    rm -f "$scratch/export/app.ipa"
    ditto -c -k --keepParent "$scratch/Payload" "$scratch/export/app.ipa"
}
make_ipa https://identity.example.invalid ios-test-client 100000000000000001
post_build "${values[@]}" >/dev/null
rejects post_build
rejects post_build "${values[@]}" STICKERS_OIDC_CLIENT_ID=other-client
make_ipa '' '' ''
post_build >/dev/null 2>&1
rejects post_build "${values[@]}"
echo "Sign-in configuration and Xcode Cloud hook checks passed."
