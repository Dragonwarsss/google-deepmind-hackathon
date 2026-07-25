import AppKit
import LocalKnowledgeCore

@MainActor
final class OpenPanelFolderPicker: FolderChoosing {
    func chooseFolderPath() -> String? {
        let panel = NSOpenPanel()
        panel.title = "Choose a folder to index"
        panel.message = "Local Knowledge Search reads only folders you explicitly add."
        panel.prompt = "Add Folder"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = false
        panel.resolvesAliases = false
        guard panel.runModal() == .OK else {
            return nil
        }
        return panel.url?.path
    }
}
