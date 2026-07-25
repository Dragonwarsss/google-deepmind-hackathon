import Foundation
@testable import LocalKnowledgeCore
import XCTest

@MainActor
private final class FakeFolderPicker: FolderChoosing {
    var selectedPath: String?

    func chooseFolderPath() -> String? {
        selectedPath
    }
}

private actor RecordingRootAdder: RootAdding {
    private var paths: [String] = []

    func addRoot(path: String) async throws -> RootResponse {
        paths.append(path)
        return RootResponse(
            rootID: "11111111-1111-4111-8111-111111111111",
            displayPath: "~/Chosen",
            approvedAt: .distantPast,
            enabled: true,
            paused: false,
            extensions: nil,
            maxFileBytes: nil,
            lastScanAt: nil,
            watcherHealth: .healthy,
            errorCode: nil
        )
    }

    func receivedPaths() -> [String] {
        paths
    }
}

@MainActor
final class RootConsentCoordinatorTests: XCTestCase {
    func testCancellingThePickerNeverSendsAPath() async {
        let picker = FakeFolderPicker()
        let adder = RecordingRootAdder()
        let coordinator = RootConsentCoordinator(picker: picker, rootAdder: adder)

        let result = await coordinator.chooseAndAdd()
        let receivedPaths = await adder.receivedPaths()

        XCTAssertNil(result)
        XCTAssertEqual(receivedPaths, [])
    }

    func testOnlyTheExplicitPickerSelectionIsSent() async {
        let picker = FakeFolderPicker()
        picker.selectedPath = "/explicitly/chosen"
        let adder = RecordingRootAdder()
        let coordinator = RootConsentCoordinator(picker: picker, rootAdder: adder)

        let result = await coordinator.chooseAndAdd()
        let receivedPaths = await adder.receivedPaths()

        XCTAssertEqual(result?.displayPath, "~/Chosen")
        XCTAssertEqual(
            receivedPaths,
            ["/explicitly/chosen"]
        )
    }
}
