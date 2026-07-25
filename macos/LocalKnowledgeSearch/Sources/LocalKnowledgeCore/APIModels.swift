import Foundation

public enum HealthState: String, Codable, Equatable, Sendable {
    case healthy
    case degraded
    case unavailable
}

public struct SearchRequest: Codable, Equatable, Sendable {
    public let query: String
    public let limit: Int
    public let rootIDs: [String]
    public let extensions: [String]
    public let createdAfter: Date?
    public let createdBefore: Date?
    public let modifiedAfter: Date?
    public let modifiedBefore: Date?

    public init(
        query: String,
        limit: Int = 10,
        rootIDs: [String] = [],
        extensions: [String] = [],
        createdAfter: Date? = nil,
        createdBefore: Date? = nil,
        modifiedAfter: Date? = nil,
        modifiedBefore: Date? = nil
    ) {
        self.query = query
        self.limit = limit
        self.rootIDs = rootIDs
        self.extensions = extensions
        self.createdAfter = createdAfter
        self.createdBefore = createdBefore
        self.modifiedAfter = modifiedAfter
        self.modifiedBefore = modifiedBefore
    }

    enum CodingKeys: String, CodingKey {
        case query
        case limit
        case rootIDs = "root_ids"
        case extensions
        case createdAfter = "created_after"
        case createdBefore = "created_before"
        case modifiedAfter = "modified_after"
        case modifiedBefore = "modified_before"
    }
}

public struct SearchResult: Codable, Equatable, Identifiable, Sendable {
    public let sourceID: String
    public let canonicalURI: String
    public let displayName: String
    public let `extension`: String
    public let createdAt: Date
    public let modifiedAt: Date
    public let fusedScore: Double
    public let snippet: String
    public let matchedChunkID: String
    public let supportingChunkIDs: [String]
    public let pageStart: Int?
    public let pageEnd: Int?
    public let slideNumber: Int?
    public let heading: String?

    public var id: String { sourceID }

    public init(
        sourceID: String,
        canonicalURI: String = "file:///approved/source",
        displayName: String,
        extension: String = ".md",
        createdAt: Date = .distantPast,
        modifiedAt: Date = .distantPast,
        fusedScore: Double = 0,
        snippet: String,
        matchedChunkID: String = "chunk",
        supportingChunkIDs: [String] = [],
        pageStart: Int? = nil,
        pageEnd: Int? = nil,
        slideNumber: Int? = nil,
        heading: String? = nil
    ) {
        self.sourceID = sourceID
        self.canonicalURI = canonicalURI
        self.displayName = displayName
        self.extension = `extension`
        self.createdAt = createdAt
        self.modifiedAt = modifiedAt
        self.fusedScore = fusedScore
        self.snippet = snippet
        self.matchedChunkID = matchedChunkID
        self.supportingChunkIDs = supportingChunkIDs
        self.pageStart = pageStart
        self.pageEnd = pageEnd
        self.slideNumber = slideNumber
        self.heading = heading
    }

    public var locationDescription: String? {
        if let slideNumber {
            return "Slide \(slideNumber)"
        }
        if let pageStart {
            if let pageEnd, pageEnd != pageStart {
                return "Pages \(pageStart)–\(pageEnd)"
            }
            return "Page \(pageStart)"
        }
        if let heading, !heading.isEmpty {
            return heading
        }
        return nil
    }

    enum CodingKeys: String, CodingKey {
        case sourceID = "source_id"
        case canonicalURI = "canonical_uri"
        case displayName = "display_name"
        case `extension`
        case createdAt = "created_at"
        case modifiedAt = "modified_at"
        case fusedScore = "fused_score"
        case snippet
        case matchedChunkID = "matched_chunk_id"
        case supportingChunkIDs = "supporting_chunk_ids"
        case pageStart = "page_start"
        case pageEnd = "page_end"
        case slideNumber = "slide_number"
        case heading
    }
}

public struct SearchResponse: Codable, Equatable, Sendable {
    public let results: [SearchResult]
}

public struct FailureCount: Codable, Equatable, Identifiable, Sendable {
    public let errorCode: String
    public let count: Int

    public var id: String { errorCode }

    enum CodingKeys: String, CodingKey {
        case errorCode = "error_code"
        case count
    }
}

public struct StatusResponse: Codable, Equatable, Sendable {
    public let service: HealthState
    public let sqlite: HealthState
    public let elasticsearch: HealthState
    public let ollama: HealthState
    public let watcher: HealthState
    public let sourceCount: Int
    public let chunkCount: Int
    public let indexSizeBytes: Int
    public let activeJobs: Int
    public let queuedJobs: Int
    public let failures: [FailureCount]
    public let lastScanAt: Date?
    public let indexingPaused: Bool
    public let schemaVersion: Int
    public let chunkingVersion: String
    public let embeddingModel: String

    public init(
        service: HealthState,
        sqlite: HealthState,
        elasticsearch: HealthState,
        ollama: HealthState,
        watcher: HealthState,
        sourceCount: Int,
        chunkCount: Int,
        indexSizeBytes: Int,
        activeJobs: Int,
        queuedJobs: Int,
        failures: [FailureCount],
        lastScanAt: Date?,
        indexingPaused: Bool,
        schemaVersion: Int,
        chunkingVersion: String,
        embeddingModel: String
    ) {
        self.service = service
        self.sqlite = sqlite
        self.elasticsearch = elasticsearch
        self.ollama = ollama
        self.watcher = watcher
        self.sourceCount = sourceCount
        self.chunkCount = chunkCount
        self.indexSizeBytes = indexSizeBytes
        self.activeJobs = activeJobs
        self.queuedJobs = queuedJobs
        self.failures = failures
        self.lastScanAt = lastScanAt
        self.indexingPaused = indexingPaused
        self.schemaVersion = schemaVersion
        self.chunkingVersion = chunkingVersion
        self.embeddingModel = embeddingModel
    }

    enum CodingKeys: String, CodingKey {
        case service
        case sqlite
        case elasticsearch
        case ollama
        case watcher
        case sourceCount = "source_count"
        case chunkCount = "chunk_count"
        case indexSizeBytes = "index_size_bytes"
        case activeJobs = "active_jobs"
        case queuedJobs = "queued_jobs"
        case failures
        case lastScanAt = "last_scan_at"
        case indexingPaused = "indexing_paused"
        case schemaVersion = "schema_version"
        case chunkingVersion = "chunking_version"
        case embeddingModel = "embedding_model"
    }
}

public struct RootResponse: Codable, Equatable, Identifiable, Sendable {
    public let rootID: String
    public let displayPath: String
    public let approvedAt: Date
    public let enabled: Bool
    public let paused: Bool
    public let extensions: [String]?
    public let maxFileBytes: Int?
    public let lastScanAt: Date?
    public let watcherHealth: HealthState
    public let errorCode: String?

    public var id: String { rootID }

    enum CodingKeys: String, CodingKey {
        case rootID = "root_id"
        case displayPath = "display_path"
        case approvedAt = "approved_at"
        case enabled
        case paused
        case extensions
        case maxFileBytes = "max_file_bytes"
        case lastScanAt = "last_scan_at"
        case watcherHealth = "watcher_health"
        case errorCode = "error_code"
    }
}

public struct SuggestedRoot: Codable, Equatable, Identifiable, Sendable {
    public let displayPath: String
    public let alreadyApproved: Bool

    public var id: String { displayPath }

    enum CodingKeys: String, CodingKey {
        case displayPath = "display_path"
        case alreadyApproved = "already_approved"
    }
}

public struct SourcesResponse: Codable, Equatable, Sendable {
    public let roots: [RootResponse]
    public let suggestions: [SuggestedRoot]
}

public struct SettingsResponse: Codable, Equatable, Sendable {
    public let extensions: [String]
    public let maxFileBytes: Int
    public let indexingPaused: Bool
    public let shortcut: String

    public init(
        extensions: [String],
        maxFileBytes: Int,
        indexingPaused: Bool,
        shortcut: String
    ) {
        self.extensions = extensions
        self.maxFileBytes = maxFileBytes
        self.indexingPaused = indexingPaused
        self.shortcut = shortcut
    }

    enum CodingKeys: String, CodingKey {
        case extensions
        case maxFileBytes = "max_file_bytes"
        case indexingPaused = "indexing_paused"
        case shortcut
    }
}

public struct AcceptedResponse: Codable, Equatable, Sendable {
    public let accepted: Bool
    public let queuedJobs: Int

    enum CodingKeys: String, CodingKey {
        case accepted
        case queuedJobs = "queued_jobs"
    }
}

struct AddRootRequest: Codable, Sendable {
    let path: String
}

struct UpdateSettingsRequest: Codable, Sendable {
    let extensions: [String]
    let maxFileBytes: Int
    let shortcut: String

    enum CodingKeys: String, CodingKey {
        case extensions
        case maxFileBytes = "max_file_bytes"
        case shortcut
    }
}

struct RescanRequest: Codable, Sendable {
    let rootID: String?

    enum CodingKeys: String, CodingKey {
        case rootID = "root_id"
    }
}

struct ErrorEnvelope: Codable, Sendable {
    struct Body: Codable, Sendable {
        let code: String
        let message: String
    }

    let error: Body
}
