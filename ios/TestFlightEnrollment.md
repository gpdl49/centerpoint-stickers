# Enroll one external TestFlight tester

After the workflow is on `main`, go to **Actions → Enroll one external TestFlight tester → Run workflow** and select `main`. Supply the ID of an existing external TestFlight group for Centerpoint Stickers (`6852648935`, `xyz.vidur.stickers`). With an authorized local `asc` profile, `asc testflight groups list --app 6852648935 --output table` can locate the group ID.

Set `TESTFLIGHT_TESTER_EMAIL` as a repository Actions secret containing the single approved email address. The job also needs the inherited `ASC_KEY_ID`, `ASC_ISSUER_ID`, and `ASC_KEY_P8` secrets. The team key needs permission to manage external testers for the app. Keep the tester address out of workflow inputs.

The workflow checks the fixed app and group before importing one tester. Repeating it preserves existing memberships and does not resend invitations. It verifies membership in the selected group and logs a generic success or failure. It does not grant an App Store Connect account role, create a group, assign builds, or submit a build for review. Seeing a build in TestFlight still requires an eligible build in that group. Apple may notify testers as part of its normal TestFlight flow. [Apple’s external testing guide](https://developer.apple.com/help/app-store-connect/test-a-beta-version/invite-external-testers)

The job runs manually on `main` only. The CLI import accepts a single-row CSV and adds only missing memberships. [asc CLI reference](https://github.com/rorkai/App-Store-Connect-CLI/tree/7.22.1)
