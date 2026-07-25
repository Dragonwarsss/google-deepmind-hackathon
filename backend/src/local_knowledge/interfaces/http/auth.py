"""Bearer authentication for every non-health request.

The token lives in the Keychain and is compared in constant time. There is no
"local requests are trusted" shortcut: any process on this Mac can reach a
loopback port, so loopback binding is a network boundary, not an identity.
"""

from __future__ import annotations

import json
import secrets

from fastapi import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from local_knowledge.domain.errors import AuthenticationError
from local_knowledge.domain.ports import SecretProvider

_SCHEME = "bearer"

_UNAUTHORIZED_BODY = json.dumps(
    {"error": {"code": AuthenticationError.code, "message": "Authentication required"}}
).encode()


def extract_bearer_token(header_value: str | None) -> str:
    if not header_value:
        raise AuthenticationError("Authentication is required")
    scheme, _, token = header_value.partition(" ")
    if scheme.lower() != _SCHEME or not token.strip():
        raise AuthenticationError("Authentication is required")
    return token.strip()


def token_matches(presented: str | None, expected: str) -> bool:
    try:
        return secrets.compare_digest(extract_bearer_token(presented), expected)
    except AuthenticationError:
        return False


class BearerTokenGuard:
    def __init__(self, secrets_provider: SecretProvider) -> None:
        self._secrets = secrets_provider

    async def __call__(self, request: Request) -> None:
        presented = extract_bearer_token(request.headers.get("authorization"))
        if not secrets.compare_digest(presented, self._secrets.api_token()):
            raise AuthenticationError("Authentication failed")


class BearerAuthAsgiGuard:
    """Bearer authentication for a mounted ASGI sub-application.

    A mounted app never sees the router's dependencies, so the MCP transport needs
    its own gate rather than inheriting the REST one. Both read the same Keychain
    token, so there is only one credential to manage.
    """

    def __init__(self, app: ASGIApp, secrets_provider: SecretProvider) -> None:
        self._app = app
        self._secrets = secrets_provider

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        header = next(
            (
                value.decode("latin-1")
                for key, value in scope.get("headers", [])
                if key == b"authorization"
            ),
            None,
        )
        if not token_matches(header, self._secrets.api_token()):
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(_UNAUTHORIZED_BODY)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": _UNAUTHORIZED_BODY})
            return
        await self._app(scope, receive, send)
