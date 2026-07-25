import Foundation

public protocol HTTPTransport: Sendable {
    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse)
}

public actor URLSessionTransport: HTTPTransport {
    private let session: URLSession

    public init() {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 15
        configuration.timeoutIntervalForResource = 30
        configuration.waitsForConnectivity = false
        session = URLSession(configuration: configuration)
    }

    public func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await session.data(for: request)
        guard let httpResponse = response as? HTTPURLResponse else {
            throw APIError.invalidResponse
        }
        return (data, httpResponse)
    }
}

public protocol BearerTokenProviding: Sendable {
    func bearerToken() throws -> String
}

public protocol SearchProviding: Sendable {
    func search(_ request: SearchRequest) async throws -> [SearchResult]
}

public protocol SourceOpening: Sendable {
    func openSource(sourceID: String) async throws
}

public protocol SettingsUpdating: Sendable {
    func updateSettings(_ settings: SettingsResponse) async throws -> SettingsResponse
}

public protocol RootAdding: Sendable {
    func addRoot(path: String) async throws -> RootResponse
}

public protocol KnowledgeAPI:
    SearchProviding,
    SourceOpening,
    SettingsUpdating,
    RootAdding,
    Sendable
{
    func status() async throws -> StatusResponse
    func sources() async throws -> SourcesResponse
    func settings() async throws -> SettingsResponse
    func removeRoot(rootID: String) async throws
    func rescan(rootID: String?) async throws -> Int
    func pauseIndexing() async throws -> SettingsResponse
    func resumeIndexing() async throws -> SettingsResponse
}

public enum APIError: Error, Equatable, Sendable {
    case invalidBaseURL
    case invalidIdentifier
    case missingCredential
    case invalidResponse
    case cannotReachService
    case server(status: Int, code: String, message: String)

    public var userMessage: String {
        switch self {
        case .invalidBaseURL:
            "The local API address is invalid."
        case .invalidIdentifier:
            "The selected item has an invalid identifier."
        case .missingCredential:
            "The API token is unavailable in Keychain."
        case .invalidResponse:
            "The local service returned an unreadable response."
        case .cannotReachService:
            "Local Knowledge Search is not running."
        case let .server(_, code, message):
            switch code {
            case "dependency_unavailable":
                "Elasticsearch or Ollama is not running."
            case "authentication_failed":
                "The local API token was rejected. Check Keychain access."
            case "source_not_found":
                "That file is no longer indexed."
            case "unsafe_path":
                "That file can no longer be opened safely."
            default:
                message
            }
        }
    }
}

public actor LocalKnowledgeAPIClient: KnowledgeAPI {
    public static let defaultBaseURL = URL(string: "http://127.0.0.1:8765/v1")!

    private let baseURL: URL
    private let tokenProvider: any BearerTokenProviding
    private let transport: any HTTPTransport
    private let encoder: JSONEncoder
    private let decoder: JSONDecoder

    public init(
        baseURL: URL = LocalKnowledgeAPIClient.defaultBaseURL,
        tokenProvider: any BearerTokenProviding,
        transport: any HTTPTransport = URLSessionTransport()
    ) throws {
        guard
            baseURL.scheme == "http",
            baseURL.host == "127.0.0.1",
            baseURL.path == "/v1"
        else {
            throw APIError.invalidBaseURL
        }
        self.baseURL = baseURL
        self.tokenProvider = tokenProvider
        self.transport = transport

        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        self.encoder = encoder

        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .custom { decoder in
            let container = try decoder.singleValueContainer()
            let value = try container.decode(String.self)
            if let date = Self.parseDate(value) {
                return date
            }
            throw DecodingError.dataCorruptedError(
                in: container,
                debugDescription: "Expected an ISO-8601 timestamp"
            )
        }
        self.decoder = decoder
    }

    public func search(_ request: SearchRequest) async throws -> [SearchResult] {
        let response: SearchResponse = try await send(
            method: "POST",
            components: ["search"],
            body: request
        )
        return response.results
    }

    public func status() async throws -> StatusResponse {
        try await send(method: "GET", components: ["status"])
    }

    public func sources() async throws -> SourcesResponse {
        try await send(method: "GET", components: ["sources"])
    }

    public func settings() async throws -> SettingsResponse {
        try await send(method: "GET", components: ["settings"])
    }

    public func addRoot(path: String) async throws -> RootResponse {
        try await send(
            method: "POST",
            components: ["sources"],
            body: AddRootRequest(path: path)
        )
    }

    public func removeRoot(rootID: String) async throws {
        let _: AcceptedResponse = try await send(
            method: "DELETE",
            components: ["sources", try validatedIdentifier(rootID)]
        )
    }

    public func updateSettings(
        _ settings: SettingsResponse
    ) async throws -> SettingsResponse {
        try await send(
            method: "PUT",
            components: ["settings"],
            body: UpdateSettingsRequest(
                extensions: settings.extensions,
                maxFileBytes: settings.maxFileBytes,
                shortcut: settings.shortcut
            )
        )
    }

    public func rescan(rootID: String?) async throws -> Int {
        let validated = try rootID.map(validatedIdentifier)
        let response: AcceptedResponse = try await send(
            method: "POST",
            components: ["index", "rescan"],
            body: RescanRequest(rootID: validated)
        )
        return response.queuedJobs
    }

    public func pauseIndexing() async throws -> SettingsResponse {
        try await send(method: "POST", components: ["index", "pause"])
    }

    public func resumeIndexing() async throws -> SettingsResponse {
        try await send(method: "POST", components: ["index", "resume"])
    }

    public func openSource(sourceID: String) async throws {
        let _: AcceptedResponse = try await send(
            method: "POST",
            components: ["sources", try validatedIdentifier(sourceID), "open"]
        )
    }

    private func validatedIdentifier(_ value: String) throws -> String {
        guard UUID(uuidString: value) != nil else {
            throw APIError.invalidIdentifier
        }
        return value
    }

    private func send<Response: Decodable & Sendable>(
        method: String,
        components: [String]
    ) async throws -> Response {
        try await send(method: method, components: components, bodyData: nil)
    }

    private func send<Response: Decodable & Sendable, Body: Encodable & Sendable>(
        method: String,
        components: [String],
        body: Body
    ) async throws -> Response {
        let data = try encoder.encode(body)
        return try await send(method: method, components: components, bodyData: data)
    }

    private func send<Response: Decodable & Sendable>(
        method: String,
        components: [String],
        bodyData: Data?
    ) async throws -> Response {
        var url = baseURL
        for component in components {
            url.appendPathComponent(component)
        }
        guard url.scheme == "http", url.host == "127.0.0.1" else {
            throw APIError.invalidBaseURL
        }

        let token = try tokenProvider.bearerToken()
        guard !token.isEmpty else {
            throw APIError.missingCredential
        }

        var request = URLRequest(url: url)
        request.httpMethod = method
        request.httpBody = bodyData
        request.timeoutInterval = 15
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        if bodyData != nil {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }

        let data: Data
        let response: HTTPURLResponse
        do {
            (data, response) = try await transport.data(for: request)
        } catch let error as APIError {
            throw error
        } catch {
            throw APIError.cannotReachService
        }

        guard (200..<300).contains(response.statusCode) else {
            if let envelope = try? decoder.decode(ErrorEnvelope.self, from: data) {
                throw APIError.server(
                    status: response.statusCode,
                    code: envelope.error.code,
                    message: envelope.error.message
                )
            }
            throw APIError.invalidResponse
        }

        do {
            return try decoder.decode(Response.self, from: data)
        } catch {
            throw APIError.invalidResponse
        }
    }

    private static func parseDate(_ value: String) -> Date? {
        let fractional = ISO8601DateFormatter()
        fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = fractional.date(from: value) {
            return date
        }
        let wholeSeconds = ISO8601DateFormatter()
        wholeSeconds.formatOptions = [.withInternetDateTime]
        return wholeSeconds.date(from: value)
    }
}
