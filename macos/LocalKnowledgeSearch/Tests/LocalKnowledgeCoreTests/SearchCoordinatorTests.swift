import Foundation
@testable import LocalKnowledgeCore
import XCTest

private actor SlowSearchProvider: SearchProviding {
    func search(_ request: SearchRequest) async throws -> [SearchResult] {
        if request.query == "old" {
            // Deliberately ignore cancellation to model an uncooperative transport.
            try? await Task.sleep(nanoseconds: 180_000_000)
        }
        return [
            SearchResult(
                sourceID: request.query == "old"
                    ? "11111111-1111-4111-8111-111111111111"
                    : "22222222-2222-4222-8222-222222222222",
                displayName: "\(request.query).md",
                snippet: request.query
            )
        ]
    }
}

private actor RecordingSourceOpener: SourceOpening {
    private var identifiers: [String] = []

    func openSource(sourceID: String) async throws {
        identifiers.append(sourceID)
    }

    func openedIdentifiers() -> [String] {
        identifiers
    }
}

private actor FailingSearchProvider: SearchProviding {
    func search(_: SearchRequest) async throws -> [SearchResult] {
        throw APIError.server(
            status: 503,
            code: "dependency_unavailable",
            message: "Search is unavailable"
        )
    }
}

final class SearchCoordinatorTests: XCTestCase {
    func testAStaleCancelledQueryCannotOverwriteTheNewerResult() async throws {
        let provider = SlowSearchProvider()
        let opener = RecordingSourceOpener()
        let coordinator = await MainActor.run {
            SearchCoordinator(
                searchProvider: provider,
                sourceOpener: opener,
                debounceNanoseconds: 0
            )
        }

        await MainActor.run { coordinator.updateQuery("old") }
        try await Task.sleep(nanoseconds: 20_000_000)
        await MainActor.run { coordinator.updateQuery("new") }
        try await Task.sleep(nanoseconds: 250_000_000)

        let state = await MainActor.run { coordinator.state }
        guard case let .results(results) = state else {
            return XCTFail("Expected results, got \(state)")
        }
        XCTAssertEqual(results.map(\.displayName), ["new.md"])
    }

    func testKeyboardSelectionAndOpenUseTheSelectedIdentifier() async throws {
        let provider = SlowSearchProvider()
        let opener = RecordingSourceOpener()
        let coordinator = await MainActor.run {
            SearchCoordinator(
                searchProvider: provider,
                sourceOpener: opener,
                debounceNanoseconds: 0
            )
        }
        await MainActor.run { coordinator.updateQuery("new") }
        try await Task.sleep(nanoseconds: 30_000_000)

        let opened = await coordinator.openSelected()
        let identifiers = await opener.openedIdentifiers()

        XCTAssertTrue(opened)
        XCTAssertEqual(
            identifiers,
            ["22222222-2222-4222-8222-222222222222"]
        )
    }

    func testDependencyUnavailableIsNotRenderedAsEmptyResults() async throws {
        let opener = RecordingSourceOpener()
        let coordinator = await MainActor.run {
            SearchCoordinator(
                searchProvider: FailingSearchProvider(),
                sourceOpener: opener,
                debounceNanoseconds: 0
            )
        }
        await MainActor.run { coordinator.updateQuery("query") }
        try await Task.sleep(nanoseconds: 30_000_000)

        let state = await MainActor.run { coordinator.state }
        XCTAssertEqual(
            state,
            .failed("Elasticsearch or Ollama is not running.")
        )
    }
}
