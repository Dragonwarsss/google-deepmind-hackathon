import Foundation
import Security

public struct KeychainTokenProvider: BearerTokenProviding {
    public static let service = "com.localknowledge.LocalKnowledgeSearch"
    public static let account = "api-bearer-token"

    public init() {}

    public func bearerToken() throws -> String {
        let query: [CFString: Any] = [
            kSecClass: kSecClassGenericPassword,
            kSecAttrService: Self.service,
            kSecAttrAccount: Self.account,
            kSecReturnData: true,
            kSecMatchLimit: kSecMatchLimitOne,
        ]
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard
            status == errSecSuccess,
            let data = result as? Data,
            let token = String(data: data, encoding: .utf8),
            !token.isEmpty
        else {
            throw APIError.missingCredential
        }
        return token
    }
}
