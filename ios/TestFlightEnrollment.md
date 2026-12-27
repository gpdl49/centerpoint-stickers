# Enroll one external TestFlight tester

After the workflow is on `main`, open **Actions → Enroll one external TestFlight tester → Run workflow** and select `main`. The app is fixed to Centerpoint Stickers (`6852648935`, `xyz.vidur.stickers`) and the workflow takes no inputs.

Set `TESTFLIGHT_TESTER_EMAIL` as a repository Actions secret containing the single approved email address. The job also needs the inherited `ASC_KEY_ID`, `ASC_ISSUER_ID`, and `ASC_KEY_P8` secrets. The team key needs permission to manage TestFlight groups and external testers for the app.

The workflow reuses the private external **Friends** group or creates it with the public link disabled. Apple requires an internal group first. If the app has no internal group and **Friends** needs to be created, the workflow creates an empty **Centerpoint Internal Setup** group with automatic distribution off. Enrollment stops if the Friends name is ambiguous, refers to an internal group, or has a public link enabled. [Apple’s external testing guide](https://developer.apple.com/help/app-store-connect/test-a-beta-version/invite-external-testers)

The job runs manually on `main` only. The CLI import accepts a single-row CSV and adds only missing memberships. [asc CLI reference](https://github.com/rorkai/App-Store-Connect-CLI/tree/7.22.1)

The workflow verifies membership in **Friends** and logs a generic success or failure. It grants no App Store Connect roles and assigns no builds. Seeing a build in TestFlight still requires an eligible build in that group. Apple may notify testers as part of normal TestFlight distribution.
