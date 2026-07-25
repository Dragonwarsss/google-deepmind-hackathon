import Combine
import Foundation

public enum SearchViewState: Equatable, Sendable {
    case idle
    case loading
    case results([SearchResult])
    case empty
    case failed(String)
}

@MainActor
public final class SearchCoordinator: ObservableObject {
    @Published public private(set) var query = ""
    @Published public private(set) var state: SearchViewState = .idle
    @Published public private(set) var selectedIndex = 0
    @Published public private(set) var openError: String?

    private let searchProvider: any SearchProviding
    private let sourceOpener: any SourceOpening
    private let debounceNanoseconds: UInt64
    private var searchTask: Task<Void, Never>?
    private var generation = 0

    public init(
        searchProvider: any SearchProviding,
        sourceOpener: any SourceOpening,
        debounceNanoseconds: UInt64 = 250_000_000
    ) {
        self.searchProvider = searchProvider
        self.sourceOpener = sourceOpener
        self.debounceNanoseconds = debounceNanoseconds
    }

    public func updateQuery(_ value: String) {
        query = value
        generation += 1
        let requestGeneration = generation
        selectedIndex = 0
        openError = nil
        searchTask?.cancel()

        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            state = .idle
            return
        }

        state = .loading
        searchTask = Task { [weak self, searchProvider, debounceNanoseconds] in
            do {
                if debounceNanoseconds > 0 {
                    try await Task.sleep(nanoseconds: debounceNanoseconds)
                }
                let results = try await searchProvider.search(
                    SearchRequest(query: trimmed, limit: 10)
                )
                try Task.checkCancellation()
                guard
                    let self,
                    self.generation == requestGeneration
                else {
                    return
                }
                self.state = results.isEmpty ? .empty : .results(results)
            } catch is CancellationError {
                return
            } catch let error as APIError {
                guard
                    let self,
                    !Task.isCancelled,
                    self.generation == requestGeneration
                else {
                    return
                }
                self.state = .failed(error.userMessage)
            } catch {
                guard
                    let self,
                    !Task.isCancelled,
                    self.generation == requestGeneration
                else {
                    return
                }
                self.state = .failed("Search could not be completed.")
            }
        }
    }

    public func moveSelection(by offset: Int) {
        guard case let .results(results) = state, !results.isEmpty else {
            return
        }
        selectedIndex = min(max(selectedIndex + offset, 0), results.count - 1)
    }

    public func select(_ index: Int) {
        guard case let .results(results) = state, results.indices.contains(index) else {
            return
        }
        selectedIndex = index
    }

    @discardableResult
    public func openSelected() async -> Bool {
        guard
            case let .results(results) = state,
            results.indices.contains(selectedIndex)
        else {
            return false
        }
        openError = nil
        do {
            try await sourceOpener.openSource(sourceID: results[selectedIndex].sourceID)
            return true
        } catch let error as APIError {
            openError = error.userMessage
            return false
        } catch {
            openError = "The selected file could not be opened."
            return false
        }
    }

    @discardableResult
    public func open(_ result: SearchResult) async -> Bool {
        openError = nil
        do {
            try await sourceOpener.openSource(sourceID: result.sourceID)
            return true
        } catch let error as APIError {
            openError = error.userMessage
            return false
        } catch {
            openError = "The selected file could not be opened."
            return false
        }
    }

    public func reset() {
        searchTask?.cancel()
        searchTask = nil
        generation += 1
        query = ""
        state = .idle
        selectedIndex = 0
        openError = nil
    }
}
