public enum SearchOverlayPresentation {
    public static func results(
        for state: SearchViewState,
        keeping previousResults: [SearchResult]
    ) -> [SearchResult] {
        switch state {
        case let .results(results):
            results
        case .loading:
            previousResults
        case .idle, .empty, .failed:
            []
        }
    }
}
