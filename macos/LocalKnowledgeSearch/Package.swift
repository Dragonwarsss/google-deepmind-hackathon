// swift-tools-version: 6.2

import PackageDescription

let package = Package(
    name: "LocalKnowledgeSearch",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .library(
            name: "LocalKnowledgeCore",
            targets: ["LocalKnowledgeCore"]
        ),
        .executable(
            name: "LocalKnowledgeSearch",
            targets: ["LocalKnowledgeSearch"]
        ),
    ],
    targets: [
        .target(
            name: "LocalKnowledgeCore",
            linkerSettings: [
                .linkedFramework("Security")
            ]
        ),
        .executableTarget(
            name: "LocalKnowledgeSearch",
            dependencies: ["LocalKnowledgeCore"],
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("AVFoundation"),
                .linkedFramework("Carbon"),
                .linkedFramework("Security"),
                .linkedFramework("Speech"),
            ]
        ),
        .testTarget(
            name: "LocalKnowledgeCoreTests",
            dependencies: ["LocalKnowledgeCore"]
        ),
    ]
)
