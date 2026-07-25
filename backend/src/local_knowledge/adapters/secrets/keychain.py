"""Secrets from the macOS Keychain.

Bearer tokens and the Elasticsearch password live only here. They are never
written to configuration files, SQLite, logs, status responses, or Docker Compose,
and this module never returns a secret to a log call.
"""

from __future__ import annotations

import secrets
from typing import Final

import keyring
from keyring.errors import KeyringError

from local_knowledge.application.config import APPLICATION_NAME
from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.domain.errors import DependencyUnavailableError

_LOGGER = get_logger("secrets.keychain")

SERVICE_NAME: Final = f"com.localknowledge.{APPLICATION_NAME}"
API_TOKEN_ACCOUNT: Final = "api-bearer-token"
ELASTICSEARCH_ACCOUNT: Final = "elasticsearch-password"
TOKEN_BYTES: Final = 32


class KeychainSecretProvider:
    def __init__(self, service_name: str = SERVICE_NAME) -> None:
        self._service_name = service_name

    def api_token(self) -> str:
        """Return the local bearer token, generating one on first use."""
        existing = self._read(API_TOKEN_ACCOUNT)
        if existing:
            return existing
        generated = secrets.token_urlsafe(TOKEN_BYTES)
        self._write(API_TOKEN_ACCOUNT, generated)
        log_event(_LOGGER, 20, "api_token_created")
        return generated

    def elasticsearch_password(self) -> str:
        password = self._read(ELASTICSEARCH_ACCOUNT)
        if not password:
            raise DependencyUnavailableError(
                "No Elasticsearch password is stored in the Keychain. Add it with: "
                f"security add-generic-password -s {self._service_name} "
                f"-a {ELASTICSEARCH_ACCOUNT} -w"
            )
        return password

    def store_elasticsearch_password(self, password: str) -> None:
        if not password:
            raise ValueError("The Elasticsearch password cannot be empty")
        self._write(ELASTICSEARCH_ACCOUNT, password)
        log_event(_LOGGER, 20, "elasticsearch_password_stored")

    def rotate_api_token(self) -> str:
        generated = secrets.token_urlsafe(TOKEN_BYTES)
        self._write(API_TOKEN_ACCOUNT, generated)
        log_event(_LOGGER, 20, "api_token_rotated")
        return generated

    def _read(self, account: str) -> str | None:
        try:
            return keyring.get_password(self._service_name, account)
        except KeyringError as error:
            raise DependencyUnavailableError(
                "The system Keychain is unavailable"
            ) from error

    def _write(self, account: str, value: str) -> None:
        try:
            keyring.set_password(self._service_name, account, value)
        except KeyringError as error:
            raise DependencyUnavailableError(
                "The system Keychain rejected the write"
            ) from error


class InMemorySecretProvider:
    """For tests and stdio MCP sessions that supply their own token."""

    def __init__(self, api_token: str, elasticsearch_password: str = "") -> None:
        if not api_token:
            raise ValueError("An API token is required")
        self._api_token = api_token
        self._elasticsearch_password = elasticsearch_password

    def api_token(self) -> str:
        return self._api_token

    def elasticsearch_password(self) -> str:
        if not self._elasticsearch_password:
            raise DependencyUnavailableError("No Elasticsearch password was provided")
        return self._elasticsearch_password
