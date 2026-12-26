# Centerpoint Stickers for Android

Open `android/` in Android Studio or use JDK 17 and the checked-in Gradle wrapper. Install Android SDK Platform 36 and Build Tools 35.0.0. The app supports Android 9 (API 28) and later. The application ID is `xyz.vidur.stickers`.

```fish
cd android
./gradlew :app:assembleDebug :app:lintDebug :app:testDebugUnitTest
# With a booted emulator or a device attached
./gradlew :app:connectedDebugAndroidTest
```

## Flows

- **Browse.** The app fetches `GET /v1/packs` from `https://stickers.vidur.xyz`, remembers the last valid catalog, and previews pack stickers. Reports send the pack ID and reason to `POST /v1/reports`. Blocking affects catalog visibility on this device and can be undone from Browse. Packs already added to WhatsApp remain available there.
- **My packs.** Select 3 to 30 original still images using Android’s document picker. The app fits them onto transparent 512 × 512 canvases and encodes them as WebP. Choose a separate tray image or use the first sticker as the source for the 96 × 96 PNG icon. Optional emoji tags apply to all stickers in a personal pack. Personal packs are stored locally.
- **Submit.** Select a still PNG, JPEG, or WebP up to 8 MiB, read and accept the submission terms, and confirm that you created and own the artwork. The app sends the selected file plus `terms_accepted=true` and `rights_confirmed=true` as multipart fields. Enter the operator’s invite for each attempt. The invite is used as the bearer token on the submissions request and is kept in memory for that request.

## WhatsApp handoff

Catalog packs are downloaded and validated before handoff. Both catalog and personal pack assets are stored in private, non-cache app storage and remain available after the process exits. Updates replace the saved catalog pack only after the new files pass validation. Pack IDs stay stable across catalog updates and the API version becomes `image_data_version`.

The exported, read-only provider uses the `com.whatsapp.sticker.READ` permission and exposes `metadata`, `metadata/<id>`, `stickers/<id>` and `stickers_asset/<id>/<filename>`. The app sends the official `ENABLE_STICKER_PACK` intent to WhatsApp or WhatsApp Business with the pack identifier, authority and name. The recipient applies its own checks and prompts for confirmation. See the [official Android sample and specification](https://github.com/WhatsApp/stickers/tree/main/Android).

## Verification and release gates

- Verified locally with the Gradle wrapper, JDK 17 and Android SDK 36. The debug APK and instrumented-test APK built, Android lint passed, and all eight JVM tests passed. The workflow passed `jactionlint`.
- JVM tests use a loopback HTTP server to verify catalog parsing, bounded media reads, submission and report payloads, invite scoping, and redirect rejection. They also cover sticker validation limits. Instrumented tests generate their own artwork and exercise the Android codecs, provider cursor and asset APIs, pack replacement, add-intent extras and local block persistence.
- [Android CI](../.github/workflows/android.yml) builds and uploads a debug APK, runs lint and JVM tests, and runs the provider tests on an API 36 emulator. The debug APK is for testing.
- The live API hostname did not resolve from the development host. Once the service and an operator invite are available, verify catalog and media retrieval, one authorized submission and one report against operator-approved test content.
- On a physical Android device with current WhatsApp and WhatsApp Business, add an original personal pack and a published catalog pack. Verify the tray and sticker picker, repeat with the app process stopped and the device offline, and check a version update. If an animated catalog pack is available, also verify its playback.
- Before Play submission, finalize the package identity and upload signing, provide production Terms of Use and a privacy policy, complete the Data safety form, and verify the moderation process and in-app reporting against Play’s UGC policy. For the new personal Play account, run a closed test with at least 12 testers continuously opted in for 14 days before applying for production access. [Play UGC policy](https://support.google.com/googleplay/android-developer/answer/9876937) · [Personal account testing requirements](https://support.google.com/googleplay/android-developer/answer/14151465)
