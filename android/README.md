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
- **Submit.** Select a still PNG, JPEG, or WebP up to 8 MiB, read and accept the submission terms, and confirm that you created and own the artwork. The app sends the selected file plus `terms_accepted=true` and `rights_confirmed=true` as multipart fields. Submitting requires a Zitadel sign-in. The app sends the access token as the bearer token on `POST /v1/submissions` only.

## Submission sign-in

Browsing, reporting, blocking and personal packs work without an account. **Sign in** on the Submit tab opens the browser through [AppAuth](https://github.com/openid/AppAuth-Android), which runs the authorization code flow with PKCE (S256), state and nonce checks.

Set all three values as Gradle properties or environment variables. A Gradle property takes precedence. They are public client identifiers and are compiled into the APK. If any is missing or empty, the build succeeds and the Submit tab says that submissions aren’t available. A malformed value fails the build.

| Setting | Value | GitHub repository variable |
| --- | --- | --- |
| `STICKERS_OIDC_ISSUER` | Issuer exactly as in its discovery document, with no trailing slash: `https://z.vidur.xyz` | `STICKERS_OIDC_ISSUER` |
| `STICKERS_OIDC_CLIENT_ID` | Client ID of `stickers-submissions-android` | `STICKERS_OIDC_CLIENT_ID_ANDROID` |
| `STICKERS_OIDC_PROJECT_ID` | ID of the project that contains the client | `STICKERS_OIDC_PROJECT_ID` |

```fish
./gradlew :app:assembleDebug \
    -PSTICKERS_OIDC_ISSUER=https://z.vidur.xyz \
    -PSTICKERS_OIDC_CLIENT_ID=$client_id \
    -PSTICKERS_OIDC_PROJECT_ID=$project_id
```

For local builds, you can put the same names in `~/.gradle/gradle.properties`. Android CI reads the repository variables (Settings → Secrets and variables → Actions → Variables). Pull requests from forks build without them.

The Zitadel client must be a native app with authentication method *None* and JWT access tokens. Register `xyz.vidur.stickers.android:/oauth2redirect` as both a redirect URI and a post-logout redirect URI. The app requests `openid urn:zitadel:iam:org:project:id:<project-id>:aud`. It doesn’t request a refresh token.

Tokens are held in memory only, so submitters sign in again after the token expires, the server rejects it, or the app process ends. **Sign out** forgets the tokens immediately, then attempts to revoke the access token and opens the browser to end the Zitadel session. The API accepts an already issued JWT until it expires, even after revocation, so keep the access token lifetime short.

## WhatsApp handoff

Catalog packs are downloaded and validated before handoff. Both catalog and personal pack assets are stored in private, non-cache app storage and remain available after the process exits. Updates replace the saved catalog pack only after the new files pass validation. Pack IDs stay stable across catalog updates and the API version becomes `image_data_version`.

The exported, read-only provider uses the `com.whatsapp.sticker.READ` permission and exposes `metadata`, `metadata/<id>`, `stickers/<id>` and `stickers_asset/<id>/<filename>`. The app sends the official `ENABLE_STICKER_PACK` intent to WhatsApp or WhatsApp Business with the pack identifier, authority and name. The recipient applies its own checks and prompts for confirmation. See the [official Android sample and specification](https://github.com/WhatsApp/stickers/tree/main/Android).

## Verification and release gates

- Verified locally with the Gradle wrapper, JDK 17 and Android SDK 36. The debug APK and instrumented-test APK built, Android lint passed, all 14 JVM tests passed, and all eight instrumented tests passed on an API 36 emulator. The workflow passed `jactionlint`.
- JVM tests use a loopback HTTP server to verify catalog parsing, bounded media reads, submission and report payloads, access token scoping, rejected sessions, and redirect rejection. They also cover session expiry and sticker validation limits. Instrumented tests generate their own artwork and exercise the Android codecs, provider cursor and asset APIs, pack replacement, add-intent extras and local block persistence. The sign-in tests run PKCE, code exchange, nonce and issuer checks, revocation and the logout request against a local TLS server, and check the Submit tab with and without sign-in configured. They don’t cover the browser step.
- [Android CI](../.github/workflows/android.yml) builds and uploads a debug APK, runs lint and JVM tests, and runs the instrumented tests on an API 36 emulator. The debug APK is for testing.
- The live API hostname did not resolve from the development host. Once the service accepts account submissions and the sign-in settings are available, verify browser sign-in and sign-out against Zitadel, catalog and media retrieval, one authorized submission and one report against operator-approved test content.
- On a physical Android device with current WhatsApp and WhatsApp Business, add an original personal pack and a published catalog pack. Verify the tray and sticker picker, repeat with the app process stopped and the device offline, and check a version update. If an animated catalog pack is available, also verify its playback.
- Before Play submission, finalize the package identity and upload signing, provide production Terms of Use and a privacy policy, complete the Data safety form, and verify the moderation process and in-app reporting against Play’s UGC policy. For the new personal Play account, run a closed test with at least 12 testers continuously opted in for 14 days before applying for production access. [Play UGC policy](https://support.google.com/googleplay/android-developer/answer/9876937) · [Personal account testing requirements](https://support.google.com/googleplay/android-developer/answer/14151465)
