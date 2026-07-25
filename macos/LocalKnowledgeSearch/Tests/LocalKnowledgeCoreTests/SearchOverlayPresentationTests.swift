@testable import LocalKnowledgeCore
import XCTest

final class SearchOverlayPresentationTests: XCTestCase {
    private let previous = [
        SearchResult(
            sourceID: "11111111-1111-4111-8111-111111111111",
            displayName: "Previous.pdf",
            snippet: "Previous result"
        )
    ]

    func testLoadingKeepsThePreviousResultsVisible() {
        XCTAssertEqual(
            SearchOverlayPresentation.results(
                for: .loading,
                keeping: previous
            ),
            previous
        )
    }

    func testCompletedSearchReplacesThePreviousResults() {
        let replacement = [
            SearchResult(
                sourceID: "22222222-2222-4222-8222-222222222222",
                displayName: "Replacement.pdf",
                snippet: "Replacement result"
            )
        ]

        XCTAssertEqual(
            SearchOverlayPresentation.results(
                for: .results(replacement),
                keeping: previous
            ),
            replacement
        )
    }

    func testTerminalResultlessStatesCollapseThePanel() {
        XCTAssertEqual(
            SearchOverlayPresentation.results(for: .idle, keeping: previous),
            []
        )
        XCTAssertEqual(
            SearchOverlayPresentation.results(for: .empty, keeping: previous),
            []
        )
        XCTAssertEqual(
            SearchOverlayPresentation.results(
                for: .failed("Unavailable"),
                keeping: previous
            ),
            []
        )
    }
}
