# Centerpoint Stickers for iOS

Open `CenterpointStickers.xcodeproj` in Xcode, select the shared **CenterpointStickers** scheme, and run on an iOS 17 or later simulator or iPhone. Xcode resolves the pinned libwebp package for WebP encoding and validation.

- **Browse** searches published packs by name, publisher, or emoji. Open a pack to preview its stickers, add it to WhatsApp, report it, or block its publisher. The catalog menu lists blocked publishers and allows unblocking. Animated packs show still previews and retain their animation on export.
- **My Packs** creates static packs from iOS Photos. The app fits each photo on a transparent 512 × 512 canvas and makes a 96 × 96 tray icon from the first sticker. Change the tray image in a sticker’s options. Drafts can be saved with fewer than three stickers. A WhatsApp export needs 3–30 valid stickers. Drafts are stored on the device, excluded from backup, and can be edited or deleted.
- **Submit** sends a file selected in Files for operator review. The user enters an operator-issued invite and confirms both the terms and distribution rights. The invite is held in memory and cleared after a successful submission. The Files picker does not upload until the user taps **Send for Review**.

The app uses `GET /v1/packs`, same-origin media URLs, `POST /v1/reports` with `pack_id` and `reason`, and bearer-authenticated `POST /v1/submissions` with multipart `file`, `terms_accepted=true`, and `rights_confirmed=true`. Catalog previews, reports, and submissions use the API at `https://stickers.vidur.xyz`. Personal pack editing uses local storage. The app does not access WhatsApp conversations.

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

- Xcode 27.2 built the app for an iPhone 17 Pro simulator running iOS 26.5 and passed 13 unit tests and 2 UI tests. Coverage included the API contract, animated and static media validation, pasteboard handoff parameters, and draft persistence and deletion.
- An unsigned Release build succeeded for generic iOS hardware. The bundle includes the privacy manifest and WebP notices. Workflow lint passed with jactionlint 2.7.2.
- The live catalog hostname did not resolve during the local check. API request and response verification used fixtures.

## Device and release gates

For local signing, export, and TestFlight upload, see the [release workflow](release/README.md).

- Verify the deployed catalog and media over HTTPS using original test assets. In an operator-approved test environment, exercise success and failure for invite submission and reporting, and confirm that reports and submissions reach moderation.
- Sign the app for a physical iPhone with current WhatsApp. Add a personal static pack, a published static pack, and a published animated pack one at a time. Verify the iOS paste prompt, WhatsApp pack preview, successful save, and sticker-picker rendering and animation. Repeat a pack import and check the behavior for an updated published pack. The local handoff writes PNG/WebP JSON under the documented pasteboard type and opens the import URL. The simulator verifies the handoff contract through injected dependencies. [WhatsApp iOS import documentation](https://github.com/WhatsApp/stickers/blob/main/iOS/README.md#structure-of-the-json-file-that-is-sent-to-whatsapp)
- Register the bundle ID, configure distribution signing and App Store Connect, run a signed device/TestFlight build, and complete App Store metadata, privacy disclosures, and review. Publish the operator’s production terms, privacy policy, and support contact. Confirm objectionable-content filtering, that operators can respond to reports promptly, and that publisher blocking works as expected before enabling public distribution. [Apple App Review Guidelines](https://developer.apple.com/app-store/review/guidelines/#user-generated-content)
