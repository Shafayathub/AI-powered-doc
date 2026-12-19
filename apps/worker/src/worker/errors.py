from enum import StrEnum


class DocumentErrorCode(StrEnum):
    """Mirrors DOCUMENT_ERROR_CODES in packages/shared/src/documents.ts."""

    UNSUPPORTED_TYPE = "UNSUPPORTED_TYPE"
    CORRUPTED_FILE = "CORRUPTED_FILE"
    ENCRYPTED_FILE = "ENCRYPTED_FILE"
    EMPTY_DOCUMENT = "EMPTY_DOCUMENT"
    FILE_MISSING = "FILE_MISSING"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class DocumentProcessingError(Exception):
    """A document cannot be processed; retrying will not help."""

    def __init__(self, code: DocumentErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
