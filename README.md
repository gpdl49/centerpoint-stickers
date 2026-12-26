# Centerpoint Stickers

Centerpoint Stickers is a community sticker studio for Android and iOS. The planned workflow lets friends build personal packs on their phones, submit artwork for review, and add published packs to WhatsApp.

## Implementation plan

1. Publish a starter pack of original artwork through a Homestacks catalog API. Accept invited uploads into a private queue. A moderator reviews the artwork and permission to redistribute it before publication and can withdraw a pack after a report.
2. Build native Android and iOS clients against the same catalog. Each client downloads a complete pack, checks its contents, and lets the user add that pack to WhatsApp. Personal pack creation provides a standalone use for the app.
3. Connect an invited Matrix device to selected bridged rooms. Collect sticker events into the private queue, deduplicate retries, and keep chat identifiers out of the public catalog. Backfill covers only the history and media available to that device.
4. Deploy the API with persistent storage through Homestacks. Enable the collector after the operator configures its device, room allowlist, credentials, and group permissions.
5. Exercise both import paths on physical phones, including offline access to downloaded packs, rejected submissions, reporting and takedown. Verify release signing and complete each store's privacy and content disclosures before submission.

## Platform constraints

WhatsApp accepts a pack through a user-initiated action. Each pack contains 3–30 stickers of one kind, static or animated. The Android client serves assets through a content provider. The iOS client hands a pack to WhatsApp through its pasteboard protocol. Apple's review guidance makes pack creation and curation important to the iOS release. Public user contributions need moderation, reporting, and blocking.

- [WhatsApp Android integration](https://github.com/WhatsApp/stickers/tree/main/Android)
- [WhatsApp iOS integration](https://github.com/WhatsApp/stickers/tree/main/iOS)
- [Apple App Review Guidelines](https://developer.apple.com/app-store/review/guidelines/)
- [Google Play user-generated content policy](https://support.google.com/googleplay/android-developer/answer/9876937)

## Component guides

- [Android app, build and WhatsApp import checks](android/README.md)
- [iOS app, simulator tests and physical-device checks](ios/README.md)
- [Backend, contributor invites and moderation commands](backend/README.md)
- [Matrix device setup and history backfill](collector/README.md)
