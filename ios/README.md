# Centerpoint Stickers for iOS

Open `CenterpointStickers.xcodeproj` in Xcode, select the shared **CenterpointStickers** scheme, and run on an iOS 17 or later simulator or iPhone. Xcode resolves two pinned packages: libwebp for WebP encoding and validation, and [AppAuth](https://github.com/openid/AppAuth-iOS) for submitter sign-in.

- **Browse** searches published packs by name, publisher, or emoji. Open a pack to preview its stickers, add it to WhatsApp, report it, or block its publisher. The catalog menu lists blocked publishers and allows unblocking. Animated packs show still previews and retain their animation on export.
- **My Packs** creates static packs from iOS Photos. The app fits each photo on a transparent 512 × 512 canvas and makes a 96 × 96 tray icon from the first sticker. Change the tray image in a sticker’s options. Drafts can be saved with fewer than three stickers. A WhatsApp export needs 3–30 valid stickers. Drafts are stored on the device, excluded from backup, and can be edited or deleted.
- **Submit** sends a file selected in Files for operator review. The user signs in with Zitadel and confirms both the terms and distribution rights. Browsing, exporting, reporting, and personal packs never ask for sign-in. The Files picker does not upload until the user taps **Send for Review**.

The app uses `GET /v1/packs`, same-origin media URLs, `POST /v1/reports` with `pack_id` and `reason`, and bearer-authenticated `POST /v1/submissions` with multipart `file`, `terms_accepted=true`, and `rights_confirmed=true`. Catalog previews, reports, and submissions use the API at `https://stickers.vidur.xyz`. Personal pack editing uses local storage. The app does not access WhatsApp conversations.

## Submitter sign-in

Sign-in uses the OIDC authorization code flow with PKCE (S256) in the system browser, through AppAuth and `ASWebAuthenticationSession`. The app is a public client with no secret. It requests `openid` and `urn:zitadel:iam:org:project:id:<project-id>:aud`, and sends the access token to `POST /v1/submissions`. The API must accept Zitadel access tokens before submissions work.

Register a Zitadel **Native** application with authentication method **None**, JWT access tokens, and the redirect URI `xyz.vidur.stickers.ios:/oauth2redirect`. The app does not need a URL type for that scheme because the browser session returns the callback directly.

- The access token stays in memory. The app requests no refresh token and stores nothing in Keychain or on disk, so closing the app or reaching the token’s expiry requires a new sign-in.
- The browser session is private and leaves no sign-in cookies on the device.
- **Sign Out** forgets the token, clears the selected file and both confirmations, and then asks Zitadel to revoke the token. An API that validates JWTs offline accepts a revoked token until it expires.
- A `401` ends the session and asks for a new sign-in. A `403` or `503` keeps it.

### Build settings

| Setting | Value |
| --- | --- |
| `STICKERS_OIDC_ISSUER` | HTTPS issuer without a trailing slash |
| `STICKERS_OIDC_CLIENT_ID` | Client ID of the iOS application |
| `STICKERS_OIDC_PROJECT_ID` | Numeric ID of the Zitadel project the API accepts as audience |

These are public identifiers. `ci_scripts/oidc_config.sh write` validates them and writes `OIDC.local.xcconfig`, which Git ignores. `OIDC.xcconfig` includes that file, and `Info.plist` carries the values into the app. `oidc_config.sh check path/to/App.app` verifies a built app. With all three unset, the app builds and shows that sign-in is unavailable. A partial or malformed set fails the build step.

- **Local:** set the values in fish, run the script once, then build in Xcode or with `xcodebuild`.

  ```fish
  set -x STICKERS_OIDC_ISSUER https://z.vidur.xyz
  set -x STICKERS_OIDC_CLIENT_ID YOUR_IOS_CLIENT_ID
  set -x STICKERS_OIDC_PROJECT_ID YOUR_PROJECT_ID
  ios/ci_scripts/oidc_config.sh write
  ```

- **Xcode Cloud:** add the three names under the workflow’s **Environment** section. Apple provides custom variables to the hook scripts, not to build settings, so `ci_post_clone.sh` writes the file and `ci_post_xcodebuild.sh` compares the exported app with the variables. [Apple’s custom build script documentation](https://developer.apple.com/documentation/xcode/writing-custom-build-scripts)
- **GitHub Actions:** the simulator workflow uses fixed test values and checks that they reach the built app. The TestFlight upload workflow reads the repository variables `STICKERS_OIDC_ISSUER`, `STICKERS_OIDC_CLIENT_ID_IOS`, and `STICKERS_OIDC_PROJECT_ID`. The client ID has a suffix because Android uses a different client.

`ci_scripts/oidc_config_test.sh` exercises the script and both Xcode Cloud hooks with a stand-in for `codesign`.

## Test the app

Run **Product → Test** in Xcode on an iPhone simulator, or run the following from the repository root with an installed simulator:

```fish
xcodebuild test -project ios/CenterpointStickers.xcodeproj \
  -scheme CenterpointStickers \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro' \
  -onlyUsePackageVersionsFromResolvedFile \
  -parallel-testing-enabled NO CODE_SIGNING_ALLOWED=NO
```

The GitHub Actions iOS workflow runs tests on an available iPhone simulator and uploads its Xcode result bundle. It needs no signing or API credentials. API tests use generated geometric art and stubbed responses.

## Verified

- Xcode 27.2 built the app for an iPhone 17 Pro simulator running iOS 26.5 and passed 23 unit tests and 2 UI tests. Coverage included the API contract, sign-in request and session handling, animated and static media validation, pasteboard handoff parameters, and draft persistence and deletion.
- On the same simulator, a temporary UI test signed in and out twice through the system browser against a local HTTPS test provider. The provider confirmed the PKCE verifier, the scopes, the absence of a client secret and cookies, and token revocation. Sign-in with the real Zitadel client and a signed-in submission remain to be verified.
- An unsigned Release build succeeded for generic iOS hardware. The bundle includes the privacy manifest and WebP notices. Workflow lint passed with jactionlint 2.7.2.
- The live catalog hostname did not resolve during the local check. API request and response verification used fixtures.

## Device and release gates

For local signing, export, and TestFlight upload, see the [release workflow](release/README.md).

- Verify the deployed catalog and media over HTTPS using original test assets. In an operator-approved test environment, exercise success and failure for sign-in, sign-out, signed-in submission, and reporting, and confirm that reports and submissions reach moderation.
- Sign the app for a physical iPhone with current WhatsApp. Add a personal static pack, a published static pack, and a published animated pack one at a time. Verify the iOS paste prompt, WhatsApp pack preview, successful save, and sticker-picker rendering and animation. Repeat a pack import and check the behavior for an updated published pack. The local handoff writes PNG/WebP JSON under the documented pasteboard type and opens the import URL. The simulator verifies the handoff contract through injected dependencies. [WhatsApp iOS import documentation](https://github.com/WhatsApp/stickers/blob/main/iOS/README.md#structure-of-the-json-file-that-is-sent-to-whatsapp)
- Register the bundle ID, configure distribution signing and App Store Connect, run a signed device/TestFlight build, and complete App Store metadata, privacy disclosures (submissions are now linked to a user ID), and review. Publish the operator’s production terms, privacy policy, and support contact. Confirm objectionable-content filtering, that operators can respond to reports promptly, and that publisher blocking works as expected before enabling public distribution. [Apple App Review Guidelines](https://developer.apple.com/app-store/review/guidelines/#user-generated-content)
