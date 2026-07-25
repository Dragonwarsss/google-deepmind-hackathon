import Foundation
@testable import LocalKnowledgeCore
import XCTest

final class StatusPresentationTests: XCTestCase {
    func testEveryDependencyAndOperationalMetricIsPresentedIndependently() {
        let scanDate = Date(timeIntervalSince1970: 1_700_000_000)
        let status = StatusResponse(
            service: .degraded,
            sqlite: .healthy,
            elasticsearch: .unavailable,
            ollama: .healthy,
            watcher: .degraded,
            sourceCount: 82,
            chunkCount: 963,
            indexSizeBytes: 4_337_610,
            activeJobs: 2,
            queuedJobs: 7,
            failures: [
                FailureCount(errorCode: "z_error", count: 2),
                FailureCount(errorCode: "a_error", count: 4),
            ],
            lastScanAt: scanDate,
            indexingPaused: false,
            schemaVersion: 1,
            chunkingVersion: "paragraph-v1",
            embeddingModel: "embeddinggemma"
        )

        let presentation = StatusPresentation(status: status)

        XCTAssertEqual(
            presentation.healthRows,
            [
                StatusHealthRow(name: "Service", state: .degraded),
                StatusHealthRow(name: "SQLite", state: .healthy),
                StatusHealthRow(name: "Elasticsearch", state: .unavailable),
                StatusHealthRow(name: "Ollama", state: .healthy),
                StatusHealthRow(name: "Watcher", state: .degraded),
            ]
        )
        XCTAssertEqual(presentation.overallHealth, .unavailable)
        XCTAssertEqual(presentation.sourceCount, 82)
        XCTAssertEqual(presentation.chunkCount, 963)
        XCTAssertEqual(presentation.indexSizeBytes, 4_337_610)
        XCTAssertEqual(presentation.activeJobs, 2)
        XCTAssertEqual(presentation.queuedJobs, 7)
        XCTAssertEqual(presentation.lastScanAt, scanDate)
        XCTAssertEqual(
            presentation.failures.map(\.errorCode),
            ["a_error", "z_error"]
        )
    }
}
