import Combine
import Foundation

@MainActor
public protocol FolderChoosing: AnyObject {
    func chooseFolderPath() -> String?
}

@MainActor
public final class RootConsentCoordinator: ObservableObject {
    @Published public private(set) var errorMessage: String?

    private let picker: any FolderChoosing
    private let rootAdder: any RootAdding

    public init(picker: any FolderChoosing, rootAdder: any RootAdding) {
        self.picker = picker
        self.rootAdder = rootAdder
    }

    @discardableResult
    public func chooseAndAdd() async -> RootResponse? {
        errorMessage = nil
        guard let path = picker.chooseFolderPath() else {
            return nil
        }
        do {
            return try await rootAdder.addRoot(path: path)
        } catch let error as APIError {
            errorMessage = error.userMessage
            return nil
        } catch {
            errorMessage = "The selected folder could not be added."
            return nil
        }
    }
}
