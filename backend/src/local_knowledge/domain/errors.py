"""Typed errors safe to translate at interface boundaries."""

from __future__ import annotations


class LocalKnowledgeError(Exception):
    """Base class for expected application failures."""

    code = "local_knowledge_error"

    def __init__(self, public_message: str) -> None:
        super().__init__(public_message)
        self.public_message = public_message


class ValidationError(LocalKnowledgeError):
    code = "validation_error"


class ConsentRequiredError(LocalKnowledgeError):
    code = "consent_required"


class PathSecurityError(LocalKnowledgeError):
    code = "unsafe_path"


class SourceNotFoundError(LocalKnowledgeError):
    code = "source_not_found"


class UnsupportedSourceError(LocalKnowledgeError):
    code = "unsupported_source"


class SourceTooLargeError(LocalKnowledgeError):
    code = "source_too_large"


class EmptyDocumentError(LocalKnowledgeError):
    code = "empty_document"


class ImageOnlyDocumentError(EmptyDocumentError):
    """A PDF carried only images. OCR is deferred, so nothing was indexed."""

    code = "image_only_document"


class ExtractionLimitError(LocalKnowledgeError):
    """A parser limit protecting against malformed or adversarial input."""

    code = "extraction_limit_exceeded"


class RootOverlapError(LocalKnowledgeError):
    code = "root_overlap"


class RootNotFoundError(LocalKnowledgeError):
    code = "root_not_found"


class SchemaMismatchError(LocalKnowledgeError):
    """Persisted derived state does not match the current schema or model."""

    code = "schema_mismatch"


class DependencyUnavailableError(LocalKnowledgeError):
    code = "dependency_unavailable"


class AuthenticationError(LocalKnowledgeError):
    code = "authentication_failed"


class IndexingPausedError(LocalKnowledgeError):
    code = "indexing_paused"
