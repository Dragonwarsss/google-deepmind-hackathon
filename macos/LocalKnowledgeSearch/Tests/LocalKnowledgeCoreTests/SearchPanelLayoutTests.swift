@testable import LocalKnowledgeCore
import XCTest

final class SearchPanelLayoutTests: XCTestCase {
    func testAResultlessPanelIsOnlyTheSearchBar() {
        XCTAssertEqual(
            SearchPanelLayout.panelHeight(for: 0),
            SearchPanelLayout.collapsedHeight
        )
        XCTAssertEqual(SearchPanelLayout.resultsHeight(for: 0), 0)
        XCTAssertEqual(
            SearchPanelLayout.cornerRadius,
            SearchPanelLayout.collapsedHeight / 2
        )
    }

    func testThePanelGrowsOnlyEnoughForItsResults() {
        let oneResult = SearchPanelLayout.panelHeight(for: 1)
        let twoResults = SearchPanelLayout.panelHeight(for: 2)

        XCTAssertGreaterThan(oneResult, SearchPanelLayout.collapsedHeight)
        XCTAssertGreaterThan(twoResults, oneResult)
    }

    func testManyResultsNeverCreateAnOversizedPanel() {
        XCTAssertEqual(
            SearchPanelLayout.resultsHeight(for: 50),
            SearchPanelLayout.maximumResultsHeight
        )
    }

    func testTheCollapsedBarIsCenteredInTheVisibleScreen() {
        let screen = CGRect(x: 100, y: 200, width: 1_200, height: 800)

        XCTAssertEqual(
            SearchPanelLayout.centeredBarOrigin(in: screen),
            CGPoint(x: 380, y: 570)
        )
    }
}
