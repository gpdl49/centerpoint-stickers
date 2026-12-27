# Enroll one external TestFlight tester

After the workflow is on `main`, open **Actions → Enroll one external TestFlight tester → Run workflow** and select `main`. The app is fixed to Centerpoint Stickers (`6852648935`, `xyz.vidur.stickers`) and the workflow takes no inputs.

Set `TESTFLIGHT_TESTER_EMAIL` as a repository Actions secret containing the single approved email address. The job also needs the inherited `ASC_KEY_ID`, `ASC_ISSUER_ID`, and `ASC_KEY_P8` secrets. The team key needs permission to manage TestFlight groups and external testers for the app.

The workflow reuses the private external **Friends** group or creates it with the public link disabled. Apple requires an internal group first. If the app has no internal group and **Friends** needs to be created, the workflow creates an empty **Centerpoint Internal Setup** group with automatic distribution off. Enrollment stops if the Friends name is ambiguous, refers to an internal group, or has a public link enabled. [Apple’s external testing guide](https://developer.apple.com/help/app-store-connect/test-a-beta-version/invite-external-testers)

The job runs manually on `main` only. The CLI import accepts a single-row CSV and adds only missing memberships. [asc CLI reference](https://github.com/rorkai/App-Store-Connect-CLI/tree/7.22.1)

The workflow verifies membership in **Friends** and logs a generic success or failure. It grants no App Store Connect roles and assigns no builds. Seeing a build in TestFlight still requires an eligible build in that group. Apple may notify testers as part of normal TestFlight distribution.

## Internal testing

Once the internal workflow is on `main`, use **Actions → Enroll one internal TestFlight tester → Run workflow**. It uses the same tester secret and checks that the matching App Store Connect user has an eligible role and can access Centerpoint Stickers. The team key must be able to read users and manage TestFlight membership.

The workflow targets **Centerpoint Internal Setup** with automatic build distribution off. It verifies membership separately, preserves external group membership, and leaves account roles and invites to the App Store Connect organization alone.

If Apple refuses the API operation or the dedicated group is missing, open [Centerpoint Stickers in App Store Connect](https://appstoreconnect.apple.com/apps/6852648935/testflight). Under **Internal Testing**, select **Centerpoint Internal Setup** or create it with automatic distribution off. Open **Invite Testers** or the **+** next to **Testers**, select the existing account, and tap **Add**. Verify the account appears in the group’s tester list. If it is already listed, no action is needed. If it is absent from Apple’s eligibility picker, stop and check its existing access under **Users and Access**. [Apple’s internal testing guide](https://developer.apple.com/help/app-store-connect/test-a-beta-version/add-internal-testers/)
