import Foundation

public struct StatusHealthRow: Equatable, Identifiable, Sendable {
    public let name: String
    public let state: HealthState

    public var id: String { name }
}

public struct StatusPresentation: Equatable, Sendable {
    public let healthRows: [StatusHealthRow]
    public let sourceCount: Int
    public let chunkCount: Int
    public let indexSizeBytes: Int
    public let activeJobs: Int
    public let queuedJobs: Int
    public let lastScanAt: Date?
    public let failures: [FailureCount]
    public let indexingPaused: Bool

    public init(status: StatusResponse) {
        healthRows = [
            StatusHealthRow(name: "Service", state: status.service),
            StatusHealthRow(name: "SQLite", state: status.sqlite),
            StatusHealthRow(name: "Elasticsearch", state: status.elasticsearch),
            StatusHealthRow(name: "Ollama", state: status.ollama),
            StatusHealthRow(name: "Watcher", state: status.watcher),
        ]
        sourceCount = status.sourceCount
        chunkCount = status.chunkCount
        indexSizeBytes = status.indexSizeBytes
        activeJobs = status.activeJobs
        queuedJobs = status.queuedJobs
        lastScanAt = status.lastScanAt
        failures = status.failures.sorted { $0.errorCode < $1.errorCode }
        indexingPaused = status.indexingPaused
    }

    public var overallHealth: HealthState {
        if healthRows.contains(where: { $0.state == .unavailable }) {
            return .unavailable
        }
        if healthRows.contains(where: { $0.state == .degraded }) {
            return .degraded
        }
        return .healthy
    }
}
