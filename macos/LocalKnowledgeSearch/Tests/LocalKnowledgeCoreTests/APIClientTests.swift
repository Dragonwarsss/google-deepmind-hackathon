import Foundation
@testable import LocalKnowledgeCore
import XCTest

private struct StubTokenProvider: BearerTokenProviding {
    func bearerToken() throws -> String {
        "unit-test-token"
    }
}

private actor StubTransport: HTTPTransport {
    private let data: Data
    private let statusCode: Int
    private var requests: [URLRequest] = []

    init(json: String, statusCode: Int = 200) {
        data = Data(json.utf8)
        self.statusCode = statusCode
    }

    func data(for request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        requests.append(request)
        let response = HTTPURLResponse(
            url: request.url!,
            statusCode: statusCode,
            httpVersion: "HTTP/1.1",
            headerFields: ["Content-Type": "application/json"]
        )!
        return (data, response)
    }

    func lastRequest() -> URLRequest? {
        requests.last
    }
}

final class APIClientTests: XCTestCase {
    private let sourceID = "11111111-1111-4111-8111-111111111111"

    func testSearchDecodesTheLiveWireShapeAndAuthenticates() async throws {
        let transport = StubTransport(
            json: """
            {
              "results": [{
                "source_id": "\(sourceID)",
                "canonical_uri": "file:///approved/notes.md",
                "display_name": "notes.md",
                "extension": ".md",
                "created_at": "2026-07-25T12:00:00.123456Z",
                "modified_at": "2026-07-25T12:01:00Z",
                "fused_score": 0.03,
                "snippet": "A local snippet.",
                "matched_chunk_id": "chunk-1",
                "supporting_chunk_ids": ["chunk-2"],
                "page_start": null,
                "page_end": null,
                "slide_number": null,
                "heading": "Notes"
              }]
            }
            """
        )
        let client = try LocalKnowledgeAPIClient(
            tokenProvider: StubTokenProvider(),
            transport: transport
        )

        let results = try await client.search(SearchRequest(query: "local", limit: 10))

        XCTAssertEqual(results.count, 1)
        XCTAssertEqual(results[0].sourceID, sourceID)
        XCTAssertEqual(results[0].heading, "Notes")
        let capturedRequest = await transport.lastRequest()
        let request = try XCTUnwrap(capturedRequest)
        XCTAssertEqual(request.url?.path, "/v1/search")
        XCTAssertEqual(
            request.value(forHTTPHeaderField: "Authorization"),
            "Bearer unit-test-token"
        )
        let body = try XCTUnwrap(request.httpBody)
        let decoder = JSONDecoder()
        let decoded = try decoder.decode(SearchRequest.self, from: body)
        XCTAssertEqual(decoded.query, "local")
        XCTAssertEqual(decoded.limit, 10)
    }

    func testOpeningSendsOnlyTheValidatedIdentifierAndReceivesNoPath() async throws {
        let transport = StubTransport(
            json: #"{"accepted":true,"queued_jobs":0}"#
        )
        let client = try LocalKnowledgeAPIClient(
            tokenProvider: StubTokenProvider(),
            transport: transport
        )

        try await client.openSource(sourceID: sourceID)

        let capturedRequest = await transport.lastRequest()
        let request = try XCTUnwrap(capturedRequest)
        XCTAssertEqual(
            request.url?.path,
            "/v1/sources/\(sourceID)/open"
        )
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertNil(request.httpBody)
        XCTAssertNil(request.url?.query)
    }

    func testOpeningRejectsAPathBeforeItReachesTheTransport() async throws {
        let transport = StubTransport(
            json: #"{"accepted":true,"queued_jobs":0}"#
        )
        let client = try LocalKnowledgeAPIClient(
            tokenProvider: StubTokenProvider(),
            transport: transport
        )

        do {
            try await client.openSource(sourceID: "/private/tmp/outside.md")
            XCTFail("Expected an invalid identifier error")
        } catch {
            XCTAssertEqual(error as? APIError, .invalidIdentifier)
        }
        let capturedRequest = await transport.lastRequest()
        XCTAssertNil(capturedRequest)
    }

    func testDependencyFailureHasAnExplicitUserMessage() async throws {
        let transport = StubTransport(
            json: """
            {"error":{"code":"dependency_unavailable","message":"Search is unavailable"}}
            """,
            statusCode: 503
        )
        let client = try LocalKnowledgeAPIClient(
            tokenProvider: StubTokenProvider(),
            transport: transport
        )

        do {
            _ = try await client.search(SearchRequest(query: "anything"))
            XCTFail("Expected a dependency error")
        } catch let error as APIError {
            XCTAssertEqual(
                error.userMessage,
                "Elasticsearch or Ollama is not running."
            )
        }
    }

    func testClientRefusesANonLoopbackBaseURL() {
        XCTAssertThrowsError(
            try LocalKnowledgeAPIClient(
                baseURL: URL(string: "https://example.com/v1")!,
                tokenProvider: StubTokenProvider()
            )
        ) { error in
            XCTAssertEqual(error as? APIError, .invalidBaseURL)
        }
    }
}
