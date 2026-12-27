import XCTest

final class CenterpointUITests: XCTestCase {
    func testBrowseBlockListAndConsentControls() {
        let app = XCUIApplication()
        app.launch()

        XCTAssertTrue(app.navigationBars["Browse Packs"].waitForExistence(timeout: 10))
        app.buttons["Catalog Options"].tap()
        app.buttons["Blocked Publishers"].tap()
        XCTAssertTrue(app.staticTexts["No blocked publishers"].waitForExistence(timeout: 5))
        app.buttons["Done"].tap()

        app.tabBars.buttons["Submit"].tap()
        XCTAssertTrue(app.navigationBars["Submit a Pack"].exists)
        XCTAssertTrue(app.buttons["Choose File"].exists)
        XCTAssertTrue(app.buttons["Sign In"].exists || app.staticTexts["Sign-in is unavailable in this build."].exists)
        XCTAssertFalse(app.buttons["Sign Out"].exists)
        XCTAssertFalse(app.buttons["Send for Review"].isEnabled)
    }

    func testCreateReopenAndDeletePersonalDraft() {
        let app = XCUIApplication()
        let name = "Studio draft \(UUID().uuidString.prefix(6))"
        app.launch()
        app.tabBars.buttons["My Packs"].tap()
        XCTAssertTrue(app.buttons["new-pack"].waitForExistence(timeout: 10))
        app.buttons["new-pack"].tap()

        let field = app.textFields["Pack name"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        field.typeText(name)
        app.buttons["Save"].tap()
        XCTAssertTrue(app.staticTexts[name].waitForExistence(timeout: 5))

        app.terminate()
        app.launch()
        app.tabBars.buttons["My Packs"].tap()
        XCTAssertTrue(app.staticTexts[name].waitForExistence(timeout: 5))
        app.staticTexts[name].tap()
        XCTAssertTrue(app.navigationBars["Edit Pack"].waitForExistence(timeout: 5))
        let add = app.buttons["Add to WhatsApp"]
        if !add.isHittable { app.swipeUp() }
        XCTAssertFalse(add.isEnabled)
        let delete = app.buttons["Delete Pack"]
        if !delete.isHittable { app.swipeUp() }
        delete.tap()
        let confirm = app.buttons["Delete"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        confirm.tap()
        let row = app.staticTexts[name]
        XCTAssertTrue(app.navigationBars["Edit Pack"].waitForNonExistence(timeout: 10))
        XCTAssertTrue(row.waitForNonExistence(timeout: 10))

        app.terminate()
        app.launch()
        app.tabBars.buttons["My Packs"].tap()
        XCTAssertTrue(app.buttons["new-pack"].waitForExistence(timeout: 10))
        XCTAssertFalse(row.exists)
    }
}
