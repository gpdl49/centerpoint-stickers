# Local iOS release to TestFlight

This workflow runs on a Mac with full Xcode selected, using the shared `CenterpointStickers` scheme and the explicit iOS bundle ID `xyz.vidur.stickers`. Use a version of Xcode accepted by App Store Connect. The CLI examples were checked with `asc` 7.22.1. [Apple’s upload requirements](https://developer.apple.com/help/app-store-connect/manage-builds/upload-builds)

## Apple account setup

1. On the iPad or Mac, use the Apple Developer account to register the explicit App ID `xyz.vidur.stickers` on the intended team. App Store Connect app `6852648935` is the intended record. Verify that it matches the bundle ID before uploading. The account holder may need to accept agreements. [App Store Connect workflow](https://developer.apple.com/help/app-store-connect/get-started/app-store-connect-workflow)
2. On the Mac, sign in to the same team in **Xcode → Settings → Accounts**. Use an Apple Account with access to **Certificates, Identifiers & Profiles** and distribution signing on that team. Have an Apple Development signing identity and its private key in the Mac’s Keychain, or let Xcode create it. For export, Xcode needs an Apple Distribution identity with its private key or permission to use Apple-managed distribution signing, plus an App Store Connect provisioning profile for the bundle ID. Automatic signing can arrange the profile when the account has permission. The scripts take the ten-character Apple Developer Team ID as `APPLE_TEAM_ID`. [Xcode signing workflow](https://help.apple.com/xcode/mac/current/en.lproj/dev60b6fbbc7.html)
3. For CLI upload, have an App Store Connect **team API key** with an upload-capable role such as Developer, its Key ID, Issuer ID, and downloaded `.p8` file. Use a dedicated `asc` profile. Keep the key outside the checkout, readable only by its owner, and keep the signing keys in Keychain. Enter any Apple Account password or second factor in Xcode or on Apple’s website. The CLI upload defaults to app ID `6852648935`. Set `ASC_APP_ID` only if you need to target a different App Store Connect record. [Creating App Store Connect API keys](https://developer.apple.com/documentation/appstoreconnectapi/creating-api-keys-for-app-store-connect-api)

When ready to configure credentials on the Mac, set the placeholder variables below to the corresponding IDs and path in fish. The key file path is passed to `asc` and the key itself stays out of shell history. Use the default Keychain storage, and keep shell tracing and `asc` debug logging off.

```fish
chmod 600 "$ASC_KEY_FILE"
asc auth login --name centerpoint-testflight --key-id "$ASC_KEY_ID" \
  --issuer-id "$ASC_ISSUER_ID" --private-key "$ASC_KEY_FILE"
asc --profile centerpoint-testflight apps view --id 6852648935 --fields bundleId --output table
```

The view command checks the exact app record and the profile’s access to it. The bundle ID should be `xyz.vidur.stickers`.

## Archive, export, and upload

Run from the repository root. An unsigned archive verifies the Release/device build, the locked Swift package, the export options plist, the bundle ID, and the requested build number. It can fetch the locked dependency during the build.

```fish
ios/release/testflight unsigned-archive 1
```

For a signed run, set `APPLE_TEAM_ID` to your team’s actual ID. Choose a build number that has not been uploaded for the current marketing version. In the following example, replace `YOURTEAMID` and use the same number in every command.

```fish
set -gx APPLE_TEAM_ID YOURTEAMID
ios/release/testflight archive 1
ios/release/testflight export 1
```

Set the three `STICKERS_OIDC_*` values before archiving, or run `ios/ci_scripts/oidc_config.sh write` once. Every phase validates the app’s sign-in settings and warns when they are missing. [Build settings](../README.md#build-settings)

The signed phases permit Xcode to contact the Apple Developer service to provision signing. Export writes an IPA locally, preserving the archive’s version and build number. Artifacts default to the ignored `ios/ReleaseArtifacts/<build-number>/` directory. Set `IOS_RELEASE_DIR` to an absolute path to store them elsewhere. Move any partial archive or export directory aside before retrying with the same number.

Run the next command only after upload is authorized. It checks the exported IPA’s bundle ID, build number, and code signature, then uploads and waits for processing. If the same build was already accepted, the command reports an existing upload. Check its processing state in App Store Connect.

```fish
ios/release/testflight upload 1
```

After processing, handle any export compliance questions and choose the internal beta group in App Store Connect. Tester assignment, tester notifications, external beta review, and App Store submission are separate operator actions. Use `unsigned-archive` for the offline check. The `asc builds upload --dry-run` flag creates an upload reservation in App Store Connect.

## Manual Actions preflight

Once the workflow is present on `main`, open **Actions → iOS App Store Connect preflight → Run workflow** and select `main`. The job issues a read-only request for app `6852648935` and verifies that Apple returns bundle ID `xyz.vidur.stickers`. Its logs show the match or a fixed failure message. There is no PR trigger or signed build step.

The repository inherits `ASC_KEY_ID`, `ASC_ISSUER_ID`, and `ASC_KEY_P8` from the organization. As in Wardrobe’s setup, `ASC_KEY_P8` is the literal multiline PEM file content, including the header and footer. Actions passes it in memory to `asc` for the lookup. The API key authenticates to App Store Connect. Signed archives and IPA exports use the separate Xcode team, signing identity, and provisioning profile on the Mac. [Wardrobe’s documented key format](https://github.com/gpdl49/wardrobe/blob/4e666fdf9f95/docs/ios/setup.md) · [asc CI authentication](https://github.com/rorkai/App-Store-Connect-CLI/blob/main/cicd/overview.mdx)

## Verification

- Xcode 27.2 created an unsigned device archive for `xyz.vidur.stickers`, version 1.0, build 27.
- Shell syntax, ShellCheck, and plist lint passed. The upload phase rejected an unsigned IPA before calling `asc`.
- Signed archive, signed IPA export, App Store Connect authentication, and upload processing remain to be verified with the intended Apple team.
- The Actions preflight passed workflow lint and mocked checks for a match, a wrong app ID, a wrong bundle ID, missing credentials, and a CLI error. The pinned Linux CLI download matched the configured SHA-256. Live App Store Connect verification awaits manual dispatch from `main`.

## Xcode Cloud delivery

Stickers follows Centerpoint Admin’s split: GitHub Actions runs unsigned simulator checks on matching PRs and `main` changes. Xcode Cloud owns signed delivery. The Stickers repository is public and has no registered `centerpoint-ios` runner, so GitHub simulator checks use GitHub-hosted macOS. The checked-in Xcode project provides the shared scheme and automatic signing. `cloud.json` supplies the Cloud script’s app, team, SDK, and build-number floor. [Centerpoint Admin reference](https://github.com/gpdl49/homestacks/tree/5579d117dcbacdbf491cafe0ab1ba875641d224f/projects/homepage/ios)

1. In Xcode with team `2J2LYH5QBS` selected, open `ios/CenterpointStickers.xcodeproj`, select the shared **CenterpointStickers** scheme, and choose **Product → Xcode Cloud → Create Workflow** if the product is new. Use existing App Store Connect app `6852648935` and authorize Apple’s GitHub integration for `gpdl49/centerpoint-stickers`. If Apple asks for GitHub organization approval, the organization owner must grant repository access. [Apple’s first-workflow instructions](https://developer.apple.com/documentation/xcode/configuring-your-first-xcode-cloud-workflow)
2. In App Store Connect’s Xcode Cloud settings, set the next build number to at least **3** and above every uploaded or pending build. The post-clone hook applies Cloud’s number in the Cloud checkout and rejects builds 1 and 2. Use Xcode 27.2 and an iOS Release **Archive** action with **TestFlight and App Store** distribution preparation. Add `STICKERS_OIDC_ISSUER`, `STICKERS_OIDC_CLIENT_ID` (the iOS client), and `STICKERS_OIDC_PROJECT_ID` to the workflow’s **Environment** section. Without them, the archive succeeds with sign-in unavailable. The post-build hook verifies the signed IPA, including these values. This archive setting does not submit a build for review.
3. Set **Branch Changes** to `main` only and **Files and Folders** to `ios/` and its descendants. Leave PR, tag, and scheduled delivery triggers disabled. Run a first archive from `main`, inspect the signed IPA verification, and confirm App Store Connect processing. Then add only the **TestFlight Internal Testing** post-action for **Centerpoint Internal Setup**. App Store and external TestFlight submission are separate operations.
4. For version **1.0**, the **Verify and assign internal TestFlight build** Actions workflow defaults to build **2** and accepts an exact build number. Use **diagnose** for a read-only check. It checks Apple’s product and repository linkage, workflow count, internal readiness, and encryption status. **assign** checks that the exact internal-only build is ready and confirms the group already contains the authorized tester. It verifies the group link afterward. If Apple reports missing export compliance, the workflow stops and leaves the declaration to the operator. [Apple’s export compliance workflow](https://developer.apple.com/help/app-store-connect/test-a-beta-version/provide-export-compliance-information-for-beta-builds)

The app declares `ITSAppUsesNonExemptEncryption` as Boolean false because its networking uses URLSession HTTPS, AppAuth uses the system’s SHA-256 and random number generator for sign-in, and its WebP dependency is an image codec. [Apple’s export compliance documentation](https://developer.apple.com/documentation/security/complying-with-encryption-export-regulations)

If local Xcode loses its Apple account session, the main-only **Upload internal TestFlight build 2** workflow can use the inherited team API key for Xcode signing and upload. It checks that build 2 is absent and verifies the archived compliance field before upload. It requires Apple provisioning and distribution-signing access on the team key. Run **Verify and assign internal TestFlight build** afterward to confirm processing and attach the build to the internal group.
